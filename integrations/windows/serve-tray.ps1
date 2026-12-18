param(
  [string]$Bind = "127.0.0.1:18992",
  [string]$SopsFile = $env:CALL_CLI_SOPS_FILE,
  [string]$TokenRef = $env:CALL_CLI_SERVE_TOKEN_REF,
  [string]$LogDir = (Join-Path $env:LOCALAPPDATA "call-cli"),
  [switch]$RequestRestart
)

$ErrorActionPreference = "Stop"

if ($RequestRestart) {
  if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
  }
  $signalPath = Join-Path $LogDir "restart.request"
  [System.IO.File]::WriteAllText($signalPath, (Get-Date).ToString("o"), (New-Object System.Text.UTF8Encoding($false)))
  exit 0
}

. (Join-Path $PSScriptRoot "serve-common.ps1")
Initialize-CallCliServeEnvironment -SopsFile $SopsFile -TokenRef $TokenRef

if ($Bind -notmatch '^[\[\]A-Za-z0-9\.\-:]+$') {
  throw "Invalid bind address: $Bind"
}

$serveLog = Join-Path $LogDir "serve.log"
$trayLog = Join-Path $LogDir "tray.log"
$restartSignal = Join-Path $LogDir "restart.request"
$maxLogBytes = 5 * 1024 * 1024
$mutexName = "Local\CallCliServeTray"
$script:serveProcess = $null
$script:lastExitCode = $null
$script:exitObserved = $false
$script:lastState = ""
$script:icons = @{}
$script:notifyIcon = $null
$script:timer = $null
$script:trayMutex = $null

function Write-TrayLog {
  param([string]$Message)
  try {
    $line = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss") + " [tray " + $PID + "] " + $Message + "`r`n"
    [System.IO.File]::AppendAllText($trayLog, $line, (New-Object System.Text.UTF8Encoding($false)))
  } catch {
  }
}

function Limit-ServeLog {
  try {
    if ((Test-Path -LiteralPath $serveLog) -and ((Get-Item -LiteralPath $serveLog).Length -gt $maxLogBytes)) {
      $old = $serveLog + ".1"
      if (Test-Path -LiteralPath $old) {
        Remove-Item -LiteralPath $old -Force
      }
      Move-Item -LiteralPath $serveLog -Destination $old -Force
    }
  } catch {
  }
}

function Get-BindEndpoint {
  $match = [regex]::Match($Bind, '^(?:\[([0-9a-fA-F:]+)\]|([^:]+)):(\d{1,5})$')
  if (-not $match.Success) {
    return $null
  }
  $hostName = if ($match.Groups[1].Success) { $match.Groups[1].Value } else { $match.Groups[2].Value }
  if ($hostName -eq "0.0.0.0") { $hostName = "127.0.0.1" }
  if ($hostName -eq "::") { $hostName = "::1" }
  return @{ Host = $hostName; Port = [int]$match.Groups[3].Value }
}

function Test-ServeListening {
  $endpoint = Get-BindEndpoint
  if (-not $endpoint) {
    return $false
  }
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $ar = $client.BeginConnect($endpoint.Host, $endpoint.Port, $null, $null)
    if (-not $ar.AsyncWaitHandle.WaitOne(600)) {
      return $false
    }
    $client.EndConnect($ar)
    return $true
  } catch {
    return $false
  } finally {
    try { $client.Close() } catch {}
  }
}

function Start-ServeProcess {
  Limit-ServeLog
  $target = Get-CallCliServeTarget
  if (-not $target) {
    Write-TrayLog "serve target not found under user profile .local directory"
    $script:lastExitCode = 127
    $script:exitObserved = $true
    return $false
  }

  if ($target.Kind -eq "cmd-shim") {
    $inner = '"' + $target.Path + '" serve --bind ' + $Bind + ' --json'
  } else {
    $inner = 'node "' + $target.Path + '" serve --bind ' + $Bind + ' --json'
  }
  $redirect = ' >> "' + $serveLog + '" 2>&1'
  $arguments = '/d /s /c "' + $inner + $redirect + '"'

  try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $env:ComSpec
    $psi.Arguments = $arguments
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WorkingDirectory = $env:USERPROFILE
    $process = [System.Diagnostics.Process]::Start($psi)
    $script:serveProcess = $process
    $script:lastExitCode = $null
    $script:exitObserved = $false
    Write-TrayLog ("started serve pid=" + $process.Id + " target=" + $target.Kind + " bind=" + $Bind)
    return $true
  } catch {
    Write-TrayLog ("start serve failed: " + $_.Exception.Message)
    $script:lastExitCode = 1
    $script:exitObserved = $true
    return $false
  }
}

