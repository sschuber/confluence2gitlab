@echo off
REM Baut dist\Confluence2GitLab.exe (eine einzelne Datei, keine Installation noetig)
REM Voraussetzung: Python 3.10+ von python.org (mit "py"-Launcher)
setlocal
cd /d "%~dp0"

if not exist .venv (
    py -3 -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
pip install -r requirements.txt pyinstaller pytest || goto :error

echo.
echo === Tests ===
python -m pytest -q tests || goto :error

echo.
echo === Build ===
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name Confluence2GitLab ^
  --icon assets\icon.ico ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --collect-all tkinterweb ^
  --collect-all tkinterweb_tkhtml ^
  --collect-all pygments ^
  --hidden-import keyring.backends.Windows ^
  app.py || goto :error

echo.
echo Fertig: dist\Confluence2GitLab.exe
goto :eof

:error
echo.
echo *** Build fehlgeschlagen ***
exit /b 1
