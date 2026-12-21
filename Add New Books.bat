@echo off
REM Double-click to add newly scanned cookbooks to Home Master Chef.
REM Finds new PDFs in the library folder, shows the cost, and asks before reading anything.
cd /d "%~dp0"
title Home Master Chef - Add new books
".venv\Scripts\python.exe" -m hmc.ingest update
echo.
pause
