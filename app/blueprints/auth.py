# app/blueprints/auth.py
from typing import Annotated, Literal

from flask import Blueprint, current_app, g, jsonify, request
from pydantic import StringConstraints, model_validator

from .. import whatsapp
from ..auth import service
from ..auth.hashing import new_numeric_code, new_session_token, token_digest
from ..auth.middleware import requires, signed_in
from ..auth.otp import WHATSAPP_MINUTES, channel, code_minutes
from ..auth.sessions import clear_cookie, revoke_session, set_cookie
from ..errors import ApiError
from ..extensions import client_ip, db, limiter
from ..mailer import EmailError, normalise_email
from ..phones import PhoneError, normalise_phone
from ..schemas.base import HasEmailOrPhone, HasPhone, Strict, parse

bp = Blueprint("auth", __name__)

Code = Annotated[str, StringConstraints(pattern=r"^\d{6}$")]
Pin = Annotated[str, StringConstraints(pattern=r"^\d{4,6}$")]
Invite = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{6}$")]
Role = Literal["admin", "owner", "po", "manager", "pos"]


def phone_key() -> str:
    """Rate-limit key: the normalised email or phone in the body (per-person limits are the main
    control, audit H7)."""
    body = request.get_json(silent=True) or {}
    body = body if isinstance(body, dict) else {}
    if channel() == "email":
        try:
            if body.get("email") is None and body.get("phone") is not None:
                # Signing in by phone: count against the account's email, so switching between
                # typing the phone and the email doesn't double the allowance.
                phone = normalise_phone(body.get("phone"))
                return "email:" + (service.email_for_phone(phone) or "phone:" + phone)
            return "email:" + normalise_email(body.get("email"))
        except (EmailError, PhoneError):
            return "email:invalid"
    try:
        return "phone:" + normalise_phone(body.get("phone"))
    except PhoneError:
        return "phone:invalid"


def phone_ip_key() -> str:
    return phone_key() + "|ip:" + client_ip()


def ip_key() -> str:
    return "ip:" + client_ip()


WA_COOKIE = "kadabu_wa"


def code_answer(start, extra: dict | None = None):
    """Answer a "send me a code" request.

    Email / SMS: the code was sent (or, for an unknown address, quietly not); same answer either way.
    WhatsApp: show the code to send, and give this browser a
    secret cookie so only it can finish. An unknown phone gets a made-up code that is never stored,
    so the answer looks the same (nobody can test which numbers are on the team).
    """
    if channel() in {"email", "sms"}:
        code = start(None)
        sent = {"sent": True, "channel": channel(), "expiresInSeconds": code_minutes() * 60}
        if isinstance(code, str):
            sent["devCode"] = code
        return jsonify({**sent, **(extra or {})})
    secret = new_session_token()
    code = start(token_digest(secret)) or new_numeric_code(6)
    seconds = WHATSAPP_MINUTES * 60
    resp = jsonify({**whatsapp.instructions(code, seconds), **(extra or {})})
    resp.set_cookie(
        WA_COOKIE,
        secret,
        max_age=seconds,
        httponly=True,
        secure=current_app.config["SESSION_COOKIE_SECURE"],
        samesite="Lax",
        path="/api/v1/auth",
    )
    return resp


# Request bodies. With SIGNIN_CHANNEL=email (in use) people identify themselves with `email` or
# `phone` (the code always goes to the account's email); the older phone channels use `phone`.


class SendCode(HasPhone):
    pass


class VerifyCode(HasPhone):
    code: Code


class InviteBody(HasPhone):
    inviteCode: Invite


class PinBody(HasPhone):
    pin: Pin | None = None


class SendCodeEmail(HasEmailOrPhone):
    pass


class VerifyCodeEmail(HasEmailOrPhone):
    code: Code


class InviteBodyEmail(HasEmailOrPhone):
    inviteCode: Invite


class PinBodyEmail(HasEmailOrPhone):
    pin: Pin | None = None


