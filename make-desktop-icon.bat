@echo off
rem Makes a "Reelboard" icon on the desktop that starts this version.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $here=(Get-Location).Path; $d=[Environment]::GetFolderPath('Desktop'); $p=Join-Path $d 'Reelboard.lnk'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut($p); $s.TargetPath=(Join-Path $here 'start.bat'); $s.WorkingDirectory=$here; $s.IconLocation=(Join-Path $here 'reelboard\assets\reelboard.ico'); $s.WindowStyle=7; $s.Save(); Write-Host ('Made: ' + $p)"
echo.
if errorlevel 1 (
  echo Could not make the desktop icon. Please send a photo of this window.
) else (
  echo Done. A "Reelboard" icon was made on the desktop.
)
echo.
echo Press any key to close this window.
pause >nul
