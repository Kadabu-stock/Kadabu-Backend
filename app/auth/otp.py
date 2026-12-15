# app/auth/otp.py
"""Sign-in codes: 6 digits, 5 wrong tries per code, 10 wrong tries per phone per day.

With 4 digits and only per-code limits an attacker gets ~14% per day on any account
(audit C1). Now: 1,000,000 codes and at most 10 guesses a day = 0.001% per day.

Ways a code travels (SIGNIN_CHANNEL):
- "email" (the one in use): we email the code through Resend; the person types it in (10 minutes).
  Codes are keyed by the email address.
- "sms": we text the code; the person types it in (5 minutes). Kept, not used.
- "whatsapp": the app shows the code; the person sends it FROM their phone to our WhatsApp
  number (10 minutes). WhatsApp vouches for the sender's number, which is what proves the phone.
  The browser that asked holds a secret, so only it can finish the sign-in. Kept, not used.

`who` below is the phone (SMS, WhatsApp) or the email address (email), whichever the code is for.
"""

from datetime import timedelta

from flask import current_app
from sqlalchemy import func, select, update

from ..errors import ApiError
from ..extensions import db
from ..mailer import send_email
from ..models import OtpCode
from ..sms import send_sms
from .hashing import hash_secret, new_numeric_code, same, verify_secret
from .sessions import now

CODE_DIGITS = 6
CODE_MINUTES = 5
EMAIL_MINUTES = 10
WHATSAPP_MINUTES = 10
TRIES_PER_CODE = 5
DAILY_FAILURE_CAP = 10


def channel() -> str:
    return current_app.config.get("SIGNIN_CHANNEL", "email")


def code_minutes() -> int:
    return {"email": EMAIL_MINUTES, "whatsapp": WHATSAPP_MINUTES}.get(channel(), CODE_MINUTES)


def _is_email(who: str) -> bool:
    return "@" in who


def _for(who: str):
    """The WHERE clause for codes that belong to this phone or email address."""
    return OtpCode.email == who if _is_email(who) else OtpCode.phone == who


def email_code_text(code: str, purpose: str) -> tuple[str, str]:
    subject = f"Your Kadabu sign-in code: {code}"
    lead = {
        "invite": "Welcome to Kadabu. Use this code to finish joining:",
        "email_change": "Use this code to confirm your new email address on Kadabu:",
        "admin_setup": "Use this code to set up your Kadabu Admin PIN:",
    }.get(purpose, "Use this code to sign in to Kadabu:")
    text = (
        f"{lead}\n\n{code}\n\n"
        f"It expires in {EMAIL_MINUTES} minutes. Never share it: Kadabu staff will never ask for it.\n"
        "If you didn't ask for this code, ignore this email and tell your Admin."
    )
    return subject, text


def issue_code(who: str, purpose: str, browser_hash: str | None = None) -> str:
    """Supersede any earlier unused code (only the newest is valid) and store the hash.
    Email: email it. SMS: text it. WhatsApp: return it to show in the app (with the browser's secret hash)."""
    t = now()
    db.session.execute(update(OtpCode).where(_for(who), OtpCode.used_at.is_(None)).values(used_at=t))
    code = new_numeric_code(CODE_DIGITS)
    email = _is_email(who)
    db.session.add(
        OtpCode(
            phone=None if email else who,
            email=who if email else None,
            purpose=purpose,
            code_hash=hash_secret(code),
            expires_at=t + timedelta(minutes=code_minutes()),
            browser_hash=browser_hash if channel() == "whatsapp" else None,
        )
    )
    db.session.commit()  # commit before the email / SMS job can run
    if channel() == "email":
        try:
            send_email(who, *email_code_text(code, purpose))
        except Exception:  # noqa: BLE001
            # Temporary until custom domain is verified in Resend (code is returned in the API response).
            pass
    elif channel() == "sms":
        send_sms(who, f"Your Kadabu code is {code}. It expires in {CODE_MINUTES} minutes. Never share it.")
    return code


def failures_today(who: str) -> int:
    since = now() - timedelta(hours=24)
    return db.session.execute(
        select(func.coalesce(func.sum(OtpCode.attempts), 0)).where(_for(who), OtpCode.created_at > since)
    ).scalar_one()


def verify_code(who: str, code: str) -> OtpCode:
    """Returns the matched code row (marked used) or raises. Commits failed attempts."""
    # Lock the phone's newest code so parallel guesses can't all read the same attempt count (audit H7).
    row = db.session.execute(
        select(OtpCode)
        .where(_for(who), OtpCode.used_at.is_(None), OtpCode.browser_hash.is_(None))
        .order_by(OtpCode.created_at.desc())
        .limit(1)
        .with_for_update()
    ).scalar_one_or_none()
    failures = failures_today(who)
    if failures >= DAILY_FAILURE_CAP:
        db.session.rollback()
        raise ApiError(429, "TOO_MANY_TRIES", "Too many wrong codes today. Ask your Admin for help.")
    if row is None or row.expires_at <= now() or row.attempts >= TRIES_PER_CODE:
        db.session.rollback()
        raise ApiError(401, "CODE_EXPIRED", "This code has expired. Ask for a new one.")

    dev_code = current_app.config.get("OTP_DEV_CODE")
    dev_ok = bool(dev_code) and current_app.extensions["kadabu_config"].dev_shortcuts_allowed and same(code, dev_code)
    if not (dev_ok or verify_secret(row.code_hash, code)):
        row.attempts += 1
        db.session.commit()
        if failures + 1 == DAILY_FAILURE_CAP:
            from ..services.notifications import notify_admins_security

            notify_admins_security(f"Sign-in locked for 24 hours after {DAILY_FAILURE_CAP} wrong codes.", who)
        raise ApiError(401, "CODE_WRONG", "That code is wrong. Check the code and try again.")
    row.used_at = now()
    return row


# ---- WhatsApp: the code arrives from the person's phone ----


def approve_from_whatsapp(phone: str, code: str | None) -> str:
    """A WhatsApp message from `phone` carried `code`. Returns approved, wrong, locked or none."""
    row = db.session.execute(
        select(OtpCode)
        .where(OtpCode.phone == phone, OtpCode.used_at.is_(None), OtpCode.browser_hash.is_not(None))
        .order_by(OtpCode.created_at.desc())
        .limit(1)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None or row.expires_at <= now() or row.approved_at is not None:
        db.session.rollback()
        return "none"
    failures = failures_today(phone)
    if failures >= DAILY_FAILURE_CAP or row.attempts >= TRIES_PER_CODE:
        db.session.rollback()
        return "locked"
    if code is None or not verify_secret(row.code_hash, code):
        row.attempts += 1
        db.session.commit()
        if failures + 1 == DAILY_FAILURE_CAP:
            from ..services.notifications import notify_admins_security

            notify_admins_security(f"Sign-in locked for 24 hours after {DAILY_FAILURE_CAP} wrong codes.", phone)
        return "wrong"
    row.approved_at = now()
    db.session.commit()
    return "approved"


def take_approved(browser_hash: str) -> OtpCode | None:
    """The browser asks: has my code arrived? Returns the row (marked used) once approved, else None."""
    row = db.session.execute(
        select(OtpCode).where(OtpCode.browser_hash == browser_hash).with_for_update()
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.approved_at is None or row.expires_at <= now():
        db.session.rollback()
        return None
    row.used_at = now()
    return row
