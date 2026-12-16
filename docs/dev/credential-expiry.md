# Expiring sign-ins

`credential_expiry.py` predicts when an integration's sign-in will stop
working, and the `expiring_credentials` Health check warns before it does. It
exists for credentials Home Assistant cannot renew: PlayStation Network keeps
only an NPSSO cookie, which Sony expires after about two months, and the owner
learned of it from a reauth card once the devices had gone dark.

## Rules

- **Warn, never renew.** A new NPSSO, API key or pasted token takes the owner
  signing in, so the card links to the entry (`#config_entry=<id>`) and stops
  there. Don't start a reauth flow early: HA's reauth repair would make the
  integration errors check report a working integration as failing.
- **Exact beats learned beats documented.** A JWT `exp` in the entry's data is
  the date, unless the entry keeps a `password` and the token was issued
  (`iat`) to last no longer than the warning window: the integration signs in
  again for a new one. Without a password a short token may be pasted by the
  owner, so it keeps its date. Otherwise the scan
  learns a lifetime per entry: from its data last changing to HA asking to
  sign in again (reauth flow, or a setup error that `is_auth_failure` reads as
  a rejected login). `_KNOWN_LIFETIMES` covers the
  first cycle of a domain whose lifetime is documented; add one only from the
  library's or service's own documentation.
- **A lifetime is learned only once the owner signs in again.** A failure is
  held as `pending_lifetime` until the entry's data changes. An outage that
  answers 401 and then clears on the same data drops it: learning it would
  predict an expiry already past and push "any day now" for a week.
- **Err early.** The shortest of the last three lifetimes predicts the next;
  an estimate warns a week or 15% of its lifetime ahead, whichever is longer.
  A lifetime under a day is a mistyped password, not an expiry. A passed
  estimate on a working entry says "any day now" for a week, then stops.
- **Any data change starts a new lifetime**, since the integration may have
  rotated its own credential. It is dated from the entry's `modified_at`, not
  the scan that noticed it, so a hub that was off still warns on time. A
  non-credential change (a new host) makes the next warning late, never false.
- **Entries holding a `refresh_token` anywhere, and Selora's own, are left
  out.** Core (OAuth2) or the integration renews them, and their hourly
  rotation would teach a one-hour lifetime or warn about a token due tomorrow.
- **Nothing derived from a credential is stored or sent** except its expiry.
  The record keeps a truncated SHA-256 of the data to tell one credential
  from the next, and JWTs are decoded without verifying, only for `exp`.
- **An expiring sign-in costs no score points** (`_UNSCORED_CHECKS`): the
  integration still works. It is announced (`NOTIFY_CHECKS`), since a push
  days ahead is the point; once it expires, `integration_errors` takes over.
