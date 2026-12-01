---
name: security
paths: (Auth|Login|Session|Token|Password|Security|Identity|Upload)[A-Za-z]*\.cs$|/Program\.cs$|appsettings[^/]*\.json$
---
Contract 11 — Security (this file touches authentication, secrets, uploads or the request pipeline):
- Every endpoint requires authentication unless it is on the short, reasoned list of anonymous
  ones. Authorization is checked on the server for the object, not only the action; the frontend's
  role checks are UX, never a boundary.
- The session is validated server-side on every request. Cookies are `HttpOnly`, `Secure` and
  `SameSite`.
- No secret in the repository, in a URL, in a log line or in an API response. A committed settings
  file holds no real credential, not even a default database password.
- Random values for security come from `RandomNumberGenerator`, never `System.Random` (Contract 01).
- CORS names its origins; no wildcard with credentials. The order of pipeline middleware is
  security-relevant: one reorder can undo a control, so a test pins it.
- Uploads: check content by its bytes, generate the stored name, store outside the web root, cap the
  size.
- A new dependency is justified in the commit message and has no open advisory.
Full contract: docs/contracts/11-security.md
