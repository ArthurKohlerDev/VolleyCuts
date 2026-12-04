@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Ambiente Python nao encontrado. Consulte a preparacao inicial no README.
  pause
  exit /b 1
)
start "VolleyCuts" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0scripts\launch_windows.py"
endlocal
