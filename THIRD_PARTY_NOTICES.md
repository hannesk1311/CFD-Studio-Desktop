# Komponenten Dritter

CFD Studio selbst steht unter GPL-3.0-or-later (siehe [LICENSE](LICENSE)). Die folgenden Komponenten haben eigene
Lizenzen. Der Quellcode in diesem Repository enthält sie nicht; `pip` lädt sie bei der Installation.

## In der Setup.exe enthalten

Die Setup.exe bringt Python und die Pakete aus `cfd_studio/requirements.txt` mit. Die genauen Versionen stehen im
Programmordner in `PAKETVERSIONEN.txt`, die mitgelieferten Lizenztexte unter `python\Lib\site-packages\*.dist-info`.

| Komponente | Lizenz (laut Paketangaben) | Quelle |
|---|---|---|
| Python | PSF License | https://www.python.org |
| gmsh | AGPL-3.0-or-later (Version 5) | https://gmsh.info |
| PySide6 / Qt | LGPL-3.0 oder GPL-2.0/3.0 | https://code.qt.io |
| VTK | BSD | https://vtk.org |
| PyVista, pyvistaqt | MIT | https://github.com/pyvista |
| cadquery-ocp | Apache-2.0; enthält OpenCASCADE (LGPL-2.1 mit Ausnahme) | https://github.com/CadQuery/ocp-build-system |
| NumPy, SciPy, pandas | BSD und kompatible | https://numpy.org, https://scipy.org, https://pandas.pydata.org |
| Matplotlib | Matplotlib License (PSF-basiert) | https://matplotlib.org |
| ReportLab | BSD | https://www.reportlab.com |
| PyAMG, openpyxl, pytest | MIT | https://pypi.org |
| py7zr | LGPL-2.1-or-later | https://github.com/miurahr/py7zr |
| Cantera | BSD-3-Clause | https://cantera.org |
| ImageIO, imageio-ffmpeg | BSD-2-Clause; imageio-ffmpeg liefert das Programm FFmpeg (GPL) mit | https://ffmpeg.org |

**Hinweis zu gmsh:** Nach Abschnitt 13 der GPLv3 darf CFD Studio mit AGPLv3-Code verbunden werden. Für das
Gesamtprogramm gilt dann zusätzlich die AGPL-Anforderung zur Nutzung über ein Netzwerk: Wer eine veränderte Fassung
über ein Netzwerk anbietet, muss den Nutzern den Quellcode zugänglich machen.

**Hinweis zur Kondensationsbibliothek:** `cfd_studio/solver/foam_lib/windows/` enthält eine fertig übersetzte Erweiterung
für OpenFOAM (GPL-3.0-or-later). Ihr Quelltext liegt daneben in `cfdsCondensation/`, das Übersetzungsskript in
`tools/kondensation_windows/`. Sie benutzt Teile der OpenFOAM-Quellen (© OpenCFD Ltd und OpenFOAM Foundation).

## Getrennt installiert

OpenFOAM für Windows (GPL-3.0-or-later) und Microsoft MPI (Lizenzbedingungen von Microsoft) sind nicht in der
Setup.exe enthalten. Das Setup lädt beide auf Wunsch als ein Paket von https://www.openfoam.com auf den PC des Nutzers;
die Lizenztexte liegen danach in dessen OpenFOAM-Ordner. OpenFOAM und CalculiX (GPL-2.0-or-later) für WSL2 installiert
der Nutzer selbst. CFD Studio startet sie als eigene Programme.

## Daten

- `cfd_studio/core/fluid_tables.json`: berechnet mit CoolProp 8.1.0 (MIT, https://coolprop.org) und Cantera
- `cfd_studio/core/solid_tables.json`, `gasket_tables.json`: einzelne Kennwerte, Quelle je Eintrag im Feld `source`.
  Produktnamen gehören den jeweiligen Herstellern. Die Werte sind teils geschätzt; maßgeblich ist das Datenblatt des
  Herstellers.
