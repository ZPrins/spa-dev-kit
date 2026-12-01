# Contract 09 — Observability

This contract governs how the application reports what it is doing: logs, correlation ids, traces,
metrics, health endpoints and alerts. Read it before adding a log call, a log sink, a metric, a
health check or an alert, and before shipping a feature whose failure would otherwise be silent.

If we cannot see it in production, we do not know it works. Observability is built with the feature,
not retrofitted during the incident.

A rule nobody can satisfy teaches readers that rules are decorative. Where your product does not yet
meet a rule below, record that beside the rule as a gap with an owner; do not leave the text
claiming something that is untrue.

## 1. Logging

1. **Every log store MUST declare an explicit retention bound where it is created.** Unbounded is a
   defect, not a default: size and file-count limits on a file sink, a retention policy or a
   scheduled delete on a log table.
2. **A log call MUST NOT interpolate into its message template.** Use named properties only.

   ```csharp
   // Wrong: every order id produces a distinct template.
   logger.LogInformation($"Order {order.Id} placed by {userId}");

   // Right: one template, two queryable properties.
   logger.LogInformation("Order {OrderId} placed by {UserId}", order.Id, userId);
   ```

   Interpolation destroys grouping and makes an error channel uncountable: you can no longer ask
   "how many times did this happen". The target is zero call sites, held by the compiler.
   *Enforce with:* the .NET analyzers `CA2254` (the template must be a constant) and `CA2017`
   (placeholder count matches arguments), both raised to error. `CA2254` sits below warning in the
   SDK's default analysis mode, so `TreatWarningsAsErrors` alone never promotes it; set its severity
   in `.editorconfig` or a `.globalconfig`:

   ```ini
   dotnet_diagnostic.CA2254.severity = error
   dotnet_diagnostic.CA2017.severity = error
   ```

   A `grep` for `Log\w*\(\s*\$"` finds only the single-line form; the analyzer finds every shape,
   including a ternary between two templates.
