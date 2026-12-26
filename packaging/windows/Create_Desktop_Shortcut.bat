@echo off
setlocal EnableExtensions
set "ROOT=%~dp0"
set "TARGET=%ROOT%Launch_CarComputerScope.bat"
set "ICO=%ROOT%ui\assets\car-computer-scope.ico"
if not exist "%ICO%" set "ICO=%ROOT%car-computer-scope.ico"

if not exist "%TARGET%" (
  echo Launch_CarComputerScope.bat was not found next to this helper.
  echo Run Create_Desktop_Shortcut.bat from the unzipped CarComputerScope-win64 folder.
  pause
  exit /b 1
)
if not exist "%ICO%" (
  echo car-computer-scope.ico was not found.
  echo Expected ui\assets\car-computer-scope.ico in this folder.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%Create_Desktop_Shortcut.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Could not create the shortcut. You can still launch with Launch_CarComputerScope.bat.
  pause
)
exit /b %RC%
