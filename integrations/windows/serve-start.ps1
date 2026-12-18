param(
  [string]$Bind = "127.0.0.1:18992",
  [string]$SopsFile = $env:CALL_CLI_SOPS_FILE,
  [string]$TokenRef = $env:CALL_CLI_SERVE_TOKEN_REF
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "serve-common.ps1")
Initialize-CallCliServeEnvironment -SopsFile $SopsFile -TokenRef $TokenRef

$target = Get-CallCliServeTarget
if (-not $target) {
  Write-Error "call-cli v2 installation was not found under $env:USERPROFILE\.local"
  exit 127
}

if ($target.Kind -eq "cmd-shim") {
  & $target.Path serve --bind $Bind --json
  exit $LASTEXITCODE
}

& node $target.Path serve --bind $Bind --json
exit $LASTEXITCODE
