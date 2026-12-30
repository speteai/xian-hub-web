# Hosting

How to serve Xian Hub in production.

## Serving the App

One process serves the website, its files and the catalog API. Run it behind an HTTPS
reverse proxy:

```bash
CONTRACTING_HUB_ENV=production uv run uvicorn contracting_hub.app:app --port 8001
```

- There is nothing to build. Templates, styles and fonts are part of the Python package.
- The proxy needs no WebSocket forwarding. It must pass the `Host` header on, because the
  hub compares it with the origin of a form that an older browser sends.
- Browsers without cookies are told apart by address. uvicorn reads it from
  `X-Forwarded-For` when the proxy runs on the same machine; for any other proxy, such as
  one outside a container, name it with `--forwarded-allow-ips`.
- Set `CONTRACTING_HUB_ENV=production`. Browsers then send the session cookie over HTTPS
  only, so signing in does not work over plain HTTP.
- An unknown page, package, contract or developer answers with HTTP 404, and a database
  that does not answer with HTTP 503.
- Files below `/static/` carry their version in the address, so browsers keep them for a
  year. Pages are never cached by a proxy.
- Run one process. The sign-in limits live in its memory.

## Storage

SQLite is the default and is sufficient for the expected hub workload: small
curated release data, catalog search, admin curation, and ratings. Production
deployments should put the SQLite database on persistent storage and back it
up. Move to Postgres only if the hub needs multi-writer operational scale,
external BI access, or stronger managed database operations than a
single-server SQLite deployment provides.

Migrate the database with every update, before you start the new version:

```bash
uv run alembic upgrade head
```

## Mail

An account stars and rates only after it opened a link that was mailed to its address. A
forgotten password is reset through a mailed link as well. Set these variables; they are
those of the main website, so both can use one mail account:

```bash
CONTRACTING_HUB_PUBLIC_URL=https://hub.example.com   # starts every link in a mail
SMTP_HOST=smtp.example.com
SMTP_USERNAME=hub@example.com
SMTP_PASSWORD=...
```

STARTTLS on port 587 is the default. For a server that expects TLS from the start, set
`SMTP_PORT=465` and `SMTP_USE_SSL=true`. The certificate of the server must be valid.
`CONTACT_EMAIL_FROM` sets another sender than the username.

If something is missing, the site still starts. Visitors browse, register and log in, and
administrators work as usual. But nobody can confirm an address or reset a password, and an
unconfirmed account can't star or rate. The log names the missing settings at the start;
administrators also see them in their profile settings. In development, mails go to the terminal instead.

- A confirmation link works once within 24 hours, a password link once within one hour.
  Opening it changes nothing; the button on the page does, because mail scanners open links.
- A new address counts only after its link was used. Until then the old one stays.
- A new password logs out every device and voids all other links of the account.
- The database keeps only hashes of the links.
- Mails are sent in the background. A failure is logged by its kind, without the address.

Accounts from before this rule keep their stars and ratings, and confirm their address
before they add or change one. An administrator without a mailbox, such as the default
`admin@contractinghub.local`, can enter a real address in the profile settings.

## Sign-In Limits

Within 15 minutes an account accepts 10 failed sign-ins and a browser 20; after that the
hub refuses without checking the password. Every registration and every use of the forms
for addresses and passwords counts towards the 20 of its browser. In the same time an
account and an address get at most three mails of each kind. The counters live in the backend
process, so a restart clears them and several backend processes count separately. Anyone who knows
an email address can use up its attempts; open sessions stay signed in.

A cookie marks the browser, and whoever deletes it starts again at zero. Limit the `POST`
requests per address in the reverse proxy as well; only forms use them.
