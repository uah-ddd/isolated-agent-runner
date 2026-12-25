# Stores the sign-in that agent accounts use for Claude Code, encrypted by Windows for you on this PC.
# Prefer a separate token with a spending limit: a running agent can read the token it is given.
param([string]$BaseUrl = '', [ValidateSet('ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY')][string]$Variable = 'ANTHROPIC_AUTH_TOKEN')
$ErrorActionPreference = 'Stop'
if ($BaseUrl -and $BaseUrl -notmatch '^https?://\S+$') { throw 'BaseUrl must be an http(s) address.' }
$token = Read-Host 'Token (hidden)' -AsSecureString
if ($token.Length -eq 0) { throw 'No token entered; nothing was changed.' }
$path = Join-Path $env:LOCALAPPDATA 'ModuleRunner\claude.xml'
[pscustomobject]@{ BaseUrl = $BaseUrl; Variable = $Variable; Token = $token } | Export-Clixml -LiteralPath $path
"Saved, encrypted: $path"
