@echo off
setlocal

title AI Trading Analyzer v1.1.0

:: ============================================================
::  AI Trading Analyzer -- Launcher (v1.1.0)
::  WARNING: ANALYSIS ONLY -- NO AUTOMATED TRADING
::
::  Edit the paths below if you move the project folder.
::  Requires: Python 3.11 or 3.12  |  Node.js/npm on PATH
:: ============================================================

set ROOT=C:\Trade\trading-ai
set BACKEND=C:\Trade\trading-ai\backend
set FRONTEND=C:\Trade\trading-ai\frontend
set VENV=C:\Trade\trading-ai\.venv\Scripts\python.exe
set NPMEXE=npm.cmd

echo.
echo ============================================================
echo   AI Trading Analyzer v1.1.0 -- Indian Markets
echo   WARNING: ANALYSIS ONLY -- NO AUTOMATED TRADING
echo ============================================================
echo.

:: ---- Step 1: Python venv ------------------------------------
echo [1/5] Checking Python venv...
if not exist "%VENV%" goto :create_venv
"%VENV%" --version >nul 2>&1
if errorlevel 1 goto :create_venv
echo       venv OK.
goto :check_backend

:create_venv
echo       venv missing or unusable -- creating it now...
where uv.exe >nul 2>&1
if not errorlevel 1 goto :create_venv_uv
py -3.12 --version >nul 2>&1
if not errorlevel 1 goto :create_venv_312
py -3.11 --version >nul 2>&1
if not errorlevel 1 goto :create_venv_311
goto :err_venv

:create_venv_uv
uv.exe venv --seed --python 3.12 "%ROOT%\.venv"
if errorlevel 1 goto :create_venv_312
goto :venv_created

:create_venv_312
py -3.12 -m venv "%ROOT%\.venv"
if errorlevel 1 goto :err_venv
goto :venv_created

:create_venv_311
py -3.11 -m venv "%ROOT%\.venv"
if errorlevel 1 goto :err_venv

:venv_created
echo       venv created.
goto :check_backend

:err_venv
echo  ERROR: Python 3.11 or 3.12 is required. Install one and rerun this launcher.
pause
exit /b 1

:: ---- Step 2: Backend packages -------------------------------
:check_backend
echo.
echo [2/5] Checking backend packages...
"%VENV%" -c "import fastapi, uvicorn, sqlalchemy, pandas, pyarrow, xgboost, groq, httpx" 2>nul
if errorlevel 1 goto :install_backend
echo       Backend packages OK.
goto :check_frontend
where npm.cmd >nul 2>&1
if errorlevel 1 goto :err_npm

:install_backend
echo       Installing backend packages. First setup can take several minutes...
"%VENV%" -m pip install -r "%BACKEND%\requirements.txt"
if errorlevel 1 goto :err_backend
echo       Backend packages installed.
goto :check_frontend
where npm.cmd >nul 2>&1
if errorlevel 1 goto :err_npm

:err_backend
echo  ERROR: pip install failed. Check internet connection.
pause
exit /b 1

:: ---- Step 3: Frontend packages (includes lightweight-charts) -
:check_frontend
where npm.cmd >nul 2>&1
if errorlevel 1 goto :err_npm
echo.
echo [3/5] Checking frontend packages (lightweight-charts, recharts...)...
if exist "%FRONTEND%\node_modules\lightweight-charts" goto :frontend_ok
echo       Running npm install (includes lightweight-charts v4), please wait...
call "%NPMEXE%" install --prefix "%FRONTEND%"
if errorlevel 1 goto :err_npm
echo       Frontend packages installed.
goto :start_backend

:frontend_ok
echo       Frontend node_modules OK.
goto :start_backend

:err_npm
echo  ERROR: npm install failed.
pause
exit /b 1

:: ---- Step 4: Start backend ----------------------------------
:start_backend
echo.
echo [4/5] Starting backend on http://localhost:8000 ...
echo       (MarketDataBroadcaster will start polling Upstox on startup)
start "AI Analyzer - Backend" /D "%BACKEND%" cmd /k ""%VENV%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000"
timeout /t 5 /nobreak >nul

:: ---- Step 5: Start frontend ---------------------------------
echo.
echo [5/5] Starting frontend on http://localhost:5173 ...
echo       (Live charts use TradingView Lightweight Charts v4)
start "AI Analyzer - Frontend" /D "%FRONTEND%" cmd /k "call %NPMEXE% run dev"
timeout /t 8 /nobreak >nul

:: ---- Open browser -------------------------------------------
echo.
echo ============================================================
echo   Both services running!
echo.
echo   Backend API  :  http://localhost:8000
echo   API Docs     :  http://localhost:8000/docs
echo   Frontend     :  http://localhost:5173
echo.
echo   Live market status  :  http://localhost:8000/api/market/status
echo   SSE stream (NIFTY)  :  http://localhost:8000/api/stream/NIFTY?timeframe=5m
echo.
echo   WARNING: Analysis only -- no automated trading.
echo ============================================================
echo.
echo   Opening browser...
start "" "http://localhost:5173"
echo.
echo   Close the two terminal windows to stop the servers.
echo   Press any key to close this launcher.
echo.
pause >nul
