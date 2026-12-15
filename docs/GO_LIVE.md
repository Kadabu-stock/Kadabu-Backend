# Going live

Plain steps to put Kadabu Central Log on the internet. Do them in order.

## 0. What still blocks go-live

- **Resend.** People sign in with a code emailed to them through Resend (section 2a). Until a
  Resend account with a verified domain is set up, nobody can sign in. Every person needs an email
  address on their account.
- **Phone alerts (Web Push)** are built but have not been tried against a real push service. Test on one
  Android phone and one iPhone (the iPhone needs Kadabu added to the Home Screen first) before telling the team.

## 1. The shape

One web address serves both parts, so the sign-in cookie just works:

```
https://app.example.com/          → the app's built files (dist/ from the frontend)
https://app.example.com/api/...   → this backend (gunicorn)
```

Pieces to rent:

| Piece | Why | Examples |
| --- | --- | --- |
| A small Linux server (2 GB RAM) | runs the backend, the worker and the web server | Hetzner, DigitalOcean, AWS Lightsail |
| Managed PostgreSQL 16 | the data, with daily backups | the same provider's managed database |
| Redis | rate limits, email and push queue | managed Redis or on the server |
| S3-compatible storage | photos (invoices, damage, receipts) | Cloudflare R2, AWS S3 |
| A domain with HTTPS | | any registrar; Caddy gets the certificate by itself |

## 2. Settings (environment variables)

| Name | Value |
| --- | --- |
| `APP_ENV` | `production` |
| `SECRET_KEY` | 40+ random characters (`python -c "import secrets;print(secrets.token_urlsafe(48))"`) |
| `DATABASE_URL` | `postgresql+psycopg://kadabu_app:...@host:5432/kadabu` (the limited app user, see `scripts/db_roles.sql`) |
| `DATABASE_MIGRATE_URL` | the migration user, only used by `flask db upgrade` |
| `REDIS_URL` | `redis://...` |
| `APP_ORIGIN` | `https://app.example.com` (must be https, no trailing slash) |
| `TRUSTED_PROXIES` | `1` (Caddy sits in front) |
| `SIGNIN_CHANNEL` | `email` (the default) |
| `EMAIL_PROVIDER` | `resend` |
| `RESEND_API_KEY` | from Resend (section 2a); starts with `re_` |
| `EMAIL_FROM` | an address on the domain you verified in Resend, e.g. `no-reply@yourdomain.com` |
| `EMAIL_FROM_NAME` | `Kadabu` (the name people see) |
| `STORAGE_BACKEND` | `s3` |
| `STORAGE_ENDPOINT` | R2: `https://<account>.r2.cloudflarestorage.com`; AWS: leave empty |
| `STORAGE_BUCKET`, `STORAGE_KEY`, `STORAGE_SECRET` | from the storage provider; the bucket stays private |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` | make once: `pip install py-vapid && vapid --gen && vapid --applicationServerKey` |
| `VAPID_SUBJECT` | `mailto:` plus an address you read |
| `DISPLAY_TZ` | `Africa/Lagos` |
| `OTP_DEV_CODE` | **leave unset** (the app refuses to start if it is set in production) |

The app checks these at start-up and stops with a clear message if one is wrong.

### 2a. Email sign-in setup with Resend (once)

How it works: the person types their email address, Kadabu emails a 6-digit code through Resend,
and they type the code into the app. The code lasts 10 minutes.

Cost: Resend's free plan covers a team this size (check current limits on resend.com/pricing).

1. Create an account at resend.com.
2. Domains → **Add Domain**. Use your domain (a subdomain such as `mail.yourdomain.com` is fine) and add
   the DNS records it shows at your domain registrar. Wait until the domain shows **Verified**, so codes
   don't land in spam. Leave open and click tracking **off** for this domain (the default). `EMAIL_FROM`
   must be an address on this domain, e.g. `no-reply@yourdomain.com`; the address doesn't need a real inbox.
   (Resend's test sender `onboarding@resend.dev` only delivers to your own account email, so it can't be
   used for the team.)
3. API Keys → **Create API Key** → permission **Sending access**, limited to your domain. Copy the key
   (shown once) into `RESEND_API_KEY`.
4. Give everyone an email address: `flask create-admin "Full Name" "0803 000 0000" you@example.com`
   for the first Admin, then Admins add each person's email in the app. For people added before
   email sign-in, run `flask set-email "0803 000 0000" person@example.com` on the server.
5. Test: sign in on a phone with your email; the code should arrive within a minute. If it doesn't,
   look at Resend → Emails (or Logs), and the worker's log.

The older WhatsApp sign-in (`SIGNIN_CHANNEL=whatsapp`) is still in the code but switched off; its
webhook answers 404.

### Photo bucket CORS

Phones upload photos straight to the bucket, so the bucket must accept uploads from the app's address:

```json
[{ "AllowedOrigins": ["https://app.example.com"], "AllowedMethods": ["POST"], "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000 }]
```

## 3. First deploy

```bash
# on the server
git clone <backend repo> && cd Kadabu-Backend
python3.12 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
flask db upgrade                       # uses DATABASE_MIGRATE_URL
flask create-admin "Full Name" "0803 000 0000" you@example.com   # first Admin; never run `flask seed` here
gunicorn -w 3 -b 127.0.0.1:8000 wsgi:app
rq worker email push sms               # second process: sends emails and push (name the queues)
```

Run gunicorn and the worker as services (systemd) so they restart after a reboot.

Build the app on your computer or in CI and copy `dist/` to the server:

```bash
cd kadabu-pwa && npm ci && npm run build      # leave VITE_API_URL empty
```

Caddy (`/etc/caddy/Caddyfile`):

```
app.example.com {
    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }
    handle {
        root * /srv/kadabu/dist
        try_files {path} /index.html
        file_server
    }
    @sw path /sw.js /push-sw.js /index.html
    header @sw Cache-Control "no-cache"
}
```

`sw.js` and `index.html` must not be cached, or phones keep an old version of the app.

## 4. Before telling the team

- [ ] `https://app.example.com/health` answers OK.
- [ ] Sign in as the Admin (PIN, then code), add one person per role, and sign in as each.
- [ ] One full order: place, invoice photo, departure, arrival, count, mismatch decision.
- [ ] One sale, one credit sale and a payment; one expense claim approved and paid with the Owner PIN.
- [ ] Phone alerts on one Android phone and one iPhone.
- [ ] A database backup restored once into a spare database, to prove backups work.

## 5. Looking after it

- **Backups:** daily automatic database backups, kept 14 days at least. The photo bucket keeps itself.
- **Errors:** the backend logs one JSON line per request; send logs to the provider's log viewer and set an
  alert on many 5xx answers. `/health` can be watched by any uptime checker (e.g. UptimeRobot).
- **Updates:** `git pull && pip install -r requirements.txt && flask db upgrade`, then restart gunicorn and
  the worker. Migrations so far only add things; read each new one before running it.
