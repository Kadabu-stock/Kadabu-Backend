# Kadabu Central Log — API

Flask + PostgreSQL backend for the Kadabu Central Log PWA. The specification is the
*Kadabu Central Log — Backend Build Guide* (revised after the production-readiness audit).

## Run it locally (Mac or Windows)

You need Python 3.12+ and PostgreSQL 13+ (16 is what CI uses). Redis is optional on your own
computer: leave `REDIS_URL` empty and rate limits are kept in memory. Staging and production need it.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # then edit DATABASE_URL if needed
createdb kadabu
flask db upgrade                   # create the tables
flask seed                         # demo data (development only)
flask run                          # http://localhost:5000/health
```

Tests need an empty database called `kadabu_test` (or set `TEST_DATABASE_URL`):

```bash
createdb kadabu_test
pytest
ruff check .
```

Sign-in is by email (`SIGNIN_CHANNEL=email`): the person types their email address and we send a
6-digit code through Resend. In development (`EMAIL_PROVIDER=console`) the email is printed in the
server log instead, and the code in `OTP_DEV_CODE` also works. The demo people from `flask seed` sign
in with `<first name>@kadabu.test` (for example `umar@kadabu.test`, the Owner). The app refuses to
start in staging or production if `OTP_DEV_CODE` is set.

If a sign-in email doesn't arrive, run `flask email-check you@example.com --send`. It shows the email
settings, what state that person's account is in, and sends a test email straight through Resend. The
app answers "sent" even when nothing was sent (so nobody can test which addresses are on the team);
the server log has a "No code sent for ..." line saying why.

Giving someone the Business Owner role in the app only asks for it: an existing Owner must approve.
On a new database with no Owner yet, invite the person, then run `flask make-owner them@example.com`.

The older WhatsApp and SMS sign-in code is still in the repository but switched off.

The API for the frontend is described in `docs/API.md` (guide and every endpoint) and
`docs/openapi.yaml` (OpenAPI 3.1, for Swagger/Redoc or generating TypeScript types).

## Production notes

- Set `APP_ENV=production`, a 32+ character `SECRET_KEY`, `REDIS_URL`, an https `APP_ORIGIN`,
  the Resend settings (docs/GO_LIVE.md section 2a), and `TRUSTED_PROXIES` to the exact number of proxies in front of the app.
- Create the two database users with `scripts/db_roles.sql`. Migrations run as
  `kadabu_migrate` (`DATABASE_MIGRATE_URL`); the API runs as `kadabu_app` (`DATABASE_URL`).
- Start: `gunicorn -w 3 wsgi:app` and `rq worker email push sms` (the worker must name the queues).
