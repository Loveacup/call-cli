# Contributing

`call-cli` v2.1 is a TypeScript / Node.js (>=24) cross-CLI coordination microkernel backed by SQLite (`node:sqlite`), ACP/OMP transports, and `@botiverse/oar`, plus a thin Python plugin wrapper for Hermes (`integrations/hermes/__init__.py`).

## Start with a bounded change

Describe the goal, affected entry point, and acceptance criteria. Keep new features separate from unrelated refactors and dependency upgrades. Never modify live user installations or `~/.config/call-cli/` while developing or running tests; always isolate state with `CALL_CLI_DB` and `CALL_CLI_CONFIG_DIR`.

For bug fixes, write a failing regression test first, then apply the smallest sufficient change.

## Local checks

```sh
npm ci
npm run build
npm run lint
npm test
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Verify secret hygiene and clean diffs before submitting:

```sh
gitleaks dir . --redact --no-banner
git diff --check
```

## Contracts to preserve

- Fresh task isolation; no hijacking of manual interactive sessions.
- SQLite `release_fences`, `turn_fences`, and single-writer locks (`writers`), audited on `close`.
- Exact `--command-id` deduplication and `user_message`-verified delivery receipts (`observed_delivered`).
- Fail-closed read-only / Orca boundaries (`authorize`, `isLocalHost`, explicit parameter validation).
- Honest reporting: state exact commands executed, observed outputs, and remaining untested scope without extrapolation.
