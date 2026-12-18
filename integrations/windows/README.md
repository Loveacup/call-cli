# Windows serve launchers and system tray

`call-cli-v2.cmd` is the command shim, `serve-start.ps1` is the legacy foreground/background launcher, and the tray deployment replaces the scheduled task console window with a system tray icon.

## Files

- `call-cli-v2.cmd` — command shim resolving `%USERPROFILE%\.local\share\call-cli-v2\dist\src\cli.js`.
- `serve-common.ps1` — shared SOPS age key discovery, optional `CALL_CLI_SOPS_FILE` / `CALL_CLI_SERVE_TOKEN_REF` handling, and serve entrypoint resolution.
- `serve-start.ps1` — legacy launcher (unchanged CLI usage: `serve-start.ps1 -Bind <host:port>`); now calls the shared helpers.
- `serve-tray.ps1` + `serve-tray.vbs` — hidden PowerShell tray host: WinForms `NotifyIcon` plus a WPF (PresentationFramework, built into Windows PowerShell 5.1) popup panel with rounded card, drop shadow, Segoe MDL2 Assets action icons, DPI scaling and screen-clamped positioning. The VBS wrapper starts PowerShell with window mode `0` and waits for exit, so the scheduled task stays `Running` while the tray is alive and no console window is created.
- `deploy-serve-tray.ps1` — reproducible deployment: backs up the task XML and existing scripts, copies files into `%USERPROFILE%\.local\share\call-cli-v2\integrations\windows`, updates the scheduled task, starts it, probes the bind port, and rolls back the old task on failure.

## Tray behavior

- Single instance per session via named mutex `Local\CallCliServeTray`.
- Status icon colors: green (running/listening), orange (starting), gray (stopped), red (error). Tooltip and the panel header show status and bind.
- Left-click or right-click the icon to toggle the WPF panel. The panel shows a colored status dot, state, bind address and uptime, then actions with Segoe MDL2 Assets glyphs: 重启服务, 打开日志, 打开日志目录, 退出. It closes on click-outside (deactivation) or Esc and is clamped to the working area of the screen containing the cursor.
- Test hook: `serve-tray.ps1 -TestPanel -TestReport <path> -TestSeconds <n> -Bind <host:port>` shows the panel standalone (no mutex, no serve start, no tray icon) for UI verification and writes panel geometry/DPI/bounds JSON to the report path.
- Serve stdout/stderr append to `%LOCALAPPDATA%\call-cli\serve.log` (rotated at 5 MiB to `serve.log.1`); tray lifecycle events go to `%LOCALAPPDATA%\call-cli\tray.log`. No environment variables or token values are written to either log.
- `serve-tray.ps1 -RequestRestart` writes `%LOCALAPPDATA%\call-cli\restart.request`; the tray timer consumes it and runs the same restart path as the 重启服务 panel action. Useful for scripts and verification.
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
