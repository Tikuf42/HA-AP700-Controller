<#
Capture Kessil AP700 traffic from the port mirror. Run it as Administrator.

  powershell -ExecutionPolicy Bypass -File tools\capture.ps1 [-Name session1] [-Adapter Ethernet] [-LampIps a,b] [-Unattended]

-Unattended: no typed labels; runs until docs\captures\raw\<name>.stop exists.

Uses Windows' built-in NetEventPacketCapture with the adapter in PROMISCUOUS mode.
pktmon can't enable promiscuous mode, so it never sees mirrored traffic between the phone and the lamps.
The capture is filtered to the lamp IPs.

While it runs, type a label for each action in the Kessil app (e.g. "angle 200 int 50") and press Enter.
Type q and press Enter to stop.
Output in docs/captures/raw/ (gitignored):
  <name>.etl           raw capture
  <name>.markers.tsv   your labels with timestamps
  <name>.frames.jsonl  one TCP packet with payload per line: time, src, dst, ports, payload hex
#>
param(
    [string]$Name = ("capture-" + (Get-Date -Format "yyyyMMdd-HHmmss")),
    [string]$Adapter = "Ethernet",
    [string[]]$LampIps,
    [switch]$Unattended
)

$ErrorActionPreference = "Stop"
if (-not $LampIps) {
    $local = Join-Path $PSScriptRoot "lamps.local.json"
    if (-not (Test-Path $local)) { Write-Host "Pass -LampIps or create tools\lamps.local.json (see tools\lamps.py)." -ForegroundColor Red; exit 1 }
    $LampIps = @((Get-Content $local -Raw | ConvertFrom-Json).PSObject.Properties.Value)
}
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Run this from an Administrator PowerShell." -ForegroundColor Red; exit 1
}

$outDir  = New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot "..\docs\captures\raw")
$etl     = Join-Path $outDir "$Name.etl"
$markers = Join-Path $outDir "$Name.markers.tsv"
$frames  = Join-Path $outDir "$Name.frames.jsonl"
$session = "ap700cap"

Get-NetEventSession -ErrorAction SilentlyContinue | Where-Object Name -eq $session | ForEach-Object {
    if ($_.SessionStatus -eq "Running") { Stop-NetEventSession -Name $session }
    Remove-NetEventSession -Name $session
}
New-NetEventSession -Name $session -LocalFilePath $etl -CaptureMode SaveToFile -MaxFileSize 512 | Out-Null
Add-NetEventPacketCaptureProvider -SessionName $session -IpAddresses $LampIps -TruncationLength 1514 | Out-Null
Add-NetEventNetworkAdapter -Name $Adapter -PromiscuousMode $true | Out-Null
Start-NetEventSession -Name $session
"time`tlabel" | Out-File -Encoding utf8 $markers
Write-Host "Capturing $($LampIps -join ', ') on $Adapter (promiscuous) -> $etl" -ForegroundColor Green
Write-Host "Type a label and press Enter for each app action. Type q to stop."

try {
    if ($Unattended) {
        # No typed labels: run until <name>.stop appears in the output folder (e.g. created by another process).
        $stop = Join-Path $outDir "$Name.stop"
        Write-Host "Unattended: create $stop to stop."
        while (-not (Test-Path $stop)) { Start-Sleep -Milliseconds 500 }
        Remove-Item $stop
    }
    while (-not $Unattended) {
        $label = Read-Host "label"
        if ($label -eq "q") { break }
        $ts = Get-Date -Format "yyyy-MM-ddTHH:mm:ss.fff"
        "$ts`t$label" | Out-File -Encoding utf8 -Append $markers
        Write-Host "  marked $ts  $label"
    }
} finally {
    Stop-NetEventSession -Name $session
    Remove-NetEventSession -Name $session
    & (Join-Path $PSScriptRoot "export_frames.ps1") -Etl $etl -Out $frames
    Write-Host "Markers: $markers"
}
