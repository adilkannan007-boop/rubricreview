@echo off
setlocal EnableExtensions

cd /d "%~dp0"

echo [1/4] Checking Python virtual environment...
set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    set "SYS_PY="
    for %%P in (
        "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
        "python"
    ) do (
        if not defined SYS_PY (
            %%~P --version >nul 2>&1
            if not errorlevel 1 set "SYS_PY=%%~P"
        )
    )
    if not defined SYS_PY (
        echo ERROR: Python 3.11+ was not found. Install Python and retry.
        exit /b 1
    )
    echo Creating .venv using %SYS_PY%...
    "%SYS_PY%" -m venv .venv
    if errorlevel 1 exit /b 1
)

echo [2/4] Ensuring dependencies are installed...
"%VENV_PY%" -c "import fastapi, uvicorn, pdfplumber, docx, pandas, sklearn, pytest, httpx" >nul 2>&1
if errorlevel 1 (
    "%VENV_PY%" -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
) else (
    echo Dependencies already installed in .venv.
)

echo [3/4] Compiling Python bytecode (app and tests)...
"%VENV_PY%" -m compileall -q app tests
if errorlevel 1 exit /b 1

echo [4/4] Running pytest suite...
"%VENV_PY%" -m pytest -v
if errorlevel 1 exit /b 1

echo.
echo Build and verification succeeded!
echo Start the server with: run.bat
echo Or: .venv\Scripts\python.exe -m uvicorn app.main:app --reload
exit /b 0
