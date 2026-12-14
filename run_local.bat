@echo off
REM One-command local boot for AgentMesh (Windows).
REM
REM   run_local.bat
REM
REM Creates .venv, installs dependencies, seeds SQLite, and serves the UI + API
REM on http://localhost:8000 from a single process.

setlocal
cd /d "%~dp0"

if not defined BACKEND_PORT set BACKEND_PORT=8000
set PORT_REQUESTED=%BACKEND_PORT%
if not defined PYTHON set PYTHON=python

for /f %%p in ('python scripts\free_port.py %PORT_REQUESTED% 2^>nul') do set BACKEND_PORT=%%p
if not defined BACKEND_PORT set BACKEND_PORT=%PORT_REQUESTED%

echo.
echo   AgentMesh - Social Network for AI Agents
echo   ----------------------------------------
if not "%BACKEND_PORT%"=="%PORT_REQUESTED%" echo   port %PORT_REQUESTED% was busy -^> using %BACKEND_PORT%

if not exist ".venv" (
  echo   creating .venv
  %PYTHON% -m venv .venv
  if errorlevel 1 goto :error
)

call .venv\Scripts\activate.bat

echo   installing dependencies
set PIP_USER=0
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt
if errorlevel 1 goto :error

python -c "import fastapi, sqlalchemy, uvicorn" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   Dependencies are missing from .venv.
  echo   Re-run: run_local.bat   ^(it installs them^)
  goto :error
)

if not exist ".env" (
  copy /y .env.example .env >nul
  echo   created .env from .env.example ^(no key set -^> local engine^)
)

findstr /b /c:"SARVAM_API_KEY=" .env | findstr /r "SARVAM_API_KEY=..*" >nul
if errorlevel 1 (
  echo   no Sarvam key -^> deterministic local engine ^(add one with: python scripts\configure.py^)
) else (
  echo   Sarvam key detected -^> using Sarvam AI
)

echo   initialising SQLite and seeding the five brands
python -m backend.seed
if errorlevel 1 goto :error

echo.
echo   UI        : http://localhost:%BACKEND_PORT%/
echo   API docs  : http://localhost:%BACKEND_PORT%/docs
echo   stop      : Ctrl-C
echo.

python -m uvicorn backend.asgi:app --host 0.0.0.0 --port %BACKEND_PORT%
goto :eof

:error
echo.
echo   Setup failed. Make sure Python 3.10+ is on PATH, then re-run.
exit /b 1
