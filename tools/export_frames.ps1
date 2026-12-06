<#
Export the TCP packets that carry a payload from a NetEventPacketCapture .etl to JSON lines.
  powershell -File tools\export_frames.ps1 -Etl x.etl -Out x.frames.jsonl [-Port 8899]
Each line: {"t": ISO time, "src": "ip:port", "dst": "ip:port", "seq": n, "hex": payload}
The mirror can deliver the same frame more than once, so duplicates (same time, src, seq, payload) are dropped.
#>
param([Parameter(Mandatory)][string]$Etl, [Parameter(Mandatory)][string]$Out, [int]$Port = 8899)

$seen = @{}
$lines = New-Object System.Collections.Generic.List[string]
foreach ($e in Get-WinEvent -Path $Etl -Oldest -ErrorAction SilentlyContinue) {
    if ($e.ProviderName -notmatch "PacketCapture") { continue }
    $frag = $e.Properties | Where-Object { $_.Value -is [byte[]] } | Select-Object -First 1
    if (-not $frag) { continue }
    $p = [byte[]]$frag.Value
    $o = 14
    if ($p.Length -ge 18 -and $p[12] -eq 0x81 -and $p[13] -eq 0x00) { $o = 18 }  # 802.1Q VLAN tag
    if ($p.Length -lt $o + 20 -or $p[$o - 2] -ne 0x08 -or $p[$o - 1] -ne 0x00) { continue }  # IPv4 only
    if ($p[$o + 9] -ne 6) { continue }  # TCP only
    $ihl = ($p[$o] -band 0x0F) * 4
    $totLen = $p[$o + 2] * 256 + $p[$o + 3]
    $t = $o + $ihl
    if ($p.Length -lt $t + 20) { continue }
    $sp = $p[$t] * 256 + $p[$t + 1]; $dp = $p[$t + 2] * 256 + $p[$t + 3]
    if ($sp -ne $Port -and $dp -ne $Port) { continue }
    $seq = [uint32]$p[$t + 4] * 16777216 + [uint32]$p[$t + 5] * 65536 + [uint32]$p[$t + 6] * 256 + $p[$t + 7]
    $doff = ($p[$t + 12] -shr 4) * 4
    $plStart = $t + $doff
    $plEnd = [Math]::Min($o + $totLen, $p.Length)
    if ($plEnd -le $plStart) { continue }  # no payload (SYN/ACK/FIN)
    $hex = -join ($p[$plStart..($plEnd - 1)] | ForEach-Object { $_.ToString("x2") })
    $src = "{0}:{1}" -f (($p[($o + 12)..($o + 15)]) -join "."), $sp
    $dst = "{0}:{1}" -f (($p[($o + 16)..($o + 19)]) -join "."), $dp
    $ts = $e.TimeCreated.ToString("yyyy-MM-ddTHH:mm:ss.ffffff")
    $key = "$src|$seq|$hex"
    if ($seen.ContainsKey($key)) { continue }
    $seen[$key] = 1
    $lines.Add(('{{"t":"{0}","src":"{1}","dst":"{2}","seq":{3},"hex":"{4}"}}' -f $ts, $src, $dst, $seq, $hex))
}
$lines | Out-File -Encoding utf8 $Out
Write-Host ("Exported {0} payload packets -> {1}" -f $lines.Count, $Out) -ForegroundColor Green
