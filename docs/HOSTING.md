# Hosting

How to serve Xian Hub in production, and why a plain static host is not enough.

## Serving the App

To generate static frontend files (routing and backend configuration are
required separately):

```bash
uv run reflex export --no-zip
```

For supported production hosting, run the frontend and backend together behind
an HTTPS reverse proxy with WebSocket forwarding:

```bash
uv run reflex run --env prod --single-port --frontend-port 8001 --backend-port 8001
```

The app's production adapter serves declared dynamic package, contract, developer and
admin page documents with HTTP 200. It uses the existing page registry and
canonical identifier rules; it does not rewrite response bodies or change
authorization. Unknown routes/assets retain their error status, non-read methods
retain their method handling, and JSON requests are not promoted to documents.
HTTP 200 identifies a declared page route, not the existence of its database
resource: an unknown contract slug or username still loads the client shell,
which displays the application's not-found view.
Absent or wildcard `Accept` permits HTML; a more specific HTML refusal wins.
Responses vary on `Accept`, preserving existing cache variation.

An export is a build artifact, not a complete hosting configuration. Reflex's
plain static-file frontend server returns HTTP 404 for dynamic page paths even
when the browser router renders them. If hosting exports separately, configure
HTML document fallback only for the declared app routes, keep missing assets and
unknown routes as errors, and connect the deployed backend/WebSocket endpoint.
Use the single-port command above when that routing policy is not supplied by
your host; a blanket fallback returning HTTP 200 for every path is unsuitable.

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

Within 15 minutes an account accepts 10 failed sign-ins and a connection 20; after that
the hub refuses without checking the password. Every registration and every use of the forms
for addresses and passwords counts towards the 20 of its connection. In the same time an
account and an address get at most three mails of each kind. The counters live in the backend
process, so a restart clears them and several backend processes count separately. Anyone who knows
an email address can use up its attempts; open sessions stay signed in. Limit the
new connections per address in the reverse proxy: a page sends all its actions over one
WebSocket, so a limit on requests does not see them.
