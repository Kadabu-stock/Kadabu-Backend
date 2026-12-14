"""RQ task: deliver one email. Runs in the worker with its own app context."""

_app = None


def _get_app():
    global _app
    if _app is None:
        from app import create_app

        _app = create_app()
    return _app


def deliver(to: str, subject: str, text: str) -> None:
    from app.mailer import deliver as _deliver

    app = _get_app()
    with app.app_context():
        _deliver(to, subject, text, dict(app.config))
