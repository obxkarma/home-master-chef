@echo off
REM Double-click to open the Home Master Chef chat in your browser.
cd /d "%~dp0"
title Home Master Chef
".venv\Scripts\python.exe" -m streamlit run app.py
pause
