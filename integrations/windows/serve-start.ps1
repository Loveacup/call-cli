param(
  [string]$Bind = "127.0.0.1:18992",
  [string]$SopsFile = $env:CALL_CLI_SOPS_FILE,
  [string]$TokenRef = $env:CALL_CLI_SERVE_TOKEN_REF
)

$ErrorActionPreference = "Stop"

if (-not $env:SOPS_AGE_KEY_FILE) {
  foreach ($candidate in @(
    (Join-Path $env:USERPROFILE ".config\sops\age\keys.txt"),
    (Join-Path $env:APPDATA "sops\age\keys.txt")
  )) {
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
      $env:SOPS_AGE_KEY_FILE = $candidate
      break
    }
  }
}

if ($SopsFile) {
  $env:CALL_CLI_SOPS_FILE = $SopsFile
}
if ($TokenRef) {
  $env:CALL_CLI_SERVE_TOKEN_REF = $TokenRef
}

$cmdShim = Join-Path $env:USERPROFILE ".local\bin\call-cli-v2.cmd"
$distEntry = Join-Path $env:USERPROFILE ".local\share\call-cli-v2\dist\src\cli.js"

if (Test-Path $cmdShim) {
  & $cmdShim serve --bind $Bind --json
  exit $LASTEXITCODE
}
if (Test-Path $distEntry) {
  & node $distEntry serve --bind $Bind --json
  exit $LASTEXITCODE
}

Write-Error "call-cli v2 installation was not found under $env:USERPROFILE\.local"
exit 127
