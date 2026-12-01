@echo off
setlocal
pushd "%~dp0"
if not "%~2"=="" (
    echo Usage: run.cmd ["resume file or input folder"] 1>&2
    popd
    exit /b 2
)
set "RESUME_PYTHON=%LOCALAPPDATA%\Coforge\ResumeStudio\venv\Scripts\python.exe"
set "PYTHONDONTWRITEBYTECODE=1"
if not exist "%RESUME_PYTHON%" (
    echo Python environment missing. Follow the setup steps in README.md. 1>&2
    popd
    exit /b 1
)
if "%~1"=="" (
    "%RESUME_PYTHON%" -m resume_automation.studio serve --host 127.0.0.1
) else (
    "%RESUME_PYTHON%" -m resume_automation --approve-all --inputs "%~1"
)
set "EXIT_CODE=%ERRORLEVEL%"
popd
exit /b %EXIT_CODE%