function Stop-ServeProcess {
  $process = $script:serveProcess
  if ($process) {
    try {
      if (-not $process.HasExited) {
        $killInfo = New-Object System.Diagnostics.ProcessStartInfo
        $killInfo.FileName = Join-Path $env:SystemRoot "System32\taskkill.exe"
        $killInfo.Arguments = "/PID " + $process.Id + " /T /F"
        $killInfo.UseShellExecute = $false
        $killInfo.CreateNoWindow = $true
        $killer = [System.Diagnostics.Process]::Start($killInfo)
        $killer.WaitForExit(5000) | Out-Null
        $process.WaitForExit(5000) | Out-Null
        Write-TrayLog ("stopped serve pid=" + $process.Id)
      }
    } catch {
      Write-TrayLog ("stop serve failed: " + $_.Exception.Message)
    }
  }
  $script:serveProcess = $null
  $deadline = (Get-Date).AddSeconds(5)
  while ((Get-Date) -lt $deadline -and (Test-ServeListening)) {
    Start-Sleep -Milliseconds 100
  }
  $script:lastExitCode = 0
  $script:exitObserved = $true
}

function Restart-Serve {
  Write-TrayLog "restart requested"
  Stop-ServeProcess
  Start-ServeProcess | Out-Null
  Update-TrayStatus | Out-Null
}

function Get-ServeStatus {
  $process = $script:serveProcess
  $alive = $false
  if ($process) {
    try { $alive = -not $process.HasExited } catch { $alive = $false }
  }
  if ($process -and -not $alive -and -not $script:exitObserved) {
    $script:exitObserved = $true
    try { $script:lastExitCode = $process.ExitCode } catch { $script:lastExitCode = -1 }
    Write-TrayLog ("serve process exited code=" + $script:lastExitCode)
  }
  $listening = Test-ServeListening
  if ($alive -and $listening) {
    $state = "Running"
  } elseif ($alive) {
    $state = "Starting"
  } elseif ($listening) {
    $state = "Running"
  } elseif ($null -ne $script:lastExitCode -and $script:lastExitCode -ne 0) {
    $state = "Error"
  } else {
    $state = "Stopped"
  }
  $pidText = "none"
  if ($alive) {
    $pidText = [string]$process.Id
  } elseif ($listening) {
    $pidText = "external"
  }
  return [pscustomobject]@{ State = $state; Listening = $listening; Pid = $pidText }
}

function Get-StatesText {
  param([string]$State)
  switch ($State) {
    "Running" { return "运行中" }
    "Starting" { return "启动中" }
    "Error" { return "异常" }
    default { return "已停止" }
  }
}

function Update-TrayStatus {
  $status = Get-ServeStatus
  $text = Get-StatesText $status.State
  $detail = "状态：" + $text + " (" + $Bind + ")"
  if ($script:statusHeader) {
    $script:statusHeader.Text = $detail
  }
  if ($script:notifyIcon) {
    $key = $status.State
    if (-not $script:icons.ContainsKey($key)) { $key = "Stopped" }
    $script:notifyIcon.Icon = $script:icons[$key]
    $tip = "call-cli serve: " + $text + " @ " + $Bind
    if ($tip.Length -gt 63) { $tip = $tip.Substring(0, 63) }
    $script:notifyIcon.Text = $tip
  }
  if ($status.State -ne $script:lastState) {
    Write-TrayLog ("state " + $script:lastState + " -> " + $status.State + " pid=" + $status.Pid)
    $script:lastState = $status.State
  }
  return $status
}

