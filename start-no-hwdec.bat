@echo off
rem Same as start.bat, but turns off GPU video decoding (for comparison tests)
call "%~dp0start.bat" --hwdec=no
