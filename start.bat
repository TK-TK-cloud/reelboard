@echo off
rem Reelboard launcher
rem The Python parts are kept in one shared place, so a new version starts right away.
rem To remove them, delete the folder %LOCALAPPDATA%\Reelboard
cd /d "%~dp0"
set "ENVDIR=%LOCALAPPDATA%\Reelboard\python-env"

if not exist "%ENVDIR%\Scripts\pythonw.exe" goto setup
fc /b "requirements.txt" "%ENVDIR%\requirements.txt" >nul 2>&1
if errorlevel 1 goto setup
goto run

:setup
echo Setting up the parts this app needs. This takes a few minutes (first time only)...
if not exist "%ENVDIR%\Scripts\python.exe" py -3 -m venv "%ENVDIR%" 2>nul
if not exist "%ENVDIR%\Scripts\python.exe" python -m venv "%ENVDIR%"
if not exist "%ENVDIR%\Scripts\python.exe" goto nopython
"%ENVDIR%\Scripts\python.exe" -m pip install --upgrade pip
"%ENVDIR%\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
copy /y "requirements.txt" "%ENVDIR%\requirements.txt" >nul

:run
start "" "%ENVDIR%\Scripts\pythonw.exe" main.py %*
exit /b 0

:nopython
echo.
echo Python was not found. Please see README.txt, step 1.
pause
exit /b 1

:failed
echo.
echo Install failed. Please check your internet connection and run start.bat again.
pause
exit /b 1
