param(
    [Parameter(Mandatory = $true)][string]$App,
    [Parameter(Mandatory = $true)][ValidateRange(1024, 65535)][int]$RelayPort,
    [switch]$Install
)

$ErrorActionPreference = 'Stop'
$exe = Get-Item -LiteralPath $App
if ($exe.Name -ine 'Claude.exe' -or $exe.PSIsContainer -or
    $exe.Directory.Name -notmatch '^(Claude|app-[\d.]+)$') {
    throw 'Choose Claude.exe inside its own Claude or app-version installation folder.'
}
if ($exe.FullName -match '\\WindowsApps\\') {
    throw 'Microsoft Store / MSIX installations are not supported by this launcher.'
}
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
if ($profiles.Count -ne 3 -or @($profiles | Where-Object { $_.Enabled -ne 'True' }).Count -ne 0 -or
    (Get-Service BFE).Status -ne 'Running' -or (Get-Service MpsSvc).Status -ne 'Running') {
    throw 'Windows Defender Firewall must be enabled on all profiles.'
}

$outside = @('0.0.0.0-127.0.0.0', '127.0.0.2-255.255.255.255', '::/0')
$otherPorts = @("1-$($RelayPort - 1)")
if ($RelayPort -lt 65535) { $otherPorts += "$($RelayPort + 1)-65535" }
$specs = @(
    @{ Label = 'outside'; Protocol = 'Any'; Address = $outside; Port = @('Any') },
    @{ Label = 'tcp-other'; Protocol = 'TCP'; Address = @('127.0.0.1'); Port = $otherPorts },
    @{ Label = 'udp-loopback'; Protocol = 'UDP'; Address = @('127.0.0.1'); Port = @('Any') }
)

$programs = @(Get-ChildItem -LiteralPath $exe.DirectoryName -Filter '*.exe' -Recurse -File)
if ($programs.Count -eq 0 -or $programs.Count -gt 60) { throw 'Unexpected contents of Claude installation folder.' }
$rules = @(Get-NetFirewallRule -PolicyStore ActiveStore -Name 'ClaudeRouteCheck-*' -ErrorAction SilentlyContinue)
foreach ($program in $programs) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($program.FullName.ToLowerInvariant())
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $hash = [BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-', '') }
    finally { $hasher.Dispose() }
    foreach ($spec in $specs) {
        $name = "ClaudeRouteCheck-$hash-$($spec.Label)"
        $rule = @($rules | Where-Object Name -eq $name)
        if ($Install -and $rule.Count -eq 0) {
            New-NetFirewallRule -Name $name -DisplayName "Claude RouteCheck $($spec.Label)" `
                -Enabled True -Direction Outbound -Action Block -Profile Any `
                -Program $program.FullName -Protocol $spec.Protocol `
                -RemoteAddress $spec.Address -RemotePort $spec.Port | Out-Null
            $rule = @(Get-NetFirewallRule -PolicyStore ActiveStore -Name $name -ErrorAction SilentlyContinue)
        }
        if ($rule.Count -ne 1 -or $rule[0].Enabled -ne 'True' -or $rule[0].Direction -ne 'Outbound' -or
            $rule[0].Action -ne 'Block' -or $rule[0].Profile -ne 'Any' -or
            $rule[0].PrimaryStatus -ne 'OK') {
            throw 'A required Claude RouteCheck firewall rule is missing or inactive.'
        }
        $appFilter = $rule | Get-NetFirewallApplicationFilter
        $ports = $rule | Get-NetFirewallPortFilter
        $addresses = $rule | Get-NetFirewallAddressFilter
        $service = $rule | Get-NetFirewallServiceFilter
        $interface = $rule | Get-NetFirewallInterfaceFilter
        $interfaceType = $rule | Get-NetFirewallInterfaceTypeFilter
        if ($appFilter.Program -ine $program.FullName -or $ports.Protocol -ne $spec.Protocol -or
            $ports.LocalPort -ne 'Any' -or $addresses.LocalAddress -ne 'Any' -or
            $service.Service -ne 'Any' -or $interface.InterfaceAlias -ne 'Any' -or
            $interfaceType.InterfaceType -ne 'Any' -or
            @(Compare-Object @($addresses.RemoteAddress) @($spec.Address)).Count -ne 0 -or
            @(Compare-Object @($ports.RemotePort) @($spec.Port)).Count -ne 0) {
            throw 'An existing firewall rule differs from the requested protection.'
        }
    }
}
