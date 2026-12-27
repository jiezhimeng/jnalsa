@echo off
setlocal
cd /d "%~dp0"
if defined JIANGNAN_PYTHON goto launch
if exist "toolkit\python.exe" set "JIANGNAN_PYTHON=toolkit\python.exe"
if not defined JIANGNAN_PYTHON if exist ".runtime\Scripts\python.exe" set "JIANGNAN_PYTHON=.runtime\Scripts\python.exe"
if not defined JIANGNAN_PYTHON (
    echo Python runtime missing. See README.md.
    exit /b 1
)
:launch
"%JIANGNAN_PYTHON%" gui.py --host 127.0.0.1 %*
exit /b %errorlevel%
