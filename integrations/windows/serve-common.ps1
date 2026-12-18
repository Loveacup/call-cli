# Shared environment and entrypoint discovery for call-cli Windows serve launchers.
function Initialize-CallCliServeEnvironment {
  param(
    [string]$SopsFile = $env:CALL_CLI_SOPS_FILE,
    [string]$TokenRef = $env:CALL_CLI_SERVE_TOKEN_REF
  )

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
}

function Get-CallCliServeTarget {
  $cmdShim = Join-Path $env:USERPROFILE ".local\bin\call-cli-v2.cmd"
  $distEntry = Join-Path $env:USERPROFILE ".local\share\call-cli-v2\dist\src\cli.js"

  if (Test-Path -LiteralPath $cmdShim -PathType Leaf) {
    return [pscustomobject]@{ Kind = "cmd-shim"; Path = $cmdShim }
  }
  if (Test-Path -LiteralPath $distEntry -PathType Leaf) {
    return [pscustomobject]@{ Kind = "node-dist"; Path = $distEntry }
  }
  return $null
}
