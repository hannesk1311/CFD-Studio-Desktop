@echo off
rem CFD Studio: WSL2 mehr Arbeitsspeicher geben (etwa 75 % des eingebauten RAM).
rem Legt %UserProfile%\.wslconfig an (eine vorhandene wird als .wslconfig.bak gesichert)
rem und startet WSL neu. Doppelklick genuegt, Administratorrechte sind nicht noetig.
setlocal
for /f "usebackq delims=" %%G in (`powershell -NoProfile -Command "[math]::Floor((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB*0.75)"`) do set GB=%%G
if "%GB%"=="" (
    echo Arbeitsspeicher konnte nicht ermittelt werden. Bitte wslconfig.txt von Hand verwenden.
    pause
    exit /b 1
)
if %GB% LSS 4 set GB=4
set "CFG=%UserProfile%\.wslconfig"
if exist "%CFG%" copy /y "%CFG%" "%CFG%.bak" >nul
(
    echo [wsl2]
    echo memory=%GB%GB
) > "%CFG%"
echo WSL bekommt jetzt %GB% GB Arbeitsspeicher. Datei: %CFG%
echo WSL wird neu gestartet ...
wsl --shutdown
echo.
echo Fertig. CFD Studio neu starten und unter Extras - Systempruefung pruefen.
pause
