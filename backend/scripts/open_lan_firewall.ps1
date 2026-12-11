# Allow LAN access to the console (run elevated). Public profile stays blocked.
$ErrorActionPreference = "Stop"
$rules = @(
    @{ Name = "Qianchuan Console 5173"; Port = 5173 },
    @{ Name = "Qianchuan Console 8000"; Port = 8000 }
)
foreach ($item in $rules) {
    $existing = Get-NetFirewallRule -DisplayName $item.Name -ErrorAction SilentlyContinue
    if ($null -eq $existing) {
        New-NetFirewallRule -DisplayName $item.Name -Direction Inbound -Protocol TCP `
            -LocalPort $item.Port -Action Allow -Profile Private,Domain | Out-Null
    } else {
        Set-NetFirewallRule -DisplayName $item.Name -Enabled True -Action Allow `
            -Profile Private,Domain | Out-Null
    }
}
Get-NetFirewallRule -DisplayName "Qianchuan Console*" | Select-Object DisplayName,Enabled,Direction,Action,Profile | Format-Table -AutoSize
