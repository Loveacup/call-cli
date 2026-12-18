param(
  [string]$Bind = "127.0.0.1:18992",
  [string]$TaskName = "CallCliServe",
  [string]$SourceDir = $PSScriptRoot,
  [string]$InstallDir = (Join-Path $env:USERPROFILE ".local\share\call-cli-v2"),
  [switch]$SkipTask,
  [switch]$NoStart
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

if ($Bind -notmatch '^[\[\]A-Za-z0-9\.\-:]+$') {
  throw "Invalid bind address: $Bind"
}

$windowsRel = "integrations\windows"
$destDir = Join-Path $InstallDir $windowsRel
$files = @(
  "call-cli-v2.cmd",
  "serve-start.ps1",
  "serve-common.ps1",
  "serve-tray.ps1",
  "serve-tray.vbs",
  "deploy-serve-tray.ps1"
)
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupDir = Join-Path $InstallDir ("backups\serve-tray-" + $stamp)
$backupXml = Join-Path $backupDir ($TaskName + ".xml")

New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
New-Item -ItemType Directory -Path $destDir -Force | Out-Null

foreach ($name in $files) {
  $source = Join-Path $SourceDir $name
  if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
    throw "Missing deployment file: $source"
  }
}

$existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existingTask) {
  Export-ScheduledTask -TaskName $TaskName | Set-Content -LiteralPath $backupXml -Encoding Unicode
  Write-Output ("Backed up task definition: " + $backupXml)
}

foreach ($file in (Get-ChildItem -LiteralPath $destDir -File -ErrorAction SilentlyContinue)) {
  Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $backupDir $file.Name) -Force
}
Write-Output ("Backed up existing Windows integration scripts: " + $backupDir)

foreach ($name in $files) {
  $source = [System.IO.Path]::GetFullPath((Join-Path $SourceDir $name))
  $destination = [System.IO.Path]::GetFullPath((Join-Path $destDir $name))
  if ($source -ne $destination) {
    Copy-Item -LiteralPath $source -Destination $destination -Force
  }
}
Write-Output ("Installed Windows integration files into: " + $destDir)

function Stop-CallCliServeProcesses {
  $stopped = @()
  $targets = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and $_.ProcessId -ne $PID -and ($_.CommandLine -notmatch 'deploy-serve-tray') -and (
      ($_.CommandLine -match 'serve-tray\.(ps1|vbs)') -or
      ($_.CommandLine -match 'serve-start\.ps1') -or
      ($_.CommandLine -match 'call-cli-v2\.cmd.*serve') -or
      ($_.CommandLine -match 'dist\\src\\cli\.js"?\s+serve')
    )
  }
  foreach ($proc in $targets) {
    $killInfo = New-Object System.Diagnostics.ProcessStartInfo
    $killInfo.FileName = Join-Path $env:SystemRoot "System32\taskkill.exe"
    $killInfo.Arguments = "/PID " + $proc.ProcessId + " /T /F"
    $killInfo.UseShellExecute = $false
    $killInfo.CreateNoWindow = $true
    try {
      $killer = [System.Diagnostics.Process]::Start($killInfo)
      $killer.WaitForExit(5000) | Out-Null
      $stopped += $proc.ProcessId
    } catch {
    }
  }
  return $stopped
}

function Test-BindListening {
  $match = [regex]::Match($Bind, '^(?:\[([0-9a-fA-F:]+)\]|([^:]+)):(\d{1,5})$')
  if (-not $match.Success) { return $false }
  $hostName = if ($match.Groups[1].Success) { $match.Groups[1].Value } else { $match.Groups[2].Value }
  if ($hostName -eq "0.0.0.0") { $hostName = "127.0.0.1" }
  if ($hostName -eq "::") { $hostName = "::1" }
  $port = [int]$match.Groups[3].Value
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $ar = $client.BeginConnect($hostName, $port, $null, $null)
    if (-not $ar.AsyncWaitHandle.WaitOne(800)) { return $false }
    $client.EndConnect($ar)
    return $true
  } catch {
    return $false
  } finally {
    try { $client.Close() } catch {}
  }
}

if (-not $SkipTask) {
  $vbsPath = Join-Path $destDir "serve-tray.vbs"
  $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
  $action = New-ScheduledTaskAction -Execute "wscript.exe" `
    -Argument ('//B //NoLogo "' + $vbsPath + '" -Bind ' + $Bind) `
    -WorkingDirectory $env:USERPROFILE
  $trigger = New-ScheduledTaskTrigger -AtLogOn -User $me
  $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
  $settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

  if ($existingTask -and $existingTask.State -eq "Running") {
    try {
      Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
      Start-Sleep -Milliseconds 300
    } catch {
    }
  }
  $stopped = Stop-CallCliServeProcesses
  if ($stopped.Count -gt 0) {
    Write-Output ("Stopped existing processes: " + ($stopped -join ", "))
  }

  try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
      -Principal $principal -Settings $settings `
      -Description ("call-cli v2 serve hub " + $Bind + " (system tray)") -Force | Out-Null
    Write-Output ("Updated scheduled task: " + $TaskName)
  } catch {
    Write-Output ("Task registration failed: " + $_.Exception.Message)
    if (Test-Path -LiteralPath $backupXml) {
      try {
        $xml = Get-Content -LiteralPath $backupXml -Raw
        Register-ScheduledTask -Xml $xml -TaskName $TaskName -Force | Out-Null
        Write-Output "Restored previous scheduled task definition"
      } catch {
        Write-Output ("Task restore failed: " + $_.Exception.Message)
      }
    }
    throw
  }

  if (-not $NoStart) {
    Start-ScheduledTask -TaskName $TaskName
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
      Start-Sleep -Milliseconds 500
      if (Test-BindListening) {
        $ready = $true
        break
      }
    }
    if (-not $ready) {
      Write-Output "Tray did not start listening on $Bind within 30s"
      try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue } catch {}
      Stop-CallCliServeProcesses | Out-Null
      if (Test-Path -LiteralPath $backupXml) {
        try {
          $xml = Get-Content -LiteralPath $backupXml -Raw
          Register-ScheduledTask -Xml $xml -TaskName $TaskName -Force | Out-Null
          Start-ScheduledTask -TaskName $TaskName
          Write-Output "Rolled back to previous scheduled task"
        } catch {
          Write-Output ("Rollback failed: " + $_.Exception.Message)
        }
      }
      throw "Tray did not start listening on $Bind"
    }
    Write-Output ("Scheduled task started and listening on " + $Bind)
  }
}

Write-Output ("Deployment complete. Backup: " + $backupDir)
