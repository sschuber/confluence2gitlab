@echo off
REM Startet die GUI ohne Build (nach einmaligem build.bat bzw. pip install -r requirements.txt)
cd /d "%~dp0"
if exist .venv\Scripts\pythonw.exe (start "" .venv\Scripts\pythonw.exe app.py) else (start "" pythonw app.py)
