@echo off
title ShieldOrder - Instant Public HTTPS Demo Tunnel (No Cold Start)
echo ============================================================================
echo   ShieldOrder · Instant Public HTTPS Tunnel (for SF Networking & Mobile)
echo ============================================================================
echo.
echo Make sure LAUNCH_SF_DEMO.bat is already running on http://127.0.0.1:8000!
echo This creates a live public HTTPS link (and QR code) directly to your
echo latest Atelier English MVP running on this laptop — zero Render cold start.
echo.
echo Press Ctrl+C when you are done to close the tunnel.
echo.
ssh -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R 80:127.0.0.1:8000 nokey@localhost.run
pause
