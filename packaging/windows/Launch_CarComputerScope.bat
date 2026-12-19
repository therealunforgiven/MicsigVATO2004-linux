@echo off
setlocal EnableExtensions
set "ROOT=%~dp0"
set "PATH=%ROOT%prefix\bin;%ROOT%python;%ROOT%python\Scripts;%PATH%"
set "SIGROK_FIRMWARE_DIR=%ROOT%firmware"
set "PYTHONHOME=%ROOT%python"
set "PYTHONPATH=%ROOT%ui;%ROOT%tools"

if exist "%ROOT%python\python.exe" (
  set "PY=%ROOT%python\python.exe"
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Python was not found. This package should include python\python.exe.
    echo If you are running from a source checkout, install Python 3 and:
    echo   pip install pyqt6 pyqtgraph numpy pyserial pyusb
    pause
    exit /b 1
  )
  set "PY=python"
  set "PYTHONHOME="
)

echo Starting Car ^& Computer Electric Diagnostic Oscilloscope...
"%PY%" "%ROOT%ui\main.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo The scope UI exited with code %RC%.
  pause
)
exit /b %RC%
