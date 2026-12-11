# Local configuration

Use `~/.config/call-cli/agents.json` to add or override members. Each entry in its `agents` object can name a `runtime`, `model`, `effort`, `lm_studio_url`, and a `secret_refs` mapping from child environment variables to paths within the SOPS document. Example runtime names appear in `call-cli guide --json`. `lm_studio_url` changes model discovery for that member. Set `tier: T3_oneshot` to limit a member to fresh read-only consultations.

Place custom Markdown scenes in `~/.config/call-cli/scenes/`. Use the front matter keys `access`, `mode`, `max_rounds`, `diff`, and `description`. Set `mode: supervised` for write scenes. Keep task instructions below the front matter.

The optional hub listens on loopback by default. To bind a Tailscale or other non-loopback address, configure `CALL_CLI_SERVE_TOKEN_REF` as the SOPS path for its bearer token. Its default reference is `call_cli.serve_token`. A remote alias in `remotes.json` carries `url` and optional `token_ref`. Use `start --remote <alias>` and the returned task identifier for subsequent controls.
