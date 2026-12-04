@echo off
setlocal EnableExtensions

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo .venv not found. Running compile.bat first...
    call "%~dp0compile.bat"
    if errorlevel 1 exit /b 1
)

echo Starting RubricReview at http://127.0.0.1:8000 ...
start "" "http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
