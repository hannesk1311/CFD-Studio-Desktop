@echo off
rem CFD Studio starten (Windows). Beim ersten Start wird die Python-Umgebung eingerichtet.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Erstinstallation: Python-Umgebung wird angelegt ...
    py -3.12 -m venv .venv 2>nul || py -m venv .venv 2>nul || python -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        echo.
        echo Python wurde nicht gefunden. Bitte Python 3.12 von python.org installieren
        echo und dabei "Add python.exe to PATH" ankreuzen. Danach diese Datei erneut starten.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r cfd_studio\requirements.txt
    if errorlevel 1 (
        echo.
        echo Installation der Pakete fehlgeschlagen. Internetverbindung pruefen und erneut starten.
        rmdir /s /q .venv
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -m cfd_studio.app.main %*
if errorlevel 1 (
    echo.
    echo CFD Studio wurde mit einem Fehler beendet. Die Meldung steht oben.
    pause
)
