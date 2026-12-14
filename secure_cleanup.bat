@echo off
setlocal EnableExtensions
title Security cleanup: browser profile + credit feature
REM ---------------------------------------------------------------------------------
REM What this does (nothing is deleted; nothing is pushed):
REM  1. kalshi-ai-trader: stops git tracking the Chrome profile folder chrome_temp2
REM     (the files stay on disk, now ignored) and commits that change.
REM  2. ShadowTraderAi: same, plus stops tracking the two users.db files.
REM  3. Moves the credit feature out of the trading app into C:\Users\Vill3\CreditVault:
REM     the Experian / Credit Karma browser sessions, credit_reports.db, the debug
REM     screenshot, backend\services\credit_*.py, experian_live_sync.py and
REM     backend\routes\credit_routes.py. The app already has the credit routes switched
REM     off, so nothing in the running app uses these files.
REM Safe to run with the app running. Safe to run twice.
REM ---------------------------------------------------------------------------------

set "APP=%~dp0"
if "%APP:~-1%"=="\" set "APP=%APP:~0,-1%"
set "SHADOW=C:\Users\Vill3\Desktop\ShadowTraderAi"
set "VAULT=C:\Users\Vill3\CreditVault"

where git >nul 2>nul
if errorlevel 1 (
    echo [ERROR] git was not found. Install Git for Windows or run this from a Git Bash/terminal where git works.
    pause
    exit /b 1
)

echo.
echo === 1/3  kalshi-ai-trader: stop tracking chrome_temp2 ===
call :untrack "%APP%" "chrome_temp2"
if errorlevel 1 goto :fail

echo.
echo === 2/3  ShadowTraderAi: stop tracking chrome_temp2 and users.db ===
if exist "%SHADOW%\.git" (
    call :untrack "%SHADOW%" "chrome_temp2 users.db data/users.db"
    if errorlevel 1 goto :fail
) else (
    echo ShadowTraderAi not found at %SHADOW% - skipped.
)

echo.
echo === 3/3  Move the credit feature to %VAULT% ===
if not exist "%VAULT%\data" mkdir "%VAULT%\data"
if not exist "%VAULT%\code\services" mkdir "%VAULT%\code\services"
if not exist "%VAULT%\code\routes" mkdir "%VAULT%\code\routes"

if exist "%APP%\backend\data\browser_profiles" (
    robocopy "%APP%\backend\data\browser_profiles" "%VAULT%\data\browser_profiles" /E /MOVE /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
    if errorlevel 8 (
        echo [ERROR] Could not move browser_profiles. Close any Chrome window opened by the credit sync and run again.
        goto :fail
    )
    if exist "%APP%\backend\data\browser_profiles" rmdir "%APP%\backend\data\browser_profiles" 2>nul
    echo Moved browser_profiles
)
for %%F in (credit_reports.db experian_sync_debug.png) do (
    if exist "%APP%\backend\data\%%F" move /Y "%APP%\backend\data\%%F" "%VAULT%\data\" >nul && echo Moved %%F
)
for %%F in (credit_advanced_features.py credit_dispute_templates.py credit_live_sync.py credit_service.py experian_live_sync.py) do (
    if exist "%APP%\backend\services\%%F" move /Y "%APP%\backend\services\%%F" "%VAULT%\code\services\" >nul && echo Moved services\%%F
)
if exist "%APP%\backend\routes\credit_routes.py" move /Y "%APP%\backend\routes\credit_routes.py" "%VAULT%\code\routes\" >nul && echo Moved routes\credit_routes.py

echo.
echo ================================================================
echo  Done. Nothing was pushed. Two commits were made locally (one per repo).
echo  Push them when you are ready. Your Chrome profile is still in the
echo  repos' HISTORY on GitHub if it was pushed before - see the chat for
echo  how to check and purge that.
echo ================================================================
pause
exit /b 0

:untrack
REM %1 = repo folder, %2 = space-separated paths to stop tracking
pushd "%~1" || exit /b 1
git diff --cached --quiet
if errorlevel 1 (
    echo [STOPPED] %~1 already has staged changes. Commit or unstage them first, then run this again.
    popd
    exit /b 1
)
for %%P in (%~2) do git rm -r --cached --quiet --ignore-unmatch "%%P"
git add .gitignore
git diff --cached --quiet
if errorlevel 1 (
    git commit -q -m "Stop tracking browser profile and local databases; ignore credit data"
    if errorlevel 1 ( popd & exit /b 1 )
    echo Committed on branch:
    git rev-parse --abbrev-ref HEAD
) else (
    echo Nothing to change - already clean.
)
popd
exit /b 0

:fail
echo.
echo Cleanup stopped - see the message above. Nothing after that step was changed.
pause
exit /b 1
