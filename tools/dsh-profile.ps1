# Create an isolated DSH Web profile. No changes to the daily DSH_HOME.
[CmdletBinding()]
param(
  [ValidatePattern('^(?:https://[a-zA-Z0-9.-]+(?::[0-9]+)?|http://127\.0\.0\.1:[0-9]+)$')]
  [string]$Origin = 'http://127.0.0.1:8765',
  [ValidatePattern('^[a-zA-Z0-9_-]{1,64}$')][string]$McpProject,
  [ValidatePattern('^dsh-session-[a-z0-9_-]+$')][string]$Session,
  [switch]$PrepareOnly
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$base = Join-Path $repo '.tmp\dsh-pilot'
if ($Session) {
    if (!$PrepareOnly) { throw 'Session names are reserved for the personal launcher.' }
    $base = Join-Path $repo ".tmp\$Session"
}
$profilePath = Join-Path $base 'home\profiles\web'
$bundle = (Join-Path $repo 'dsh-plugin').Replace('\', '/')
New-Item -ItemType Directory -Force -Path $profilePath, "$base\work", "$base\temp", "$base\agents" | Out-Null
$pkg = @{
  name = 'dsh-profile-web'
  private = $true
  dependencies = @{'ember-research-panel' = "link:$bundle"}
  dsh = @{profile = @{bundles = @('@deepseek-ai/dsh-base', '@deepseek-ai/dsh-web-app', 'ember-research-panel')}}
}
$pkg | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$profilePath\package.json" -Encoding utf8
"packages: ['.']`nnodeLinker: hoisted`nautoInstallPeers: false" | Set-Content -LiteralPath "$profilePath\pnpm-workspace.yaml" -Encoding utf8
foreach ($filename in @('cordis.yml','cordis.patch.yml')) {
  $target = Join-Path $profilePath $filename
  if (!(Test-Path -LiteralPath $target)) { '[]' | Set-Content -LiteralPath $target -Encoding utf8 }
}
pnpm --dir $profilePath install --offline --ignore-scripts --store-dir "$base\store"
if ($LASTEXITCODE -ne 0) { throw 'Failed to link DSH profile' }
$labPatch = Join-Path $base 'workspace.yml'
@(
    '- id: workspace-controller'
    '  config:'
    '    documentsDirectory: !!js process.cwd()'
) | Set-Content -LiteralPath $labPatch -Encoding utf8
if ($PrepareOnly) { return }

$install = Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness'
$exe = Join-Path $install 'DeepSeek Harness.exe'
$cli = Join-Path $install 'resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
$start = [System.Diagnostics.ProcessStartInfo]::new($exe)
$start.UseShellExecute = $false
$start.WorkingDirectory = "$base\work"
$start.Environment.Clear()
foreach ($key in @('SystemRoot','WINDIR','PATH','PATHEXT','COMSPEC','ProgramFiles','ProgramFiles(x86)',
      'LOCALAPPDATA','APPDATA','USERPROFILE','SystemDrive','PROCESSOR_ARCHITECTURE','NODE_EXTRA_CA_CERTS')) {
    $value = [System.Environment]::GetEnvironmentVariable($key)
    if ($value) { $start.Environment[$key] = $value }
}
$start.Environment['ELECTRON_RUN_AS_NODE'] = '1'
$start.Environment['DSH_HOME'] = "$base\home"
$start.Environment['DSH_AGENTS_HOME'] = "$base\agents"
$start.Environment['DSH_TELEMETRY_MODE'] = 'DISABLED'
$start.Environment['EMBER_ORIGIN'] = $Origin
$start.Environment['TEMP'] = "$base\temp"
$start.Environment['TMP'] = "$base\temp"
foreach ($item in @('--expose-internals', $cli, '--profile', 'web', '--patch', $labPatch, '--no-open', '--port', '0')) {
    $start.ArgumentList.Add($item)
}
if ($McpProject) {
    @(
      '- id: mcp-manager'
      '  config:'
      '    servers:'
      '      ember:'
      '        transport: streamable-http'
      "        url: $Origin/mcp/$McpProject"
      '        headers:'
      '          Authorization: Bearer ${credential:EMBER_MCP_TOKEN}'
    ) | Add-Content -LiteralPath $labPatch -Encoding utf8
    $token = Read-Host -MaskInput "Personal read-only MCP token for $Origin/mcp/$McpProject"
    if ($token -cnotmatch '^[a-zA-Z0-9_-]{43}$') { throw 'Invalid token format' }
    $start.Environment['EMBER_MCP_TOKEN'] = $token
}
$child = [System.Diagnostics.Process]::Start($start)
try { $child.WaitForExit() }
finally { if (!$child.HasExited) { $child.Kill() } }
