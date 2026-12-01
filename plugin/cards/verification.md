---
name: verification
commands: \bdotnet\s+test\b|\bvitest\b|\bplaywright\s+test\b|\bnpm\b.*\b(run\s+)?test\b|\bgates\.sh\b
---
Contract 04 — verification traps (a green result is only evidence if you know what it executed):
- `dotnet test --filter` that matches zero tests EXITS 0. vstest ANDs a command-line filter with the
  one in a `.runsettings` file, so asking for a category the settings file excludes runs nothing.
- `--no-build` runs the last binary that BUILT. Check the build succeeded first; a result from a run
  whose build failed is void.
- `vitest run -t <name>` that matches no test reports them skipped and exits 0. Never pass
  `passWithNoTests` / `--pass-with-no-tests` in a gate.
- Always read how many tests executed, not only the colour.
- The default run may exclude categories (database, end-to-end). A bare green run covers none of
  them: `bash scripts/landing/gates.sh` runs every gate the project declares.
- Time only on a quiet host. A benchmark taken while other gates run measures the other gates.
Full contract: docs/contracts/04-testing-strategy.md
