# Hermes call-cli rollback

Run from this repository after confirming Hermes is idle.

```sh
export CALL_CLI_BACKUP_DIR="/path/to/call-cli-phase2-backup"
export CALL_CLI_ARCHIVE_DIR="/path/to/call-cli-v1-archive"
time bash v2/integrations/hermes/rollback.sh --check
bash v2/integrations/hermes/rollback.sh --apply
launchctl kickstart -k "gui/$(id -u)/ai.hermes.gateway"
call-cli --help
```

The check validates the five backup digests, compares the configuration, catalog link and launcher, then extracts both archives and checks the archived SQLite database. The apply command stops if Hermes leases are present. It moves the v2 plugin to the rollback directory and restores the v1 plugin. The v1 task database stays at its original live path throughout the cutover. The extracted database remains available for a separate data recovery, which would replace live data.

Run the gateway restart only when Hermes has no active sessions. This reloads the restored plugin registration. The v2 stable installation can remain present, since the restored launcher points to the restored v1 plugin.
