@echo off
setlocal
title Meridian v5.1 - Live Demo Launcher (San Francisco)
cd /d "%~dp0backend"

echo ============================================================================
echo   Meridian v5.1 · Context-Aware Smart Limit Orders (Demo Launcher)
echo   Works 100%% locally + offline-safe (Zero Wi-Fi / Render cold-start risk)
echo ============================================================================
echo.

REM Check if Meridian is already running on port 8000
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 (
    echo [OK] Meridian is ALREADY live at http://127.0.0.1:8000
    echo Opening browser now...
    start "" "http://127.0.0.1:8000"
    echo.
    echo Tip: Press F11 in Chrome for full-screen stage demo mode!
    pause
    exit /b 0
)

echo [1/2] Starting deterministic Meridian engine (<1ms sidecar + Atelier UI)...
start "Meridian Engine" /min cmd /c "cd /d "%~dp0backend" && ".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000"

echo [2/2] Waiting for engine health check...
set /a tries=0
:wait_loop
set /a tries+=1
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/v1/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 goto ready
if %tries% GEQ 25 (
    echo [ERROR] Server did not respond in time. Check the minimized Meridian Engine window.
    pause
    exit /b 1
)
timeout /t 1 /nobreak >nul
goto wait_loop

:ready
echo.
echo [READY] Meridian is LIVE at http://127.0.0.1:8000
echo         OMS Swagger API at http://127.0.0.1:8000/docs
echo.
echo Opening Chrome/Browser... (Press F11 for clean stage full-screen)
start "" "http://127.0.0.1:8000"
echo.
echo Keep the minimized "Meridian Engine" terminal open during your demo.
pause
