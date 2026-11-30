@echo off
rem Prorab local board: start the server at every logon (Startup folder, no admin rights needed).
rem To remove autostart, delete the file shown below.
rem The Startup file is written in the console code page, so the path is stored in its short
rem (8.3) form. If this folder has non-Latin letters in its path and short names are switched
rem off on that drive, move the folder to a Latin-only path before installing.
rem Arguments (for example --port 8799) are stored in the Startup file and passed to start-pult.cmd.
setlocal
set "D=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
if not exist "%D%\" goto nostartup
set "S=%D%\prorab-pult.cmd"
if not exist "%S%" goto write
for %%A in ("%S%") do set "ATTR=%%~aA"
if /i "%ATTR:~0,1%"=="d" goto isdir
del /f /q "%S%" >nul 2>nul
if exist "%S%" goto failed
:write
> "%S%" echo @call "%~sdp0start-pult.cmd" quiet %*
if not exist "%S%" goto failed
findstr /c:"start-pult.cmd" "%S%" >nul
if errorlevel 1 goto failed
echo Autostart installed: %S%
pause
exit /b 0
:nostartup
echo Startup folder not found: %D%
echo Nothing installed.
pause
exit /b 1
:isdir
echo %S% is a folder, not a file. Remove or rename it and run this script again.
pause
exit /b 1
:failed
echo Could not write %S%
pause
exit /b 1
