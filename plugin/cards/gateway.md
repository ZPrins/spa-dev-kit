---
name: gateway
paths: nginx[^/]*$|\.conf$|docker-compose[^/]*\.ya?ml$|compose[^/]*\.ya?ml$|Dockerfile[^/]*$
---
Contract 13 — Edge and gateway (this file configures the gateway or the running stack):
- Gateway configs drift apart. Change one, check the others.
- A config bind-mounted from a working checkout goes live on the next reload, outside a deploy, and
  a rollback leaves it behind.
- Cache directives on success responses only; security headers on every response. Never `always`
  on a caching directive: a 404 once went out `immutable` and the CDN pinned it.
- A miss on an asset-like path is a 404, never the app shell.
- The metrics endpoint is not reachable from the edge.
- The read timeout for long requests is a decision made once and written down; do not change it in
  passing.
- Read a header at the gateway before claiming what clients receive: the gateway changes what the
  API wrote.
- Editing a database service's definition in a compose file restarts that database on the next
  deploy (Contract 03). Say so before deploying, and let the user decide.
Full contract: docs/contracts/13-edge-and-gateway.md
