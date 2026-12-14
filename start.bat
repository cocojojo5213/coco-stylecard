@echo off
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -c "import sys" >nul 2>nul && set "PY=python"
)
if not defined PY goto :nopython
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul || goto :nopython

if not exist ".venv\Scripts\python.exe" (
  echo [Coco StyleCard] Creating a virtual environment...
  %PY% -m venv .venv || goto :failed
)
fc /b requirements.txt .venv\requirements.installed >nul 2>nul || (
  echo [Coco StyleCard] Installing dependencies...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :failed
  copy /y requirements.txt .venv\requirements.installed >nul
)

".venv\Scripts\python.exe" -m stylecard serve --open
exit /b %errorlevel%

:nopython
echo [Coco StyleCard] Python 3.10 or newer is required: https://www.python.org/downloads/
pause
exit /b 1

:failed
echo [Coco StyleCard] Setup failed. See the messages above.
pause
exit /b 1
