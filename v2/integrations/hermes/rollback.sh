#!/bin/bash
set -euo pipefail

backup="${CALL_CLI_BACKUP_DIR:?set CALL_CLI_BACKUP_DIR to your Phase 2 backup directory}"
archive="${CALL_CLI_ARCHIVE_DIR:-$HOME/.local/share/call-cli-v1-archive}"
mode=${1:---check}
[[ "$mode" == --check || "$mode" == --apply ]] || exit 2
(cd "$backup" && shasum -a 256 -c SHA256SUMS.txt)
cmp -s "$backup/hermes-config.yaml" "$HOME/.hermes/config.yaml" || {
  echo "Hermes config changed since backup. Review independently before rollback." >&2; exit 2;
}
cmp -s "$backup/bin-call-cli.launcher" "$HOME/.local/bin/call-cli"
[[ "$(readlink "$backup/catalog-call-cli")" == "$(readlink "$HOME/.agents/catalog/call-cli")" ]]
mkdir -p "$archive"
staging=$(mktemp -d "$archive/rollback.XXXXXX")
mkdir "$staging/plugins" "$staging/data"
tar -xzf "$backup/plugins-call-cli.tgz" -C "$staging/plugins"
tar -xzf "$backup/plugin-data-call-cli.tgz" -C "$staging/data"
[[ -f "$staging/plugins/call-cli/plugin.yaml" && -f "$staging/data/call-cli/tasks.sqlite3" ]]
python3 - "$staging/data/call-cli/tasks.sqlite3" <<'PY'
import sqlite3
import sys
with sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True) as db:
    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise SystemExit("v1 archive SQLite quick_check failed")
PY
if [[ "$mode" == --check ]]; then
  echo "Rollback payload validated at $staging. Live files untouched."
  exit 0
fi
# Refuse the swap while any Hermes chat lease remains.
python3 - "$HOME/.hermes/runtime/active_sessions.json" <<'PY'
import json
import sys
with open(sys.argv[1]) as state:
    if json.load(state)["entries"]:
        raise SystemExit("Hermes sessions present. Rollback stopped.")
PY
live="$HOME/.hermes/plugins/call-cli"
mv "$live" "$staging/displaced-plugin"
if ! mv "$staging/plugins/call-cli" "$live"; then
  mv "$staging/displaced-plugin" "$live"
  exit 1
fi
echo "Restored v1 plugin. Existing v1 data, configuration and launcher were preserved."
echo "Validated snapshot of v1 data is at $staging/data/call-cli."
