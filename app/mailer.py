# app/mailer.py
"""Email through Resend: sign-in codes and account-security notices.

Messages go through the RQ queue with retries. If Redis is down, the email is sent directly so
sign-in keeps working (same pattern as app/sms.py).

EMAIL_PROVIDER:
- "console": development prints the email in the server log; tests keep it in a list.
- "resend": Resend's email API with RESEND_API_KEY, from EMAIL_FROM (an address on a domain
  verified in Resend). Open and click tracking stay off for that domain (Resend's default).
"""

import html
import logging
import re

from flask import current_app

log = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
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
            # Only an RQ worker (`rq worker email`) sends it from here; without one it waits in Redis.
            log.info("email_queued queue=email (sent by the RQ worker)")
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
            log.info("email_printed provider=console (set EMAIL_PROVIDER=resend to really send)")
        return
    if provider == "resend":
        _resend(to, subject, text, config)
        return
    raise EmailNotSent(f"Email provider {provider!r} is not supported")


def resend_payload(to: str, subject: str, text: str, config: dict) -> dict:
    body_html = "<br>".join(html.escape(line) for line in text.splitlines())
    name = (config.get("EMAIL_FROM_NAME") or "Kadabu").replace('"', "")
    return {
        "from": f'"{name}" <{config["EMAIL_FROM"]}>',
        "to": [to],
        "subject": subject,
        "text": text,
        "html": f'<div style="font-family:sans-serif;font-size:15px">{body_html}</div>',
    }


def _resend(to: str, subject: str, text: str, config: dict) -> None:
    import requests

    resp = requests.post(
        RESEND_URL,
        json=resend_payload(to, subject, text, config),
        headers={"Authorization": f"Bearer {config['RESEND_API_KEY']}", "User-Agent": "kadabu-backend"},
        timeout=10,
    )
    if resp.status_code >= 300:
        # Never log the address or the message (it holds the code). Resend's error says why
        # (bad key, unverified sender domain, test sender used for someone else's address, ...).
        log.warning("resend_send_failed status=%s error=%s", resp.status_code, _resend_error(resp))
        raise EmailNotSent(f"Resend answered {resp.status_code}")
    try:
        email_id = resp.json().get("id")
    except ValueError:
        email_id = None
    log.info("email_sent provider=resend id=%s", email_id)


def _resend_error(resp) -> str:
    try:
        body = resp.json()
        return str(body.get("message") or body)[:300]
    except ValueError:
        return resp.text[:300]
