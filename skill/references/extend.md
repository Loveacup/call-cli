# Local configuration

Use `~/.config/call-cli/agents.json` to add or override members. Each entry in its `agents` object can name a `runtime`, `model`, `effort`, `lm_studio_url`, and a `secret_refs` mapping from child environment variables to paths within the SOPS document. Example runtime names appear in `call-cli guide --json`. `lm_studio_url` changes model discovery for that member. Set `tier: T3_oneshot` to limit a member to fresh read-only consultations.

Place custom Markdown scenes in `~/.config/call-cli/scenes/`. Use the front matter keys `access`, `mode`, `max_rounds`, `diff`, and `description`. Set `mode: supervised` for write scenes. Keep task instructions below the front matter.

The optional hub listens on loopback by default. To bind a non-loopback address, configure `CALL_CLI_SERVE_TOKEN_REF` as the SOPS path for its bearer token; otherwise `serve` defaults to flat `CALL_CLI_SERVE_TOKEN` (falling back to `call_cli.serve_token` only if absent). A remote alias in `remotes.json` carries `url` and optional `token_ref`; non-loopback `Remote` targets without `token_ref` or `CALL_CLI_REMOTE_TOKEN_REF` automatically use `CALL_CLI_SERVE_TOKEN` (with fallback to `call_cli.serve_token`). Use `start --remote <alias>` and the returned task identifier for subsequent controls.
