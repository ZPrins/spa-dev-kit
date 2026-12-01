---
name: background-work
paths: (Job|Worker|BackgroundService|HostedService|Scheduler)\.cs$
---
Contracts 05 and 06 — background work (this file runs outside an HTTP request):
- Background work reads the DATABASE, never a cache. The signature of getting this wrong is that
  your change appears to have no effect.
- No process-local state that one process writes and another reads (a static dictionary of job
  status). With an API process and a worker process, the status stays "queued" for ever where the
  users are, while it works on a one-process development machine.
- A job carries its tenant scope explicitly; there is no request to take it from (Contract 12).
- A whole-dataset computation must not cap rows: a partial read reported honestly is still a wrong
  answer.
- A job is safe to run twice and safe to be killed half-way: it records what it finished, and a
  failure ends as "failed", never as "running" for ever.
- Use the project's one durable queue. Do not add a second scheduling mechanism.
Full contracts: docs/contracts/05-performance-and-scalability.md and
docs/contracts/06-modular-monolith-architecture.md
