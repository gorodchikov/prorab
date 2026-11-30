@echo off
rem Prorab local board: starts the server in the background and opens the page.
rem   start-pult.cmd          - start + open http://localhost:8787/
rem   start-pult.cmd quiet    - start only (used by autostart)
rem   start-pult.cmd --lan    - also reachable from other computers on the local network
rem   start-pult.cmd --port N - another port (the page opens on it too)
rem   Other arguments (for example --outbox FOLDER) go to server.py as they are.
rem In cmd.exe type .\start-pult.cmd (cmd does not look in the current folder; PowerShell needs .\ too).
rem Run it in a normal window or by double-click: the background server keeps the output pipe
rem of the console open, so a caller that waits for the end of the output waits as long as the server lives.
rem Do not put a percent sign in the folder path.
setlocal
set "HERE=%~dp0"
cd /d "%HERE%"
set "OPEN=1"
set "ARGS="
set "PORT=8787"
:args
if "%~1"=="" goto run
if /i "%~1"=="quiet" goto a_quiet
if /i "%~1"=="--port" goto a_port
set "A=%~1"
rem A path that ends with a backslash (Tab-completion adds one) would escape the closing quote: double it.
if "%A:~-1%"=="\" set "A=%A%\"
set ARGS=%ARGS% "%A%"
shift
goto args
:a_quiet
set "OPEN="
shift
goto args
:a_port
if "%~2"=="" goto badport
for /f "delims=0123456789" %%X in ("%~2") do goto badport
set "PORT=%~2"
set ARGS=%ARGS% --port %~2
shift
shift
goto args
:badport
echo --port needs a number, for example: start-pult.cmd --port 8799
exit /b 1
:run
set "PY="
where pyw >nul 2>nul
if not errorlevel 1 set "PY=pyw -3"
if not defined PY (
  where pythonw >nul 2>nul
  if not errorlevel 1 set "PY=pythonw"
)
if not defined PY (
  echo Python 3 not found: neither pyw nor pythonw is on PATH.
  pause
  exit /b 1
)
start "" %PY% "%HERE%server.py" %ARGS%
if defined OPEN (
  ping -n 3 127.0.0.1 >nul
  start "" http://localhost:%PORT%/
)
endlocal
