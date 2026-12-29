# Discovery only. No settings, routes or firewall rules are modified.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$profiles = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue)
$adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue)
$routes = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -AddressFamily IPv4 -ErrorAction SilentlyContinue)
$neighbors = @(Get-NetNeighbor -AddressFamily IPv4 -ErrorAction SilentlyContinue)
$dns = @(Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue)
$addresses = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred -ErrorAction SilentlyContinue)
$cards = foreach ($nic in $adapters) {
    $ix = $nic.ifIndex
    $net = $profiles | Where-Object InterfaceIndex -eq $ix | Select-Object -First 1
    $route = $routes | Where-Object InterfaceIndex -eq $ix | Sort-Object RouteMetric | Select-Object -First 1
    $servers = $dns | Where-Object InterfaceIndex -eq $ix | Select-Object -First 1
    $gateway = $neighbors | Where-Object { $_.InterfaceIndex -eq $ix -and $_.IPAddress -eq $route.NextHop } | Select-Object -First 1
    if ($nic.HardwareInterface -and -not $nic.Virtual -and $nic.Status -eq 'Up' -and $route.NextHop -and
        (!$gateway -or !$gateway.LinkLayerAddress -or $gateway.LinkLayerAddress -eq '00-00-00-00-00-00')) {
        try {
            $ping = [System.Net.NetworkInformation.Ping]::new()
            try { $null = $ping.Send([string]$route.NextHop, 600) } finally { $ping.Dispose() }
            $gateway = Get-NetNeighbor -AddressFamily IPv4 -InterfaceIndex $ix -IPAddress $route.NextHop -ErrorAction SilentlyContinue | Select-Object -First 1
        } catch {}
    }
    $ips = @($addresses | Where-Object { $_.InterfaceIndex -eq $ix -and -not $_.SkipAsSource })
    if (!$ips) { $ips = ,$null }
    foreach ($ip in $ips) {
        [pscustomobject]@{
            name = $nic.Name
            model = $nic.InterfaceDescription
            physical = [bool]($nic.HardwareInterface -and -not $nic.Virtual)
            online = [bool]($nic.Status -eq 'Up')
            guid = [string]$nic.InterfaceGuid
            category = [string]$net.NetworkCategory
            profile = [string]$net.Name
            gateway = [string]$route.NextHop
            gateway_mac = [string]$gateway.LinkLayerAddress
            metric = [int]$route.RouteMetric + [int]$route.InterfaceMetric
            ip = [string]$ip.IPAddress
            prefix = [int]$ip.PrefixLength
            dns = @($servers.ServerAddresses | Where-Object { $_ })
        }
    }
}
ConvertTo-Json -InputObject @($cards) -Depth 4 -Compress
