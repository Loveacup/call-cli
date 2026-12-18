param(
  [string]$Bind = "127.0.0.1:18992",
  [string]$SopsFile = $env:CALL_CLI_SOPS_FILE,
  [string]$TokenRef = $env:CALL_CLI_SERVE_TOKEN_REF,
  [string]$LogDir = (Join-Path $env:LOCALAPPDATA "call-cli"),
  [switch]$RequestRestart,
  [switch]$TestPanel,
  [string]$TestReport = "",
  [int]$TestSeconds = 20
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
$script:exiting = $false
$script:panel = $null
$script:panelDot = $null
$script:panelStatusText = $null
$script:panelBindText = $null
$script:panelUptimeText = $null
$script:panelVisible = $false
$script:lastPanelHidden = $null
$script:panelGeometry = $null
$script:serveStartedAt = $null
$script:trayStartedAt = Get-Date
$script:dispatcher = $null

function Write-TrayLog {
  param([string]$Message)
  try {
    if (-not (Test-Path -LiteralPath $LogDir)) {
      New-Item -ItemType Directory -Path $LogDir -Force -ErrorAction SilentlyContinue | Out-Null
    }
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
    $script:serveStartedAt = Get-Date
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
  $script:serveStartedAt = $null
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

function Get-StateColor {
  param([string]$State)
  switch ($State) {
    "Running" { return @(46, 204, 113) }
    "Starting" { return @(243, 156, 18) }
    "Error" { return @(231, 76, 60) }
    default { return @(138, 143, 152) }
  }
}

function Format-Uptime {
  param([TimeSpan]$Span)
  if ($Span.TotalSeconds -lt 60) {
    return "刚刚启动"
  }
  $totalMinutes = [int][Math]::Floor($Span.TotalMinutes)
  if ($totalMinutes -lt 60) {
    return ([string]$totalMinutes + " 分钟")
  }
  $hours = [int][Math]::Floor($totalMinutes / 60)
  $minutes = $totalMinutes % 60
  if ($hours -lt 24) {
    if ($minutes -gt 0) { return ([string]$hours + " 小时 " + $minutes + " 分钟") }
    return ([string]$hours + " 小时")
  }
  $days = [int][Math]::Floor($hours / 24)
  $hours = $hours % 24
  if ($hours -gt 0) { return ([string]$days + " 天 " + $hours + " 小时") }
  return ([string]$days + " 天")
}

function New-RoundedBrush {
  param([int]$R, [int]$G, [int]$B)
  return (New-Object System.Windows.Media.SolidColorBrush([System.Windows.Media.Color]::FromRgb($R, $G, $B)))
}

$panelXaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="call-cli serve"
        Width="332"
        SizeToContent="Height"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent"
        ResizeMode="NoResize"
        ShowInTaskbar="False"
        Topmost="True"
        FontFamily="Segoe UI, Microsoft YaHei UI"
        UseLayoutRounding="True"
        SnapsToDevicePixels="True">
  <Window.Resources>
    <Style x:Key="ActionButton" TargetType="Button">
      <Setter Property="Background" Value="Transparent"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Foreground" Value="#FF202020"/>
      <Setter Property="Height" Value="42"/>
      <Setter Property="HorizontalContentAlignment" Value="Stretch"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="FocusVisualStyle" Value="{x:Null}"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="Bg" Background="{TemplateBinding Background}" CornerRadius="8" SnapsToDevicePixels="True">
              <ContentPresenter VerticalAlignment="Center" Margin="12,0"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="Bg" Property="Background" Value="#FFEEEEEE"/>
              </Trigger>
              <Trigger Property="IsPressed" Value="True">
                <Setter TargetName="Bg" Property="Background" Value="#FFE2E2E2"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
    <Style x:Key="ActionLabel" TargetType="TextBlock">
      <Setter Property="FontSize" Value="14"/>
      <Setter Property="VerticalAlignment" Value="Center"/>
      <Setter Property="Margin" Value="14,0,0,0"/>
    </Style>
    <Style x:Key="ActionGlyph" TargetType="TextBlock">
      <Setter Property="FontFamily" Value="Segoe MDL2 Assets"/>
      <Setter Property="FontSize" Value="16"/>
      <Setter Property="Width" Value="20"/>
      <Setter Property="TextAlignment" Value="Center"/>
      <Setter Property="VerticalAlignment" Value="Center"/>
    </Style>
  </Window.Resources>
  <Border Margin="16" CornerRadius="12" Background="#FFFCFCFC" BorderBrush="#1F000000" BorderThickness="1">
    <Border.Effect>
      <DropShadowEffect BlurRadius="24" ShadowDepth="4" Direction="270" Opacity="0.22" Color="#000000"/>
    </Border.Effect>
    <StackPanel Margin="12,12,12,10">
      <Border Background="#FFF3F4F6" CornerRadius="8" Padding="12,10,12,10">
        <StackPanel>
          <Grid>
            <Grid.ColumnDefinitions>
              <ColumnDefinition Width="*"/>
              <ColumnDefinition Width="Auto"/>
            </Grid.ColumnDefinitions>
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <Ellipse x:Name="StatusDot" Width="10" Height="10" Fill="#FF8A8F98" VerticalAlignment="Center" Margin="0,0,8,0"/>
              <TextBlock x:Name="StatusText" Text="已停止" FontSize="15" FontWeight="SemiBold" Foreground="#FF1F1F1F" VerticalAlignment="Center"/>
            </StackPanel>
            <TextBlock x:Name="BindText" Grid.Column="1" Text="127.0.0.1:18992" FontSize="12" Foreground="#FF6B6B6B" VerticalAlignment="Center" Margin="8,0,0,0"/>
          </Grid>
          <TextBlock x:Name="UptimeText" Text="服务未运行" FontSize="12" Foreground="#FF6B6B6B" Margin="18,5,0,0"/>
        </StackPanel>
      </Border>
      <StackPanel Margin="0,8,0,0">
        <Button x:Name="RestartButton" Style="{StaticResource ActionButton}">
          <StackPanel Orientation="Horizontal">
            <TextBlock Style="{StaticResource ActionGlyph}" Text="&#xE72C;"/>
            <TextBlock Style="{StaticResource ActionLabel}" Text="重启服务"/>
          </StackPanel>
        </Button>
        <Button x:Name="OpenLogButton" Style="{StaticResource ActionButton}">
          <StackPanel Orientation="Horizontal">
            <TextBlock Style="{StaticResource ActionGlyph}" Text="&#xE8A5;"/>
            <TextBlock Style="{StaticResource ActionLabel}" Text="打开日志"/>
          </StackPanel>
        </Button>
        <Button x:Name="OpenLogDirButton" Style="{StaticResource ActionButton}">
          <StackPanel Orientation="Horizontal">
            <TextBlock Style="{StaticResource ActionGlyph}" Text="&#xE838;"/>
            <TextBlock Style="{StaticResource ActionLabel}" Text="打开日志目录"/>
          </StackPanel>
        </Button>
        <Border Height="1" Background="#FFE9E9E9" Margin="8,6,8,6"/>
        <Button x:Name="ExitButton" Style="{StaticResource ActionButton}" Foreground="#FFC42B1C">
          <StackPanel Orientation="Horizontal">
            <TextBlock Style="{StaticResource ActionGlyph}" Text="&#xE7E8;"/>
            <TextBlock Style="{StaticResource ActionLabel}" Text="退出"/>
          </StackPanel>
        </Button>
      </StackPanel>
    </StackPanel>
  </Border>
</Window>
'@

function Initialize-UiAssemblies {
  Add-Type -AssemblyName System.Windows.Forms
  Add-Type -AssemblyName System.Drawing
  Add-Type -AssemblyName PresentationFramework
  Add-Type -AssemblyName PresentationCore
  Add-Type -AssemblyName WindowsBase
  if (-not ("CallCliNativeDpi" -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class CallCliNativeDpi {
  [DllImport("user32.dll")]
  public static extern bool SetProcessDPIAware();
}
"@
  }
  try {
    [CallCliNativeDpi]::SetProcessDPIAware() | Out-Null
  } catch {
  }
}

function Update-PanelStatus {
  param([object]$Status)
  if (-not $script:panel) {
    return
  }
  try {
    $rgb = Get-StateColor $Status.State
    $script:panelDot.Fill = New-RoundedBrush $rgb[0] $rgb[1] $rgb[2]
    $script:panelStatusText.Text = Get-StatesText $Status.State
    $script:panelBindText.Text = $Bind
    if ($Status.State -eq "Running") {
      $since = $script:serveStartedAt
      if (-not $since) { $since = $script:trayStartedAt }
      $script:panelUptimeText.Text = "已运行 " + (Format-Uptime ((Get-Date) - $since))
    } elseif ($Status.State -eq "Starting") {
      $script:panelUptimeText.Text = "正在启动服务"
    } elseif ($Status.State -eq "Error") {
      $script:panelUptimeText.Text = "服务异常退出"
    } else {
      $script:panelUptimeText.Text = "服务未运行"
    }
  } catch {
    Write-TrayLog ("update panel failed: " + $_.Exception.Message)
  }
}

function Update-TrayStatus {
  $status = Get-ServeStatus
  $text = Get-StatesText $status.State
  Update-PanelStatus $status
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
    if (-not (Test-Path -LiteralPath $LogDir)) {
      New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
    }
    Start-Process -FilePath (Join-Path $env:SystemRoot "explorer.exe") -ArgumentList ('"' + $LogDir + '"')
  } catch {
    Write-TrayLog ("open log directory failed: " + $_.Exception.Message)
  }
}

function Exit-Tray {
  Write-TrayLog "exit requested"
  $script:exiting = $true
  try {
    if ($script:timer) { $script:timer.Stop() }
  } catch {}
  try {
    if ($script:panel) { $script:panel.Close() }
  } catch {}
  try {
    if ($script:dispatcher) {
      $script:dispatcher.InvokeShutdown()
    } else {
      [System.Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()
    }
  } catch {}
}

function New-PanelWindow {
  $window = [System.Windows.Markup.XamlReader]::Parse($panelXaml)
  $script:panelDot = $window.FindName("StatusDot")
  $script:panelStatusText = $window.FindName("StatusText")
  $script:panelBindText = $window.FindName("BindText")
  $script:panelUptimeText = $window.FindName("UptimeText")

  $window.FindName("RestartButton").Add_Click({
    try { Restart-Serve } catch { Write-TrayLog ("panel restart failed: " + $_.Exception.Message) }
  })
  $window.FindName("OpenLogButton").Add_Click({ Open-ServeLog })
  $window.FindName("OpenLogDirButton").Add_Click({ Open-LogDirectory })
  $window.FindName("ExitButton").Add_Click({ Exit-Tray })

  $window.Add_PreviewKeyDown({
    param($sender, $e)
    if ($e.Key -eq [System.Windows.Input.Key]::Escape) {
      Hide-Panel
      $e.Handled = $true
    }
  })
  $window.Add_Deactivated({
    param($sender, $e)
    if ($script:panelVisible) {
      Hide-Panel
    }
  })
  return $window
}

function Ensure-Panel {
  if (-not $script:panel) {
    $script:panel = New-PanelWindow
  }
  return $script:panel
}

function Show-Panel {
  try {
    $window = Ensure-Panel
    $script:lastPanelHidden = $null
    Update-TrayStatus | Out-Null

    $window.Opacity = 0
    $window.Left = -20000
    $window.Top = -20000
    $window.Show()
    $window.UpdateLayout()

    $dipFromDevice = [System.Windows.Media.Matrix]::Identity
    $deviceFromDip = [System.Windows.Media.Matrix]::Identity
    $source = [System.Windows.PresentationSource]::FromVisual($window)
    if ($source -and $source.CompositionTarget) {
      $dipFromDevice = $source.CompositionTarget.TransformFromDevice
      $deviceFromDip = $source.CompositionTarget.TransformToDevice
    }

    $cursor = [System.Windows.Forms.Cursor]::Position
    $screen = [System.Windows.Forms.Screen]::FromPoint($cursor)
    $work = $screen.WorkingArea
    $bounds = $screen.Bounds

    $cursorDip = $dipFromDevice.Transform((New-Object System.Windows.Point($cursor.X, $cursor.Y)))
    $workTopLeft = $dipFromDevice.Transform((New-Object System.Windows.Point($work.Left, $work.Top)))
    $workBottomRight = $dipFromDevice.Transform((New-Object System.Windows.Point($work.Right, $work.Bottom)))

    $panelWidth = $window.ActualWidth
    $panelHeight = $window.ActualHeight
    $gap = 10.0
    $edge = 8.0

    $left = $cursorDip.X - ($panelWidth / 2)
    $top = $cursorDip.Y - $panelHeight - $gap
    if ($top -lt ($workTopLeft.Y + $edge)) {
      $top = $cursorDip.Y + $gap
    }
    if (($top + $panelHeight) -gt ($workBottomRight.Y - $edge)) {
      $top = $workBottomRight.Y - $panelHeight - $edge
    }
    if ($top -lt ($workTopLeft.Y + $edge)) {
      $top = $workTopLeft.Y + $edge
    }
    if ($left -lt ($workTopLeft.X + $edge)) {
      $left = $workTopLeft.X + $edge
    }
    if (($left + $panelWidth) -gt ($workBottomRight.X - $edge)) {
      $left = $workBottomRight.X - $panelWidth - $edge
    }

    $window.Left = $left
    $window.Top = $top
    $window.Opacity = 1
    $window.Activate() | Out-Null
    [void]$window.Focus()
    $script:panelVisible = $true

    $windowTopLeftPx = $deviceFromDip.Transform((New-Object System.Windows.Point($window.Left, $window.Top)))
    $windowBottomRightPx = $deviceFromDip.Transform((New-Object System.Windows.Point(($window.Left + $panelWidth), ($window.Top + $panelHeight))))
    $inBounds = ($left -ge ($workTopLeft.X - 0.5)) -and ($top -ge ($workTopLeft.Y - 0.5)) -and
      (($left + $panelWidth) -le ($workBottomRight.X + 0.5)) -and (($top + $panelHeight) -le ($workBottomRight.Y + 0.5))
    $script:panelGeometry = [pscustomobject]@{
      PanelCreated = $true
      WindowLeft = [Math]::Round($window.Left, 2)
      WindowTop = [Math]::Round($window.Top, 2)
      WindowWidth = [Math]::Round($panelWidth, 2)
      WindowHeight = [Math]::Round($panelHeight, 2)
      PanelBoundsPx = @(
        [Math]::Round($windowTopLeftPx.X), [Math]::Round($windowTopLeftPx.Y),
        [Math]::Round($windowBottomRightPx.X), [Math]::Round($windowBottomRightPx.Y)
      )
      DpiScale = [Math]::Round($deviceFromDip.M11, 4)
      Cursor = @($cursor.X, $cursor.Y)
      ScreenBounds = @($bounds.Left, $bounds.Top, $bounds.Right, $bounds.Bottom)
      WorkArea = @($work.Left, $work.Top, $work.Right, $work.Bottom)
      InBounds = $inBounds
      State = $script:lastState
      Bind = $Bind
    }
  } catch {
    Write-TrayLog ("show panel failed: " + $_.Exception.Message)
  }
}

function Hide-Panel {
  if ($script:panel -and $script:panelVisible) {
    try {
      $script:panel.Hide()
      $script:panelVisible = $false
      $script:lastPanelHidden = Get-Date
    } catch {
      Write-TrayLog ("hide panel failed: " + $_.Exception.Message)
    }
  }
}

function Toggle-Panel {
  if ($script:panelVisible) {
    Hide-Panel
    return
  }
  if ($script:lastPanelHidden) {
    $elapsed = ((Get-Date) - $script:lastPanelHidden).TotalMilliseconds
    $script:lastPanelHidden = $null
    if ($elapsed -lt 300) {
      return
    }
  }
  Show-Panel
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
  $graphics.FillEllipse($brush, 3, 3, $size - 7, $size - 7)
  $graphics.DrawEllipse($pen, 3, 3, $size - 7, $size - 7)
  $graphics.Dispose()
  $brush.Dispose()
  $pen.Dispose()
  $handle = $bitmap.GetHicon()
  $script:iconHandles += $handle
  $script:iconBitmaps += $bitmap
  return [System.Drawing.Icon]::FromHandle($handle)
}

if ($TestPanel) {
  if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
  }
  try {
    Initialize-UiAssemblies
    $script:dispatcher = [System.Windows.Threading.Dispatcher]::CurrentDispatcher
    $script:serveStartedAt = (Get-Date).AddMinutes(-7)
    Show-Panel
    if ($TestReport) {
      $reportDir = Split-Path -Parent $TestReport
      if ($reportDir -and -not (Test-Path -LiteralPath $reportDir)) {
        New-Item -ItemType Directory -Path $reportDir -Force | Out-Null
      }
      $report = $script:panelGeometry
      if ($report) {
        $report | Add-Member -NotePropertyName Timestamp -NotePropertyValue ((Get-Date).ToString("o")) -Force
        $report | Add-Member -NotePropertyName PanelTitle -NotePropertyValue $script:panel.Title -Force
        $report | Add-Member -NotePropertyName StatusText -NotePropertyValue $script:panelStatusText.Text -Force
        $report | Add-Member -NotePropertyName UptimeText -NotePropertyValue $script:panelUptimeText.Text -Force
      }
      ($report | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath $TestReport -Encoding UTF8
    }
    Write-TrayLog ("test panel shown geometry=" + ($script:panelGeometry | ConvertTo-Json -Compress -Depth 5))
    $closeTimer = New-Object System.Windows.Threading.DispatcherTimer
    $closeTimer.Interval = [TimeSpan]::FromSeconds([Math]::Max(1, $TestSeconds))
    $closeTimer.Add_Tick({
      try { $closeTimer.Stop() } catch {}
      try { if ($script:panel) { $script:panel.Close() } } catch {}
      [System.Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()
    })
    $closeTimer.Start()
    [System.Windows.Threading.Dispatcher]::Run()
  } catch {
    Write-TrayLog ("test panel failed: " + $_.Exception.Message)
    try {
      if ($TestReport) {
        ([pscustomobject]@{ PanelCreated = $false; Error = $_.Exception.Message } | ConvertTo-Json) | Set-Content -LiteralPath $TestReport -Encoding UTF8
      }
    } catch {}
    exit 1
  }
  exit 0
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
  Initialize-UiAssemblies
  [System.Windows.Forms.Application]::EnableVisualStyles()
  $script:dispatcher = [System.Windows.Threading.Dispatcher]::CurrentDispatcher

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

  Ensure-Panel | Out-Null

  $script:notifyIcon = New-Object System.Windows.Forms.NotifyIcon
  $script:notifyIcon.Icon = $script:icons.Stopped
  $script:notifyIcon.Text = "call-cli serve"
  $script:notifyIcon.Add_MouseUp({
    param($sender, $e)
    if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left -or $e.Button -eq [System.Windows.Forms.MouseButtons]::Right) {
      Toggle-Panel
    }
  })
  $script:notifyIcon.Visible = $true
  Write-TrayLog "notify icon visible=true"

  $script:timer = New-Object System.Windows.Threading.DispatcherTimer
  $script:timer.Interval = [TimeSpan]::FromSeconds(2)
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

  [System.Windows.Threading.Dispatcher]::Run()
} finally {
  if ($script:timer) {
    try { $script:timer.Stop() } catch {}
  }
  Stop-ServeProcess
  if ($script:panel) {
    try { $script:panel.Close() } catch {}
  }
  if ($script:notifyIcon) {
    try { $script:notifyIcon.Visible = $false; $script:notifyIcon.Dispose() } catch {}
  }
  Write-TrayLog "tray stopped"
  try { $script:trayMutex.ReleaseMutex() } catch {}
  try { $script:trayMutex.Dispose() } catch {}
}
