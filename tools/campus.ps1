# Windows launcher. Normal browsing needs the public certificate and server address only.
[CmdletBinding(DefaultParameterSetName='Browse')]
param(
    [Parameter(ParameterSetName='Browse')][switch]$Check,
    [Parameter(ParameterSetName='Browse')][switch]$NoBrowser,
    [Parameter(ParameterSetName='Personal',Mandatory)][switch]$Dsh,
    [Parameter(ParameterSetName='Account',Mandatory)][switch]$SetPassword,
    [Parameter(ParameterSetName='Account')][string]$Account,
    [Parameter(ParameterSetName='Account')][SecureString]$NewPassword
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repo
$connection = Join-Path $repo 'local\campus'
$vpnTools = Join-Path $repo 'local\vpn'
$cert = Join-Path $connection 'pilot.pem'
if (!(Test-Path -LiteralPath "$connection\server.txt" -PathType Leaf) -or
    !(Test-Path -LiteralPath $cert -PathType Leaf)) {
    throw '请向运维人员取得已核验的 server.txt 和 pilot.pem，放到项目 local\campus 目录。'
}
$server = (Get-Content -LiteralPath "$connection\server.txt" -Raw).Trim()

function Get-PilotVpnAddress {
    $name = $env:EMBER_VPN_ADAPTER
    $prefix = $env:EMBER_VPN_PREFIX
    if ([string]::IsNullOrWhiteSpace($name) -or !$prefix) { return }
    if ($prefix -cnotmatch '\A(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){2}\z') {
        throw 'EMBER_VPN_PREFIX 需要以点分隔的三个 IPv4 数字段。'
    }
    foreach ($part in $prefix.Split('.')) {
        if ([int]$part -gt 255) { throw 'IPv4 字段不能超过 255。' }
    }
    foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($adapter.Name -ceq $name -and $adapter.OperationalStatus -eq 'Up') {
            foreach ($item in $adapter.GetIPProperties().UnicastAddresses) {
                if ($item.Address.AddressFamily -eq [Net.Sockets.AddressFamily]::InterNetwork -and
                    $item.Address.IPAddressToString.StartsWith("$prefix.", [StringComparison]::Ordinal)) {
                    return $item.Address.IPAddressToString
                }
            }
        }
    }
}

function Connect-PilotVpn {
    if (Get-PilotVpnAddress) { return }
    if ([string]::IsNullOrWhiteSpace($env:EMBER_VPN_ADAPTER) -or !$env:EMBER_VPN_PREFIX -or
        !(Test-Path -LiteralPath "$vpnTools\vpn.ps1" -PathType Leaf)) {
        throw '请检查站点地址和证书并连接团队网络。使用专用 VPN 工具时请先按 docs/campus.md 配置。'
    }
    Write-Host '请在 Windows 提示中确认建立 VPN。使用期间请保留 VPN 窗口，结束时在该窗口按 Ctrl+C。'
    $vpn = Start-Process -FilePath (Get-Process -Id $PID).Path -Verb RunAs -PassThru `
        -ArgumentList "-NoProfile -File `"$vpnTools\vpn.ps1`""
    for ($i=0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        if ($vpn.HasExited) { throw 'VPN 未能建立，请检查网络连接状态。' }
        if (Get-PilotVpnAddress) { Start-Sleep -Seconds 4; return }
    }
    throw 'VPN 连接超时。'
}

