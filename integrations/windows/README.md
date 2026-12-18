# Windows serve launchers and system tray

`call-cli-v2.cmd` is the command shim, `serve-start.ps1` is the legacy foreground/background launcher, and the tray deployment replaces the scheduled task console window with a system tray icon.

## Files

- `call-cli-v2.cmd` — command shim resolving `%USERPROFILE%\.local\share\call-cli-v2\dist\src\cli.js`.
- `serve-common.ps1` — shared SOPS age key discovery, optional `CALL_CLI_SOPS_FILE` / `CALL_CLI_SERVE_TOKEN_REF` handling, and serve entrypoint resolution.
- `serve-start.ps1` — legacy launcher (unchanged CLI usage: `serve-start.ps1 -Bind <host:port>`); now calls the shared helpers.
- `serve-tray.ps1` + `serve-tray.vbs` — hidden PowerShell WinForms `NotifyIcon` tray host. The VBS wrapper starts PowerShell with window mode `0` and waits for exit, so the scheduled task stays `Running` while the tray is alive and no console window is created.
- `deploy-serve-tray.ps1` — reproducible deployment: backs up the task XML and existing scripts, copies files into `%USERPROFILE%\.local\share\call-cli-v2\integrations\windows`, updates the scheduled task, starts it, probes the bind port, and rolls back the old task on failure.

## Tray behavior

- Single instance per session via named mutex `Local\CallCliServeTray`.
- Status icon colors: green (running/listening), orange (starting), gray (stopped), red (error). Tooltip and the disabled header in the context menu show status and bind.
- Context menu: 查看状态, 打开日志, 打开日志目录, 重启服务, 退出. Double-clicking the icon opens status.
- Serve stdout/stderr append to `%LOCALAPPDATA%\call-cli\serve.log` (rotated at 5 MiB to `serve.log.1`); tray lifecycle events go to `%LOCALAPPDATA%\call-cli\tray.log`. No environment variables or token values are written to either log.
- `serve-tray.ps1 -RequestRestart` writes `%LOCALAPPDATA%\call-cli\restart.request`; the tray timer consumes it and runs the same restart path as the 重启服务 menu item. Useful for scripts and verification.
- `退出` stops the serve process tree, hides/disposes the tray icon, and exits; the task becomes ready and will start again at next logon.

## Deployment

Copy this `integrations/windows` directory to a staging folder on the Windows host, then run from an elevated or current-user PowerShell that can register the user's scheduled task:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy-serve-tray.ps1 `
  -Bind 192.168.2.31:18992 `
  -SourceDir .\ `
  -TaskName CallCliServe
```

The task keeps the same name and logon trigger (`AtLogOn`, interactive token, limited run level) and runs:

```text
wscript.exe //B //NoLogo "<install>\integrations\windows\serve-tray.vbs" -Bind 192.168.2.31:18992
```

Backups are written under `%USERPROFILE%\.local\share\call-cli-v2\backups\serve-tray-<timestamp>\` (previous task XML as `<TaskName>.xml` plus previous scripts). The old console task can be restored by importing that XML, e.g.:

```powershell
Register-ScheduledTask -TaskName CallCliServe -Xml (Get-Content <backup>\CallCliServe.xml -Raw) -Force
Start-ScheduledTask -TaskName CallCliServe
```

## Notes and limitations

- The tray appears only after the user with the logon trigger logs in; the service does not run before logon or as a Windows service.
- Windows 11 may place new notification-area icons in the overflow flyout. Pin the icon in Taskbar settings if it should always be visible.
- The task action uses `wscript.exe` (GUI subsystem) and the serve process is launched with `CreateNoWindow = true`; if the host later changes Windows Terminal / conhost behavior, re-check visible windows from the interactive session.
