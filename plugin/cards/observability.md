---
name: observability
paths: (Metrics?|Telemetry|Health[A-Za-z]*|[A-Za-z]*Log[A-Za-z]*Middleware|Logging[A-Za-z]*)\.cs$|/Observability/
---
Contract 09 — Observability (this file is part of logging, metrics or health):
- Log calls use message templates with named properties. No string interpolation or concatenation
  in a log call: it defeats structured search and allocates when the level is off.
- Never log secrets, tokens, passwords, or raw business data. A denylist of key names is a floor,
  not a guarantee.
- Every request has a correlation id; it is in every log line and in the error body the user sees.
- A log sink never blocks the request path and never drops silently. Trace sampling keeps errors.
- A liveness endpoint answers whether the process is up and names no tables, hosts or versions.
  Never let an orchestrator restart the app because a dependency is down.
- A feature that writes data names the business signal that shows it is working, and an alert says
  what to do, not only that something is wrong.
Full contract: docs/contracts/09-observability.md