def parse_who(phone_model, email_model):
    """Parse the body for the channel in use; returns (body, who).

    Email channel: `who` is the email address typed, or the email on the account whose phone was
    typed. None when that phone matches nobody (or someone with no email): the caller then gives
    the same answer as for an unknown address.
    """
    if channel() == "email":
        body = parse(email_model)
        return body, body.email or service.email_for_phone(body.phone)
    body = parse(phone_model)
    return body, body.phone


class SetPin(Strict):
    pin: Pin
    pinRepeat: Pin

    @model_validator(mode="after")
    def _match(self):
        if self.pin != self.pinRepeat:
            raise ValueError("The two PINs don't match.")
        return self


class RoleBody(Strict):
    role: Role
    pin: Pin | None = None


@bp.post("/auth/otp/send")
@limiter.limit("3 per 15 minutes", key_func=phone_key)
@limiter.limit("20 per hour", key_func=ip_key)
def otp_send():
    _, who = parse_who(SendCode, SendCodeEmail)
    return code_answer(lambda h: who and service.send_signin_code(who, h))


@bp.post("/auth/invite")
@limiter.limit("5 per 15 minutes", key_func=phone_key)
@limiter.limit("20 per hour", key_func=ip_key)
def invite():
    body, who = parse_who(InviteBody, InviteBodyEmail)
    return code_answer(lambda h: who and service.send_invite_code(who, body.inviteCode, h))


@bp.post("/auth/otp/verify")
@limiter.limit("30 per 15 minutes", key_func=ip_key)
def otp_verify():
    if channel() == "whatsapp":
        # The code is shown on screen in this mode, so typing it in proves nothing. Never allow it.
        raise ApiError(400, "WRONG_CHANNEL", "Send the code on WhatsApp instead.")
    body, who = parse_who(VerifyCode, VerifyCodeEmail)
    if who is None:
        raise ApiError(401, "CODE_EXPIRED", "This code has expired. Ask for a new one.")
    result = service.verify_and_sign_in(who, body.code)
    resp = jsonify(result["body"])
    set_cookie(resp, result["token"])
    return resp


@bp.post("/auth/whatsapp/check")
@limiter.limit("40 per minute", key_func=ip_key)
def whatsapp_check():
    """The app asks every few seconds: has my WhatsApp message arrived? Signs in once it has."""
    if channel() != "whatsapp":
        raise ApiError(404, "NOT_FOUND", "Not found.")
    secret = request.cookies.get(WA_COOKIE)
    if not secret:
        raise ApiError(401, "CODE_EXPIRED", "This code has expired. Ask for a new one.")
    result = service.finish_whatsapp_sign_in(token_digest(secret))
    if result is None:
        return jsonify({"status": "waiting"})
    resp = jsonify({"status": "signed_in", **result["body"]})
    set_cookie(resp, result["token"])
    resp.delete_cookie(WA_COOKIE, path="/api/v1/auth")
    return resp


@bp.post("/auth/admin/pin")
@limiter.limit("5 per 15 minutes", key_func=phone_ip_key)
@limiter.limit("20 per hour", key_func=ip_key)
def admin_pin():
    body, who = parse_who(PinBody, PinBodyEmail)
    return code_answer(lambda h: who and service.admin_pin_step(who, body.pin, h), {"next": "code"})


@bp.post("/auth/admin/pin/set")
@signed_in
def admin_pin_set():
    body = parse(SetPin)
    return jsonify(service.set_first_pin(g.user, g.session, body.pin))


@bp.post("/auth/owner/pin")
@requires("auth.owner_pin")
@limiter.limit("5 per 15 minutes")
def owner_pin_set():
    body = parse(SetPin)
    service.set_owner_pin(g.user, g.session, body.pin)
    return jsonify({"ok": True})


@bp.post("/auth/role")
@signed_in
@limiter.limit("10 per 15 minutes")
def switch_role():
    body = parse(RoleBody)
    return jsonify(service.switch_role(g.user, g.session, body.role, body.pin))


@bp.post("/auth/logout")
@signed_in
def logout():
    revoke_session(g.session)
    db.session.commit()
    resp = jsonify({"ok": True})
    clear_cookie(resp)
    return resp


@bp.get("/me")
@signed_in
def me():
    return jsonify(service.signin_body(g.user, g.session))