function Show-StatusDialog {
  $status = Update-TrayStatus
  $lines = @(
    "状态: " + (Get-StatesText $status.State) + " (" + $status.State + ")",
    "监听: " + $Bind,
    "Serve PID: " + $status.Pid,
    "Serve 日志: " + $serveLog,
    "Tray 日志: " + $trayLog,
    "",
    "最近日志:"
  )
  try {
    if (Test-Path -LiteralPath $serveLog) {
      $tail = Get-Content -LiteralPath $serveLog -Tail 8 -ErrorAction SilentlyContinue
      if ($tail) {
        foreach ($line in $tail) { $lines += $line }
      } else {
        $lines += "(空)"
      }
    } else {
      $lines += "(暂无)"
    }
  } catch {
    $lines += "(读取日志失败)"
  }
  [System.Windows.Forms.MessageBox]::Show(($lines -join [Environment]::NewLine), "call-cli serve",
    [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Information) | Out-Null
}

function Open-ServeLog {
  try {
    if (-not (Test-Path -LiteralPath $serveLog)) {
      New-Item -ItemType File -Path $serveLog -Force | Out-Null
    }
    Start-Process -FilePath (Join-Path $env:SystemRoot "System32\notepad.exe") -ArgumentList ('"' + $serveLog + '"')
  } catch {
    Write-TrayLog ("open log failed: " + $_.Exception.Message)
  }
}

function Open-LogDirectory {
  try {
    Start-Process -FilePath (Join-Path $env:SystemRoot "explorer.exe") -ArgumentList ('"' + $LogDir + '"')
  } catch {
    Write-TrayLog ("open log directory failed: " + $_.Exception.Message)
  }
}

function Exit-Tray {
  Write-TrayLog "exit requested"
  $script:exiting = $true
  if ($script:timer) {
    try { $script:timer.Stop() } catch {}
  }
  [System.Windows.Forms.Application]::Exit()
}

function New-StatusIcon {
  param([System.Drawing.Color]$Color)
  $size = 32
  $bitmap = New-Object System.Drawing.Bitmap($size, $size)
  $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
  $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
  $graphics.Clear([System.Drawing.Color]::Transparent)
  $brush = New-Object System.Drawing.SolidBrush($Color)
  $pen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(190, 0, 0, 0), 2)
  $graphics.FillEllipse($brush, 3, 3, $size - 6, $size - 6)
  $graphics.DrawEllipse($pen, 3, 3, $size - 6, $size - 6)
  $graphics.Dispose()
  $brush.Dispose()
  $pen.Dispose()
  $handle = $bitmap.GetHicon()
  $script:iconHandles += $handle
  $script:iconBitmaps += $bitmap
  return [System.Drawing.Icon]::FromHandle($handle)
}

$script:trayMutex = New-Object System.Threading.Mutex($false, $mutexName)
$acquired = $false
try {
  $acquired = $script:trayMutex.WaitOne(0)
} catch [System.Threading.AbandonedMutexException] {
  $acquired = $true
}
if (-not $acquired) {
  exit 0
}

