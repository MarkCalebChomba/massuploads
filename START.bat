@echo off
title Oda Pap Product Manager
color 0A

echo.
echo ============================================================
echo           ODA PAP - PRODUCT MANAGER
echo ============================================================
echo.

:: Kill any processes using our ports
echo Clearing ports 8500 and 8501...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8500" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a 2>nul
)
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8501" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a 2>nul
)

:: Also kill any Python processes to be safe
taskkill /F /IM python.exe 2>nul
taskkill /F /IM pythonw.exe 2>nul

:: Wait for ports to clear
timeout /t 2 /nobreak >nul

echo.
echo Starting services...
echo.

:: Start Dashboard (port 8500)
echo [1/2] Starting Dashboard on http://localhost:8500 ...
start "Dashboard" /min cmd /c "cd /d %~dp0 && python dashboard.py"

:: Wait for dashboard to start
timeout /t 4 /nobreak >nul

:: Start Image Selector (port 8501)
echo [2/2] Starting Image Selector on http://localhost:8501 ...
start "ImageSelector" /min cmd /c "cd /d %~dp0 && python image_selector.py"

:: Wait for image selector to start
timeout /t 3 /nobreak >nul

echo.
echo ============================================================
echo   READY!
echo ============================================================
echo.
echo   Dashboard:       http://localhost:8500
echo   Image Selector:  http://localhost:8501
echo.
echo   Opening Dashboard in browser...
echo ============================================================
echo.

:: Open browser
start http://localhost:8500/products

echo.
echo Press any key to STOP all services and exit...
pause >nul

:: Cleanup - kill by window title
taskkill /F /FI "WINDOWTITLE eq Dashboard*" 2>nul
taskkill /F /FI "WINDOWTITLE eq ImageSelector*" 2>nul
taskkill /F /IM python.exe 2>nul

echo.
echo Services stopped. Goodbye!
timeout /t 2 >nul
