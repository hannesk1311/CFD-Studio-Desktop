@echo off
rem CFD Studio aktualisieren: neueste Version von GitHub holen.
rem Projekte (Ordner CFD_Studio_Projekte) und die Python-Umgebung bleiben erhalten.
setlocal
cd /d "%~dp0"
set "REPO=https://github.com/hannesk1311/cfd-studio-desktop.git"
set "BRANCH=main"

where git >nul 2>nul
if errorlevel 1 (
    echo Git wurde nicht gefunden. Bitte "Git for Windows" von git-scm.com installieren
    echo und danach diese Datei erneut starten.
    pause
    exit /b 1
)

if not exist ".git" (
    echo Erstes Aktualisieren: Ordner wird mit GitHub verbunden ...
    git init -q
    git remote add origin "%REPO%"
)

echo Neueste Version wird geladen ...
git fetch origin "%BRANCH%"
if errorlevel 1 (
    echo.
    echo Laden fehlgeschlagen. Internetverbindung pruefen.
    pause
    exit /b 1
)
git reset -q --hard FETCH_HEAD
echo.
git log -1 --format="Stand: %%cd  -  %%s" --date=format:"%%d.%%m.%%Y %%H:%%M"

if exist ".venv\Scripts\python.exe" (
    echo.
    echo Python-Pakete werden geprueft ...
    ".venv\Scripts\python.exe" -m pip install -q -r cfd_studio\requirements.txt
)
echo.
echo Fertig. CFD Studio wie gewohnt mit CFD_Studio_starten starten.
pause
