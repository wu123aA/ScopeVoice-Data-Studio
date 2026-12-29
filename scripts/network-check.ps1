$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$config=Get-Content -LiteralPath 'scripts/lan.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$adapter=Get-NetIPAddress -AddressFamily IPv4 -IPAddress $config.bind -ErrorAction SilentlyContinue
if(-not $adapter){throw "IPv4 changed. Sync drafts at the previous origin first. Check IP, SAN and QR."}
$profile=Get-NetConnectionProfile -InterfaceIndex $adapter.InterfaceIndex
$network=Get-NetIPConfiguration -InterfaceIndex $adapter.InterfaceIndex
$prefix=$adapter.PrefixLength
if(-not $config.network.EndsWith("/$prefix")){throw "Network prefix changed. Recheck the permitted laboratory subnet."}
[pscustomobject]@{
  Interface=$adapter.InterfaceAlias; IPv4=$config.bind; Prefix=$prefix
  Gateway=$network.IPv4DefaultGateway.NextHop; DNS=($network.DNSServer.ServerAddresses -join ',')
  Profile=[string]$profile.NetworkCategory
  FirewallEnabled=(Get-NetFirewallProfile -Name $profile.NetworkCategory).Enabled
} | Format-List
$tcp=Get-NetTCPConnection -State Listen | Where-Object {$_.LocalPort -in 8768,$config.port}
$tcp | Format-Table LocalAddress,LocalPort,OwningProcess
$lan=$tcp | Where-Object {$_.LocalAddress -eq $config.bind -and $_.LocalPort -eq $config.port}
if(-not $lan){throw "LAN listener missing. Run start-lan.bat and recheck."}
$owned=(Get-Content -LiteralPath logs/lan-instance.json -Raw | ConvertFrom-Json).pid
if($lan.OwningProcess -ne $owned){throw "Listener does not belong to this project."}
$program=(Get-Process -Id $owned).Path
if($null -eq $program){throw "Cannot read listener program."}
Write-Output "LAN listener program: $program"
$ports=Get-NetTCPConnection -State Listen -OwningProcess $owned
if(@($ports).Count -ne 1){throw 'Additional TCP listener detected'}
$udp=Get-NetUDPEndpoint -OwningProcess $owned -ErrorAction SilentlyContinue
if($udp){throw "Unexpected UDP endpoint"}
if($tcp | Where-Object {$_.LocalPort -eq 8768 -and $_.LocalAddress -ne '127.0.0.1'}){throw "Check other listeners on port 8768"}
Write-Output 'Owned listener: single IPv4 TCP, no UDP. Firewall rules managed by this project:'
$rules=Get-NetFirewallRule -PolicyStore ActiveStore -Name 'ScopeVoice-Lab-Phone-*' -ErrorAction SilentlyContinue
if($rules){$rules | Format-Table Name,Action,Profile,Enabled}else{Write-Output 'None'}
Write-Output 'This check does not prove phone reachability. Never skip TLS warnings.'
