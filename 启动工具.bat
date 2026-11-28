@echo off
rem ============================================================
rem  Photo Date Fixer - launcher
rem  Drag a .zip onto this file to open it directly.
rem  Finds a Python that has Pillow, then opens the GUI (no console).
rem ============================================================
setlocal EnableExtensions
set "HERE=%~dp0"
set "SCRIPT=%HERE%photo_date_tool.pyw"

if not exist "%SCRIPT%" (
  echo [ERROR] photo_date_tool.pyw not found next to this file.
  pause
  exit /b 1
)

rem 1) portable python that sits next to the tool
if exist "%HERE%pythonw.exe" (
  start "" "%HERE%pythonw.exe" "%SCRIPT%" %*
  exit /b 0
)

rem 2) explicit override:  set PHOTO_DATE_PYTHON=C:\path\to\pythonw.exe
if defined PHOTO_DATE_PYTHON (
  if exist "%PHOTO_DATE_PYTHON%" (
    start "" "%PHOTO_DATE_PYTHON%" "%SCRIPT%" %*
    exit /b 0
  )
)

rem 3) py launcher (pyw runs without a console window)
where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 "%SCRIPT%" %*
  exit /b 0
)

rem 4) pythonw on PATH
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%SCRIPT%" %*
  exit /b 0
)

rem 5) last resort: python (a console window will stay open)
where python >nul 2>nul
if not errorlevel 1 (
  start "" python "%SCRIPT%" %*
  exit /b 0
)

echo [ERROR] No Python found. Install Python 3.9+ with Pillow, then retry.
echo         https://www.python.org/downloads/
echo         Then run:  python -m pip install pillow
pause
exit /b 1
