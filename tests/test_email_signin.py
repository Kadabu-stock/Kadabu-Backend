"""Email sign-in (SIGNIN_CHANNEL=email, the channel in use): a 6-digit code is emailed through Resend."""

import pytest
from sqlalchemy import select

from app.config import Config
from app.extensions import db
from app.mailer import EmailNotSent, deliver, normalise_email, resend_payload
from app.models import Notification, OtpCode, User
from tests.conftest import ORIGIN, admin_sign_in, last_code, sign_in

API = "/api/v1"
OWNER, MUSA, SANI, FATIMA = "+2348030001002", "+2348030001003", "+2348030001007", "+2348030001009"
UMAR_EMAIL, MUSA_EMAIL, SANI_EMAIL, FATIMA_EMAIL = (
    "umar@kadabu.test",
    "musa@kadabu.test",
    "sani@kadabu.test",
    "fatima@kadabu.test",
)


def post(c, path, body=None):
    return c.post(API + path, json=body or {}, headers=ORIGIN)


def patch(c, path, body):
    return c.patch(API + path, json=body, headers=ORIGIN)


def user(phone):
    return db.session.execute(select(User).where(User.phone == phone, User.removed_at.is_(None))).scalar_one()


def outbox(app):
    return app.extensions["email_outbox"]


# ---- Asking for a code ----


def test_email_is_the_default_channel():
    import os

    saved = os.environ.pop("SIGNIN_CHANNEL")
    try:
        assert Config().SIGNIN_CHANNEL == "email"
    finally:
        os.environ["SIGNIN_CHANNEL"] = saved