if ($SetPassword) {
    # Operator-only action. Never read an existing pilot password or send it to this PC.
    $admin = Get-Content -Raw -LiteralPath "$connection\admin.json" | ConvertFrom-Json
    if ($admin.hostIp -notmatch '^[0-9.]+$' -or $admin.hostName -notmatch '^[a-z0-9-]+$' -or
        $admin.user -notmatch '^[a-z0-9-]+$' -or [int]$admin.port -lt 1 -or [int]$admin.port -gt 65535) { throw '运维配置无效。' }
    if (!$Account) {
        Write-Host '请输入校内试用账号或原模拟账号。更新后该账号所有旧登录和助手令牌失效。'
        $Account = Read-Host '请输入账号'
    }
    # Only a single ASCII identifier can enter the SSH command. The host checks the exact roster.
    if ($Account -cnotmatch '\A[a-z][a-z0-9_-]{0,63}\z') { throw '账号格式无效。' }
    Connect-PilotVpn
    $source = Get-PilotVpnAddress
    if (!$source) { throw '找不到已配置的专用 VPN 地址。' }
    $env:SSH_ASKPASS = "$vpnTools\ask.exe"
    $env:SSH_ASKPASS_REQUIRE = 'force'
    $env:DISPLAY = 'localhost:0'
    $target = "$($admin.user)@$($admin.hostIp)"
    $opts = @('-T','-F','none','-b',$source,'-p',[string]$admin.port,
        '-o','ConnectTimeout=10','-o','PreferredAuthentications=password','-o','NumberOfPasswordPrompts=1',
        '-o','StrictHostKeyChecking=yes','-o',"UserKnownHostsFile=$vpnTools\known_hosts",
        '-o','GlobalKnownHostsFile=none','-o','HostKeyAlgorithms=ssh-ed25519')
    $remote = 'test "$(hostname)" = ' + $admin.hostName + ' && cd /opt/ember-demo/app && ' +
        "umask 027 && sudo -k -S -p '' -u demo-api -g demo-seal .venv/bin/python -B -m tools.pilot_password $Account --stdin"
    try {
        if (!$NewPassword) {
            $NewPassword = Read-Host "为 $Account 设置新密码（12 至 256 位）" -AsSecureString
            $confirm = Read-Host '再输入一次' -AsSecureString
            if ((ConvertFrom-SecureString $NewPassword -AsPlainText) -cne (ConvertFrom-SecureString $confirm -AsPlainText)) {
                throw '两次输入不一致。'
            }
        }
        if ($NewPassword.Length -lt 12 -or $NewPassword.Length -gt 256) { throw '密码长度不符。' }
        # SSH handles its own login via ASKPASS. The two stdin lines go to sudo and the setter.
        & {
            & "$vpnTools\ask.exe" "$target's password:"
            if ($LASTEXITCODE -ne 0) { throw '运维认证未就绪。' }
            ConvertFrom-SecureString $NewPassword -AsPlainText | ConvertTo-Json -Compress
        } | & "$env:WINDIR\System32\OpenSSH\ssh.exe" @opts $target $remote
        if ($LASTEXITCODE -ne 0) { throw '未能设置校内账号，请检查认证、试用组清单和试点状态。' }
    } finally {
        if ($confirm) { $confirm.Dispose() }
        $NewPassword = $null
    }
    return
}

if (!(Get-Command uv -ErrorAction SilentlyContinue)) { throw '请先安装 uv。' }
if ($Dsh -and (!(Get-Command pnpm -ErrorAction SilentlyContinue) -or
    !(Test-Path -LiteralPath "$env:LOCALAPPDATA\Programs\DeepSeek Harness\DeepSeek Harness.exe"))) {
    throw '个人入口需要 Windows 版 DeepSeek Harness 和 pnpm。只浏览课题组可用 campus.cmd。'
}
$bridgeArgs = @('run','--locked','python','-m','tools.campus_bridge','--server',$server,'--ca',$cert)
& uv @bridgeArgs --check 2>$null
if ($LASTEXITCODE -ne 0) {
    Connect-PilotVpn
    & uv @bridgeArgs --check
    if ($LASTEXITCODE -ne 0) { throw '校内地址或证书校验失败。' }
}
if ($Check) { return }
Write-Host '校内服务器 · 合成数据试点。首次使用请在运维电脑通过 campus-account.cmd 为所需账号设密。'
if ($Dsh) { $bridgeArgs += '--dsh' }
elseif (!$NoBrowser) { $bridgeArgs += '--open' }
& uv @bridgeArgs
exit $LASTEXITCODE
