@echo off
title Python Docs Extractor Universal

if not exist venv\Scripts\python.exe (
    echo [ERROR] Virtual environment 'venv' not found in this directory.
    echo Please make sure you have created the virtual environment and installed the requirements.
    echo.
    pause
    exit /b 1
)

venv\Scripts\python.exe -m docextract.cli %*
echo.
echo ===================================================
pause
