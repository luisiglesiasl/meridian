# Meridian · Render Free-Tier Keep-Alive Script
# Run this before a live demo so https://meridian-portal-8x1n.onrender.com
# stays warm in memory (zero 45-second cold starts).

$url = "https://meridian-portal-8x1n.onrender.com/api/v1/market/real-cases"
Write-Host "=== Meridian Render Keep-Alive Active ===" -ForegroundColor Cyan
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
