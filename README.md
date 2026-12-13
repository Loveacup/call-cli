# call-cli (`v2.1.0`)

> **Documentation notice**: The full bilingual visual README overhaul (Wave 2C) is pending. Legacy v1 source files are archived on branch `v1-legacy` and tag `v1.3-final`.

Cross-CLI consultation and supervised task microkernel built on TypeScript, Node.js 24+ (`node:sqlite`), ACP/OMP transports, and `@botiverse/oar`.

## Requirements

- Node.js `>=24`
- Python `3.12+` (only if running or testing the Hermes thin-shell integration)
- Optional: `sops` for encrypted secret injection and non-loopback `serve` / `remote` bearer authentication

## Quick Start

```sh
npm ci
npm run build
npm test
node dist/src/cli.js guide --json
```

See [skill/SKILL.md](skill/SKILL.md) and [skill/references/protocol.md](skill/references/protocol.md) for current v2.1 commands (`guide`, `doctor`, `models`, `cast`, `start`, `watch`, `pulse`, `list`, `show`, `events`, `steer`, `intervene`, `answer`, `close`, `serve`), `--agy-mode <single|swarm>` / AGY shorthands, and remote SOPS defaults.

## Development Checks

```sh
npm run build
npm run lint
npm test
python3 -m unittest discover -s tests -p 'test_*.py' -v
```
