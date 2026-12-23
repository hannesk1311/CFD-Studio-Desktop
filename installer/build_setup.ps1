# CFD Studio: Setup.exe bauen (Windows, PowerShell 5+).
# Ablauf: eingebettetes Python 3.12 laden, alle Pakete hineininstallieren, Programm dazukopieren,
# mit Inno Setup zu einer Setup.exe packen. Läuft auf GitHub Actions (windows-latest) oder lokal.
#   powershell -ExecutionPolicy Bypass -File installer\build_setup.ps1
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$PyVersion = "3.12.10"
$Root = Split-Path -Parent $PSScriptRoot
$Build = Join-Path $Root "build\app"
$Py = Join-Path $Build "python"

if (Test-Path (Join-Path $Root "build")) { Remove-Item -Recurse -Force (Join-Path $Root "build") }
New-Item -ItemType Directory -Force -Path $Py | Out-Null

Write-Host "Python $PyVersion (eingebettet) laden ..."
$zip = Join-Path $env:TEMP "python-embed.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip" -OutFile $zip
Expand-Archive $zip -DestinationPath $Py -Force

# Suchpfad: Standardbibliothek, Programmordner (eine Ebene höher), site-packages aktivieren
$pth = Get-ChildItem $Py -Filter "python3*._pth" | Select-Object -First 1
$stdzip = (Get-ChildItem $Py -Filter "python3*.zip" | Select-Object -First 1).Name
Set-Content -Path $pth.FullName -Encoding ascii -Value @($stdzip, ".", "..", "Lib\site-packages", "import site")

Write-Host "pip einrichten ..."
Invoke-WebRequest "https://bootstrap.pypa.io/get-pip.py" -OutFile (Join-Path $env:TEMP "get-pip.py")
& "$Py\python.exe" (Join-Path $env:TEMP "get-pip.py") --no-warn-script-location
if ($LASTEXITCODE -ne 0) { throw "get-pip fehlgeschlagen" }

Write-Host "Pakete installieren ..."
& "$Py\python.exe" -m pip install --no-warn-script-location -r (Join-Path $Root "cfd_studio\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install fehlgeschlagen" }

Write-Host "Programm kopieren ..."
$dst = Join-Path $Build "cfd_studio"
robocopy (Join-Path $Root "cfd_studio") $dst /E /XD __pycache__ projects .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Kopieren fehlgeschlagen" }
Copy-Item (Join-Path $Root "README.md") $Build
Copy-Item (Join-Path $Root "LICENSE") (Join-Path $Build "LICENSE.txt")
Copy-Item (Join-Path $Root "THIRD_PARTY_NOTICES.md") $Build
# Genaue Paketversionen beilegen (Lizenztexte liegen je Paket unter python\Lib\site-packages\*.dist-info)
& "$Py\python.exe" -m pip freeze | Set-Content -Encoding utf8 (Join-Path $Build "PAKETVERSIONEN.txt")
if ($LASTEXITCODE -ne 0) { throw "pip freeze fehlgeschlagen" }

# Version: Programmversion + Datum + Git-Stand
$ver = & "$Py\python.exe" -c "from cfd_studio.app.config import APP_VERSION; print(APP_VERSION)"
$sha = (git -C $Root rev-parse --short HEAD) 2>$null
$stamp = Get-Date -Format "yyyyMMdd"
$full = "$ver.$stamp"
Set-Content -Path (Join-Path $dst "BUILD.txt") -Encoding utf8 -Value "Version $full`nStand $sha`nGebaut $(Get-Date -Format 'dd.MM.yyyy HH:mm')"

Write-Host "Anleitung und KI-Hilfe-Prompt beilegen ..."
Copy-Item (Join-Path $PSScriptRoot "ANLEITUNG.txt") $Build
Copy-Item (Join-Path $PSScriptRoot "wsl\WSL_Speicher_einstellen.bat") $Build
$env:PYTHONIOENCODING = "utf-8"
$prompt = & "$Py\python.exe" -m cfd_studio.core.ai_help
if ($LASTEXITCODE -ne 0) { throw "KI-Prompt konnte nicht erzeugt werden" }
$utf8bom = New-Object System.Text.UTF8Encoding $true
[System.IO.File]::WriteAllText((Join-Path $Build "KI_Hilfe_Prompt.txt"), ($prompt -join "`r`n"), $utf8bom)

Write-Host "Probestart (Import aller Programmteile) ..."
$env:QT_QPA_PLATFORM = "offscreen"
& "$Py\python.exe" -c "import cfd_studio.ui.main_window, pyvista, vtk, PySide6, scipy, pyamg, reportlab, openpyxl; print('Import ok')"
if ($LASTEXITCODE -ne 0) { throw "Probestart fehlgeschlagen" }
Remove-Item Env:\QT_QPA_PLATFORM

Write-Host "Setup.exe bauen ..."
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    choco install innosetup -y --no-progress | Out-Null
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
}
& $iscc "/DMyAppVersion=$full" (Join-Path $PSScriptRoot "cfd_studio.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup fehlgeschlagen" }
# Anleitung und Prompt auch neben die Setup.exe (Download enthält alle drei Dateien)
Copy-Item (Join-Path $Build "ANLEITUNG.txt") (Join-Path $PSScriptRoot "Output")
Copy-Item (Join-Path $Build "KI_Hilfe_Prompt.txt") (Join-Path $PSScriptRoot "Output")
Get-ChildItem (Join-Path $PSScriptRoot "Output") | ForEach-Object { Write-Host "Fertig: $($_.FullName) ($([math]::Round($_.Length / 1MB)) MB)" }
