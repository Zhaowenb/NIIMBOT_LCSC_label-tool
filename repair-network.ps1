[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
$ErrorActionPreference='Stop'
$b1Root=$PSScriptRoot
$b1Result=Join-Path $b1Root 'data/network-repair.json'
try {
    $b1Python=(Get-Command python -ErrorAction Stop).Source
    $b1PythonWindowless=Join-Path (Split-Path $b1Python) 'pythonw.exe'
    if(-not (Test-Path -LiteralPath $b1PythonWindowless)){throw 'pythonw.exe was not found'}
    $b1RuleName='NIIMBOT-B1-Local-Web-8765'
    $b1Rule=Get-NetFirewallRule -Name $b1RuleName -ErrorAction SilentlyContinue
    if($b1Rule){
        Set-NetFirewallRule -Name $b1RuleName -Enabled True -Direction Inbound -Action Allow -Profile Private -RemoteAddress LocalSubnet -Protocol TCP -LocalPort 8765 -Program $b1PythonWindowless | Out-Null
    } else {
        New-NetFirewallRule -Name $b1RuleName -DisplayName 'NIIMBOT B1 local label web tool' -Direction Inbound -Action Allow -Profile Private -RemoteAddress LocalSubnet -Protocol TCP -LocalPort 8765 -Program $b1PythonWindowless | Out-Null
    }
    @{ok=$true;port=8765;scope='Private network / LocalSubnet';program=$b1PythonWindowless}|ConvertTo-Json|Set-Content -LiteralPath $b1Result -Encoding UTF8
} catch {
    @{ok=$false;error=$_.Exception.Message}|ConvertTo-Json|Set-Content -LiteralPath $b1Result -Encoding UTF8
    exit 1
}
