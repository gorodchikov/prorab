@echo off
rem Prorab local board: stop the running server and start it again (after server.py was updated).
rem Arguments are passed to start-pult.cmd (for example: restart-pult.cmd --lan or --port 8799).
rem The board on the same port is stopped: without --port that is 8787.
rem Run it in a normal window or by double-click (see the note in start-pult.cmd).
setlocal
set "HERE=%~dp0"
cd /d "%HERE%"
set "PORT=8787"
:scan
if "%~1"=="" goto check
if /i "%~1"=="--port" set "PORT=%~2"
shift
goto scan
:check
if "%PORT%"=="" goto badport
for /f "delims=0123456789" %%X in ("%PORT%") do goto badport
curl -s -X POST -H "X-Pult: 1" http://127.0.0.1:%PORT%/api/shutdown >nul 2>nul
ping -n 3 127.0.0.1 >nul
call "%HERE%start-pult.cmd" quiet %*
set "TRIES=0"
:wait
ping -n 3 127.0.0.1 >nul
curl -s -f -o nul --max-time 3 http://127.0.0.1:%PORT%/
if not errorlevel 1 goto ok
set /a TRIES+=1
if %TRIES% LSS 3 goto wait
echo Board did NOT start on port %PORT%. Check the arguments; the log is server.log next to server.py.
pause
exit /b 1
:ok
echo Board restarted: http://localhost:%PORT%/
ping -n 4 127.0.0.1 >nul
endlocal
exit /b 0
:badport
echo --port needs a number, for example: restart-pult.cmd --port 8799
exit /b 1