def test_known_and_unknown_email_get_the_same_answer_and_only_known_gets_mail(app, client, seeded):
    known = post(client, "/auth/otp/send", {"email": UMAR_EMAIL})
    unknown = post(client, "/auth/otp/send", {"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json == unknown.json == {"sent": True, "channel": "email", "expiresInSeconds": 600}
    assert [to for to, _, _ in outbox(app)] == [UMAR_EMAIL]
    to, subject, text = outbox(app)[0]
    code = last_code(app, UMAR_EMAIL)
    assert code in subject and code in text and "10 minutes" in text
    row = db.session.execute(select(OtpCode)).scalar_one()
    assert row.email == UMAR_EMAIL and row.phone is None and code not in row.code_hash


def test_email_is_matched_ignoring_case_and_spaces(app, client, seeded):
    assert post(client, "/auth/otp/send", {"email": "  UMAR@Kadabu.Test "}).status_code == 200
    code = last_code(app, UMAR_EMAIL)
    r = post(client, "/auth/otp/verify", {"email": "Umar@kadabu.test", "code": code})
    assert r.status_code == 200, r.json
    me = client.get(API + "/me").json
    assert me["user"]["email"] == UMAR_EMAIL and me["activeRole"] == "owner"


def test_bad_email_and_phone_bodies_are_refused(app, client, seeded):
    assert post(client, "/auth/otp/send", {"email": "not-an-email"}).status_code == 400
    assert post(client, "/auth/otp/send", {"phone": "12"}).status_code == 400
    assert post(client, "/auth/otp/send", {}).status_code == 400  # one of email / phone is needed
    both = post(client, "/auth/otp/send", {"email": UMAR_EMAIL, "phone": OWNER})
    assert both.status_code == 400 and both.json["error"]["code"] == "VALIDATION"
    assert outbox(app) == []


# ---- Signing in by typing the phone number (the code still goes to the email) ----


def test_phone_number_signs_in_with_a_code_sent_to_the_accounts_email(app, client, seeded):
    r = post(client, "/auth/otp/send", {"phone": "0803 000 1002"})
    assert r.status_code == 200
    assert r.json == {"sent": True, "channel": "email", "expiresInSeconds": 600}
    assert [to for to, _, _ in outbox(app)] == [UMAR_EMAIL]
    code = last_code(app, UMAR_EMAIL)
    r = post(client, "/auth/otp/verify", {"phone": "+234 803 000 1002", "code": code})
    assert r.status_code == 200, r.json
    assert r.json["user"]["email"] == UMAR_EMAIL and r.json["activeRole"] == "owner"


def test_code_asked_by_phone_can_be_typed_with_the_email_and_back(app, client, seeded):
    post(client, "/auth/otp/send", {"phone": OWNER})
    r = post(client, "/auth/otp/verify", {"email": UMAR_EMAIL, "code": last_code(app, UMAR_EMAIL)})
    assert r.status_code == 200, r.json


def test_unknown_phone_and_phone_without_email_get_the_same_answer_and_no_mail(app, client, seeded):
    u = user(SANI)
    u.email = None
    db.session.commit()
    known = post(client, "/auth/otp/send", {"phone": OWNER})
    unknown = post(client, "/auth/otp/send", {"phone": "0803 999 9999"})
    no_email = post(client, "/auth/otp/send", {"phone": SANI})
    assert known.json == unknown.json == no_email.json
    assert [to for to, _, _ in outbox(app)] == [UMAR_EMAIL]
    r = post(client, "/auth/otp/verify", {"phone": "0803 999 9999", "code": "123456"})
    assert r.status_code == 401 and r.json["error"]["code"] == "CODE_EXPIRED"


def test_send_limit_is_shared_between_phone_and_email(app, seeded):
    bodies = [{"email": UMAR_EMAIL}, {"phone": OWNER}, {"email": UMAR_EMAIL}, {"phone": "0803 000 1002"}]
    codes = [post(app.test_client(), "/auth/otp/send", b).status_code for b in bodies]
    assert codes == [200, 200, 200, 429]


def test_invite_and_admin_pin_accept_the_phone_number(app, client, seeded):
    r = post(client, "/auth/invite", {"phone": FATIMA, "inviteCode": "KD7Q2M"})
    assert r.status_code == 200 and outbox(app)[-1][0] == FATIMA_EMAIL
    r = post(client, "/auth/otp/verify", {"phone": FATIMA, "code": last_code(app, FATIMA_EMAIL)})
    assert r.status_code == 200 and r.json["user"]["name"] == "Fatima Garba"
    c = app.test_client()
    r = post(c, "/auth/admin/pin", {"phone": MUSA, "pin": "1234"})
    assert r.status_code == 200 and r.json["next"] == "code" and outbox(app)[-1][0] == MUSA_EMAIL
    r = post(c, "/auth/otp/verify", {"phone": MUSA, "code": last_code(app, MUSA_EMAIL)})
    assert r.status_code == 200 and r.json["activeRole"] == "admin"


def test_new_code_replaces_the_old_one(app, client, seeded):
    post(client, "/auth/otp/send", {"email": UMAR_EMAIL})
    first = last_code(app, UMAR_EMAIL)
    post(client, "/auth/otp/send", {"email": UMAR_EMAIL})
    second = last_code(app, UMAR_EMAIL)
    if first != second:
        assert post(client, "/auth/otp/verify", {"email": UMAR_EMAIL, "code": first}).status_code == 401
    assert post(client, "/auth/otp/verify", {"email": UMAR_EMAIL, "code": second}).status_code == 200


def test_five_wrong_codes_end_the_code(app, client, seeded):
    post(client, "/auth/otp/send", {"email": UMAR_EMAIL})
    code = last_code(app, UMAR_EMAIL)
    wrong = "000000" if code != "000000" else "111111"
    codes = [
        post(client, "/auth/otp/verify", {"email": UMAR_EMAIL, "code": wrong}).json["error"]["code"] for _ in range(5)
    ]
    assert codes == ["CODE_WRONG"] * 5
    assert post(client, "/auth/otp/verify", {"email": UMAR_EMAIL, "code": code}).json["error"]["code"] == "CODE_EXPIRED"


def test_send_is_rate_limited_per_email(app, seeded):
    codes = [post(app.test_client(), "/auth/otp/send", {"email": UMAR_EMAIL}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


# ---- Invite, Admin ----


def test_invited_person_joins_with_invite_code_and_emailed_code(app, client, seeded):
    r = post(client, "/auth/invite", {"email": FATIMA_EMAIL, "inviteCode": "kd7q2m"})
    assert r.status_code == 200 and r.json["channel"] == "email"
    assert "finish joining" in outbox(app)[-1][2]
    r = post(client, "/auth/otp/verify", {"email": FATIMA_EMAIL, "code": last_code(app, FATIMA_EMAIL)})
    assert r.status_code == 200 and r.json["user"]["name"] == "Fatima Garba"
    db.session.expire_all()
    assert user(FATIMA).joined_at is not None


def test_wrong_invite_code_sends_nothing(app, client, seeded):
    r = post(client, "/auth/invite", {"email": FATIMA_EMAIL, "inviteCode": "AAAAAA"})
    assert r.status_code == 200 and outbox(app) == []


def test_admin_signs_in_with_pin_then_emailed_code(app, seeded):
    c = admin_sign_in(app, MUSA)
    assert c.get(API + "/me").json["activeRole"] == "admin"
    wrong = post(app.test_client(), "/auth/admin/pin", {"email": MUSA_EMAIL, "pin": "9999"})
    assert wrong.status_code == 401 and wrong.json["error"]["code"] == "PIN_WRONG"


# ---- WhatsApp is switched off ----


def test_whatsapp_routes_are_off(app, client, seeded):
    assert post(client, "/auth/whatsapp/check").status_code == 404
    assert client.get(API + "/webhooks/whatsapp?hub.mode=subscribe").status_code == 404
    assert client.post(API + "/webhooks/whatsapp", json={}).status_code == 404


# ---- People management ----


def test_new_person_needs_a_unique_email(app, seeded):
    c = admin_sign_in(app, MUSA)
    body = {"name": "New Person", "phone": "0803 555 0001", "roles": ["po"]}
    r = post(c, "/users", body)
    assert r.status_code == 400 and r.json["error"]["details"]["fields"][0]["field"] == "email"
    r = post(c, "/users", {**body, "email": SANI_EMAIL})
    assert r.status_code == 409 and r.json["error"]["code"] == "EMAIL_TAKEN"
    r = post(c, "/users", {**body, "email": "New.Person@Example.com"})
    assert r.status_code == 201 and r.json["user"]["email"] == "new.person@example.com"
    # They join with the invite code and an emailed code.
    invite = r.json["inviteCode"]
    fresh = app.test_client()
    assert post(fresh, "/auth/invite", {"email": "new.person@example.com", "inviteCode": invite}).status_code == 200
    code = last_code(app, "new.person@example.com")
    assert post(fresh, "/auth/otp/verify", {"email": "new.person@example.com", "code": code}).status_code == 200


def test_email_change_needs_owner_approval_then_a_code_from_the_new_address(app, seeded):
    owner_session = sign_in(app, OWNER)
    sani_session = sign_in(app, SANI)
    c = admin_sign_in(app, MUSA)
    new = "sani.new@example.com"
    r = patch(c, f"/users/{user(SANI).id}", {"email": new})
    assert r.status_code == 200 and r.json["pendingApprovals"]
    db.session.expire_all()
    assert user(SANI).email == SANI_EMAIL  # nothing changed yet
    assert any(to == SANI_EMAIL and "email address" in subj for to, subj, _ in outbox(app))
    # The new address can't sign in before an Owner approves.
    post(app.test_client(), "/auth/otp/send", {"email": new})
    assert last_code(app, new) is None
    req_id = r.json["pendingApprovals"][0]
    changes = owner_session.get(API + "/user-changes").json["items"]
    assert changes[0]["kind"] == "email" and changes[0]["newEmail"] == new
    assert post(c, f"/user-changes/{req_id}/decide", {"approve": True}).status_code == 403
    assert post(owner_session, f"/user-changes/{req_id}/decide", {"approve": True}).json["status"] == "approved"
    # Approved: a code to the new address signs Sani in, moves the account and ends old sessions.
    fresh = sign_in(app, new)
    assert fresh.get(API + "/me").json["user"]["name"] == "Sani Danjuma"
    db.session.expire_all()
    assert user(SANI).email == new
    assert sani_session.get(API + "/me").status_code == 401
    assert any("email address was changed" in n.text for n in db.session.execute(select(Notification)).scalars())
    # The old address no longer gets codes.
    before = len(outbox(app))
    post(app.test_client(), "/auth/otp/send", {"email": SANI_EMAIL})
    assert len(outbox(app)) == before


def test_rejected_email_change_never_signs_in(app, seeded):
    owner_session = sign_in(app, OWNER)
    c = admin_sign_in(app, MUSA)
    req_id = patch(c, f"/users/{user(SANI).id}", {"email": "x@example.com"}).json["pendingApprovals"][0]
    assert post(owner_session, f"/user-changes/{req_id}/decide", {"approve": False}).json["status"] == "rejected"
    post(app.test_client(), "/auth/otp/send", {"email": "x@example.com"})
    assert last_code(app, "x@example.com") is None


def test_email_of_someone_not_yet_joined_is_fixed_directly(app, seeded):
    c = admin_sign_in(app, MUSA)
    r = patch(c, f"/users/{user(FATIMA).id}", {"email": "fatima.garba@example.com"})
    assert r.status_code == 200 and r.json["pendingApprovals"] == []
    assert r.json["user"]["email"] == "fatima.garba@example.com"


def test_email_already_used_or_waiting_is_refused(app, seeded):
    c = admin_sign_in(app, MUSA)
    assert patch(c, f"/users/{user(SANI).id}", {"email": UMAR_EMAIL}).json["error"]["code"] == "EMAIL_TAKEN"
    assert patch(c, f"/users/{user(SANI).id}", {"email": "w@example.com"}).status_code == 200
    assert patch(c, f"/users/{user(OWNER).id}", {"email": "w@example.com"}).json["error"]["code"] == "EMAIL_TAKEN"


def test_phone_change_applies_once_an_owner_approves(app, seeded):
    owner_session = sign_in(app, OWNER)
    c = admin_sign_in(app, MUSA)
    r = patch(c, f"/users/{user(SANI).id}", {"phone": "0803 777 0001"})
    assert r.status_code == 200
    assert any(to == SANI_EMAIL and "phone number" in subj for to, subj, _ in outbox(app))
    db.session.expire_all()
    assert user(SANI).phone == SANI
    req_id = r.json["pendingApprovals"][0]
    assert post(owner_session, f"/user-changes/{req_id}/decide", {"approve": True}).json["status"] == "applied"
    db.session.expire_all()
    assert db.session.execute(select(User.phone).where(User.email == SANI_EMAIL)).scalar_one() == "+2348037770001"


def test_set_email_cli_only_fills_a_missing_address(app, seeded):
    u = user(SANI)
    u.email = None
    db.session.commit()
    runner = app.test_cli_runner()
    r = runner.invoke(args=["set-email", "0803 000 1007", "Sani@Example.com"])
    assert r.exit_code == 0, r.output
    db.session.expire_all()
    assert user(SANI).email == "sani@example.com"
    again = runner.invoke(args=["set-email", "0803 000 1007", "other@example.com"])
    assert again.exit_code != 0 and "already have" in again.output


def test_state_and_people_list_show_email(app, seeded):
    c = admin_sign_in(app, MUSA)
    people = c.get(API + "/users").json["items"]
    assert {p["email"] for p in people} >= {UMAR_EMAIL, SANI_EMAIL}


# ---- Resend ----

RS = {
    "APP_ENV": "production",
    "EMAIL_PROVIDER": "resend",
    "RESEND_API_KEY": "re_secret",
    "EMAIL_FROM": "no-reply@kadabu.ng",
    "EMAIL_FROM_NAME": "Kadabu",
}


def test_normalise_email():
    assert normalise_email("  A.B@Example.COM ") == "a.b@example.com"
    for bad in ["", "a@b", "no at.com", "a b@c.com", None]:
        with pytest.raises(ValueError):
            normalise_email(bad)


def test_resend_payload_has_text_and_escaped_html():
    p = resend_payload("a@b.com", "Code: 123456", "Use <this>\n123456", RS)
    assert p["to"] == ["a@b.com"]
    assert p["from"] == '"Kadabu" <no-reply@kadabu.ng>'
    assert p["subject"] == "Code: 123456"
    assert p["text"] == "Use <this>\n123456"
    assert "&lt;this&gt;<br>123456" in p["html"]


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code = status
        self.body = body if body is not None else {"id": "email_123"}
        self.text = str(self.body)

    def json(self):
        return self.body


def test_resend_is_called_with_the_key(app, monkeypatch):
    import requests

    calls = []

    def fake_post(url, json, headers, timeout):
        calls.append((url, json, headers))
        return FakeResponse(200)

    monkeypatch.setattr(requests, "post", fake_post)
    deliver("a@b.com", "Subject", "Body", RS)
    url, body, headers = calls[0]
    assert url == "https://api.resend.com/emails"
    assert headers["Authorization"] == "Bearer re_secret" and body["subject"] == "Subject"


def test_resend_error_raises_so_the_job_retries(app, monkeypatch):
    import requests

    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse(401))
    with pytest.raises(EmailNotSent):
        deliver("a@b.com", "Subject", "Body", RS)


@pytest.fixture
def logs(app, caplog):
    """The app's logging setup replaces the root handlers, and the migrations' logging config
    disables existing loggers, so turn ours back on and hook pytest's capture back in."""
    import logging

    for name in ("app", "app.mailer"):
        logging.getLogger(name).disabled = False
    root = logging.getLogger()
    root.addHandler(caplog.handler)
    level = root.level
    root.setLevel(logging.INFO)
    yield caplog
    root.removeHandler(caplog.handler)
    root.setLevel(level)


def test_resend_success_and_failure_are_logged_with_resends_reason(app, monkeypatch, logs):
    import requests

    caplog = logs
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse(200))
    deliver("a@b.com", "Subject", "Body", RS)
    assert "email_sent provider=resend id=email_123" in caplog.text
    refusal = {"statusCode": 403, "message": "You can only send testing emails to your own email address"}
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse(403, refusal))
    with pytest.raises(EmailNotSent):
        deliver("a@b.com", "Subject", "Body", RS)
    assert "status=403 error=You can only send testing emails" in caplog.text
    assert "a@b.com" not in caplog.text


def test_server_log_says_why_no_code_was_sent(app, client, seeded, logs):
    caplog = logs
    post(client, "/auth/otp/send", {"email": "nobody@example.com"})
    assert "No code sent for sign-in: no active account" in caplog.text
    post(client, "/auth/invite", {"email": UMAR_EMAIL, "inviteCode": "ABC123"})
    assert "No code sent for invite" in caplog.text and "already joined" in caplog.text
    assert "nobody@example.com" not in caplog.text and UMAR_EMAIL not in caplog.text
    assert outbox(app) == []


def test_email_check_command_explains_the_setup(app, seeded):
    r = app.test_cli_runner().invoke(args=["email-check", UMAR_EMAIL, "--send"])
    assert r.exit_code == 0, r.output
    assert "EMAIL_PROVIDER = console" in r.output and "has joined" in r.output
    assert [to for to, _, _ in outbox(app)] == [UMAR_EMAIL]
    r = app.test_cli_runner().invoke(args=["email-check", "nobody@example.com"])
    assert "nobody active has nobody@example.com" in r.output


def test_owner_waiting_for_approval_is_told_so_and_make_owner_fixes_it(app, seeded):
    from app.models import UserChangeRequest

    admin = admin_sign_in(app, MUSA)
    r = admin.post(
        API + "/users",
        json={"name": "New Owner", "phone": "+2348030009999", "email": "new.owner@kadabu.test", "roles": ["owner"]},
        headers=ORIGIN,
    )
    assert r.status_code in (200, 201), r.json
    invite = r.json["inviteCode"]
    c = app.test_client()
    assert post(c, "/auth/invite", {"email": "new.owner@kadabu.test", "inviteCode": invite}).status_code == 200
    r = post(c, "/auth/otp/verify", {"email": "new.owner@kadabu.test", "code": last_code(app, "new.owner@kadabu.test")})
    assert r.status_code == 403 and r.json["error"]["code"] == "NO_ROLE_YET"

    out = app.test_cli_runner().invoke(args=["email-check", "new.owner@kadabu.test"]).output
    assert "has no role yet" in out and "flask make-owner" in out
    out = app.test_cli_runner().invoke(args=["make-owner", "new.owner@kadabu.test"]).output
    assert "is now a Business Owner" in out
    db.session.expire_all()
    req = db.session.execute(select(UserChangeRequest).where(UserChangeRequest.kind == "grant_owner")).scalar_one()
    assert req.status == "applied"

    assert post(c, "/auth/otp/send", {"email": "new.owner@kadabu.test"}).status_code == 200
    r = post(c, "/auth/otp/verify", {"email": "new.owner@kadabu.test", "code": last_code(app, "new.owner@kadabu.test")})
    assert r.status_code == 200 and r.json["activeRole"] == "owner"
