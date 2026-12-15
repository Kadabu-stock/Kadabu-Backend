# Kadabu Central Log: REST API for the frontend

Everything the PWA needs to talk to the backend. Part 1 explains how the API behaves as a whole
(read it once). Part 2 lists every endpoint with its body, rules and a real example taken from
the running server.

The same information in machine-readable form is in **`docs/openapi.yaml`** (OpenAPI 3.1). Open it
in [Swagger Editor](https://editor.swagger.io) or Redoc to click through it, or generate
TypeScript types from it:

```bash
npx openapi-typescript docs/openapi.yaml -o src/api/schema.d.ts
```

Request schemas in the OpenAPI file come straight from the server's validation models. Response
schemas and every example come from real responses (the demo data from `flask seed`).

**Contents**

- [Part 1. How the API works](#part-1-how-the-api-works)
  - [1. Basics](#1-basics)
  - [2. Conventions](#2-conventions)
  - [3. Signing in](#3-signing-in)
  - [4. Roles and what each can do](#4-roles-and-what-each-can-do)
  - [5. Errors](#5-errors)
  - [6. Rate limits](#6-rate-limits)
  - [7. Photos](#7-photos)
  - [8. Offline mode](#8-offline-mode)
  - [9. Notifications, badges and phone alerts](#9-notifications-badges-and-phone-alerts)
  - [10. Running it locally](#10-running-it-locally)
  - [11. What changed from WhatsApp sign-in](#11-what-changed-from-whatsapp-sign-in)
- [Part 2. Endpoint reference](#part-2-endpoint-reference)
  - [Sign-in](#sign-in)
  - [App state](#app-state)
  - [People](#people)
  - [Setup](#setup)
  - [Orders](#orders)
  - [Photos](#photos)
  - [Stock](#stock)
  - [Sales](#sales)
  - [Expenses](#expenses)
  - [Reports](#reports)
  - [Notifications](#notifications)
  - [Offline](#offline)
  - [System](#system)

---

# Part 1. How the API works

## 1. Basics

| | |
| --- | --- |
| Base path | `/api/v1` (the health check is `/health`) |
| Format | JSON in, JSON out. Send `Content-Type: application/json` on every request with a body. |
| Sign-in | A session cookie, `kadabu_session`. HttpOnly, so JavaScript never sees it. |
| Hosting | The app and the API are served from **the same address** (`https://app.example.com/` for the app, `https://app.example.com/api/...` for the API), so the cookie just works. |
| Time zone | Times are stored in UTC. "Today" in reports means Africa/Lagos. |

Every `fetch` must send the cookie:

```ts
fetch("/api/v1/me", { credentials: "include" });
// RTK Query: fetchBaseQuery({ baseUrl: "/api/v1", credentials: "include" })
```

**Cross-site protection.** For `POST`, `PATCH` and `DELETE` the server checks the browser's
`Origin` header against the app's address (`APP_ORIGIN`). A request from any other site gets
`403 FORBIDDEN`. Browsers add the header themselves; don't set it. A body that is not JSON gets
`415 VALIDATION`.

## 2. Conventions

**Ids and numbers.** Every record has an `id` (a UUID). Orders, sales and stock requests also have
a short number people read: `KDB-0001`, `S-1001`, `SR-0001`. Wherever a path says `{ref}`, either
the number or the id works.

**Money** is whole naira as an integer: `12500` means ₦12,500. There are no kobo.

**Times** are ISO 8601 strings with a time zone, e.g. `2026-12-14T13:18:53.180031+00:00`. When you
send a time (`eta`, `from`, `to`, `recordedAt`) it must include the zone (`+01:00` or `Z`).
The one exception is `GET /app/state`, which uses milliseconds since 1970, the way the app's
`Db` object stores them.

**Phone numbers** may be typed any common way (`0803 000 1002`, `+2348030001002`); the server
stores and returns `+2348030001002`.

**Email addresses** are trimmed and lower-cased by the server. `Umar@Kadabu.Test ` and
`umar@kadabu.test` are the same person.

**Strict bodies.** Unknown fields are refused, and types are not converted: `"12"` is not `12`,
and `12.0` is not `12`. Leave out optional fields you don't use (or send `null`).

**`can` flags.** Orders, sales, claims, stock requests and spot checks come with a `can` object,
for example `"can": {"approve": true, "pay": false, "reject": true}`. Show a button only when its
flag is `true`. The server works the rules out (who placed it, who counted it, the state it is
in), so the app never has to.

**Paging.** Lists that can grow return `{"items": [...], "nextCursor": "..."}` newest first. To get
the next page, send `?cursor=<nextCursor>`. `nextCursor` is `null` on the last page. `limit` is
1 to 100 (default 30) where it is offered.

**Safe retries (`clientRef`).** Sales, payments on a sale, photo uploads and offline actions take
a `clientRef` that the app makes once (a UUID is fine; 8 to 80 characters from
`A-Z a-z 0-9 . _ : -`). If the connection drops and the app sends the same thing again with the
same `clientRef`, the server returns the first answer (HTTP 200 instead of 201) and records
nothing twice. Using a `clientRef` again for something different gives `409 IDEMPOTENCY_CONFLICT`.

## 3. Signing in

People sign in with their **email address and a 6-digit code** that the server emails to them
through Resend. The code lasts 10 minutes. There are no passwords.

**Email or phone.** The sign-in box can take either. Send `{"email": "..."}` when the person typed
an email address (it has an `@`), or `{"phone": "..."}` when they typed a phone number (any usual
form: `0803 000 1002`, `+2348030001002`). Send exactly one of the two. A phone number only finds
the account: the code still goes to that account's **email**, so say "we've emailed you a code"
either way. Use the same field for `/auth/otp/verify` (either one works for a code asked with the
other). This works on `/auth/otp/send`, `/auth/otp/verify`, `/auth/invite` and `/auth/admin/pin`.
Someone with no email address on their account can't sign in by phone: the answer looks the same
as for an unknown number and no code is sent (the server log says why). An Admin adds the email.

### Normal sign-in

```
1. POST /auth/otp/send    {"email": "umar@kadabu.test"}
   → 200 {"sent": true, "channel": "email", "expiresInSeconds": 600}
2. The person opens the email and types the code.
3. POST /auth/otp/verify  {"email": "umar@kadabu.test", "code": "482913"}
   → 200 + Set-Cookie kadabu_session=…
     {"user": {...}, "activeRole": "owner", "roleChoices": []}

The same with a phone number:
1. POST /auth/otp/send    {"phone": "0803 000 1002"}      (code emailed to umar@kadabu.test)
2. POST /auth/otp/verify  {"phone": "0803 000 1002", "code": "482913"}
```

- Step 1 answers the same whether or not the address belongs to anyone (and sends nothing to an
  unknown address). Always go to the code screen. This stops strangers from finding out who is on
  the team.
- Asking again sends a new code; the older one stops working. Offer "Send a new code" after
  about 30 seconds. The server allows 3 sends per address per 15 minutes.
- Show `error.message` for a wrong code (`CODE_WRONG`). After 5 wrong tries the code is used up
  (`CODE_EXPIRED`: ask for a new one). After 10 wrong codes in 24 hours the address is locked for
  the day (`TOO_MANY_TRIES`) and the Admins are told.

### Choosing a role

Some people hold several roles (a PO who is also a Manager, for example). After sign-in:

- `activeRole` set: go straight in.
- `activeRole: null` and `roleChoices: ["manager", "po"]`: show a role picker, then
  `POST /auth/role {"role": "po"}`. Until a role is chosen, role-based endpoints answer
  `403 ROLE_REQUIRED`.
- The person can switch later with the same call. Switching to `admin` needs the Admin PIN
  (`{"role": "admin", "pin": "1234"}`) unless it was entered in the last 12 hours.

### First sign-in (invite)

An Admin adds the person (`POST /users`) and gets a 6-character invite code once. They pass it on
by hand. The new person:

```
1. POST /auth/invite      {"email": "fatima@kadabu.test", "inviteCode": "KD7Q2M"}
2. POST /auth/otp/verify  {"email": "fatima@kadabu.test", "code": "<emailed code>"}
```

Invite codes last 7 days. An Admin can make a new one (`POST /users/{id}/invite-code`).

### Admin sign-in

Admins use a separate "Admin sign-in" screen: email + PIN, then the emailed code.

```
1. POST /auth/admin/pin   {"email": "musa@kadabu.test", "pin": "1234"}   → {"sent": true, "next": "code", ...}
2. POST /auth/otp/verify  {"email": "musa@kadabu.test", "code": "<emailed code>"}  → activeRole "admin"
```

**First time, no PIN yet:** step 1 without `pin`. After step 2 the answer has
`"pinSetupRequired": true`; show "Choose your PIN" and send
`POST /auth/admin/pin/set {"pin": "4826", "pinRepeat": "4826"}` within 10 minutes.

A person whose only role is `admin` gets `403 ADMIN_SIGNIN_REQUIRED` from normal sign-in: send
them to Admin sign-in.

### Owner PIN

Owners approve and pay expense claims with a PIN. If approving answers `403 PIN_REQUIRED` with
"Set your PIN first.", show "Choose your PIN" and send
`POST /auth/owner/pin {"pin": "...", "pinRepeat": "..."}`. Setting it only works within 15 minutes
of signing in; after that the answer is `PIN_REQUIRED` "Sign in again with a new code to set your
PIN".

### Staying signed in, signing out

- The session lasts 30 days from the last use, so people who use the app stay signed in.
- On app start, call `GET /me`. `401 NOT_SIGNED_IN` means show the sign-in screen. Any `401` from
  any call means the same.
- If an Admin removes someone's role or moves them to another warehouse, their sessions end; the
  next call answers `401`.
- `POST /auth/logout` ends the session. In offline mode, don't allow it while actions are waiting
  to sync.

## 4. Roles and what each can do

| Role (`code`) | Works on |
| --- | --- |
| Admin (`admin`) | People, warehouses, products, expense types. Signs in with a PIN. Sees no business data. |
| Business Owner (`owner`) | Everything read-only, reports, approving and paying expense claims (PIN), approving people changes. |
| Procurement Officer (`po`) | Orders and trips, drivers, deciding delivery differences, stock requests, spot checks, voids, expense claims. |
| Warehouse Manager (`manager`) | Their own warehouse: counting deliveries, reporting losses and stock counts. |
| POS Manager (`pos`) | Their own warehouse: customers, sales, payments, asking for voids. |

Managers and POS Managers only ever see their own warehouse; asking for another one answers
`404 NOT_FOUND`.

Each endpoint in Part 2 says which active role may call it. A wrong role gets
`403 FORBIDDEN`. On top of that, record-level rules apply (a counter can't decide their own
count, a PO can't approve their own stock request, and so on): use the `can` flags.

## 5. Errors

Every error has the same shape:

```json
{
  "error": {
    "code": "VALIDATION",
    "message": "Some fields are missing or wrong.",
    "details": { "fields": [{ "field": "items.0.qty", "problem": "Input should be greater than 0" }] }
  }
}
```

`message` is plain English and safe to show to the person. Use `code` to decide what to do.
For `VALIDATION`, `details.fields` (when present) says which input to highlight; `field` is a
dotted path into the body.

| HTTP | `code` | Meaning | What the app should do |
| --- | --- | --- | --- |
| 400 | `VALIDATION` | Missing or wrong input, or a business rule about the input | Show the message; highlight `details.fields` |
| 401 | `NOT_SIGNED_IN` | No session, or it ended | Go to the sign-in screen |
| 401 | `CODE_WRONG` | Wrong sign-in code | Show the message, let them retry |
| 401 | `CODE_EXPIRED` | Code too old, used up, or replaced | Offer "Send a new code" |
| 401 | `PIN_WRONG` | Wrong PIN | Show the message |
| 403 | `FORBIDDEN` | Not allowed in this role, or request from another site | Hide the action |
| 403 | `ROLE_REQUIRED` | No role chosen yet | Show the role picker |
| 403 | `PIN_REQUIRED` | This needs a PIN (or the Admin PIN again after 12 hours) | Ask for the PIN and resend |
| 403 | `ADMIN_SIGNIN_REQUIRED` | Admin-only person on normal sign-in, or no Admin PIN set | Send to Admin sign-in |
| 403 | `NO_ROLE_YET` | Signed in with a code but has no role yet (Business Owner role waiting for an Owner's approval) | Show the message |
| 403 | `NOT_YOUR_DECISION` | Someone else must decide (you placed, counted or asked for it) | Hide the action |
| 404 | `NOT_FOUND` | No such record, or not visible to you | Show "not found" |
| 409 | `STALE_STATE` | The record changed since you loaded it | Reload it and let them try again |
| 409 | `BUSY` | The database was busy | Retry after a second |
| 409 | `INSUFFICIENT_STOCK` | Not enough packs in stock | Show the message (details say how many) |
| 409 | `IDEMPOTENCY_CONFLICT` | A `clientRef` was reused for something else | Make a new `clientRef` |
| 409 | `EMAIL_TAKEN`, `PHONE_TAKEN`, `NAME_TAKEN` | Already used by someone or something else | Show the message |
| 409 | `IN_USE` | Can't archive: still has stock, orders or staff | Show the message and `details` |
| 409 | `LAST_OF_ROLE` | Would leave no Owner or no Admin | Show the message |
| 409 | `ALREADY_JOINED`, `NOTHING_CHANGED` | Nothing to do | Show the message |
| 413 | `TOO_LARGE` | Body over 256 KB (photos never go through the API) | |
| 415 | `VALIDATION` | Body was not JSON | Send JSON |
| 429 | `TOO_MANY_TRIES` | Rate limit, or sign-in locked | Show the message; wait |
| 500 | `SERVER_ERROR` | Bug on the server | Show the message; it was logged |
| 503 | `UNAVAILABLE` | Database down | Retry later |

## 6. Rate limits

| What | Limit |
| --- | --- |
| Every endpoint (default) | 120 per minute per person (per IP before sign-in) |
| `POST /auth/otp/send` | 3 per email per 15 minutes, 20 per IP per hour |
| `POST /auth/invite` | 5 per email per 15 minutes, 20 per IP per hour |
| `POST /auth/otp/verify` | 30 per IP per 15 minutes |
| `POST /auth/admin/pin` | 5 per email+IP per 15 minutes, 20 per IP per hour |
| `POST /auth/role` | 10 per 15 minutes |
| `POST /auth/owner/pin` | 5 per 15 minutes |
| `POST /expenses/{id}/approve`, `/pay` | 10 per 15 minutes |
| `POST /sync` | 60 per minute |

Going over answers `429 TOO_MANY_TRIES`. Responses carry `X-RateLimit-Limit`,
`X-RateLimit-Remaining` and `X-RateLimit-Reset` headers.

## 7. Photos

Photos (supplier invoices, damage, receipts, stock) go **straight from the phone to file storage**,
not through the API. Three steps:

```
1. POST /api/v1/uploads {"kind": "invoice", "mime": "image/jpeg", "bytes": 245000}
   → 201 {"fileId": "…", "upload": {"url": "https://…", "fields": {"key": "…", "Content-Type": "image/jpeg", …}, "maxBytes": 245000}}
2. POST the file to upload.url as multipart/form-data:
   every pair from upload.fields, then the file as a field named "file" (it must be last).
   No cookie or credentials on this request.
3. Use fileId in the record: POST /orders/KDB-0001/invoice {"fileId": "…"}
```

- `bytes` is the size of the file; the storage refuses anything bigger. Up to 8 MB; shrink photos
  on the phone first (about 1600 px on the long side is plenty). Upload soon after step 1: the
  upload link expires.
- Kinds and who may upload: `invoice` and `receipt` (PO), `damage` and `stock` (Manager).
- To show a photo, use the record's photo `url` (`/api/v1/files/{id}`): `GET` it to get a link
  valid for 10 minutes, or put `/api/v1/files/{id}?redirect=1` straight into `<img src>`.
- In development the upload URL is the API itself (`/api/v1/dev/uploads`), so the same code works.

## 8. Offline mode

Some actions can be recorded without network and sent later in one batch to `POST /sync`: sales,
delivery handover and count, stock counts, losses, spot checks. Everything else needs network.
The full rules (item kinds, answers, what the app must enforce) are in `docs/OFFLINE.md`. The
short version:

1. While online, keep a copy of `GET /app/state`.
2. Offline, queue each action with a `clientRef` and `recordedAt`, and update the local copy.
3. Back online, send the queue oldest first (up to 50 per call), handle each result
   (`accepted`, `flagged`, `rejected`, `retry`), then reload `GET /app/state`.

## 9. Notifications, badges and phone alerts

- **Bell:** `GET /notifications` (paged). Each has `text`, `read`, a `link` to open, the `buttons` to
  show, and `doneLabel` once someone has acted (show it instead of buttons).
- **Badges:** `GET /me/badges` returns counts per tab (`bell`, `orders`, `stock`, `sales`,
  `expenses`, `people`). Poll every 30 to 60 seconds while the app is open.
- **Phone alerts (Web Push):** `GET /push/key` gives the VAPID public key (`null` while push is off
  on the server). Subscribe with the browser's Push API using that key, then send
  `subscription.toJSON()` to `POST /push/subscribe`. On sign-out the server drops it by itself.

## 10. Running it locally

Follow the README. With `flask seed` and `EMAIL_PROVIDER=console`:

- Codes are printed in the backend's terminal instead of emailed. `OTP_DEV_CODE=123456` in
  `.env` also works as a code for everyone (development only).
- Demo people sign in with `<first name>@kadabu.test`:

| Email | Name | Roles | Warehouse |
| --- | --- | --- | --- |
| `umar@kadabu.test` | Alhaji Umar Bello | Owner | |
| `musa@kadabu.test` | Musa Abdullahi | Admin (PIN `1234`), PO | |
| `abdullahi@kadabu.test` | Abdullahi Garba | PO | |
| `hauwa@kadabu.test` | Hauwa Bukar | Manager | Maiduguri |
| `babagana@kadabu.test` | Babagana Modu | Manager | Maiduguri |
| `sani@kadabu.test` | Sani Danjuma | Manager | Kaduna |
| `fatima@kadabu.test` | Fatima Garba | Manager, not joined (invite `KD7Q2M`) | Kaduna |
| `aisha@kadabu.test` | Aisha Lawan | POS Manager | Maiduguri |
| `grace@kadabu.test` | Grace Audu | POS Manager | Kaduna |

- Run the app on `http://localhost:5173` (the default `APP_ORIGIN`) and proxy `/api` to the
  backend so the cookie stays same-origin. In `vite.config.ts`:
  `server: { proxy: { "/api": "http://localhost:5000" } }`.

## 11. What changed from WhatsApp sign-in

For anyone who built against the earlier WhatsApp sign-in:

- The sign-in screens ask for an **email address or phone number**. Every sign-in body
  (`/auth/otp/send`, `/auth/otp/verify`, `/auth/invite`, `/auth/admin/pin`) takes `email` or
  `phone` (exactly one). The code always goes to the account's email address.
- After "send code", show a box to type the 6-digit code and call `POST /auth/otp/verify`. There
  is no WhatsApp link, no shown code and no polling. `POST /auth/whatsapp/check` answers `404`.
- The answer to "send code" is `{"sent": true, "channel": "email", "expiresInSeconds": 600}`.
- People have an `email` field everywhere a person appears (`/me`, `/users`, `/app/state`).
  `POST /users` needs `email`; `PATCH /users/{id}` accepts it. `GET /user-changes` items have
  `newEmail` and kind `email`.

---

# Part 2. Endpoint reference

Paths below are full paths. "Who" is the active role the endpoint accepts; record-level rules
(shown through `can` flags) may narrow it further. Examples are real responses with long lists
shortened (`"…"` means more items).

## Sign-in

### `POST /api/v1/auth/otp/send`

**Email me a sign-in code.** Send `email` or `phone` (one). A phone number only finds the account; the code goes to its email, and a phone of nobody (or of someone with no email yet) gets the same answer with nothing sent. Sends a 6-digit code to the email address if it belongs to someone who has joined (or to an email change an Owner approved). The answer is the same for unknown addresses and no email is sent, so the app can't tell who is on the team: always move to the code screen. A new code replaces the previous one. Limits: 3 per email per 15 minutes, 20 per IP per hour.

**Who:** Anyone.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `email` | text | one of email / phone | min length 3, max length 254 |
| `phone` | text | one of email / phone | min length 4, max length 30. Finds the account; the code still goes to its email |

Example request:

```json
{
  "email": "umar@kadabu.test"
}
```

Example response `200`:

```json
{
  "channel": "email",
  "expiresInSeconds": 600,
  "sent": true
}
```

Example error `400`:

Request:

```json
{
  "email": "bad"
}
```

```json
{
  "error": {
    "code": "VALIDATION",
    "details": {
      "fields": [
        {
          "field": "email",
          "problem": "Value error, Enter a valid email address."
        }
      ]
    },
    "message": "Some fields are missing or wrong."
  }
}
```


### `POST /api/v1/auth/otp/verify`

**Sign in with the emailed code.** On success sets the `kadabu_session` cookie (HttpOnly, 30 days) and returns who signed in. If `activeRole` is null and `roleChoices` has several roles, show the role picker and call `POST /auth/role`. 5 wrong tries end a code (`CODE_EXPIRED`); 10 wrong codes in 24 hours lock email sign-in for that address (`TOO_MANY_TRIES`) and alert the Admins. Also finishes an invite (`POST /auth/invite`) and the Admin PIN step (`POST /auth/admin/pin`): the same call, the code decides which. Admins (role `admin` only) can't use normal sign-in: they get `ADMIN_SIGNIN_REQUIRED` and must use Admin sign-in.

**Who:** Anyone.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `email` | text | one of email / phone | min length 3, max length 254 |
| `phone` | text | one of email / phone | min length 4, max length 30. Finds the account; the code still goes to its email |
| `code` | text | yes | pattern `^\d{6}$` |

Example request:

```json
{
  "email": "umar@kadabu.test",
  "code": "394245"
}
```

Example response `200`:

```json
{
  "activeRole": "owner",
  "roleChoices": [],
  "user": {
    "email": "umar@kadabu.test",
    "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
    "name": "Alhaji Umar Bello",
    "organisation": {
      "id": "ef7dee40-d595-41e7-bf66-7529a37afb7d",
      "name": "Kadabu"
    },
    "phone": "+2348030001002",
    "roles": [
      "owner"
    ],
    "warehouseId": null
  }
}
```

Example error `401`:

Request:

```json
{
  "email": "umar@kadabu.test",
  "code": "000000"
}
```

```json
{
  "error": {
    "code": "CODE_EXPIRED",
    "details": {},
    "message": "This code has expired. Ask for a new one."
  }
}
```


### `POST /api/v1/auth/invite`

**Join with an invite code.** First sign-in for someone an Admin added. They type their email and the 6-character invite code the Admin gave them (any case). If both match, a sign-in code is emailed; finish with `POST /auth/otp/verify`. Wrong invite codes get the same answer and nothing is sent. Invite codes last 7 days.

**Who:** Anyone.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `email` | text | one of email / phone | min length 3, max length 254 |
| `phone` | text | one of email / phone | min length 4, max length 30. Finds the account; the code still goes to its email |
| `inviteCode` | text | yes | pattern `^[A-Za-z0-9]{6}$` |

Example request:

```json
{
  "email": "fatima@kadabu.test",
  "inviteCode": "KD7Q2M"
}
```

Example response `200`:

```json
{
  "channel": "email",
  "expiresInSeconds": 600,
  "sent": true
}
```


### `POST /api/v1/auth/admin/pin`

**Admin sign-in, step 1: PIN.** Admins sign in with their PIN, then an emailed code (`POST /auth/otp/verify`). The answer has `next: "code"`. First time (no PIN set yet): send no `pin`; a code is emailed and the session after verifying is only allowed to set the PIN (`pinSetupRequired: true`), then call `POST /auth/admin/pin/set`. 20 wrong PINs lock PIN sign-in for 60 minutes. Limits: 5 per email+IP per 15 minutes.

**Who:** Anyone.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `email` | text | one of email / phone | min length 3, max length 254 |
| `phone` | text | one of email / phone | min length 4, max length 30. Finds the account; the code still goes to its email |
| `pin` | text | no | pattern `^\d{4,6}$` |

Example request:

```json
{
  "email": "musa@kadabu.test",
  "pin": "1234"
}
```

Example response `200`:

```json
{
  "channel": "email",
  "expiresInSeconds": 600,
  "next": "code",
  "sent": true
}
```


### `POST /api/v1/auth/admin/pin/set`

**Admin sign-in: set the first PIN.** Only from the short session that `POST /auth/otp/verify` gives an Admin with no PIN (10 minutes). PIN is 4 to 6 digits, typed twice. Returns the signed-in body with `activeRole: "admin"`.

**Who:** Signed in.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `pin` | text | yes | pattern `^\d{4,6}$` |
| `pinRepeat` | text | yes | pattern `^\d{4,6}$` |


### `POST /api/v1/auth/owner/pin`

**Owner: set the PIN for approving and paying claims.** Owners need a PIN before approving or paying expense claims. The first PIN can only be set from a sign-in less than 15 minutes old (else `PIN_REQUIRED`: sign in again). Can't be changed here once set.

**Who:** Active role: Owner.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `pin` | text | yes | pattern `^\d{4,6}$` |
| `pinRepeat` | text | yes | pattern `^\d{4,6}$` |

Example request:

```json
{
  "pin": "4321",
  "pinRepeat": "4321"
}
```

Example response `200`:

```json
{
  "ok": true
}
```


### `POST /api/v1/auth/role`

**Choose or switch the working role.** People with several roles work in one at a time. Switching to `admin` needs the Admin PIN unless it was entered in the last 12 hours. Returns the signed-in body.

**Who:** Signed in.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `role` | one of `admin`, `owner`, `po`, `manager`, `pos` | yes |  |
| `pin` | text | no | pattern `^\d{4,6}$` |

Example request:

```json
{
  "role": "admin",
  "pin": "1234"
}
```

Example response `200`:

```json
{
  "activeRole": "admin",
  "roleChoices": [],
  "user": {
    "email": "musa@kadabu.test",
    "id": "fb33c29e-7c6c-4f89-b07d-6345b8f867af",
    "name": "Musa Abdullahi",
    "organisation": {
      "id": "ef7dee40-d595-41e7-bf66-7529a37afb7d",
      "name": "Kadabu"
    },
    "phone": "+2348030001003",
    "roles": [
      "admin",
      "po"
    ],
    "warehouseId": null
  }
}
```


### `POST /api/v1/auth/logout`

**Sign out.** Ends this session and clears the cookie. (Offline mode: don't allow sign-out while actions are waiting to sync.)

**Who:** Signed in.


Example response `200`:

```json
{
  "ok": true
}
```


### `GET /api/v1/me`

**Who is signed in.** Call on app start. `401 NOT_SIGNED_IN` means show the sign-in screen.

**Who:** Signed in.


Example response `200`:

```json
{
  "activeRole": "owner",
  "roleChoices": [],
  "user": {
    "email": "umar@kadabu.test",
    "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
    "name": "Alhaji Umar Bello",
    "organisation": {
      "id": "ef7dee40-d595-41e7-bf66-7529a37afb7d",
      "name": "Kadabu"
    },
    "phone": "+2348030001002",
    "roles": [
      "owner"
    ],
    "warehouseId": null
  }
}
```

Example error `401`:

```json
{
  "error": {
    "code": "NOT_SIGNED_IN",
    "details": {},
    "message": "Please sign in."
  }
}
```


### `POST /api/v1/auth/whatsapp/check`

**(Switched off) WhatsApp sign-in check.** Old WhatsApp sign-in. Answers `404` while `SIGNIN_CHANNEL=email`. Don't use.

**Who:** Anyone.


## App state

### `GET /api/v1/app/state`

**Everything this person may see, in the app's data shape.** One snapshot in the PWA's `Db` shape (`src/types.ts`): users, warehouses, products, stock, orders, requests, sales, expenses, notes and more, limited by the active role exactly like the single endpoints (Managers and POS see only their warehouse). Times are milliseconds since 1970 here (other endpoints use ISO 8601). Every record carries `can` flags: show a button only when its flag is true. Reload after every change and after `POST /sync`. Needs a chosen role (`ROLE_REQUIRED`).

**Who:** Signed in, role chosen.


Example response `200`:

```json
{
  "adjustments": [],
  "customers": [],
  "drivers": [
    {
      "id": "795fb64e-7028-43ab-ba71-6ffee7490b04",
      "name": "Ibrahim Musa",
      "phone": "+2348030001013"
    },
    "…"
  ],
  "expenseTypes": [],
  "expenses": [],
  "me": {
    "activeRole": "manager",
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "roles": [
      "manager"
    ],
    "wh": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
  },
  "notes": [
    {
      "actor": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
      "id": "b74deafb-964f-4f12-986b-0acfe49bc6de",
      "kind": "stock",
      "read": false,
      "text": "Abdullahi Garba applied a spot check at Kaduna Warehouse. Stock corrected: Energy drink 50cl · 24-pack -6, Bottled water 75cl · 12-pack -1.",
      "to": "764e2967-1efd-429a-8f23-6a97cf858dc7",
      "ts": 1797254349476
    },
    "…"
  ],
  "orders": [
    {
      "by": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
      "can": {
        "arrive": false,
        "cancel": false,
        "changeCounter": false,
        "count": false,
        "decideMismatch": false,
        "delay": false,
        "depart": false,
        "uploadInvoice": false
      },
      "created": 1797254349006,
      "driver": "78e5922c-8bdb-4717-b364-0d08f11840b2",
      "eta": 1797451200000,
      "events": [
        {
          "by": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
          "kind": "msg",
          "photo": null,
          "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
          "ts": 1797254349006
        },
        "…"
      ],
      "id": "KDB-0001",
      "items": [
        {
          "h": 300,
          "p": "9c0fb0e4-2046-4589-af72-2646f45e8616",
          "q": 300,
          "r": 296
        },
        "…"
      ],
      "manager": "764e2967-1efd-429a-8f23-6a97cf858dc7",
      "note": "Lagos depot run",
      "receivedAt": 1797254349263,
      "review": {
        "by": "764e2967-1efd-429a-8f23-6a97cf858dc7",
        "decidedBy": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
        "decider": "po",
        "photo": "/api/v1/files/06758035-4361-469f-8494-bb8410d83d43?redirect=1",
        "reason": "Damaged in transit",
        "ts": 1797254349207
      },
      "status": "received",
      "uuid": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
      "wh": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    }
  ],
  "products": [
    {
      "id": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "name": "Bottled water 75cl · 12-pack",
      "price": 3200
    },
    "…"
  ],
  "requests": [],
  "saleSeq": 0,
  "sales": [],
  "seq": 0,
  "spotChecks": [],
  "stock": {
    "f8098b65-6bc2-4bc6-841d-a13692bdf12e": {
      "9c0fb0e4-2046-4589-af72-2646f45e8616": 290,
      "c92221cf-f559-449d-8fc8-1c5620685a2c": 384
    }
  },
  "stockReqs": [
    {
      "by": "764e2967-1efd-429a-8f23-6a97cf858dc7",
      "can": {
        "decide": false
      },
      "cancelled": false,
      "decidedAt": 1797254349445,
      "decidedBy": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
      "id": "SR-0001",
      "kind": "loss",
      "lines": [
        {
          "p": "c92221cf-f559-449d-8fc8-1c5620685a2c",
          "q": 2
        }
      ],
      "note": "Roof leak",
      "photo": "/api/v1/files/7289f68a-2998-4bee-a1f3-a70122bc19a3?redirect=1",
      "reason": "Damaged in store",
      "status": "approved",
      "ts": 1797254349373,
      "uuid": "c1dd1fbd-f8d8-4522-8fa3-96ebf79e33d8",
      "wh": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    },
    "…"
  ],
  "users": [
    {
      "email": "umar@kadabu.test",
      "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
      "joined": true,
      "name": "Alhaji Umar Bello",
      "phone": "+2348030001002",
      "role": "owner",
      "roles": [
        "owner"
      ],
      "wh": null
    },
    "…"
  ],
  "v": 17,
  "warehouses": [
    {
      "address": "",
      "city": "Kaduna",
      "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
      "name": "Kaduna Warehouse",
      "state": "Kaduna"
    },
    "…"
  ]
}
```


## People

### `GET /api/v1/users`

**List people.** Admin. Everyone active, by name. `joined: false` means they still need to use their invite code.

**Who:** Active role: Admin.


Example response `200`:

```json
{
  "items": [
    {
      "email": "abdullahi@kadabu.test",
      "hasPin": false,
      "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
      "joined": true,
      "joinedAt": "2026-12-14T13:19:07.964969+00:00",
      "name": "Abdullahi Garba",
      "phone": "+2348030001012",
      "roles": [
        "po"
      ],
      "warehouseId": null
    },
    {
      "email": "aisha@kadabu.test",
      "hasPin": false,
      "id": "c798d8aa-4491-4b25-809f-743a76ccb484",
      "joined": true,
      "joinedAt": "2026-12-14T13:19:07.964969+00:00",
      "name": "Aisha Lawan",
      "phone": "+2348030001010",
      "roles": [
        "pos"
      ],
      "warehouseId": "a66d3a8e-4fc6-4b92-9679-dfdb2e6d055e"
    },
    "…"
  ]
}
```

Example error `403`:

```json
{
  "error": {
    "code": "FORBIDDEN",
    "details": {},
    "message": "You can't do this in your current role."
  }
}
```


### `POST /api/v1/users`

**Add a person.** Admin. `email` is required (they sign in with it); `phone` too. Managers and POS Managers need `warehouseId`. The answer holds the invite code ONCE: show it so the Admin can pass it on; it is never shown again (make a new one with `POST /users/{id}/invite-code`). Asking for `owner` creates a request an Owner must approve (`pendingApprovals`); other roles apply at once. `warnings` lists role combinations to point out.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `phone` | text | yes | min length 4, max length 30 |
| `name` | text | yes | min length 1, max length 120 |
| `email` | text | no | min length 3, max length 254 |
| `roles` | list of one of `admin`, `owner`, `po`, `manager`, `pos` | yes | min items 1, max items 5 |
| `warehouseId` | id (UUID) | no |  |

Example request:

```json
{
  "name": "Bello Sule",
  "phone": "0803 555 0101",
  "email": "bello@example.com",
  "roles": [
    "manager"
  ],
  "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
}
```

Example response `201`:

```json
{
  "inviteCode": "Z7SAWS",
  "pendingApprovals": [],
  "user": {
    "email": "bello@example.com",
    "hasPin": false,
    "id": "596013eb-22e3-46c4-91d0-1bba2f9ac984",
    "joined": false,
    "joinedAt": null,
    "name": "Bello Sule",
    "phone": "+2348035550101",
    "roles": [
      "manager"
    ],
    "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
  },
  "warnings": []
}
```


### `PATCH /api/v1/users/{user_id}`

**Edit a person.** Admin. Send only what changes. Rules: an Admin can't change their own roles; removing `owner`/`admin` from the last one is refused (`LAST_OF_ROLE`); changing someone's warehouse or removing a role signs them out. Email: for someone who has joined, the change waits for an Owner's approval (`pendingApprovals`), then takes effect when they sign in with a code sent to the new address; the old address is told. For someone not yet joined it applies at once. Phone: waits for an Owner's approval, then applies.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | no | min length 1, max length 120 |
| `phone` | text | no |  |
| `email` | text | no | min length 3, max length 254 |
| `roles` | list of one of `admin`, `owner`, `po`, `manager`, `pos` | no | min items 1, max items 5 |
| `warehouseId` | id (UUID) | no |  |

Example request:

```json
{
  "name": "Bello Sule Musa"
}
```

Example response `200`:

```json
{
  "pendingApprovals": [],
  "user": {
    "email": "bello@example.com",
    "hasPin": false,
    "id": "596013eb-22e3-46c4-91d0-1bba2f9ac984",
    "joined": false,
    "joinedAt": null,
    "name": "Bello Sule Musa",
    "phone": "+2348035550101",
    "roles": [
      "manager"
    ],
    "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
  },
  "warnings": []
}
```


### `DELETE /api/v1/users/{user_id}`

**Remove a person.** Admin. Signs them out and cancels their open change requests. You can't remove yourself or the last Owner/Admin.

**Who:** Active role: Admin.


Example response `200`:

```json
{
  "ok": true
}
```


### `POST /api/v1/users/{user_id}/invite-code`

**Make a new invite code.** Admin. For someone who hasn't joined yet (`ALREADY_JOINED` otherwise). The old code stops working.

**Who:** Active role: Admin.


Example response `200`:

```json
{
  "inviteCode": "8JSWQN"
}
```


### `GET /api/v1/user-changes`

**Changes waiting for an Owner.** Owner. Pending owner grants, email changes and phone changes.

**Who:** Active role: Owner.


Example response `200`:

```json
{
  "items": [
    {
      "createdAt": "2026-12-14T13:19:08.930933+00:00",
      "id": "e3a59041-0cfb-44b7-9e20-c1b8323ade99",
      "kind": "email",
      "newEmail": "sani.danjuma@example.com",
      "newPhone": null,
      "requestedBy": "fb33c29e-7c6c-4f89-b07d-6345b8f867af",
      "userId": "764e2967-1efd-429a-8f23-6a97cf858dc7"
    }
  ]
}
```


### `POST /api/v1/user-changes/{request_id}/decide`

**Approve or reject a change.** Owner. Not your own request (`NOT_YOUR_DECISION`). Result `status`: `applied` (owner grant, phone change), `approved` (email change: waits for the person's sign-in from the new address) or `rejected`.

**Who:** Active role: Owner.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `approve` | true/false | yes |  |

Example request:

```json
{
  "approve": false
}
```

Example response `200`:

```json
{
  "id": "e3a59041-0cfb-44b7-9e20-c1b8323ade99",
  "status": "rejected"
}
```


## Setup

### `GET /api/v1/warehouses`

**List warehouses.** Everyone signed in with a role.

**Who:** Active role: Admin, Owner, PO, Manager, POS Manager.


Example response `200`:

```json
{
  "items": [
    {
      "city": "Kaduna",
      "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
      "name": "Kaduna Warehouse",
      "state": "Kaduna"
    },
    {
      "city": "Maiduguri",
      "id": "a66d3a8e-4fc6-4b92-9679-dfdb2e6d055e",
      "name": "Maiduguri Warehouse",
      "state": "Borno"
    }
  ]
}
```


### `POST /api/v1/warehouses`

**Add a warehouse.** Admin.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | yes | min length 1, max length 120 |
| `state` | text | yes | min length 1, max length 120 |
| `city` | text | yes | min length 1, max length 120 |

Example request:

```json
{
  "name": "Kano Warehouse",
  "state": "Kano",
  "city": "Kano"
}
```

Example response `201`:

```json
{
  "city": "Kano",
  "id": "64002671-93f0-4de6-adcc-578e038c273c",
  "name": "Kano Warehouse",
  "state": "Kano"
}
```


### `PATCH /api/v1/warehouses/{wid}`

**Edit a warehouse.** Admin. Send only what changes.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | no | min length 1, max length 120 |
| `state` | text | no | min length 1, max length 120 |
| `city` | text | no | min length 1, max length 120 |

Example request:

```json
{
  "city": "Kano City"
}
```

Example response `200`:

```json
{
  "city": "Kano City",
  "id": "64002671-93f0-4de6-adcc-578e038c273c",
  "name": "Kano Warehouse",
  "state": "Kano"
}
```


### `DELETE /api/v1/warehouses/{wid}`

**Archive a warehouse.** Admin. Refused with `IN_USE` while it has stock, open orders or staff; `details` says how many.

**Who:** Active role: Admin.


Example response `200`:

```json
{
  "ok": true
}
```

Example error `409`:

```json
{
  "error": {
    "code": "IN_USE",
    "details": {
      "openOrders": 0,
      "packs": 0,
      "staff": 3
    },
    "message": "This warehouse still has stock, moving orders or staff."
  }
}
```


### `GET /api/v1/products`

**List products.** Everyone with a role. Prices are whole naira.

**Who:** Active role: Admin, Owner, PO, Manager, POS Manager.


Example response `200`:

```json
{
  "items": [
    {
      "id": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "name": "Bottled water 75cl · 12-pack",
      "priceNaira": 3200
    },
    {
      "id": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "name": "Energy drink 50cl · 24-pack",
      "priceNaira": 14000
    },
    "…"
  ]
}
```


### `POST /api/v1/products`

**Add a product.** Admin.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | yes | min length 1, max length 120 |
| `priceNaira` | whole number | yes | ≥ 0, ≤ 10000000000 |

Example request:

```json
{
  "name": "Juice 1L · 12-pack",
  "priceNaira": 9000
}
```

Example response `201`:

```json
{
  "id": "9928075f-e395-478e-a857-e69e6321fc6e",
  "name": "Juice 1L · 12-pack",
  "priceNaira": 9000
}
```


### `PATCH /api/v1/products/{pid}`

**Edit a product or its price.** Admin. New prices apply to sales from now on.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | no | min length 1, max length 120 |
| `priceNaira` | whole number | no | ≥ 0, ≤ 10000000000 |

Example request:

```json
{
  "priceNaira": 9500
}
```

Example response `200`:

```json
{
  "id": "9928075f-e395-478e-a857-e69e6321fc6e",
  "name": "Juice 1L · 12-pack",
  "priceNaira": 9500
}
```


### `DELETE /api/v1/products/{pid}`

**Archive a product.** Admin. Refused with `IN_USE` while any warehouse has stock of it.

**Who:** Active role: Admin.


Example response `200`:

```json
{
  "ok": true
}
```


### `GET /api/v1/expense-types`

**List expense types.** Admin, PO, Owner.

**Who:** Active role: Admin, Owner, PO.


Example response `200`:

```json
{
  "items": [
    {
      "id": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
      "name": "Fuel"
    },
    {
      "id": "4ca3ef2a-ed3f-4b44-a4d0-66cd65362478",
      "name": "Loading"
    },
    "…"
  ]
}
```


### `POST /api/v1/expense-types`

**Add an expense type.** Admin. Names are unique (`NAME_TAKEN`).

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | yes | min length 1, max length 120 |

Example request:

```json
{
  "name": "Parking"
}
```

Example response `201`:

```json
{
  "id": "5b37dd22-f3c0-4b93-8770-71fdf17520d0",
  "name": "Parking"
}
```


### `PATCH /api/v1/expense-types/{tid}`

**Rename an expense type.** Admin.

**Who:** Active role: Admin.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | yes | min length 1, max length 120 |

Example request:

```json
{
  "name": "Parking fees"
}
```

Example response `200`:

```json
{
  "id": "5b37dd22-f3c0-4b93-8770-71fdf17520d0",
  "name": "Parking fees"
}
```


### `DELETE /api/v1/expense-types/{tid}`

**Archive an expense type.** Admin. Old claims keep it.

**Who:** Active role: Admin.


Example response `200`:

```json
{
  "ok": true
}
```


## Orders

### `GET /api/v1/drivers`

**List drivers.** PO.

**Who:** Active role: PO.


Example response `200`:

```json
{
  "items": [
    {
      "id": "795fb64e-7028-43ab-ba71-6ffee7490b04",
      "name": "Ibrahim Musa",
      "phone": "+2348030001013"
    },
    {
      "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
      "name": "Yusuf Bello",
      "phone": "+2348030001005"
    }
  ]
}
```


### `POST /api/v1/drivers`

**Add a driver.** PO. A phone already on file returns that driver as it is.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `phone` | text | yes | min length 4, max length 30 |
| `name` | text | yes | min length 1, max length 120 |

Example request:

```json
{
  "name": "Yusuf Bello",
  "phone": "0803 000 1005"
}
```

Example response `201`:

```json
{
  "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
  "name": "Yusuf Bello",
  "phone": "+2348030001005"
}
```


### `GET /api/v1/orders`

**List orders.** Owner, PO, Manager (own warehouse only). Newest first, paged with `cursor`. `needs_me=true` keeps only orders waiting on the caller.

**Who:** Active role: Owner, PO, Manager.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `status` | one of `assigned`, `invoiced`, `in_transit`, `delivered`, `review`, `received`, `cancelled` |  |
| `warehouse_id` | id (UUID) |  |
| `placed_by` | id (UUID) |  |
| `needs_me` | true/false | default `false` |
| `cursor` | text | max length 100 |
| `limit` | whole number | ≥ 1, ≤ 100, default `30` |


Example response `200`:

```json
{
  "items": [
    {
      "createdAt": "2026-12-14T13:19:09.006408+00:00",
      "eta": "2026-12-16T14:00:00+00:00",
      "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
      "number": "KDB-0001",
      "packs": 700,
      "placedBy": {
        "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
        "name": "Abdullahi Garba"
      },
      "status": "assigned",
      "warehouse": "Kaduna Warehouse",
      "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    }
  ],
  "nextCursor": null
}
```


### `POST /api/v1/orders`

**Place an order.** PO. Give `driverId` or `newDriver`. Status starts `assigned`. Order numbers look like `KDB-0001`; every `{ref}` below accepts the number or the id.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `warehouseId` | id (UUID) | yes |  |
| `driverId` | id (UUID) | no |  |
| `newDriver` | `NewDriver` (object below) | no |  |
| `items` | list of `Line` (object below) | yes | min items 1, max items 50 |
| `note` | text | no | max length 500 |
| `eta` | date-time (ISO 8601 with time zone) | no |  |

`NewDriver`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `phone` | text | yes | min length 4, max length 30 |
| `name` | text | yes | min length 1, max length 120 |

`Line`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `productId` | id (UUID) | yes |  |
| `qty` | whole number | yes | > 0, ≤ 1000000 |

Example request:

```json
{
  "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
  "driverId": "78e5922c-8bdb-4717-b364-0d08f11840b2",
  "items": [
    {
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "qty": 400
    },
    {
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "qty": 300
    }
  ],
  "note": "Lagos depot run",
  "eta": "2026-12-16T15:00:00+01:00"
}
```

Example response `201`:

```json
{
  "can": {
    "arrive": false,
    "cancel": true,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": false,
    "uploadInvoice": true
  },
  "cancelReason": null,
  "counter": null,
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    }
  ],
  "files": [],
  "handoverBy": null,
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": null,
      "handed": null,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": null,
      "handed": null,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": null,
    "cancelledAt": null,
    "countedAt": null,
    "departedAt": null,
    "eta": "2026-12-16T14:00:00+00:00",
    "invoicedAt": null,
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "assigned",
  "totals": {
    "counted": null,
    "handed": null,
    "ordered": 700
  },
  "version": 1,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `GET /api/v1/orders/{ref}`

**One order with its timeline.** Owner, PO, Manager (own warehouse). `events` is the timeline; `files` are its photos; `can` says which buttons to show.

**Who:** Active role: Owner, PO, Manager.


Example response `200`:

```json
{
  "can": {
    "arrive": false,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "decision": {
    "at": "2026-12-14T13:19:09.251935+00:00",
    "by": {
      "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
      "name": "Abdullahi Garba"
    },
    "decision": "accepted"
  },
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    },
    {
      "at": "2026-12-14T13:19:09.185254+00:00",
      "id": "06758035-4361-469f-8494-bb8410d83d43",
      "kind": "damage",
      "url": "/api/v1/files/06758035-4361-469f-8494-bb8410d83d43"
    }
  ],
  "handoverBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": 296,
      "handed": 300,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": 400,
      "handed": 400,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": "2026-12-14T13:19:09.177101+00:00",
    "cancelledAt": null,
    "countedAt": "2026-12-14T13:19:09.207487+00:00",
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T20:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": "2026-12-14T13:19:09.263771+00:00"
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "received",
  "totals": {
    "counted": 696,
    "handed": 700,
    "ordered": 700
  },
  "version": 7,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `GET /api/v1/orders/{ref}/counters`

**Who may count this delivery.** PO. Managers of the order's warehouse, never the placing PO or the person recording the handover.

**Who:** Active role: PO.


Example response `200`:

```json
{
  "items": [
    {
      "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
      "name": "Sani Danjuma"
    },
    {
      "id": "61d9c400-7305-42f1-9e85-2342615e55d6",
      "name": "Fatima Garba"
    }
  ]
}
```


### `POST /api/v1/orders/{ref}/invoice`

**Attach the supplier invoice photo.** PO. Upload the photo first (`POST /uploads`, kind `invoice`), then send its `fileId`. Status → `invoiced`.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `fileId` | id (UUID) | yes |  |

Example request:

```json
{
  "fileId": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": false,
    "cancel": true,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": true,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": null,
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    }
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    }
  ],
  "handoverBy": null,
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": null,
      "handed": null,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": null,
      "handed": null,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": null,
    "cancelledAt": null,
    "countedAt": null,
    "departedAt": null,
    "eta": "2026-12-16T14:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "invoiced",
  "totals": {
    "counted": null,
    "handed": null,
    "ordered": 700
  },
  "version": 2,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/depart`

**The truck left.** PO. After the invoice. Optional new `eta`. Status → `in_transit`.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `eta` | date-time (ISO 8601 with time zone) | no |  |

Example request:

```json
{
  "eta": "2026-12-16T18:00:00+01:00"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": true,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": true,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": null,
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    }
  ],
  "handoverBy": null,
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": null,
      "handed": null,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": null,
      "handed": null,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": null,
    "cancelledAt": null,
    "countedAt": null,
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T17:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "in_transit",
  "totals": {
    "counted": null,
    "handed": null,
    "ordered": 700
  },
  "version": 3,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/delay`

**Report a delay.** PO, while in transit. Needs network (not offline).

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `reason` | one of `Heavy traffic`, `Truck breakdown`, `Checkpoint or police stop`, `Bad road or weather`, `Other` | yes |  |
| `eta` | date-time (ISO 8601 with time zone) | no |  |
| `note` | text | no | max length 500 |

Example request:

```json
{
  "reason": "Heavy traffic",
  "eta": "2026-12-16T21:00:00+01:00",
  "note": "Stuck at Zaria"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": true,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": true,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": null,
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    }
  ],
  "handoverBy": null,
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": null,
      "handed": null,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": null,
      "handed": null,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": null,
    "cancelledAt": null,
    "countedAt": null,
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T20:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "in_transit",
  "totals": {
    "counted": null,
    "handed": null,
    "ordered": 700
  },
  "version": 4,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/arrive`

**Record the handover at the warehouse.** PO. Packs handed over per product and the Manager who will count (`counterId`, from `/counters`). Status → `delivered`. Can be done offline (`order_arrive`).

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `items` | list of `HandedLine` (object below) | yes | min items 1, max items 50 |
| `counterId` | id (UUID) | yes |  |

`HandedLine`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `productId` | id (UUID) | yes |  |
| `handed` | whole number | yes | ≥ 0, ≤ 1000000 |

Example request:

```json
{
  "items": [
    {
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "handed": 400
    },
    {
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "handed": 300
    }
  ],
  "counterId": "764e2967-1efd-429a-8f23-6a97cf858dc7"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": false,
    "cancel": false,
    "changeCounter": true,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    }
  ],
  "handoverBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": null,
      "handed": 300,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": null,
      "handed": 400,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": "2026-12-14T13:19:09.177101+00:00",
    "cancelledAt": null,
    "countedAt": null,
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T20:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "delivered",
  "totals": {
    "counted": null,
    "handed": 700,
    "ordered": 700
  },
  "version": 5,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/count`

**Count the delivery.** The chosen Manager. If every count matches, stock goes up and status → `received`. A difference needs a `reason` (and a damage photo for `Damaged in transit`); status → `review` for the placing PO. Can be done offline (`order_count`).

**Who:** Active role: Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `items` | list of `CountedLine` (object below) | yes | min items 1, max items 50 |
| `reason` | one of `Damaged in transit`, `Short-shipped by supplier`, `Missing on arrival`, `Other` | no |  |
| `note` | text | no | max length 500 |
| `fileId` | id (UUID) | no |  |

`CountedLine`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `productId` | id (UUID) | yes |  |
| `counted` | whole number | yes | ≥ 0, ≤ 1000000 |

Example request:

```json
{
  "items": [
    {
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "counted": 400
    },
    {
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "counted": 296
    }
  ],
  "reason": "Damaged in transit",
  "note": "4 packs crushed",
  "fileId": "06758035-4361-469f-8494-bb8410d83d43"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": false,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    },
    {
      "at": "2026-12-14T13:19:09.185254+00:00",
      "id": "06758035-4361-469f-8494-bb8410d83d43",
      "kind": "damage",
      "url": "/api/v1/files/06758035-4361-469f-8494-bb8410d83d43"
    }
  ],
  "handoverBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": 296,
      "handed": 300,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": 400,
      "handed": 400,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": "2026-12-14T13:19:09.177101+00:00",
    "cancelledAt": null,
    "countedAt": "2026-12-14T13:19:09.207487+00:00",
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T20:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": {
    "at": "2026-12-14T13:19:09.207487+00:00",
    "by": {
      "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
      "name": "Sani Danjuma"
    },
    "decidedBy": "po",
    "deciders": [
      "Abdullahi Garba"
    ],
    "note": "4 packs crushed",
    "photoUrl": "/api/v1/files/06758035-4361-469f-8494-bb8410d83d43",
    "reason": "Damaged in transit",
    "shortAfterHandover": 4,
    "shortAtHandover": 0
  },
  "status": "review",
  "totals": {
    "counted": 696,
    "handed": 700,
    "ordered": 700
  },
  "version": 6,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/review`

**Decide a counting difference.** The placing PO (another PO if they left), never the counter. `accept` adds the counted packs to stock (status `received`); `recount` sends it back to the counter.

**Who:** Active role: Owner, PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `decision` | one of `accept`, `recount` | yes |  |
| `note` | text | no | max length 500 |

Example request:

```json
{
  "decision": "accept",
  "note": "OK, driver to explain"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": false,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "decision": {
    "at": "2026-12-14T13:19:09.251935+00:00",
    "by": {
      "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
      "name": "Abdullahi Garba"
    },
    "decision": "accepted"
  },
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    },
    {
      "at": "2026-12-14T13:19:09.185254+00:00",
      "id": "06758035-4361-469f-8494-bb8410d83d43",
      "kind": "damage",
      "url": "/api/v1/files/06758035-4361-469f-8494-bb8410d83d43"
    }
  ],
  "handoverBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": 296,
      "handed": 300,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": 400,
      "handed": 400,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": "2026-12-14T13:19:09.177101+00:00",
    "cancelledAt": null,
    "countedAt": "2026-12-14T13:19:09.207487+00:00",
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T20:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": "2026-12-14T13:19:09.263771+00:00"
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "received",
  "totals": {
    "counted": 696,
    "handed": 700,
    "ordered": 700
  },
  "version": 7,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/cancel`

**Cancel an order.** PO, before the truck leaves. Reason required.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `reason` | text | yes | min length 1, max length 300 |

Example request:

```json
{
  "reason": "Supplier out of stock"
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": false,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": false,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": "Supplier out of stock",
  "counter": null,
  "decision": null,
  "driver": {
    "id": "795fb64e-7028-43ab-ba71-6ffee7490b04",
    "name": "Ibrahim Musa",
    "phone": "+2348030001013"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.273403+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 50 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.309561+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba cancelled the order: Supplier out of stock.",
      "type": "cancelled"
    }
  ],
  "files": [],
  "handoverBy": null,
  "id": "ca7d52bc-dee8-4c41-896f-b15df3cbe629",
  "items": [
    {
      "counted": null,
      "handed": null,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 50,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": null,
    "cancelledAt": "2026-12-14T13:19:09.320956+00:00",
    "countedAt": null,
    "departedAt": null,
    "eta": null,
    "invoicedAt": null,
    "placedAt": "2026-12-14T13:19:09.273403+00:00",
    "receivedAt": null
  },
  "note": null,
  "number": "KDB-0002",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "cancelled",
  "totals": {
    "counted": null,
    "handed": null,
    "ordered": 50
  },
  "version": 2,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/orders/{ref}/counter`

**Change who counts.** PO, after the handover and before the count (status `delivered`), for example when the chosen Manager left.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `counterId` | id (UUID) | yes |  |


### `POST /api/v1/orders/{ref}/messages`

**Add a note to the timeline.** Anyone who can see the order.

**Who:** Active role: Owner, PO, Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `text` | text | yes | min length 1, max length 1000 |

Example request:

```json
{
  "text": "Driver says 2 hours more."
}
```

Example response `200`:

```json
{
  "can": {
    "arrive": true,
    "cancel": false,
    "changeCounter": false,
    "count": false,
    "decideMismatch": false,
    "delay": true,
    "depart": false,
    "uploadInvoice": false
  },
  "cancelReason": null,
  "counter": null,
  "decision": null,
  "driver": {
    "id": "78e5922c-8bdb-4717-b364-0d08f11840b2",
    "name": "Yusuf Bello",
    "phone": "+2348030001005"
  },
  "events": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.006408+00:00",
      "fileUrl": null,
      "text": "Abdullahi Garba placed the order: 700 packs for Kaduna Warehouse.",
      "type": "placed"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.063721+00:00",
      "fileUrl": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "text": "Abdullahi Garba uploaded the invoice.",
      "type": "invoice"
    },
    "…"
  ],
  "files": [
    {
      "at": "2026-12-14T13:19:09.033571+00:00",
      "id": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
      "kind": "invoice",
      "url": "/api/v1/files/ade6dbc5-f8cb-4ea8-881d-cd763a0509e8"
    }
  ],
  "handoverBy": null,
  "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "items": [
    {
      "counted": null,
      "handed": null,
      "name": "Energy drink 50cl · 24-pack",
      "ordered": 300,
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
    },
    {
      "counted": null,
      "handed": null,
      "name": "Bottled water 75cl · 12-pack",
      "ordered": 400,
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
    }
  ],
  "milestones": {
    "arrivedAt": null,
    "cancelledAt": null,
    "countedAt": null,
    "departedAt": "2026-12-14T13:19:09.094839+00:00",
    "eta": "2026-12-16T20:00:00+00:00",
    "invoicedAt": "2026-12-14T13:19:09.074055+00:00",
    "placedAt": "2026-12-14T13:19:09.006408+00:00",
    "receivedAt": null
  },
  "note": "Lagos depot run",
  "number": "KDB-0001",
  "placedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "review": null,
  "status": "in_transit",
  "totals": {
    "counted": null,
    "handed": null,
    "ordered": 700
  },
  "version": 4,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


## Photos

### `POST /api/v1/uploads`

**Get an upload slot for a photo.** Kinds: `invoice` and `receipt` (PO), `damage` and `stock` (Manager). JPEG/PNG/WebP, up to 8 MB (shrink on the phone). Step 2: POST the file as `multipart/form-data` to `upload.url` with every pair in `upload.fields` plus a `file` field (last). Then use `fileId` in the record. With `clientRef`, a retry returns the same slot (200 instead of 201); `upload` is null once the photo is in use.

**Who:** Active role: PO, Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `kind` | one of `invoice`, `damage`, `receipt`, `stock` | yes |  |
| `mime` | one of `image/jpeg`, `image/png`, `image/webp` | yes |  |
| `bytes` | whole number | yes | > 0, ≤ 8388608 |
| `clientRef` | text | no | min length 8, max length 80, pattern `^[A-Za-z0-9._:-]+$` |

Example request:

```json
{
  "kind": "invoice",
  "mime": "image/jpeg",
  "bytes": 120000
}
```

Example response `201`:

```json
{
  "fileId": "ade6dbc5-f8cb-4ea8-881d-cd763a0509e8",
  "upload": {
    "fields": {
      "Content-Type": "image/jpeg",
      "key": "ef7dee40-d595-41e7-bf66-7529a37afb7d/invoice/ac2dc8c1-1459-42e5-b34d-8f6facc62579"
    },
    "maxBytes": 120000,
    "url": "/api/v1/dev/uploads"
  }
}
```


### `GET /api/v1/files/{file_id}`

**Open a photo.** Anyone who can see the record it belongs to. Returns a link valid 10 minutes. For `<img src>` use `?redirect=1`: the server answers 302 to the link.

**Who:** Active role: Owner, PO, Manager, POS Manager.


Example response `200`:

```json
{
  "expiresInSeconds": 600,
  "url": "/api/v1/dev/files/ef7dee40-d595-41e7-bf66-7529a37afb7d/invoice/ac2dc8c1-1459-42e5-b34d-8f6facc62579"
}
```


## Stock

### `GET /api/v1/stock`

**Stock levels.** Owner, PO, Manager and POS (own warehouse only). Every active product per warehouse, 0 included.

**Who:** Active role: Owner, PO, Manager, POS Manager.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `warehouse_id` | id (UUID) |  |


Example response `200`:

```json
{
  "warehouses": [
    {
      "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
      "items": [
        {
          "name": "Bottled water 75cl · 12-pack",
          "packs": 400,
          "priceNaira": 3200,
          "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
        },
        {
          "name": "Energy drink 50cl · 24-pack",
          "packs": 296,
          "priceNaira": 14000,
          "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
        },
        "…"
      ],
      "name": "Kaduna Warehouse"
    },
    {
      "id": "a66d3a8e-4fc6-4b92-9679-dfdb2e6d055e",
      "items": [
        {
          "name": "Bottled water 75cl · 12-pack",
          "packs": 0,
          "priceNaira": 3200,
          "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c"
        },
        {
          "name": "Energy drink 50cl · 24-pack",
          "packs": 0,
          "priceNaira": 14000,
          "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616"
        },
        "…"
      ],
      "name": "Maiduguri Warehouse"
    }
  ]
}
```


### `GET /api/v1/stock/movements`

**Stock history (ledger).** Owner, PO. Every change to stock, newest first. `cursor` is the last item's `id` (a number). Kinds: delivery, sale, sale_void, loss, count, spot_check, shortfall.

**Who:** Active role: Owner, PO.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `warehouse_id` | id (UUID) |  |
| `product_id` | id (UUID) |  |
| `from` | date-time (ISO 8601 with time zone) |  |
| `to` | date-time (ISO 8601 with time zone) |  |
| `cursor` | whole number | ≥ 1 |
| `limit` | whole number | ≥ 1, ≤ 100, default `30` |


Example response `200`:

```json
{
  "items": [
    {
      "approvedBy": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.232688+00:00",
      "delta": 400,
      "id": 2,
      "kind": "delivery",
      "orderId": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "reason": "Order KDB-0001",
      "requestedBy": "Sani Danjuma",
      "saleId": null,
      "spotCheckId": null,
      "stockRequestId": null,
      "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    },
    {
      "approvedBy": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.232688+00:00",
      "delta": 296,
      "id": 1,
      "kind": "delivery",
      "orderId": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
      "product": "Energy drink 50cl · 24-pack",
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "reason": "Order KDB-0001",
      "requestedBy": "Sani Danjuma",
      "saleId": null,
      "spotCheckId": null,
      "stockRequestId": null,
      "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    }
  ],
  "nextCursor": null
}
```


### `POST /api/v1/stock-requests`

**Report a loss or a stock count.** Manager. `kind: "loss"`: packs lost with a reason (`Damaged in store` needs a photo). `kind: "count"`: what is on the shelf, with a reason and note. A PO decides. Can be done offline (`loss`, `stock_count`).

**Who:** Active role: Manager.

Body (`CountRequest`):

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `kind` | `count` | yes |  |
| `items` | list of `CountedLine` (object below) | yes | min items 1, max items 100 |
| `reason` | one of `Miscount at last delivery`, `Found extra stock`, `Stock missing` | yes |  |
| `note` | text | yes | min length 1, max length 500 |
| `fileId` | id (UUID) | no |  |

`CountedLine`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `productId` | id (UUID) | yes |  |
| `counted` | whole number | yes | ≥ 0, ≤ 1000000 |

Body (`LossRequest`):

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `kind` | `loss` | yes |  |
| `productId` | id (UUID) | yes |  |
| `packs` | whole number | yes | > 0, ≤ 1000000 |
| `reason` | one of `Damaged in store`, `Expired`, `Missing` | yes |  |
| `note` | text | no | max length 500 |
| `fileId` | id (UUID) | no |  |

Example request:

```json
{
  "kind": "loss",
  "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
  "packs": 2,
  "reason": "Damaged in store",
  "note": "Roof leak",
  "fileId": "7289f68a-2998-4bee-a1f3-a70122bc19a3"
}
```

Example response `201`:

```json
{
  "can": {
    "decide": false
  },
  "createdAt": "2026-12-14T13:19:09.373217+00:00",
  "decidedAt": null,
  "decidedBy": null,
  "decisionNote": null,
  "id": "c1dd1fbd-f8d8-4522-8fa3-96ebf79e33d8",
  "kind": "loss",
  "lines": [
    {
      "delta": -2,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "systemPacks": 400
    }
  ],
  "note": "Roof leak",
  "number": "SR-0001",
  "photo": {
    "at": "2026-12-14T13:19:09.333274+00:00",
    "id": "7289f68a-2998-4bee-a1f3-a70122bc19a3",
    "kind": "damage",
    "url": "/api/v1/files/7289f68a-2998-4bee-a1f3-a70122bc19a3"
  },
  "reason": "Damaged in store",
  "requestedBy": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "status": "pending",
  "warehouse": {
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `GET /api/v1/stock-requests`

**List stock requests.** Owner, PO, Manager (own warehouse). Filter by `status`.

**Who:** Active role: Owner, PO, Manager.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `status` | one of `pending`, `approved`, `rejected`, `cancelled` |  |
| `warehouse_id` | id (UUID) |  |
| `cursor` | text | max length 80 |
| `limit` | whole number | ≥ 1, ≤ 100, default `30` |


Example response `200`:

```json
{
  "items": [
    {
      "can": {
        "decide": true
      },
      "createdAt": "2026-12-14T13:19:09.392472+00:00",
      "decidedAt": null,
      "decidedBy": null,
      "decisionNote": null,
      "id": "402c6fa6-26f5-4ee1-9997-23e9b5ba5ab6",
      "kind": "count",
      "lines": [
        {
          "delta": -6,
          "product": "Energy drink 50cl · 24-pack",
          "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
          "systemPacks": 296
        }
      ],
      "note": "Shelf count Monday",
      "number": "SR-0002",
      "photo": null,
      "reason": "Stock missing",
      "requestedBy": {
        "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
        "name": "Sani Danjuma"
      },
      "status": "pending",
      "warehouse": {
        "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
        "name": "Kaduna Warehouse"
      }
    },
    {
      "can": {
        "decide": true
      },
      "createdAt": "2026-12-14T13:19:09.373217+00:00",
      "decidedAt": null,
      "decidedBy": null,
      "decisionNote": null,
      "id": "c1dd1fbd-f8d8-4522-8fa3-96ebf79e33d8",
      "kind": "loss",
      "lines": [
        {
          "delta": -2,
          "product": "Bottled water 75cl · 12-pack",
          "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
          "systemPacks": 400
        }
      ],
      "note": "Roof leak",
      "number": "SR-0001",
      "photo": {
        "at": "2026-12-14T13:19:09.333274+00:00",
        "id": "7289f68a-2998-4bee-a1f3-a70122bc19a3",
        "kind": "damage",
        "url": "/api/v1/files/7289f68a-2998-4bee-a1f3-a70122bc19a3"
      },
      "reason": "Damaged in store",
      "requestedBy": {
        "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
        "name": "Sani Danjuma"
      },
      "status": "pending",
      "warehouse": {
        "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
        "name": "Kaduna Warehouse"
      }
    }
  ],
  "nextCursor": null
}
```


### `GET /api/v1/stock-requests/{ref}`

**One stock request.** `{ref}` is the number (`SR-0001`) or the id.

**Who:** Active role: Owner, PO, Manager.


Example response `200`:

```json
{
  "can": {
    "decide": true
  },
  "createdAt": "2026-12-14T13:19:09.373217+00:00",
  "decidedAt": null,
  "decidedBy": null,
  "decisionNote": null,
  "id": "c1dd1fbd-f8d8-4522-8fa3-96ebf79e33d8",
  "kind": "loss",
  "lines": [
    {
      "delta": -2,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "systemPacks": 400
    }
  ],
  "note": "Roof leak",
  "number": "SR-0001",
  "photo": {
    "at": "2026-12-14T13:19:09.333274+00:00",
    "id": "7289f68a-2998-4bee-a1f3-a70122bc19a3",
    "kind": "damage",
    "url": "/api/v1/files/7289f68a-2998-4bee-a1f3-a70122bc19a3"
  },
  "reason": "Damaged in store",
  "requestedBy": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "status": "pending",
  "warehouse": {
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/stock-requests/{ref}/decide`

**Approve or reject a stock request.** PO, not the person who asked. Approving changes stock.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `approve` | true/false | yes |  |

Example request:

```json
{
  "approve": true,
  "note": "Write off"
}
```

Example response `200`:

```json
{
  "can": {
    "decide": false
  },
  "createdAt": "2026-12-14T13:19:09.373217+00:00",
  "decidedAt": "2026-12-14T13:19:09.445312+00:00",
  "decidedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "decisionNote": "Write off",
  "id": "c1dd1fbd-f8d8-4522-8fa3-96ebf79e33d8",
  "kind": "loss",
  "lines": [
    {
      "delta": -2,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "systemPacks": 400
    }
  ],
  "note": "Roof leak",
  "number": "SR-0001",
  "photo": {
    "at": "2026-12-14T13:19:09.333274+00:00",
    "id": "7289f68a-2998-4bee-a1f3-a70122bc19a3",
    "kind": "damage",
    "url": "/api/v1/files/7289f68a-2998-4bee-a1f3-a70122bc19a3"
  },
  "reason": "Damaged in store",
  "requestedBy": {
    "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
    "name": "Sani Danjuma"
  },
  "status": "approved",
  "warehouse": {
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/spot-checks`

**Record a spot check.** PO, not for a warehouse they manage. Count EVERY product with stock in that warehouse (else `VALIDATION` with `details.missing`). Nothing changes stock until applied.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `warehouseId` | id (UUID) | yes |  |
| `items` | list of `CountedLine` (object below) | yes | min items 1, max items 200 |

`CountedLine`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `productId` | id (UUID) | yes |  |
| `counted` | whole number | yes | ≥ 0, ≤ 1000000 |

Example request:

```json
{
  "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
  "items": [
    {
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "counted": 397
    },
    {
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "counted": 290
    },
    {
      "productId": "87bbb03a-8af6-46c2-a680-c944b01d9cff",
      "counted": 0
    },
    {
      "productId": "bfe3ebf7-f800-4083-a986-254b39d4a794",
      "counted": 0
    }
  ]
}
```

Example response `201`:

```json
{
  "appliedAt": null,
  "can": {
    "apply": true
  },
  "createdAt": "2026-12-14T13:19:09.456893+00:00",
  "differences": 2,
  "doneBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "52953e54-6d03-4a14-a617-0f498d9a74da",
  "lines": [
    {
      "countedPacks": 0,
      "difference": 0,
      "product": "Malt drink 33cl · 24-pack",
      "productId": "87bbb03a-8af6-46c2-a680-c944b01d9cff",
      "systemPacks": 0
    },
    {
      "countedPacks": 290,
      "difference": -6,
      "product": "Energy drink 50cl · 24-pack",
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "systemPacks": 296
    },
    "…"
  ],
  "warehouse": {
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `GET /api/v1/spot-checks`

**List spot checks.** PO, Owner.

**Who:** Active role: Owner, PO.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `warehouse_id` | id (UUID) |  |
| `cursor` | text | max length 80 |
| `limit` | whole number | ≥ 1, ≤ 100, default `30` |


Example response `200`:

```json
{
  "items": [
    {
      "appliedAt": null,
      "can": {
        "apply": true
      },
      "createdAt": "2026-12-14T13:19:09.456893+00:00",
      "differences": 2,
      "doneBy": {
        "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
        "name": "Abdullahi Garba"
      },
      "id": "52953e54-6d03-4a14-a617-0f498d9a74da",
      "lines": [
        {
          "countedPacks": 0,
          "difference": 0,
          "product": "Malt drink 33cl · 24-pack",
          "productId": "87bbb03a-8af6-46c2-a680-c944b01d9cff",
          "systemPacks": 0
        },
        {
          "countedPacks": 290,
          "difference": -6,
          "product": "Energy drink 50cl · 24-pack",
          "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
          "systemPacks": 296
        },
        "…"
      ],
      "warehouse": {
        "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
        "name": "Kaduna Warehouse"
      }
    }
  ],
  "nextCursor": null
}
```


### `GET /api/v1/spot-checks/{check_id}`

**One spot check.** 

**Who:** Active role: Owner, PO.


Example response `200`:

```json
{
  "appliedAt": null,
  "can": {
    "apply": true
  },
  "createdAt": "2026-12-14T13:19:09.456893+00:00",
  "differences": 2,
  "doneBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "52953e54-6d03-4a14-a617-0f498d9a74da",
  "lines": [
    {
      "countedPacks": 0,
      "difference": 0,
      "product": "Malt drink 33cl · 24-pack",
      "productId": "87bbb03a-8af6-46c2-a680-c944b01d9cff",
      "systemPacks": 0
    },
    {
      "countedPacks": 290,
      "difference": -6,
      "product": "Energy drink 50cl · 24-pack",
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "systemPacks": 296
    },
    "…"
  ],
  "warehouse": {
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


### `POST /api/v1/spot-checks/{check_id}/apply`

**Apply a spot check to stock.** The PO who did it, within 24 hours. Applies `counted − system at check time`, so sales since then are kept.

**Who:** Active role: PO.


Example response `200`:

```json
{
  "appliedAt": "2026-12-14T13:19:09.495299+00:00",
  "can": {
    "apply": false
  },
  "createdAt": "2026-12-14T13:19:09.456893+00:00",
  "differences": 2,
  "doneBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "id": "52953e54-6d03-4a14-a617-0f498d9a74da",
  "lines": [
    {
      "countedPacks": 0,
      "difference": 0,
      "product": "Malt drink 33cl · 24-pack",
      "productId": "87bbb03a-8af6-46c2-a680-c944b01d9cff",
      "systemPacks": 0
    },
    {
      "countedPacks": 290,
      "difference": -6,
      "product": "Energy drink 50cl · 24-pack",
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "systemPacks": 296
    },
    "…"
  ],
  "warehouse": {
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse"
  }
}
```


## Sales

### `GET /api/v1/customers`

**Search customers.** POS. Customers of their own warehouse; `q` matches name or phone (up to 20).

**Who:** Active role: POS Manager.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `q` | text | max length 60 |


Example response `200`:

```json
{
  "items": [
    {
      "id": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
      "name": "Alhaji Sani Stores",
      "owed": 0,
      "phone": "+2348034440001"
    }
  ]
}
```


### `POST /api/v1/customers`

**Add a customer.** POS.

**Who:** Active role: POS Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | yes | min length 1, max length 120 |
| `phone` | text | no | min length 4, max length 30 |

Example request:

```json
{
  "name": "Alhaji Sani Stores",
  "phone": "0803 444 0001"
}
```

Example response `201`:

```json
{
  "id": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
  "name": "Alhaji Sani Stores",
  "owed": 0,
  "phone": "+2348034440001"
}
```


### `POST /api/v1/sales`

**Make a sale.** POS, at their own warehouse. `clientRef` is made by the app once per sale: sending the same sale again returns the first answer (200 instead of 201), so retries never double-sell. The server computes the total from today's prices. `payMode`: `full` (payment = total), `deposit` (0 < payment < total), `later` (no payment). Not enough stock → `INSUFFICIENT_STOCK`. Sale numbers look like `S-1001`. Can be done offline (`sale`).

**Who:** Active role: POS Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `clientRef` | text | yes | min length 8, max length 80, pattern `^[A-Za-z0-9._:-]+$` |
| `customerId` | id (UUID) | no |  |
| `newCustomer` | `NewCustomer` (object below) | no |  |
| `items` | list of `SaleLine` (object below) | yes | min items 1, max items 50 |
| `payMode` | one of `full`, `deposit`, `later` | yes |  |
| `payment` | `Payment` (object below) | no |  |
| `total` | whole number | no | ignored: the server works out the total |

`NewCustomer`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | text | yes | min length 1, max length 120 |
| `phone` | text | no | min length 4, max length 30 |

`SaleLine`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `productId` | id (UUID) | yes |  |
| `qty` | whole number | yes | > 0, ≤ 100000 |

`Payment`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `amount` | whole number | yes | > 0, ≤ 10000000000 |
| `method` | one of `cash`, `transfer`, `card` | yes |  |

Example request:

```json
{
  "clientRef": "pos-grace-000001",
  "customerId": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
  "items": [
    {
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "qty": 10
    }
  ],
  "payMode": "deposit",
  "payment": {
    "amount": 20000,
    "method": "transfer"
  }
}
```

Example response `201`:

```json
{
  "at": "2026-12-14T13:19:09.523578+00:00",
  "balance": 12000,
  "business": "Kadabu",
  "can": {
    "askVoid": true,
    "decideVoid": false,
    "takePayment": true
  },
  "customer": {
    "id": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
    "name": "Alhaji Sani Stores",
    "owed": 0,
    "phone": "+2348034440001"
  },
  "id": "6fdfca1e-361b-4799-a446-f3ef00ff4c75",
  "lines": [
    {
      "lineTotal": 32000,
      "price": 3200,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "qty": 10
    }
  ],
  "number": "S-1001",
  "paid": 20000,
  "payMode": "deposit",
  "payments": [
    {
      "amount": 20000,
      "at": "2026-12-14T13:19:09.523578+00:00",
      "method": "transfer"
    }
  ],
  "servedBy": "Grace Audu",
  "total": 32000,
  "voidRequest": null,
  "voided": null,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse",
    "state": "Kaduna"
  }
}
```


### `GET /api/v1/sales`

**List sales.** POS (own warehouse), Owner. Newest first, paged.

**Who:** Active role: Owner, POS Manager.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `warehouse_id` | id (UUID) |  |
| `from` | date-time (ISO 8601 with time zone) |  |
| `to` | date-time (ISO 8601 with time zone) |  |
| `cursor` | text | max length 80 |
| `limit` | whole number | ≥ 1, ≤ 100, default `30` |


Example response `200`:

```json
{
  "items": [
    {
      "at": "2026-12-14T13:19:09.523578+00:00",
      "balance": 7000,
      "customer": "Alhaji Sani Stores",
      "id": "6fdfca1e-361b-4799-a446-f3ef00ff4c75",
      "number": "S-1001",
      "paid": 25000,
      "total": 32000,
      "voidRequested": false,
      "voided": false,
      "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    }
  ],
  "nextCursor": null
}
```


### `GET /api/v1/sales/owed`

**Sales with money still owed.** 

**Who:** Active role: Owner, POS Manager.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `warehouse_id` | id (UUID) |  |


Example response `200`:

```json
{
  "items": [
    {
      "at": "2026-12-14T13:19:09.523578+00:00",
      "balance": 7000,
      "customer": "Alhaji Sani Stores",
      "customerPhone": "+2348034440001",
      "id": "6fdfca1e-361b-4799-a446-f3ef00ff4c75",
      "number": "S-1001",
      "paid": 25000,
      "total": 32000,
      "voidRequested": false,
      "voided": false,
      "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    }
  ],
  "totalOwed": 7000
}
```


### `GET /api/v1/sales/void-requests`

**Voids waiting for a PO.** PO.

**Who:** Active role: PO.


Example response `200`:

```json
{
  "items": [
    {
      "at": "2026-12-14T13:19:09.587803+00:00",
      "balance": 0,
      "business": "Kadabu",
      "can": {
        "askVoid": false,
        "decideVoid": true,
        "takePayment": false
      },
      "customer": {
        "id": "ca998e8b-373f-4231-99f1-de2f72b40844",
        "name": "Walk-in Buyer",
        "owed": 0,
        "phone": null
      },
      "id": "20185ad2-41a0-4d76-a6e5-317ae91575b9",
      "lines": [
        {
          "lineTotal": 28000,
          "price": 14000,
          "product": "Energy drink 50cl · 24-pack",
          "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
          "qty": 2
        }
      ],
      "number": "S-1002",
      "paid": 28000,
      "payMode": "full",
      "payments": [
        {
          "amount": 28000,
          "at": "2026-12-14T13:19:09.587803+00:00",
          "method": "cash"
        }
      ],
      "servedBy": "Grace Audu",
      "total": 28000,
      "voidRequest": {
        "at": "2026-12-14T13:19:09.645279+00:00",
        "by": "Grace Audu",
        "reason": "Entered twice"
      },
      "voided": null,
      "warehouse": {
        "city": "Kaduna",
        "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
        "name": "Kaduna Warehouse",
        "state": "Kaduna"
      }
    }
  ]
}
```


### `GET /api/v1/sales/{ref}`

**One sale.** 

**Who:** Active role: Owner, POS Manager.


Example response `200`:

```json
{
  "at": "2026-12-14T13:19:09.523578+00:00",
  "balance": 7000,
  "business": "Kadabu",
  "can": {
    "askVoid": true,
    "decideVoid": false,
    "takePayment": true
  },
  "customer": {
    "id": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
    "name": "Alhaji Sani Stores",
    "owed": 0,
    "phone": "+2348034440001"
  },
  "id": "6fdfca1e-361b-4799-a446-f3ef00ff4c75",
  "lines": [
    {
      "lineTotal": 32000,
      "price": 3200,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "qty": 10
    }
  ],
  "number": "S-1001",
  "paid": 25000,
  "payMode": "deposit",
  "payments": [
    {
      "amount": 20000,
      "at": "2026-12-14T13:19:09.523578+00:00",
      "method": "transfer"
    },
    {
      "amount": 5000,
      "at": "2026-12-14T13:19:09.559874+00:00",
      "method": "cash"
    }
  ],
  "servedBy": "Grace Audu",
  "total": 32000,
  "voidRequest": null,
  "voided": null,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse",
    "state": "Kaduna"
  }
}
```


### `GET /api/v1/sales/{ref}/receipt`

**Receipt data for a sale.** Same body as the sale; `business` and `warehouse` are for the printed header.

**Who:** Active role: Owner, POS Manager.


Example response `200`:

```json
{
  "at": "2026-12-14T13:19:09.523578+00:00",
  "balance": 7000,
  "business": "Kadabu",
  "can": {
    "askVoid": true,
    "decideVoid": false,
    "takePayment": true
  },
  "customer": {
    "id": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
    "name": "Alhaji Sani Stores",
    "owed": 0,
    "phone": "+2348034440001"
  },
  "id": "6fdfca1e-361b-4799-a446-f3ef00ff4c75",
  "lines": [
    {
      "lineTotal": 32000,
      "price": 3200,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "qty": 10
    }
  ],
  "number": "S-1001",
  "paid": 25000,
  "payMode": "deposit",
  "payments": [
    {
      "amount": 20000,
      "at": "2026-12-14T13:19:09.523578+00:00",
      "method": "transfer"
    },
    {
      "amount": 5000,
      "at": "2026-12-14T13:19:09.559874+00:00",
      "method": "cash"
    }
  ],
  "servedBy": "Grace Audu",
  "total": 32000,
  "voidRequest": null,
  "voided": null,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse",
    "state": "Kaduna"
  }
}
```


### `POST /api/v1/sales/{ref}/payments`

**Take a payment on a sale.** POS. Up to the balance. Its own `clientRef`, same retry rule as sales.

**Who:** Active role: POS Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `clientRef` | text | yes | min length 8, max length 80, pattern `^[A-Za-z0-9._:-]+$` |
| `amount` | whole number | yes | > 0, ≤ 10000000000 |
| `method` | one of `cash`, `transfer`, `card` | yes |  |

Example request:

```json
{
  "clientRef": "pay-grace-000001",
  "amount": 5000,
  "method": "cash"
}
```

Example response `201`:

```json
{
  "at": "2026-12-14T13:19:09.523578+00:00",
  "balance": 7000,
  "business": "Kadabu",
  "can": {
    "askVoid": true,
    "decideVoid": false,
    "takePayment": true
  },
  "customer": {
    "id": "5352e73c-98e7-4e50-9b69-6644d8e4cda5",
    "name": "Alhaji Sani Stores",
    "owed": 0,
    "phone": "+2348034440001"
  },
  "id": "6fdfca1e-361b-4799-a446-f3ef00ff4c75",
  "lines": [
    {
      "lineTotal": 32000,
      "price": 3200,
      "product": "Bottled water 75cl · 12-pack",
      "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
      "qty": 10
    }
  ],
  "number": "S-1001",
  "paid": 25000,
  "payMode": "deposit",
  "payments": [
    {
      "amount": 20000,
      "at": "2026-12-14T13:19:09.523578+00:00",
      "method": "transfer"
    },
    {
      "amount": 5000,
      "at": "2026-12-14T13:19:09.559874+00:00",
      "method": "cash"
    }
  ],
  "servedBy": "Grace Audu",
  "total": 32000,
  "voidRequest": null,
  "voided": null,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse",
    "state": "Kaduna"
  }
}
```


### `POST /api/v1/sales/{ref}/void-request`

**Ask to void a sale.** POS, with a reason. A PO decides.

**Who:** Active role: POS Manager.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `reason` | text | yes | min length 1, max length 300 |

Example request:

```json
{
  "reason": "Entered twice"
}
```

Example response `200`:

```json
{
  "at": "2026-12-14T13:19:09.587803+00:00",
  "balance": 0,
  "business": "Kadabu",
  "can": {
    "askVoid": false,
    "decideVoid": false,
    "takePayment": false
  },
  "customer": {
    "id": "ca998e8b-373f-4231-99f1-de2f72b40844",
    "name": "Walk-in Buyer",
    "owed": 0,
    "phone": null
  },
  "id": "20185ad2-41a0-4d76-a6e5-317ae91575b9",
  "lines": [
    {
      "lineTotal": 28000,
      "price": 14000,
      "product": "Energy drink 50cl · 24-pack",
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "qty": 2
    }
  ],
  "number": "S-1002",
  "paid": 28000,
  "payMode": "full",
  "payments": [
    {
      "amount": 28000,
      "at": "2026-12-14T13:19:09.587803+00:00",
      "method": "cash"
    }
  ],
  "servedBy": "Grace Audu",
  "total": 28000,
  "voidRequest": {
    "at": "2026-12-14T13:19:09.645279+00:00",
    "by": "Grace Audu",
    "reason": "Entered twice"
  },
  "voided": null,
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse",
    "state": "Kaduna"
  }
}
```


### `POST /api/v1/sales/{ref}/void`

**Approve or reject a void.** PO. Approving puts the packs back in stock; any refund is given in person.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `approve` | true/false | yes |  |
| `note` | text | no | max length 500 |

Example request:

```json
{
  "approve": true,
  "note": "Duplicate"
}
```

Example response `200`:

```json
{
  "at": "2026-12-14T13:19:09.587803+00:00",
  "balance": 0,
  "business": "Kadabu",
  "can": {
    "askVoid": false,
    "decideVoid": false,
    "takePayment": false
  },
  "customer": {
    "id": "ca998e8b-373f-4231-99f1-de2f72b40844",
    "name": "Walk-in Buyer",
    "owed": 0,
    "phone": null
  },
  "id": "20185ad2-41a0-4d76-a6e5-317ae91575b9",
  "lines": [
    {
      "lineTotal": 28000,
      "price": 14000,
      "product": "Energy drink 50cl · 24-pack",
      "productId": "9c0fb0e4-2046-4589-af72-2646f45e8616",
      "qty": 2
    }
  ],
  "number": "S-1002",
  "paid": 28000,
  "payMode": "full",
  "payments": [
    {
      "amount": 28000,
      "at": "2026-12-14T13:19:09.587803+00:00",
      "method": "cash"
    }
  ],
  "servedBy": "Grace Audu",
  "total": 28000,
  "voidRequest": null,
  "voided": {
    "at": "2026-12-14T13:19:09.675124+00:00",
    "note": "Duplicate",
    "reason": "Entered twice"
  },
  "warehouse": {
    "city": "Kaduna",
    "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
    "name": "Kaduna Warehouse",
    "state": "Kaduna"
  }
}
```


## Expenses

### `POST /api/v1/expenses`

**Claim an expense.** PO. Optional `orderId` and receipt photo (`POST /uploads`, kind `receipt`). Needs network.

**Who:** Active role: PO.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `typeId` | id (UUID) | yes |  |
| `amount` | whole number | yes | > 0, ≤ 10000000000 |
| `orderId` | id (UUID) | no |  |
| `note` | text | no | max length 500 |
| `fileId` | id (UUID) | no |  |

Example request:

```json
{
  "typeId": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
  "amount": 45000,
  "orderId": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
  "note": "Diesel Lagos to Kaduna",
  "fileId": "3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c"
}
```

Example response `201`:

```json
{
  "amount": 45000,
  "can": {
    "approve": false,
    "pay": false,
    "reject": false
  },
  "claimedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "createdAt": "2026-12-14T13:19:09.700149+00:00",
  "decidedAt": null,
  "decidedBy": null,
  "decisionNote": null,
  "id": "0ae0657c-27fa-42e3-80a2-ab65653b2bbf",
  "note": "Diesel Lagos to Kaduna",
  "order": {
    "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
    "number": "KDB-0001"
  },
  "paidAt": null,
  "paidBy": null,
  "receipt": {
    "at": "2026-12-14T13:19:09.685158+00:00",
    "id": "3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c",
    "kind": "receipt",
    "url": "/api/v1/files/3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c"
  },
  "status": "pending",
  "type": {
    "id": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
    "name": "Fuel"
  }
}
```


### `GET /api/v1/expenses`

**List claims.** PO (own claims), Owner (all). Filters and paging.

**Who:** Active role: Owner, PO.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `status` | one of `pending`, `approved`, `rejected`, `reimbursed` |  |
| `claimed_by` | id (UUID) |  |
| `from` | date-time (ISO 8601 with time zone) |  |
| `to` | date-time (ISO 8601 with time zone) |  |
| `cursor` | text | max length 80 |
| `limit` | whole number | ≥ 1, ≤ 100, default `30` |


Example response `200`:

```json
{
  "items": [
    {
      "amount": 8000,
      "can": {
        "approve": true,
        "pay": false,
        "reject": true
      },
      "claimedBy": {
        "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
        "name": "Abdullahi Garba"
      },
      "createdAt": "2026-12-14T13:19:09.715941+00:00",
      "decidedAt": null,
      "decidedBy": null,
      "decisionNote": null,
      "id": "0684ad5f-04d8-43b8-8ad2-346d7f25db5a",
      "note": null,
      "order": null,
      "paidAt": null,
      "paidBy": null,
      "receipt": null,
      "status": "pending",
      "type": {
        "id": "4ca3ef2a-ed3f-4b44-a4d0-66cd65362478",
        "name": "Loading"
      }
    },
    {
      "amount": 45000,
      "can": {
        "approve": true,
        "pay": false,
        "reject": true
      },
      "claimedBy": {
        "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
        "name": "Abdullahi Garba"
      },
      "createdAt": "2026-12-14T13:19:09.700149+00:00",
      "decidedAt": null,
      "decidedBy": null,
      "decisionNote": null,
      "id": "0ae0657c-27fa-42e3-80a2-ab65653b2bbf",
      "note": "Diesel Lagos to Kaduna",
      "order": {
        "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
        "number": "KDB-0001"
      },
      "paidAt": null,
      "paidBy": null,
      "receipt": {
        "at": "2026-12-14T13:19:09.685158+00:00",
        "id": "3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c",
        "kind": "receipt",
        "url": "/api/v1/files/3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c"
      },
      "status": "pending",
      "type": {
        "id": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
        "name": "Fuel"
      }
    }
  ],
  "nextCursor": null
}
```


### `GET /api/v1/expenses/{claim_id}`

**One claim.** 

**Who:** Active role: Owner, PO.


Example response `200`:

```json
{
  "amount": 45000,
  "can": {
    "approve": true,
    "pay": false,
    "reject": true
  },
  "claimedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "createdAt": "2026-12-14T13:19:09.700149+00:00",
  "decidedAt": null,
  "decidedBy": null,
  "decisionNote": null,
  "id": "0ae0657c-27fa-42e3-80a2-ab65653b2bbf",
  "note": "Diesel Lagos to Kaduna",
  "order": {
    "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
    "number": "KDB-0001"
  },
  "paidAt": null,
  "paidBy": null,
  "receipt": {
    "at": "2026-12-14T13:19:09.685158+00:00",
    "id": "3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c",
    "kind": "receipt",
    "url": "/api/v1/files/3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c"
  },
  "status": "pending",
  "type": {
    "id": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
    "name": "Fuel"
  }
}
```


### `POST /api/v1/expenses/{claim_id}/approve`

**Approve a claim.** Owner, with their PIN (see `POST /auth/owner/pin`). 10 per 15 minutes.

**Who:** Active role: Owner.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `pin` | text | no | pattern `^\d{4,6}$` |
| `note` | text | no | max length 500 |

Example request:

```json
{
  "pin": "4321",
  "note": "OK"
}
```

Example response `200`:

```json
{
  "amount": 45000,
  "can": {
    "approve": false,
    "pay": true,
    "reject": false
  },
  "claimedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "createdAt": "2026-12-14T13:19:09.700149+00:00",
  "decidedAt": "2026-12-14T13:19:09.782820+00:00",
  "decidedBy": {
    "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
    "name": "Alhaji Umar Bello"
  },
  "decisionNote": "OK",
  "id": "0ae0657c-27fa-42e3-80a2-ab65653b2bbf",
  "note": "Diesel Lagos to Kaduna",
  "order": {
    "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
    "number": "KDB-0001"
  },
  "paidAt": null,
  "paidBy": null,
  "receipt": {
    "at": "2026-12-14T13:19:09.685158+00:00",
    "id": "3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c",
    "kind": "receipt",
    "url": "/api/v1/files/3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c"
  },
  "status": "approved",
  "type": {
    "id": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
    "name": "Fuel"
  }
}
```

Example error `409`:

Request:

```json
{
  "pin": "4321"
}
```

```json
{
  "error": {
    "code": "STALE_STATE",
    "details": {
      "status": "rejected"
    },
    "message": "This claim has moved on. Refresh to see it."
  }
}
```


### `POST /api/v1/expenses/{claim_id}/reject`

**Reject a claim.** Owner.

**Who:** Active role: Owner.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `note` | text | no | max length 500 |

Example request:

```json
{
  "note": "No receipt"
}
```

Example response `200`:

```json
{
  "amount": 8000,
  "can": {
    "approve": false,
    "pay": false,
    "reject": false
  },
  "claimedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "createdAt": "2026-12-14T13:19:09.715941+00:00",
  "decidedAt": "2026-12-14T13:19:09.852224+00:00",
  "decidedBy": {
    "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
    "name": "Alhaji Umar Bello"
  },
  "decisionNote": "No receipt",
  "id": "0684ad5f-04d8-43b8-8ad2-346d7f25db5a",
  "note": null,
  "order": null,
  "paidAt": null,
  "paidBy": null,
  "receipt": null,
  "status": "rejected",
  "type": {
    "id": "4ca3ef2a-ed3f-4b44-a4d0-66cd65362478",
    "name": "Loading"
  }
}
```


### `POST /api/v1/expenses/{claim_id}/pay`

**Mark an approved claim paid.** Owner, with their PIN.

**Who:** Active role: Owner.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `pin` | text | no | pattern `^\d{4,6}$` |

Example request:

```json
{
  "pin": "4321"
}
```

Example response `200`:

```json
{
  "amount": 45000,
  "can": {
    "approve": false,
    "pay": false,
    "reject": false
  },
  "claimedBy": {
    "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
    "name": "Abdullahi Garba"
  },
  "createdAt": "2026-12-14T13:19:09.700149+00:00",
  "decidedAt": "2026-12-14T13:19:09.782820+00:00",
  "decidedBy": {
    "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
    "name": "Alhaji Umar Bello"
  },
  "decisionNote": "OK",
  "id": "0ae0657c-27fa-42e3-80a2-ab65653b2bbf",
  "note": "Diesel Lagos to Kaduna",
  "order": {
    "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
    "number": "KDB-0001"
  },
  "paidAt": "2026-12-14T13:19:09.837947+00:00",
  "paidBy": {
    "id": "ee08ee58-a2a4-42c4-b62c-77c9721aee49",
    "name": "Alhaji Umar Bello"
  },
  "receipt": {
    "at": "2026-12-14T13:19:09.685158+00:00",
    "id": "3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c",
    "kind": "receipt",
    "url": "/api/v1/files/3a9a1e4f-84f0-4682-9e3f-989a23f5dd1c"
  },
  "status": "reimbursed",
  "type": {
    "id": "b7f2d47c-4a8f-4478-a7cb-90c9dc695fad",
    "name": "Fuel"
  }
}
```


## Reports

### `GET /api/v1/reports/overview`

**Owner's dashboard.** Owner. Stock value, orders moving, claims waiting, today's sales.

**Who:** Active role: Owner.


Example response `200`:

```json
{
  "claimsWaiting": {
    "toDecide": {
      "count": 0,
      "totalNaira": 0
    },
    "toPay": {
      "count": 0,
      "totalNaira": 0
    }
  },
  "ordersMoving": {
    "assigned": 0,
    "delivered": 0,
    "in_transit": 0,
    "invoiced": 0,
    "review": 0
  },
  "packsReceivedThisWeek": 696,
  "salesToday": {
    "collected": 25000,
    "owedOnTodaysSales": 7000,
    "sales": 1,
    "sold": 32000
  },
  "stock": [
    {
      "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
      "items": [
        {
          "packs": 387,
          "product": "Bottled water 75cl · 12-pack"
        },
        {
          "packs": 290,
          "product": "Energy drink 50cl · 24-pack"
        }
      ],
      "name": "Kaduna Warehouse",
      "packs": 677,
      "valueNaira": 5298400
    }
  ],
  "weekStart": "2026-12-14"
}
```


### `GET /api/v1/reports/sales`

**Sales over a period.** Owner. `from`/`to` are ISO 8601 with a time zone (URL-encode the `+`).

**Who:** Active role: Owner.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `from` | date-time (ISO 8601 with time zone) |  |
| `to` | date-time (ISO 8601 with time zone) |  |


Example response `200`:

```json
{
  "from": "2026-12-01T00:00:00+01:00",
  "products": [
    {
      "packs": 10,
      "product": "Bottled water 75cl · 12-pack",
      "sold": 32000
    }
  ],
  "to": "2026-12-14T13:19:09.918800+00:00",
  "totals": {
    "collected": 25000,
    "owed": 7000,
    "sales": 1,
    "sold": 32000
  },
  "voided": {
    "sales": 1,
    "totalNaira": 28000
  },
  "warehouses": [
    {
      "collected": 25000,
      "owed": 7000,
      "sales": 1,
      "sold": 32000,
      "warehouse": "Kaduna Warehouse"
    }
  ]
}
```


### `GET /api/v1/reports/sales-today`

**Today's sales per warehouse.** Owner. "Today" is Africa/Lagos time.

**Who:** Active role: Owner.


Example response `200`:

```json
{
  "date": "2026-12-14",
  "totals": {
    "collected": 25000,
    "owedOnTodaysSales": 7000,
    "sales": 1,
    "sold": 32000
  },
  "warehouses": [
    {
      "collected": 25000,
      "owedOnTodaysSales": 7000,
      "sales": 1,
      "sold": 32000,
      "warehouse": "Kaduna Warehouse",
      "warehouseId": "f8098b65-6bc2-4bc6-841d-a13692bdf12e"
    },
    {
      "collected": 0,
      "owedOnTodaysSales": 0,
      "sales": 0,
      "sold": 0,
      "warehouse": "Kano Warehouse",
      "warehouseId": "64002671-93f0-4de6-adcc-578e038c273c"
    },
    "…"
  ]
}
```


### `GET /api/v1/reports/expenses`

**Expenses by type and by order.** Owner.

**Who:** Active role: Owner.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `from` | date-time (ISO 8601 with time zone) |  |
| `to` | date-time (ISO 8601 with time zone) |  |


Example response `200`:

```json
{
  "approvedNotPaid": 0,
  "byOrder": [
    {
      "claims": 1,
      "order": "KDB-0001",
      "total": 45000
    }
  ],
  "byType": [
    {
      "claims": 1,
      "total": 45000,
      "type": "Fuel"
    }
  ],
  "pending": 0,
  "total": 45000
}
```


### `GET /api/v1/reports/stock-differences`

**Losses and count fixes per warehouse and person.** Owner, PO. `days` 1 to 366 (default 30).

**Who:** Active role: Owner, PO.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `days` | whole number | ≥ 1, ≤ 366, default `30` |


Example response `200`:

```json
{
  "days": 30,
  "from": "2026-11-15T00:00:00+01:00",
  "warehouses": [
    {
      "byPerson": [
        {
          "netCountFix": -7,
          "packsLost": 0,
          "person": {
            "id": "c61cbdf3-c708-4d21-b24e-7e51d30c25ae",
            "name": "Abdullahi Garba"
          }
        },
        {
          "netCountFix": 0,
          "packsLost": 2,
          "person": {
            "id": "764e2967-1efd-429a-8f23-6a97cf858dc7",
            "name": "Sani Danjuma"
          }
        }
      ],
      "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
      "name": "Kaduna Warehouse",
      "netCountFix": -7,
      "packsLost": 2
    }
  ]
}
```


## Notifications

### `GET /api/v1/notifications`

**The bell.** Newest first, paged with `cursor`. `link` says what to open; `buttons` which actions to show; `doneLabel` replaces the buttons once someone has acted.

**Who:** Signed in.

Query parameters (all optional):

| Name | Type | Rules |
| --- | --- | --- |
| `cursor` | text | max length 80 |


Example response `200`:

```json
{
  "items": [
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.715941+00:00",
      "doneLabel": "Rejected",
      "id": "65c9f7d2-93a1-4bcf-93cc-6dda57a82d1d",
      "kind": "expense",
      "link": {
        "buttons": [],
        "id": "0684ad5f-04d8-43b8-8ad2-346d7f25db5a",
        "status": "rejected",
        "type": "expense",
        "url": "/expenses/0684ad5f-04d8-43b8-8ad2-346d7f25db5a"
      },
      "read": true,
      "text": "Abdullahi Garba claimed ₦8,000 for Loading. Approve or reject.",
      "title": "Expense claim"
    },
    {
      "actor": "Abdullahi Garba",
      "at": "2026-12-14T13:19:09.700149+00:00",
      "doneLabel": "Approved",
      "id": "327e0914-9d2a-4738-aa42-fa08d038ee68",
      "kind": "expense",
      "link": {
        "buttons": [],
        "id": "37be0a9a-e06d-4bb2-a4b1-f43aeaa715a4",
        "ref": "KDB-0001",
        "status": "received",
        "type": "order",
        "url": "/orders/KDB-0001"
      },
      "read": true,
      "text": "Abdullahi Garba claimed ₦45,000 for Fuel on KDB-0001. Approve or reject.",
      "title": "Expense claim"
    },
    "…"
  ],
  "nextCursor": null,
  "unreadCount": 11
}
```


### `POST /api/v1/notifications/{notification_id}/read`

**Mark one read.** Returns the new unread count.

**Who:** Signed in.


Example response `200`:

```json
{
  "unreadCount": 11
}
```


### `POST /api/v1/notifications/read-all`

**Mark all read.** 

**Who:** Signed in.


Example response `200`:

```json
{
  "unreadCount": 0
}
```


### `GET /api/v1/me/badges`

**Counts for the tab badges.** Poll every 30 to 60 seconds while the app is open.

**Who:** Signed in.


Example response `200`:

```json
{
  "bell": 3,
  "expenses": 3,
  "orders": 0,
  "people": 0,
  "sales": 0,
  "stock": 0
}
```


### `GET /api/v1/push/key`

**Web Push public key.** `publicKey` is null while push is switched off on the server.

**Who:** Signed in.


Example response `200`:

```json
{
  "publicKey": null
}
```


### `POST /api/v1/push/subscribe`

**Turn on phone alerts.** Send the browser's `PushSubscription.toJSON()`. Only known browser push services are accepted.

**Who:** Signed in.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `endpoint` | text | yes | min length 10, max length 1000 |
| `keys` | `SubKeys` (object below) | yes |  |
| `expirationTime` | whole number | no |  |

`SubKeys`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `p256dh` | text | yes | min length 8, max length 200, pattern `^[A-Za-z0-9_\-=]+$` |
| `auth` | text | yes | min length 8, max length 200, pattern `^[A-Za-z0-9_\-=]+$` |

Example request:

```json
{
  "endpoint": "https://fcm.googleapis.com/fcm/send/abc123def456",
  "keys": {
    "p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM",
    "auth": "tBHItJI5svbpez7KI4CCXg"
  }
}
```

Example response `201`:

```json
{
  "ok": true
}
```


### `DELETE /api/v1/push/subscribe`

**Turn off phone alerts.** 

**Who:** Signed in.

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `endpoint` | text | yes | min length 10, max length 1000 |

Example request:

```json
{
  "endpoint": "https://fcm.googleapis.com/fcm/send/abc123def456"
}
```

Example response `200`:

```json
{
  "ok": true
}
```


## Offline

### `POST /api/v1/sync`

**Send actions recorded offline.** Always 200 once the batch is valid, with one result per item (`accepted`, `flagged`, `rejected`, `retry`). Full rules in `docs/OFFLINE.md`. 60 calls per minute.

**Who:** Signed in, role chosen (each item is checked against its own action).

Body:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `items` | list of `SyncItem` (object below) | yes | min items 1, max items 50 |

`SyncItem`:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `clientRef` | text | yes | min length 8, max length 80, pattern `^[A-Za-z0-9._:-]+$` |
| `kind` | text | yes | min length 1, max length 40 |
| `recordedAt` | date-time (ISO 8601 with time zone) | yes |  |
| `body` | object | yes |  |

Example request:

```json
{
  "items": [
    {
      "clientRef": "off-grace-000001",
      "kind": "sale",
      "recordedAt": "2026-12-14T09:30:00+01:00",
      "body": {
        "items": [
          {
            "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
            "qty": 3
          }
        ],
        "payMode": "full",
        "payment": {
          "amount": 9600,
          "method": "cash"
        }
      }
    },
    {
      "clientRef": "off-grace-000002",
      "kind": "expense",
      "recordedAt": "2026-12-14T09:31:00+01:00",
      "body": {}
    }
  ]
}
```

Example response `200`:

```json
{
  "results": [
    {
      "clientRef": "off-grace-000001",
      "result": {
        "at": "2026-12-14T08:30:00+00:00",
        "balance": 0,
        "business": "Kadabu",
        "can": {
          "askVoid": true,
          "decideVoid": false,
          "takePayment": false
        },
        "customer": null,
        "id": "d8abc46d-d76c-4fac-a3ad-7b552d64639b",
        "lines": [
          {
            "lineTotal": 9600,
            "price": 3200,
            "product": "Bottled water 75cl · 12-pack",
            "productId": "c92221cf-f559-449d-8fc8-1c5620685a2c",
            "qty": 3
          }
        ],
        "number": "S-1003",
        "paid": 9600,
        "payMode": "full",
        "payments": [
          {
            "amount": 9600,
            "at": "2026-12-14T08:30:00+00:00",
            "method": "cash"
          }
        ],
        "servedBy": "Grace Audu",
        "total": 9600,
        "voidRequest": null,
        "voided": null,
        "warehouse": {
          "city": "Kaduna",
          "id": "f8098b65-6bc2-4bc6-841d-a13692bdf12e",
          "name": "Kaduna Warehouse",
          "state": "Kaduna"
        }
      },
      "status": "accepted"
    },
    {
      "clientRef": "off-grace-000002",
      "error": {
        "code": "NEEDS_NETWORK",
        "details": {},
        "message": "This can only be done with network."
      },
      "status": "rejected"
    }
  ],
  "serverTime": "2026-12-14T13:19:10.055685+00:00"
}
```


## System

### `GET /health`

**Health check.** No sign-in. 503 when the database or Redis is down.

**Who:** Anyone.


Example response `200`:

```json
{
  "checks": {
    "database": "ok"
  },
  "status": "ok",
  "version": "dev"
}
```

