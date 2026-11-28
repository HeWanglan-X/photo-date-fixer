@echo off
rem ============================================================
rem  Optional: install HEIC/HEIF support (iPhone photos)
rem  Needs network. Installs into the same Python used by the tool.
rem ============================================================
setlocal EnableExtensions
set "HERE=%~dp0"

if exist "%HERE%python.exe" (
  echo Using: %HERE%python.exe
  "%HERE%python.exe" -m pip install --upgrade pillow-heif
  goto :done
)

if defined PHOTO_DATE_PYTHON (
  echo Using: %PHOTO_DATE_PYTHON%
  "%PHOTO_DATE_PYTHON%" -m pip install --upgrade pillow-heif
  goto :done
)

where py >nul 2>nul
if not errorlevel 1 (
  echo Using: py -3
  py -3 -m pip install --upgrade pillow-heif
  goto :done
)

where python >nul 2>nul
if not errorlevel 1 (
  echo Using: python
  python -m pip install --upgrade pillow-heif
  goto :done
)

echo [ERROR] No Python found.
pause
exit /b 1

:done
echo.
echo Done. Try scanning a HEIC album again.
pause