if (-not (Test-Path -LiteralPath $LogDir)) {
  New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

try {
  Add-Type -AssemblyName System.Windows.Forms
  Add-Type -AssemblyName System.Drawing
  [System.Windows.Forms.Application]::EnableVisualStyles()

  $script:iconHandles = @()
  $script:iconBitmaps = @()
  $script:icons = @{
    Running = New-StatusIcon ([System.Drawing.Color]::FromArgb(46, 204, 113))
    Starting = New-StatusIcon ([System.Drawing.Color]::FromArgb(243, 156, 18))
    Stopped = New-StatusIcon ([System.Drawing.Color]::FromArgb(127, 140, 141))
    Error = New-StatusIcon ([System.Drawing.Color]::FromArgb(231, 76, 60))
  }

  if (Test-Path -LiteralPath $restartSignal) {
    Remove-Item -LiteralPath $restartSignal -Force -ErrorAction SilentlyContinue
  }
  $script:parentPid = $null
  try {
    $self = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $PID) -ErrorAction SilentlyContinue
    if ($self -and $self.ParentProcessId) { $script:parentPid = [int]$self.ParentProcessId }
  } catch {
  }
  Write-TrayLog ("tray starting pid=" + $PID + " parent=" + $script:parentPid + " bind=" + $Bind + " logDir=" + $LogDir)

  $script:statusHeader = New-Object System.Windows.Forms.ToolStripMenuItem
  $script:statusHeader.Text = "状态：启动中"
  $script:statusHeader.Enabled = $false

  $viewStatusItem = New-Object System.Windows.Forms.ToolStripMenuItem
  $viewStatusItem.Text = "查看状态"
  $viewStatusItem.Add_Click({ Show-StatusDialog })

  $openLogItem = New-Object System.Windows.Forms.ToolStripMenuItem
  $openLogItem.Text = "打开日志"
  $openLogItem.Add_Click({ Open-ServeLog })

  $openLogDirItem = New-Object System.Windows.Forms.ToolStripMenuItem
  $openLogDirItem.Text = "打开日志目录"
  $openLogDirItem.Add_Click({ Open-LogDirectory })

  $restartItem = New-Object System.Windows.Forms.ToolStripMenuItem
  $restartItem.Text = "重启服务"
  $restartItem.Add_Click({
    try { Restart-Serve } catch { Write-TrayLog ("menu restart failed: " + $_.Exception.Message) }
  })

  $exitItem = New-Object System.Windows.Forms.ToolStripMenuItem
  $exitItem.Text = "退出"
  $exitItem.Add_Click({ Exit-Tray })

  $menu = New-Object System.Windows.Forms.ContextMenuStrip
  $menu.Items.Add($script:statusHeader) | Out-Null
  $menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
  $menu.Items.Add($viewStatusItem) | Out-Null
  $menu.Items.Add($openLogItem) | Out-Null
  $menu.Items.Add($openLogDirItem) | Out-Null
  $menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
  $menu.Items.Add($restartItem) | Out-Null
  $menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
  $menu.Items.Add($exitItem) | Out-Null

  $script:notifyIcon = New-Object System.Windows.Forms.NotifyIcon
  $script:notifyIcon.Icon = $script:icons.Stopped
  $script:notifyIcon.Text = "call-cli serve"
  $script:notifyIcon.ContextMenuStrip = $menu
  $script:notifyIcon.Add_DoubleClick({ Show-StatusDialog })
  $script:notifyIcon.Visible = $true
  Write-TrayLog "notify icon visible=true"

  $script:timer = New-Object System.Windows.Forms.Timer
  $script:timer.Interval = 2000
  $script:timer.Add_Tick({
    try {
      if (-not $script:exiting -and $script:parentPid) {
        $parent = Get-Process -Id $script:parentPid -ErrorAction SilentlyContinue
        if (-not $parent) {
          Write-TrayLog "parent process exited; stopping tray"
          Exit-Tray
          return
        }
      }
      if (-not $script:exiting -and (Test-Path -LiteralPath $restartSignal)) {
        Remove-Item -LiteralPath $restartSignal -Force -ErrorAction SilentlyContinue
        Write-TrayLog "restart signal received"
        Restart-Serve
      }
      Update-TrayStatus | Out-Null
    } catch {
      Write-TrayLog ("timer error: " + $_.Exception.Message)
    }
  })
  $script:timer.Start()

  Start-ServeProcess | Out-Null
  Update-TrayStatus | Out-Null

  [System.Windows.Forms.Application]::Run()
} finally {
  if ($script:timer) {
    try { $script:timer.Stop(); $script:timer.Dispose() } catch {}
  }
  Stop-ServeProcess
  if ($script:notifyIcon) {
    try { $script:notifyIcon.Visible = $false; $script:notifyIcon.Dispose() } catch {}
  }
  Write-TrayLog "tray stopped"
  try { $script:trayMutex.ReleaseMutex() } catch {}
  try { $script:trayMutex.Dispose() } catch {}
}
