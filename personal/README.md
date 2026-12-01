# Optional add-ons

Two small Claude Code plugins that change how a session behaves for the person using it. They are
personal preferences, not project rules, so nothing else in the kit depends on them.

| Plugin | What it does | Install |
|---|---|---|
| `quiet-output` | When a Bash command is a build, an install or a test run, its output goes to a log file. Short output is shown whole; long output is reduced to errors, failures, warnings and the final summary, with the path of the full log. The command's exit status is unchanged, and a command that already pipes or redirects its output is left alone. | `/plugin install quiet-output@spa-dev-kit` |
| `adhd-mode` | Switches on the `i-have-adhd` output style at the start of every session: the next action first, numbered steps, the state restated each turn, specific time estimates, no preamble. Say "normal mode" in a session to turn it off for that session. | `/plugin install adhd-mode@spa-dev-kit` |

Both need the marketplace first: `/plugin marketplace add ZPrins/spa-dev-kit`.

`quiet-output` keeps its logs for two days under the system temp folder (`claude-quiet/`); set
`CLAUDE_QUIET_LOG_DIR` to move them.

`adhd-mode` carries the `i-have-adhd` skill by Ayoub Ghriss, unchanged, under its MIT licence
([`adhd-mode/LICENSE`](adhd-mode/LICENSE)).
