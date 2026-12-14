# app/mailer.py
"""Email through SendGrid: sign-in codes and account-security notices.

Messages go through the RQ queue with retries. If Redis is down, the email is sent directly so
sign-in keeps working (same pattern as app/sms.py).

EMAIL_PROVIDER:
- "console": development prints the email in the server log; tests keep it in a list.
- "sendgrid": SendGrid's v3 Mail Send API with SENDGRID_API_KEY, from EMAIL_FROM (a sender
  address or domain verified in SendGrid).
"""

import html
import logging
import re

from flask import current_app

log = logging.getLogger(__name__)

SENDGRID_URL = "https://api.sendgrid.com/v3/mail/send"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailError(ValueError):
    pass


class EmailNotSent(RuntimeError):
    pass


def normalise_email(raw) -> str:
    """Trimmed and lower-cased, so the same address always matches the same person."""
    if not isinstance(raw, str):
        raise EmailError("Enter an email address.")
    value = raw.strip().lower()
    if len(value) > 254 or not _EMAIL.fullmatch(value):
        raise EmailError("Enter a valid email address.")
    return value


def send_email(to: str, subject: str, text: str) -> None:
    """Call only after the database transaction that created the code has committed."""
    url = current_app.config.get("REDIS_URL")
    if url:
        try:
            import redis
            from rq import Queue, Retry

            q = Queue("email", connection=redis.Redis.from_url(url, socket_timeout=2))
            # Short retry window: a sign-in code is useless after 10 minutes.
            q.enqueue("app.jobs.mail.deliver", to, subject, text, retry=Retry(max=2, interval=[10, 30]), ttl=240)
            return
        except Exception:  # noqa: BLE001
            log.warning("email_queue_unavailable_sending_directly")
    deliver(to, subject, text, dict(current_app.config))


def deliver(to: str, subject: str, text: str, config: dict) -> None:
    provider = config.get("EMAIL_PROVIDER", "console")
    if provider == "console":
        if config.get("APP_ENV") == "test":
            current_app.extensions.setdefault("email_outbox", []).append((to, subject, text))
        else:
            print(f"[Email to {to}] {subject}\n{text}", flush=True)  # development only; refused elsewhere
        return
    if provider == "sendgrid":
        _sendgrid(to, subject, text, config)
        return
    raise EmailNotSent(f"Email provider {provider!r} is not supported")


def sendgrid_payload(to: str, subject: str, text: str, config: dict) -> dict:
    body_html = "<br>".join(html.escape(line) for line in text.splitlines())
    return {
        "personalizations": [{"to": [{"email": to}]}],
        "from": {"email": config["EMAIL_FROM"], "name": config.get("EMAIL_FROM_NAME") or "Kadabu"},
        "subject": subject,
        "content": [
            {"type": "text/plain", "value": text},
            {"type": "text/html", "value": f'<div style="font-family:sans-serif;font-size:15px">{body_html}</div>'},
        ],
        # Codes and security notices: no tracking pixels or rewritten links.
        "tracking_settings": {"click_tracking": {"enable": False}, "open_tracking": {"enable": False}},
    }


def _sendgrid(to: str, subject: str, text: str, config: dict) -> None:
    import requests

    resp = requests.post(
        SENDGRID_URL,
        json=sendgrid_payload(to, subject, text, config),
        headers={"Authorization": f"Bearer {config['SENDGRID_API_KEY']}"},
        timeout=10,
    )
    if resp.status_code >= 300:
        # Never log the address or the message (it holds the code); the status is enough to debug.
        log.warning("sendgrid_send_failed status=%s", resp.status_code)
        raise EmailNotSent(f"SendGrid answered {resp.status_code}")
