# Referral invitation presentation

The Russian OWNER canon and 21 localized editions live in invitation-copy.json;
the backend copy is identical, checked by regression test. A selected universal
image (1200×628) and its small thumbnail are checked-in assets. Copy link still
copies the actual original backend referral link. Only an explicit share tap
generates a prepared message for an authenticated Telegram session; the user
selects destination themselves, cancellation never sends anything. The backend
derives the verified Telegram subject and existing code from server authority.
Failure or unsupported clients fall back to the original Telegram link.

Other networks receive a public, static, no-index invitation page with Open
Graph / X image metadata and the personal code in the URL. No database call,
third-party script, identifying data beyond the existing opaque code, or
automatic redirect is performed by those pages. The recipient must click Start.
The bot from the URL must match the deployment's configured bot to open it
directly; otherwise the canonical application root receives ref_... through
its existing transport. An arbitrary bot or redirect target is never accepted.

Build: npm run build (prebuild creates solely derived invitation HTML in
public/invitation/<locale>/, without changing checked-in locale assets).
GitHub Pages computes its HTTPS public root during the native Pages build.
For server/SFX deployments configure NEXT_PUBLIC_EFHC_INVITATION_ROOT_URL
with the actual HTTPS frontend root (including base path), and
NEXT_PUBLIC_EFHC_REFERRAL_BOT_NAME with the server-configured BOT_USERNAME
if different from NEXT_PUBLIC_TWA_RETURN_URL. The backend uses its existing
WEBAPP_URL / FRONTEND_URL / APP_URL for the public media URL. No TEST host,
bot token, or identity is embedded in static source. Without public root
configuration the standalone page still works locally, but rich external
preview depends on the platform resolving a relative image URL.