3. **The tenant and the correlation id MUST arrive by central enrichment**, never by a convention
   each call site remembers. One enricher (a logging scope opened in middleware, or the logging
   library's enricher) adds them to every event. Verify it for more than one tenant, not once.
4. **A sink MUST NOT block the request path and MUST NOT drop silently.** A shipping queue is
   bounded, drops the oldest when full, and counts every drop in a metric (for example
   `app.logging.dropped_events_total`). A cap that is indistinguishable from the end of the data is
   a lie.
5. **Security and audit events MUST go to a durable store (a Postgres table) with their own
   retention**, never to the operational log where they expire with it. "Who changed this role"
   has to be answerable after the debug logs have rotated away.
6. **Levels MUST mean something.**

   | Level | Meaning |
   |---|---|
   | `Information` | A business event |
   | `Warning` | A recoverable anomaly |
   | `Error` | A failed operation someone should act on |

   An `Error` nobody would act on is a `Warning`. If you suppress repeated events, the suppression
   **MUST** carry a `Warning` floor and be tested at every level it can touch. Lesson: a repetition
   filter applied at `Information` deleted the whole request log while every unit test stayed green,
   because the tests all used `Error` events.
7. **`Information` in a per-request or per-row path SHOULD be justified in review.** Default to
   `Debug`, and make the minimum level changeable at runtime so that detail can be turned on during
   an incident without a deploy. *Enforce with:* review; a reviewer checks that a new `Information`
   call on such a path says why it is not `Debug`.
8. **A change that adds a sink SHOULD state its retention, its bound and its failure behaviour**
   (what happens when the destination is down). *Enforce with:* review.
9. **Logs MUST NOT contain secrets, tokens, cookies, or the bodies of sensitive endpoints**, nor
   personal or commercially sensitive business data (Contract 11). Scrubbing is central: one seam,
   not a rule each endpoint remembers. The request log scrubs its query string at the single place
   it is recorded. A denylist of key names is a floor, not a guarantee: a new secret-bearing key is
   outside it on the day it is added, and so are headers, cookies and bodies unless the seam covers
   them. Prefer logging an allowlist of known-safe fields.
10. **A correlation id MUST be generated at the edge and propagated through traces, queued jobs and
    outgoing HTTP calls**, so that a user's report maps to a trace in one step.
    - Middleware accepts or creates the id, sets the response header and opens the logging scope.
    - A queued job stores the id of the request that enqueued it and restores it when it runs.
      Lesson: a correlation id that stops at the HTTP boundary is lost exactly where it is needed,
      when the work continues in a second process.
    - The error body the client receives carries the id (Contract 10), and the React client shows
      it in its error state so a user can quote it.

## 2. Telemetry stack

- **OpenTelemetry MUST be the instrumentation**, so the telemetry backend is swappable. ASP.NET Core,
  `HttpClient` and runtime instrumentation feed traces and metrics.
- **Sampling MUST keep errors.** Sample successful traces at a low ratio (for example 5%) and always
  keep traces of failed requests. A trace you have only for the sampled requests that worked is a
  trace of the wrong requests.
- Health and metrics paths **SHOULD** be filtered out of tracing; a probe every 15 seconds is noise.
- **Export is a deployment decision.** Whether telemetry leaves the host (OTLP to a collector or a
  hosted service) **MUST** be configuration, and for a product installed at customer sites it
  **SHOULD** default to off: a site that chose on-premises did so to keep its data there.
- **Resource attributes MUST name the service, the build (commit hash) and the environment**, so
  that every signal says which code produced it.
- A span per database command **SHOULD NOT** be switched on without measuring it. On a page that
  issues hundreds of commands it reproduces, as telemetry volume, the per-row cost problem that
  Contract 05 warns about. If you decide against it, write the reason beside the configuration so
  the next person does not add it blind.
- Logs may travel over OpenTelemetry or through a logging library to files. Whichever you choose, a
  local file with bounded retention **SHOULD** remain as the durable floor: it is what is left when
  the collector is the thing that failed.

## 3. Metrics

Every feature ships with its signals.

| Signal | Source |
|---|---|
| HTTP rate, errors and duration per route | Auto-instrumented |
| Application instruments (admission, work budgets, memory, dropped log events) | One meter class in the backend |
| Jobs: per-type counters and duration, queue depth, age of the oldest queued item | The job queue |
| Database pool utilisation, slow-query count | The data-access layer |
| Integration events published, handled, failed | The outbox dispatcher (Contract 06) |
| **One business signal per feature** that would show it silently broken | The feature |
| Frontend Core Web Vitals and unhandled client errors | The React client |

- **Each significant feature MUST have one business signal** that would show it silently broken:
  rows imported, orders placed, invoices issued, emails sent. This is the metric form of a trap:
  *"shipped, tests green" does not mean the feature has ever processed real data.* Lesson: a feature
  was documented as shipped, with dozens of passing unit tests, for weeks while the table it writes
  held zero rows. A counter at zero would have said so on the first day.
- **The meter class MUST be constructed at startup**, not lazily on first use. Lesson: a meter class
  that was registered with the container but never resolved served `/metrics` with every
  application number silently absent. Nothing errors; the dashboard is just empty. Resolve it
  eagerly, and do not make it lazy later.
- Metric names **SHOULD** share one prefix (for example `app.`) and follow OpenTelemetry naming.
  Tag values **MUST** be bounded: a route template, never a raw URL; a job type, never a job id. A
  tenant is an acceptable tag only while the number of tenants is small.
- The React client **SHOULD** report unhandled errors (the route error boundary of Contract 08, and
  `window.onerror` / `unhandledrejection`) to one backend endpoint, with the correlation id of the
  failed request where there is one. That endpoint is rate-limited and scrubbed like any other log
  input (§1 rule 9).

## 4. Health

Liveness and dependency health are different questions, and must be different endpoints.

| Path | Answers | Evaluates |
|---|---|---|
| `/healthz` on the gateway | Is the edge up? | Nothing upstream (Contract 13) |
| `/health` on the backend | Is this process alive? | **No checks at all** |
| `/health/schema` | Is the database at the version this build expects? | The `schema` tag only |
| `/health/background` | Are this process's background workers running? | The `background` tag only |

- **The liveness endpoint MUST be dependency-free.** The container runtime polls it (for example
  every 15 seconds) and restarts the container when it fails. A database blip must not read as a
  dead container: restarting every API instance because Postgres paused for ten seconds turns a
  blip into an outage.
- **Every registered health check MUST be evaluated by some endpoint, and by the right one.** A
  check nothing evaluates is decoration. Lesson: a background-worker health check was registered
  but mapped to no endpoint, so a worker that had exhausted its supervised restarts kept reporting
  healthy. *Enforce with:* a test that lists the registered checks and fails on any whose tags no
  mapped endpoint selects.
- **Each process is polled on the endpoint that describes it.** Where the API and the worker are
  separate processes, the worker's container polls `/health/background` and the API's polls
  `/health`. Putting the background tag on the API's liveness endpoint restarts the API when a job
  worker dies.
- **An anonymous health endpoint MUST NOT leak detail.** It reports a status and at most a boolean;
  it names no tables, hosts or versions. Detail (the build hash, which instances share the database
  and whether they agree on a build) belongs on an authenticated endpoint.
- A readiness probe that opens a database connection on every poll is a legitimate design, but it is
  a behaviour change with a cost: decide it deliberately, give it a short timeout, and do not let
  the container runtime restart on it.
- A synthetic check (sign in, load one page, assert it rendered) run every few minutes **SHOULD**
  exist for production. It is the only probe that sees what a user sees.

## 5. Alerts and SLOs

- **Alerts page on symptoms and notify on causes.** A symptom is an SLO burning (users see errors or
  slowness). A cause is a full disk or a deep queue. Paging on causes wakes people for things that
  users never noticed.
- **Every alert MUST link a runbook.** An alert that fires with no action to take is deleted or
  demoted.
- The team **MUST** record its SLOs and thresholds. Start with three: API availability, p95 latency
  of interactive endpoints, and job processing lag (age of the oldest queued item).
- If alerts are evaluated in-process over the log or metric stream, they **SHOULD NOT** be persisted
  across a restart. An alert describes a condition true *now*; a restart re-evaluates within one
  interval, and persistence would resurrect alerts that had already cleared.
- A volume rule ("errors are spiking") **SHOULD** compare the latest window with the median window
  of the hour before, and **SHOULD** wait two windows after a process start. A start-up burst
  measured against the previous process's steady traffic reads as a spike.

## 6. Definition of Done

Contract 04 requires that a change to runtime behaviour states where its telemetry appears: which
log event or metric shows it working. The answer is usually "auto-instrumented", but writing the
statement forces the check. A feature that writes data also names its business signal (§3).

## How to adopt this contract

- Choose and record: the logging library and sinks, each sink's retention, the trace sampling ratio,
  and whether telemetry export is on or off by default.
- Name your enrichment properties (tenant, correlation id) and the header that carries the
  correlation id, and decide how a queued job inherits it.
- Write down your health paths and which container polls which, your three SLOs with thresholds,
  and where runbooks live.
- Turn these into checks first: `CA2254` and `CA2017` as errors (§1 rule 2, a two-line change), the
  test that every registered health check is evaluated (§4), and a test that the meter class is
  constructed at startup (§3).
- For every rule you do not yet meet, record the gap beside the rule with an owner. Do not delete
  the rule.
