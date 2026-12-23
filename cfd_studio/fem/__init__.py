"""Festigkeitsrechnung (FEM) mit CalculiX – thermische Spannungen nach der CFD-Rechnung.

Ablauf wie in SolidWorks: erst Strömung und Wärme (CFD), dann die Temperaturen der Festkörper
in die Festigkeitsrechnung übernehmen.

* ``mesh``: Tetraedernetz (C3D10) je Bauteil mit gmsh – Bauteile werden *nicht* verschmolzen,
  damit zwischen ihnen Verbindungen (verklebt) oder Kontakt mit Spiel möglich sind.
* ``deck``: CalculiX-Eingabedatei (Einheiten mm, N, MPa, °C).
* ``results``: Ergebnisse aus der ``.frd``-Datei (Verschiebung, Spannung, Kontakt).
* ``thermal``: Temperaturen aus einem CFD-Lauf auf die FEM-Knoten übertragen.
* ``workflow``: alles zusammen, mit Start von ``ccx`` über dasselbe Backend wie OpenFOAM (WSL).
"""
