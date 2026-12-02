# ShieldOrder · Render Free-Tier Keep-Alive Script (YC AI Demo Night)
# Run this at 4:45 PM PST on Dec 4, 2026 so https://shieldorder-b2b-portal.onrender.com
# stays hot in memory (zero 45-second cold starts during 5:00 PM - 8:30 PM PST).

$url = "https://shieldorder-b2b-portal.onrender.com/api/v1/market/real-cases"
Write-Host "=== ShieldOrder Render Keep-Alive Active ===" -ForegroundColor Cyan
Write-Host "Target: $url"
Write-Host "Pinging every 4 minutes. Press Ctrl+C to stop.`n"

while ($true) {
    $ts = Get-Date -Format "HH:mm:ss"
    try {
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $resp = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 60
        $sw.Stop()
        Write-Host "[$ts] OK HTTP $($resp.StatusCode) · Response in $($sw.ElapsedMilliseconds) ms" -ForegroundColor Green
    } catch {
        Write-Host "[$ts] WARN Ping failed: $($_.Exception.Message)" -ForegroundColor Yellow
    }
    Start-Sleep -Seconds 240
}
