# Optional add-ons

Three small Claude Code plugins that change how a session behaves for the person using it. They are
personal preferences, not project rules, so nothing else in the kit depends on them.

| Plugin | What it does | Install |
|---|---|---|
| `quiet-output` | When a Bash command is a build, an install or a test run, its output goes to a log file. Short output is shown whole; long output is reduced to errors, failures, warnings and the final summary, with the path of the full log. The command's exit status is unchanged, and a command that already pipes or redirects its output is left alone. | `/plugin install quiet-output@spa-dev-kit` |
| `adhd-mode` | Switches on the `i-have-adhd` output style at the start of every session: the next action first, numbered steps, the state restated each turn, specific time estimates, no preamble. Say "normal mode" in a session to turn it off for that session. | `/plugin install adhd-mode@spa-dev-kit` |
| `keep-warm` | Keeps an idle session's prompt cache from expiring. After 50 minutes without a request it sends one small request over the conversation, which renews the cache, so your next message is fast and cheap. **It costs tokens while a session sits idle**; see below. | `/plugin install keep-warm@spa-dev-kit` |

All three need the marketplace first: `/plugin marketplace add ZPrins/spa-dev-kit`.

All three work on Linux, macOS and Windows. On Windows `quiet-output` and `adhd-mode` need Git for
Windows and Python 3 ([details](../README.md#windows)); `quiet-output` only rewrites commands run through
the `Bash` tool.

`quiet-output` keeps its logs for two days under the system temp folder (`claude-quiet/`); set
`CLAUDE_QUIET_LOG_DIR` to move them.

`adhd-mode` carries the `i-have-adhd` skill by Ayoub Ghriss, unchanged, under its MIT licence
([`adhd-mode/LICENSE`](adhd-mode/LICENSE)).

## keep-warm: what it costs and when it stops

A conversation's prompt cache lapses about an hour after its last request. The next message then
pays for the whole conversation again at the full price. `keep-warm` prevents that for a session
you leave open: each ping reads the conversation at the much lower cache-read price. It adds
nothing to the conversation and starts no turn. `/keep-warm` shows what it has done in the session.

It pays off for sessions you come back to, and is wasted on ones you never return to. Three limits
keep the waste bounded:

- A session that has made no request yet is never pinged.
- A ping that finds the cache already cold stops the pings. That means the cache does not last an
  hour where you are (some plans and overage use a five-minute cache), so every further ping would
  buy the whole conversation again.
- After 12 pings in a row with no request from you (about ten hours), it stops.

Your next request starts it again in every case. Closing the session ends it.

## keep-warm in the landing train panel

`/keep-warm` covers one session. To see every session on the machine at once, install the
[landing train panel](../landing-panel/README.md) as well. It adds a keep-warm section:

```
Keep-warm  4 open sessions · 3 warm from use, 1 needed a ping
  pings, 1 h 2 (2 ok) · last at 14:05
  next ping  14:55 (in 23:10) if the idlest session stays idle
```

| Row | What it tells you |
|---|---|
| Heading | How many sessions are open. "Warm from use" means you used the session recently enough that it needed no ping. "Needed a ping" means it sat idle and was pinged in the last hour. |
| `pings, 1 h` | Pings sent in the last hour over all sessions, how many were answered, and when the last one went out. A ping that got no answer shows as `FAILED`. |
| `next ping` | When the next ping goes out if the idlest session stays idle. "None due" means no open session is waiting for one. |

Each ping costs tokens, so the `pings, 1 h` row is the one to watch: it is what your idle sessions
cost in the last hour.

How it works, and what follows from that:

- Each session with `keep-warm` writes a small status file, one per session, in your user cache
  folder under `spa-dev-kit/keep-warm/`. The panel only reads them.
- The section covers the sessions of one user on one machine, in any repository.
- The section is absent when no session has `keep-warm`. Without the panel, `keep-warm` works the
  same; only the section is missing.
- A session counts as open while it has rewritten its file in the last eleven minutes. A file left
  by a session closed for a day is deleted.
- Both plugins must be up to date: `keep-warm` 0.2.0 or later writes the file, and
  `land-train-panel` 0.7.0 or later reads it.

Not tried yet: two real sessions pinging on one machine, and any of it seen by a person on Windows.
The automated tests cover the file, the sums and the drawing, on Linux and Windows.
