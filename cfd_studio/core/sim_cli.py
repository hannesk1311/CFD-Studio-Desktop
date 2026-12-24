"""CFD-Studio-Simulation aus dem Chat steuern – ein Schritt je Befehl.

Aufruf (aus dem Programmordner): python -m cfd_studio.core.sim_cli <befehl> …  (früher .claude/skills/…/sim.py)
  python sim.py teile    <step>                                  Bauteilnamen der STEP (schnell, ohne Zerlegung)
  python sim.py neu      <ordner> <step> [--symmetrie x-] [--deckel NAME ...] [--ignorieren NAME ...]
  python sim.py zeige    <ordner>                                Bauteile, Strömungsräume, Öffnungen, Setup
  python sim.py setup    <ordner> <aenderung.json>               Setup ändern (siehe SKILL.md), prüft das Ergebnis
  python sim.py netz     <ordner>                                CFD-Netz erzeugen
  python sim.py netzbilder <ordner>                              Netzbilder (PNG) in <ordner>/bilder
  python sim.py rechnen  <ordner> [--openfoam] [--iterationen N]
  python sim.py ergebnis <ordner> [lauf]                         Kennwerte des (letzten) Laufs
  python sim.py festigkeit <ordner> [lauf] [--element 6] [--ausschnitt z -200 -50] [--schweissen]
Lange Schritte (neu, netz, rechnen, festigkeit) im Hintergrund starten, Ausgabe in eine Logdatei.
"""
import argparse
import copy
import json
import sys
import time
from pathlib import Path

# Windows schreibt sonst in cp1252 und bricht bei „←“, „ε“ o. Ä. ab (UnicodeEncodeError),
# wenn die Ausgabe umgeleitet wird (Logdatei, lokale API). UTF-8 geht überall.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def project(folder: Path):
    from cfd_studio.core import cht_project as cp
    files = sorted(Path(folder).glob("*.cfdcht"))
    if not files:
        sys.exit(f"Kein Projekt in {folder} – zuerst: sim.py neu {folder} <step>")
    p = cp.load(files[0])
    if p.setup and int(p.setup.get("n_processes") or 1) > 1:          # z. B. Projekt von einem größeren Rechner
        from cfd_studio.core.resource_manager import physical_cores

        p.setup["n_processes"] = min(int(p.setup["n_processes"]), physical_cores())
    return p


def geometry(p):
    import cfd_studio.geometry.cht_geometry as cg
    return cg.ChtGeometry.load(p.geometry_dir())


def say_filter(line: str):
    line = line.rstrip()
    if "@@" in line:                                 # Stufenmeldung: Fortschritt/Restzeit der Oberfläche
        print(line[line.index("@@"):][:300], flush=True)
        return
    if (line.startswith("CFD Studio") and "@@" not in line) or any(w in line for w in ("Warnung", "Fehler", "Hinweis", "Durchlauf")):
        log(line[:300])


# ---------------------------------------------------------------- Schritte

def cmd_teile(a):
    from cfd_studio.geometry.cht_geometry import step_parts, LID_WORDS, PORT_WORDS
    names = step_parts(Path(a.step))
    if not names:
        print("Nur ein Körper oder keine Namen gefunden.")
    for n in names:
        tag = " ← Deckel" if any(w in n.lower() for w in LID_WORDS) else " ← Anschluss" if any(w in n.lower() for w in PORT_WORDS) else ""
        print(f"  {n}{tag}")
    print(f"{len(names)} Bauteilnamen. Deckel werden an „deckel“/„lid“ im Namen erkannt.")


def cmd_neu(a):
    from cfd_studio.core import cht_project as cp
    from cfd_studio.geometry.cht_geometry import analyze_assembly_process
    folder = Path(a.ordner)
    if a.symmetrie not in cp.SYMMETRY_CHOICES:
        sys.exit(f"Symmetrie unbekannt: {a.symmetrie}. Möglich: {', '.join(cp.SYMMETRY_CHOICES)}")
    p = cp.create(folder.parent, folder.name)
    p.symmetry = a.symmetrie
    p.lids = list(a.deckel or [])
    p.ignore = list(a.ignorieren or [])
    p.import_step(Path(a.step))
    p.save()
    t = time.time()
    geo = analyze_assembly_process(p.step_path(), p.geometry_dir(), symmetry=cp.SYMMETRY_CHOICES[p.symmetry][1],
                                   ignore=tuple(p.ignore), lids=tuple(p.lids), discs=tuple(p.discs),
                                   progress=lambda s: say_filter(s) if s.startswith("@@") else log(s[:200]),
                                   cancelled=lambda: False)
    from cfd_studio.solver.cht_case import default_setup
    p.setup = default_setup(geo).to_dict()
    p.save()
    log(f"ZERLEGT in {(time.time() - t) / 60:.1f} min: {len(geo.bodies)} Bauteile, {len(geo.fluids)} Strömungsräume")
    show(p, geo)


def show(p, geo):
    from cfd_studio.solver.cht_case import ChtSetup, material_label
    print(f"\nProjekt {p.path}\nSTEP: {p.step_file} | Symmetrie: {p.symmetry} | zusätzliche Deckel: {p.lids or '–'}"
          f" | ignoriert: {p.ignore or '–'}")
    print("\nBAUTEILE (Schlüssel, Name, Hüllquader mm, Volumen cm³):")
    for b in geo.bodies:
        bb = [round(v * 1000, 1) for v in b.bounds]
        print(f"  {b.key:8s} {b.name[:34]:34s} x {bb[0]}…{bb[3]}  y {bb[1]}…{bb[4]}  z {bb[2]}…{bb[5]}"
              f"  {b.volume * 1e6:.1f}" + ("" if b.point else "  (kein Innenpunkt – wird nicht vernetzt)"))
    print("\nSTRÖMUNGSRÄUME:")
    for f in geo.fluids:
        ops = ", ".join(f"{o.name} ({o.area * 1e4:.1f} cm²)" for o in f.openings)
        print(f"  {f.key}: Volumen {f.volume * 1e6:.0f} cm³ | Öffnungen: {ops or 'KEINE'}")
        if len(f.openings) < 2:
            print("    ⚠ weniger als 2 Öffnungen – Deckel fehlt? (sim.py neu … --deckel NAME)")
    if getattr(geo, "excluded_volume", 0):
        print(f"  ausgeschlossene Hohlräume (ohne Strömung): {geo.excluded_volume * 1e6:.0f} cm³")
    if not p.setup:
        return
    s = ChtSetup.from_dict(p.setup)
    print("\nSETUP:")
    for f in s.fluids:
        unit = "kg/h" if f.flow_kind == "mass_flow" else "l/min"
        val = f.flow_value * 3600 if f.flow_kind == "mass_flow" else f.flow_value * 60000
        extra = f" | Brennstoff {f.fuel}, λ {f.air_ratio}" if f.fuel else ""
        whole = f" (ganzes Modell {2 * val:.4g} {unit})" if p.symmetry != "none" else ""
        print(f"  Fluid {f.key} „{f.name}“ ({'Gas' if f.kind == 'gas' else 'Flüssigkeit'}): {f.inlet} → {f.outlet},"
              f" {val:.4g} {unit}{whole}, {f.t_inlet:g} °C, Druck Auslass {f.p_outlet / 1e5:.3f} bar{extra}")
    keys = {b.key for b in geo.bodies if b.point}
    used = set()
    for so in s.solids:
        used |= set(so.bodies)
        names = ", ".join(next((b.name for b in geo.bodies if b.key == k), k) for k in so.bodies)
        print(f"  Festkörper „{so.name}“ = {material_label(so.material)}: {names}")
    if keys - used:
        print(f"  ⚠ ohne Werkstoff: {sorted(keys - used)}")
    for w in s.walls:
        print(f"  Wand „{w.name}“ ({w.kind}): {w.targets}")
    for c in s.contacts:
        print(f"  Kontakt {c.body_a} ↔ {c.body_b}: R = {c.resistance:.3g} m²·K/W ({c.label()})")
    if s.heat_sources:
        print(f"  Wärmequellen: {s.heat_sources}")
    for lm in s.local_meshes:
        lm = lm if isinstance(lm, dict) else lm.__dict__
        print(f"  Lokales Netz „{lm['name']}“: {lm['bodies'] or lm['box']} Stufe Fläche {lm['surface_level']}, fest {lm['solid_level']}")
    print(f"  Netz: Grundzelle {s.cell_size * 1000:.1f} mm, Wandstufe {s.surface_level}, Längsstreckung {s.axial_stretch},"
          f" Grenzschichten {s.layers} | Löser {s.solver}, {s.iterations} Iterationen, {s.n_processes} Prozesse")
    try:
        from cfd_studio.core.cht_workflow import estimate_cells_geometry
        n = estimate_cells_geometry(geo, s)
        if n:
            print(f"  Geschätzte Zellen: {n / 1e6:.2f} Mio. (Richtwert: bis ~4 Mio. auf diesem Rechner)")
    except Exception:  # noqa: BLE001 – Schätzung ist nur Beiwerk
        pass
    print(f"\nLäufe: {p.runs or '–'}")


def cmd_zeige(a):
    p = project(Path(a.ordner))
    show(p, geometry(p))


# Deutsche bzw. naheliegende Namen, die Sprachmodelle gern verwenden → richtige Schlüssel
SETUP_ALIASES = {"festkörper": "solids", "festkoerper": "solids", "feststoffe": "solids", "bauteile": "solids",
                 "fluide": "fluid_aenderung", "fluids_aenderung": "fluid_aenderung", "fluid_änderung": "fluid_aenderung",
                 "zellgroesse_mm": "zelle_mm", "zellgröße_mm": "zelle_mm", "iterationen": "iterations",
                 "prozesse": "n_processes"}
FLUID_ALIASES = {"eingang": "inlet", "einlass": "inlet", "eintritt": "inlet", "ausgang": "outlet",
                 "auslass": "outlet", "austritt": "outlet", "art": "kind", "typ": "kind", "temperatur": "t_inlet",
                 "t_ein": "t_inlet", "eintrittstemperatur": "t_inlet", "druck_bar": "p_bar", "brennstoff": "fuel",
                 "luftzahl": "air_ratio", "lambda": "air_ratio", "massenstrom_kg_h": "kg_h_gesamt",
                 "volumenstrom_l_min": "l_min_gesamt"}
SOLID_ALIASES = {"werkstoff": "material", "körper": "bodies", "koerper": "bodies", "teile": "bodies"}
FLUID_EXTRA = {"kg_h", "kg_h_gesamt", "l_min", "l_min_gesamt", "p_bar"}


def _rename(d: dict, aliases: dict) -> dict:
    return {aliases.get(str(k).strip().lower(), k): v for k, v in d.items()}


def check_setup_change(ch: dict, current: dict) -> dict:
    """Setup-Änderung prüfen, bevor sie angewendet wird: übliche Fehlbenennungen übersetzen, unbekannte
    Felder mit verständlicher Meldung (samt erlaubten Namen) ablehnen statt mit Python-Fehler abzubrechen."""
    from dataclasses import fields
    from cfd_studio.solver.cht_case import ChtFluidSetup, ChtSetup, ChtSolidSetup
    if not isinstance(ch, dict):
        sys.exit("Setup-Änderung muss ein JSON-Objekt sein.")
    errs = []
    ch = _rename(ch, SETUP_ALIASES)
    if isinstance(ch.get("n_processes"), int):                 # nur physische Kerne, wie in der Oberfläche
        from cfd_studio.core.resource_manager import physical_cores

        if ch["n_processes"] > physical_cores():
            print(f"Hinweis: {ch['n_processes']} Prozesse gewünscht, der Rechner hat {physical_cores()} physische "
                  f"Kerne. Es gelten {physical_cores()}.")
            ch["n_processes"] = physical_cores()
    top = {f.name for f in fields(ChtSetup)} | {"fluid_aenderung", "zelle_mm"}
    errs += [f"unbekannter Schlüssel „{k}“" for k in ch if k not in top]
    fluid_ok = {f.name for f in fields(ChtFluidSetup)} | FLUID_EXTRA
    fa = ch.get("fluid_aenderung", {})
    if not isinstance(fa, dict):
        errs.append("fluid_aenderung muss ein Objekt sein: {\"fluid1\": {...}, \"fluid2\": {...}}")
        fa = {}
    for key, upd in list(fa.items()):
        if not isinstance(upd, dict):
            errs.append(f"fluid_aenderung.{key} muss ein Objekt sein")
            continue
        upd = fa[key] = _rename(upd, FLUID_ALIASES)
        errs += [f"fluid_aenderung.{key}: unbekanntes Feld „{k}“" for k in upd if k not in fluid_ok]
    if "fluids" in ch:
        errs.append("Fluide bitte über „fluid_aenderung“ ändern (z. B. {\"fluid_aenderung\": {\"fluid1\": "
                    "{\"name\": \"wasser\", \"inlet\": \"…\"}}}), nicht über „fluids“")
    solid_ok = {f.name for f in fields(ChtSolidSetup)}
    from cfd_studio.solver.cht_case import TURBULENCE_MODELS, ChtContact
    if "contacts" in ch:
        if not isinstance(ch["contacts"], list):
            errs.append("contacts muss eine Liste sein: [{\"body_a\": \"body1\", \"body_b\": \"body2\", "
                        "\"layers\": [{\"material\": \"gasket_graphite\", \"thickness_mm\": 2}]}]")
        else:
            for i, c in enumerate(ch["contacts"]):
                try:
                    ChtContact(**c)
                except (TypeError, ValueError) as exc:
                    errs.append(f"contacts[{i}]: {exc} (erlaubt: body_a, body_b, resistance, layers)")
    if ch.get("turbulence_model", "kOmegaSST") not in TURBULENCE_MODELS:
        errs.append(f"turbulence_model muss eines von {', '.join(TURBULENCE_MODELS)} sein")
    from cfd_studio.solver.cht_case import RADIATION_MODELS
    if ch.get("radiation", "off") not in RADIATION_MODELS:
        errs.append(f"radiation muss eines von {', '.join(RADIATION_MODELS)} sein")
    for key, lo, hi in (("wall_emissivity", 0.0, 1.0), ("gas_absorption", 0.0, 100.0)):
        if key in ch and not (isinstance(ch[key], (int, float)) and lo <= ch[key] <= hi):
            errs.append(f"{key} muss eine Zahl zwischen {lo:g} und {hi:g} sein")
    if "solids" in ch:
        if not isinstance(ch["solids"], list):
            errs.append("solids muss eine Liste sein: [{\"name\": …, \"material\": …, \"bodies\": [\"body1\"]}]")
        else:
            ch["solids"] = [_rename(x, SOLID_ALIASES) if isinstance(x, dict) else x for x in ch["solids"]]
            for i, so in enumerate(ch["solids"]):
                if not isinstance(so, dict):
                    errs.append(f"solids[{i}] muss ein Objekt sein")
                    continue
                errs += [f"solids[{i}]: unbekanntes Feld „{k}“" for k in so if k not in solid_ok]
                miss = [k for k in ("name", "material") if k not in so]
                if miss:
                    errs.append(f"solids[{i}]: es fehlt {', '.join(miss)}")
    if errs:
        sys.exit("Setup nicht übernommen:\n- " + "\n- ".join(errs)
                 + "\nErlaubt oben: solids, fluid_aenderung, zelle_mm, " + ", ".join(sorted(top - {"fluids", "solids",
                                                                                              "fluid_aenderung",
                                                                                              "zelle_mm"}))
                 + "\nErlaubt je Fluid: " + ", ".join(sorted(fluid_ok - {"key", "flow_kind", "flow_value",
                                                                         "inlet_area"}))
                 + "\nErlaubt je Festkörper: " + ", ".join(sorted(solid_ok))
                 + "\nFluide: " + ", ".join(f["key"] + " (" + f["name"] + ")" for f in current.get("fluids", [])))
    return ch


def cmd_setup(a):
    """JSON-Änderung anwenden. Schlüssel wie ChtSetup.to_dict(); Fluide/Festkörper per Liste ersetzen oder
    über "fluid_aenderung": {"fluid1": {...}} teilweise ändern. Einheiten bequem: "kg_h", "l_min", "zelle_mm"."""
    p = project(Path(a.ordner)); geo = geometry(p)
    ch = json.loads(Path(a.json).read_text(encoding="utf-8"))
    try:
        apply_setup(p, geo, ch)
    except SetupRejected as exc:
        print(f"NICHT übernommen:\n  {exc}"); sys.exit(2)
    print("Übernommen.")
    show(p, geo)


class SetupRejected(Exception):
    """Setup-Änderung fachlich abgelehnt (Öffnung/Werkstoff unbekannt, Bauteil doppelt …)."""


def apply_setup(p, geo, ch: dict) -> None:
    """Setup-Änderung ``ch`` prüfen und ins Projekt ``p`` übernehmen (speichert). Fehler: ``SystemExit`` mit
    Meldung (Format/Schlüssel, aus :func:`check_setup_change`) oder :class:`SetupRejected` (Inhalt)."""
    from cfd_studio.solver.cht_case import ChtSetup, SOLID_MATERIALS
    d = copy.deepcopy(p.setup)
    ch = check_setup_change(ch, d)
    main_changes: dict[str, dict] = {}       # Fluide mit Öffnungsliste: erst nach dem Aufbau setzen
    for key, upd in ch.pop("fluid_aenderung", {}).items():
        f = next((f for f in d["fluids"] if key in (f["key"], f["name"])), None)
        if f is None:
            sys.exit(f"Fluid {key} gibt es nicht ({[f['key'] for f in d['fluids']]})")
        upd = dict(upd)
        part = 2.0 if p.symmetry != "none" else 1.0      # Halbmodell: Ströme gelten für das halbe Modell
        if "kg_h_gesamt" in upd:
            upd["kg_h"] = upd.pop("kg_h_gesamt") / part
        if "l_min_gesamt" in upd:
            upd["l_min"] = upd.pop("l_min_gesamt") / part
        if "kg_h" in upd:
            f["flow_kind"], f["flow_value"] = "mass_flow", upd.pop("kg_h") / 3600.0
        if "l_min" in upd:
            f["flow_kind"], f["flow_value"] = "volume_flow", upd.pop("l_min") / 60000.0
        if "p_bar" in upd:
            f["p_outlet"] = upd.pop("p_bar") * 1e5
        if f.get("openings") is not None and "openings" not in upd:
            main = ("flow_kind", "flow_value", "p_outlet", "t_inlet")
            old = next(x for x in p.setup["fluids"] if x["key"] == f["key"])
            changes = {k: upd.pop(k) for k in main if k in upd}
            changes.update({k: f[k] for k in main if k not in changes and f.get(k) != old.get(k)})
            if {"inlet", "outlet"} & set(upd):
                sys.exit(f"Fluid {key} hat eine Öffnungsliste: Ein- und Auslass dort oder in der Oberfläche ändern")
            main_changes[f["key"]] = changes
        f.update(upd)
    if "zelle_mm" in ch:
        ch["cell_size"] = ch.pop("zelle_mm") / 1000.0
    d.update(ch)
    try:
        s = ChtSetup.from_dict(d)
        for f in s.fluids:
            if main_changes.get(f.key):
                f.set_main(**main_changes[f.key])
    except (TypeError, ValueError, KeyError) as e:
        sys.exit(f"Setup nicht übernommen: {e}")
    # Prüfungen
    errs = []
    ops = {f.key: {o.name: o for o in f.openings} for f in geo.fluids}
    for f in s.fluids:
        if f.key not in ops:
            errs.append(f"Fluid {f.key}: Strömungsraum unbekannt")
            continue
        for side in ("inlet", "outlet"):
            if getattr(f, side) not in ops[f.key]:
                errs.append(f"Fluid {f.name}: {side} „{getattr(f, side)}“ ist keine Öffnung von {f.key} ({list(ops[f.key])})")
        if f.inlet in ops[f.key]:
            f.inlet_area = ops[f.key][f.inlet].area
        for o in f.openings or []:
            if o.name not in ops[f.key]:
                errs.append(f"Fluid {f.name}: „{o.name}“ ist keine Öffnung von {f.key} ({list(ops[f.key])})")
            else:
                o.area = ops[f.key][o.name].area
    seen = {}
    for so in s.solids:
        if so.material not in SOLID_MATERIALS and not so.material.startswith("custom:"):
            errs.append(f"Werkstoff „{so.material}“ unbekannt – möglich: {', '.join(SOLID_MATERIALS)}")
        for b in so.bodies:
            if b in seen:
                errs.append(f"{b} steht in „{seen[b]}“ und „{so.name}“")
            seen[b] = so.name
    if errs:
        raise SetupRejected("\n  ".join(errs))
    p.setup = s.to_dict(); p.save()


def cmd_beschreibung(a):
    """Textbeschreibung der Baugruppe für einen Chat ohne Dateizugriff (z. B. Copilot im Browser)."""
    from cfd_studio.core.copilot_bridge import describe
    p = project(Path(a.ordner))
    text = describe(p, geometry(p), max_chars=a.max_zeichen)
    if a.datei:
        Path(a.datei).write_text(text, encoding="utf-8", newline="\n")
        print(f"Beschreibung gespeichert: {a.datei} ({len(text)} Zeichen)")
    else:
        print(text)


def cmd_antwort(a):
    """Antwort des Chats (Datei oder ``-`` für Standardeingabe) lesen, JSON ausziehen, prüfen und übernehmen."""
    from cfd_studio.core.copilot_bridge import BridgeError, apply_reply
    p = project(Path(a.ordner)); geo = geometry(p)
    text = sys.stdin.read() if a.datei == "-" else Path(a.datei).read_text(encoding="utf-8", errors="replace")
    try:
        apply_reply(p, geo, text)
    except BridgeError as exc:
        print(exc); sys.exit(2)
    print("Übernommen.")
    show(p, geo)


def runner():
    """OpenFOAM-Backend wie in der Oberfläche: Einstellungen des Programms (unter Windows WSL2 oder
    OpenFOAM direkt unter Windows)."""
    from cfd_studio.app.config import BackendUnavailable, create_backend, load_settings
    from cfd_studio.solver.openfoam_manager import CaseRunner, openfoam_path_problem
    folder = next((Path(x) for x in sys.argv[2:3]), Path.cwd()).resolve()
    problem = openfoam_path_problem(folder)
    if problem:
        sys.exit("Fehler: " + problem)
    try:
        backend = create_backend(load_settings())
    except BackendUnavailable as e:
        sys.exit(f"Fehler: {e}")
    from cfd_studio.solver.openfoam_manager import WslBackend
    if sys.platform == "win32" and isinstance(backend, WslBackend):
        from cfd_studio.solver.openfoam_manager import wsl_distributions
        if not wsl_distributions():
            sys.exit("Fehler: WSL2 mit Ubuntu und OpenFOAM wurde nicht gefunden. Vernetzen und OpenFOAM brauchen "
                     "WSL2 (Installation siehe README, Schritt WSL/OpenFOAM) oder OpenFOAM direkt unter Windows "
                     "(Ordner unter Extras → Einstellungen angeben).")
    return CaseRunner(backend)


def cmd_netz(a):
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.core.cht_workflow import run_mesh, missing_openings
    p = project(Path(a.ordner)); geo = geometry(p); s = ChtSetup.from_dict(p.setup)
    t = time.time()
    if a.nachbereitung:                            # Netz hat die Oberfläche erzeugt: nur Kennzahlen und Bilder
        from cfd_studio.core.cht_workflow import mesh_info
        cells = (mesh_info(p.mesh_dir()) or {}).get("cells") or {}
        if not cells:
            sys.exit("Kein Netz im Projekt gefunden.")
        log(f"NETZ {sum(cells.values()):,} Zellen {cells}")
    else:
        cells = run_mesh(geo, p.geometry_dir(), s, p.mesh_dir(), runner(), say_filter, n_processes=s.n_processes)
        p.save()
        log(f"NETZ {sum(cells.values()):,} Zellen {cells} in {(time.time() - t) / 60:.0f} min")
    from cfd_studio.core.cht_workflow import mesh_info as _mi, quality_verdict
    word, qlines = quality_verdict((_mi(p.mesh_dir()) or {}).get("quality"))
    log(f"NETZQUALITÄT: {word}")
    for ql in qlines:
        log("  " + ql)
    miss = missing_openings(p.mesh_dir(), s)
    log("FEHLENDE ÖFFNUNGEN: " + (", ".join(miss) if miss else "keine"))
    try:                                           # Netzbilder gleich mitliefern (Skill: dem Nutzer schicken)
        cmd_netzbilder(argparse.Namespace(ordner=a.ordner))
    except Exception as exc:  # noqa: BLE001 – Bilder sind Beiwerk, das Netz ist fertig
        log(f"Hinweis: Netzbilder konnten nicht erstellt werden ({exc}) – später mit „sim.py netzbilder“ nachholen.")


def cmd_netzbilder(a):
    """Netzbilder als PNG: Übersicht (Längsschnitt), Querschnitt, Detail am Einlass, je ein Bild pro Bereich
    (Fluide und Festkörper). Schnitte zeigen ganze Zellen wie die Netzansicht in SolidWorks."""
    import numpy as np
    import pyvista as pv
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.postprocessing.visualization import load_mesh_regions, mesh_section
    pv.OFF_SCREEN = True
    p = project(Path(a.ordner)); geo = geometry(p); s = ChtSetup.from_dict(p.setup)
    regions = [f.name for f in s.fluids] + [so.name for so in s.solids]
    out = Path(a.ordner) / "bilder"; out.mkdir(exist_ok=True)
    grids = load_mesh_regions(p.mesh_dir(), regions)
    regions = [r for r in regions if r in grids]
    lo = np.min([g.bounds[0::2] for g in grids.values()], axis=0); hi = np.max([g.bounds[1::2] for g in grids.values()], axis=0)
    ext = hi - lo
    long_ax = int(np.argmax(ext))
    if p.symmetry != "none":                         # Halbmodell: Schnittebene = Symmetrieebene
        from cfd_studio.core import cht_project as cp
        axis, side = cp.SYMMETRY_CHOICES[p.symmetry][1]; axis = "xyz".index(axis)
        n_ax, n_pos = axis, 0.0005 * side
    else:                                            # sonst Mittelebene der mittleren Querachse
        n_ax = [i for i in np.argsort(ext) if i != long_ax][0]; n_pos = float(lo[n_ax] + ext[n_ax] / 2)
    q_pos = float(lo[long_ax] + ext[long_ax] / 2)
    pal = ["#f2a65a", "#5aa0f2", "#9aa3ad", "#7bbf7a", "#c27ac0", "#d9c36a"]
    col = {r: pal[i % len(pal)] for i, r in enumerate(regions)}
    horiz = [i for i in range(3) if i != n_ax]
    h_ax = long_ax if long_ax != n_ax else horiz[0]
    v_ax = [i for i in horiz if i != h_ax][0]

    def shot(sections, name, window=None, size=(1800, 1000), legend=True, edges=True):
        pl = pv.Plotter(off_screen=True, window_size=size); pl.set_background("white")
        for r, m in sections.items():
            if m.n_cells:
                pl.add_mesh(m, color=col[r], show_edges=edges, edge_color="#202020", line_width=0.4, label=r)
        if legend:
            pl.add_legend(bcolor="white", size=(0.16, 0.05 + 0.04 * len(sections)))
        d = [0, 0, 0]; d[n_ax] = 1; up = [0, 0, 0]; up[v_ax] = 1
        pl.view_vector(d, viewup=up) if False else None
        pos = np.array([(lo[i] + hi[i]) / 2 for i in range(3)])
        if window is not None:
            pos = np.array(window[0], float)
        cam = pos.copy(); cam[n_ax] += 1.0
        pl.camera_position = [tuple(cam), tuple(pos), tuple(up)]
        pl.camera.parallel_projection = True
        span = window[1] if window is not None else max(ext[h_ax], ext[v_ax] * size[0] / size[1]) * 0.55
        pl.camera.parallel_scale = span * size[1] / size[0] if window is None else span
        pl.screenshot(str(out / f"{name}.png")); pl.close()
        files.append(out / f"{name}.png")

    files = []
    longi = mesh_section(grids, n_ax, n_pos)
    shot(longi, "netz_uebersicht", legend=True)
    quer = mesh_section(grids, long_ax, q_pos)
    if quer:                                         # Querschnitt: Blick entlang der Längsachse
        pl = pv.Plotter(off_screen=True, window_size=(1400, 1100)); pl.set_background("white")
        for r, m in quer.items():
            pl.add_mesh(m, color=col[r], show_edges=True, edge_color="#202020", line_width=0.4, label=r)
        pl.add_legend(bcolor="white", size=(0.16, 0.05 + 0.04 * len(quer)))
        pl.view_vector([1 if long_ax == 0 else 0, 1 if long_ax == 1 else 0, 1 if long_ax == 2 else 0],
                       viewup=[0, 0, 1] if long_ax != 2 else [0, 1, 0])
        pl.reset_camera(); pl.camera.zoom(1.1)
        pl.screenshot(str(out / "netz_querschnitt.png")); pl.close(); files.append(out / "netz_querschnitt.png")
    f0 = next((f for f in geo.fluids if s.fluids and f.key == s.fluids[0].key), None)
    inl = next((o for o in f0.openings if o.name == s.fluids[0].inlet), None) if f0 else None
    if inl is not None:                              # Detail am Einlass des ersten Fluids (Fenster 12 % der Länge)
        c = np.array(inl.centroid); c[n_ax] = n_pos
        c[long_ax] += np.sign((lo[long_ax] + hi[long_ax]) / 2 - c[long_ax]) * 0.04 * ext[long_ax]   # Öffnung nicht am Bildrand
        shot(longi, "netz_detail_einlass", window=(c, 0.07 * ext[long_ax]), size=(1400, 1000), legend=False)
    for r in regions:
        if r in longi:
            shot({r: longi[r]}, f"netz_{r}", legend=False)
    print("BILDER:")
    for f in files:
        print(f"  {f}")
    print("Zellzahlen:", {r: int(grids[r].n_cells) for r in regions})


def cmd_rechnen(a):
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.core.cht_workflow import run_cht, run_cht_openfoam
    p = project(Path(a.ordner)); geo = geometry(p); s = ChtSetup.from_dict(p.setup)
    if not (p.mesh_dir() / "constant").exists():
        sys.exit("Noch kein Netz – zuerst: sim.py netz")
    if a.iterationen:
        s.iterations = a.iterationen
    rd = p.new_run_dir(); p.save()
    t = time.time()
    if a.openfoam or not a.cfdstudio:     # immer OpenFOAM, auch bei älteren Projekten mit eigenem Löser
        s.solver = "openfoam"
        r = runner()
        if a.kaltstart:
            start = None
        else:                      # wie in der Oberfläche: zuerst nur die Strömung (Startwerte), dann alles gekoppelt
            from cfd_studio.core.cht_workflow import openfoam_start_values
            start = openfoam_start_values(geo, p.geometry_dir(), s, p.mesh_dir(), rd, r, say_filter,
                                          s.n_processes, None)
        summ = run_cht_openfoam(geo, s, p.mesh_dir(), rd, r, say_filter, n_processes=s.n_processes,
                                init_from=start)
    else:
        s.solver = "own"
        summ = run_cht(geo, p.geometry_dir(), s, p.mesh_dir(), rd, runner(), say_filter, n_processes=s.n_processes)
    p.save()
    log(f"GERECHNET {rd.name} in {(time.time() - t) / 60:.0f} min")
    report(p, rd, summ)


def report(p, rd: Path, summ: dict):
    from cfd_studio.postprocessing.cht_results import evaluate, result_rows, quality_checks
    half = p.symmetry != "none"
    der = evaluate(rd, summ, symmetry=half)
    print(f"\nERGEBNIS {rd.name}" + (" (Halbmodell – Werte je Fluid gelten für die Hälfte)" if half else ""))
    last = None
    for sec, name, val, note in result_rows(summ, der):
        if sec != last:
            print(f"\n[{sec}]"); last = sec
        print(f"  {name}: {val}" + (f"  ({note})" if note else ""))
    print("\n[Prüfungen]")
    for name, val, note in quality_checks(summ, der):
        print(f"  {name}: {val}" + (f"  ({note})" if note else ""))


def _objective(a):
    from cfd_studio.core.cht_cases import CaseError, Objective
    cons = []
    for g in a.grenze or []:
        for op in ("<=", ">="):
            if op in g:
                name, _, lim = g.partition(op)
                try:
                    cons.append([name.strip(), op, float(lim.replace(",", "."))])
                except ValueError:
                    sys.exit(f"Fehler: Grenze „{g}“ – erwartet z. B. \"abgas: Δp [Pa]<=50\"")
                break
        else:
            sys.exit(f"Fehler: Grenze „{g}“ – erwartet <= oder >=")
    return Objective(a.ziel, "min" if a.min else "max", cons)


def _case_report(p, study, sums, obj):
    from cfd_studio.core.cht_cases import case_table, rank
    header, rows = case_table(study, sums)
    print("\nFALLSTUDIE " + study.name)
    for r in rows:
        print("  Fall {}: ".format(r[0]) + "; ".join(f"{h}={v:.5g}" if isinstance(v, (int, float)) else f"{h}={v}"
                                                      for h, v in zip(header[1:], r[1:]) if v is not None))
    order = rank(study, sums, obj)
    print(f"\nRANGFOLGE nach {obj.kpi} ({'min' if obj.sense == 'min' else 'max'})"
          + (" mit Grenzen " + ", ".join(f"{n}{o}{l:g}" for n, o, l in obj.constraints) if obj.constraints else ""))
    for k, (i, v, viol) in enumerate(order, 1):
        print(f"  {k}. Fall {i}: {v:.5g}" + ("  (verletzt eine Grenze)" if viol else ""))


def cmd_fallstudie(a):
    """Mehrere Fälle mit verschiedenen Randbedingungen/Parametern rechnen. JSON: {"kreuzprodukt": {Schlüssel: [Werte]}}
    oder {"liste": {Schlüssel: [Wert je Fall]}} oder {"faelle": [{Schlüssel: Wert}, …]}."""
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.core import cht_cases as cc
    p = project(Path(a.ordner)); geo = geometry(p); s = ChtSetup.from_dict(p.setup)
    if not (p.mesh_dir() / "constant").exists():
        sys.exit("Noch kein Netz – zuerst: sim.py netz")
    spec = json.loads(Path(a.json).read_text(encoding="utf-8"))
    try:
        if "kreuzprodukt" in spec:
            cases = cc.grid_cases(spec["kreuzprodukt"])
        elif "liste" in spec:
            cases = cc.list_cases(spec["liste"])
        elif "faelle" in spec:
            cases = list(spec["faelle"])
        else:
            sys.exit("Fehler: JSON braucht kreuzprodukt, liste oder faelle")
        if a.openfoam:
            s.solver = "openfoam"
        if a.iterationen:
            s.iterations = a.iterationen
        cc.validate_cases(s, cases)
    except cc.CaseError as exc:
        sys.exit(f"Fehler: {exc}")
    obj = _objective(a)
    study = cc.CaseStudy(cases, objective=obj.__dict__)
    t = time.time()
    log(f"FALLSTUDIE {len(cases)} Fälle")
    sums = cc.run_cases(study, s, geo, p.geometry_dir(), p.mesh_dir(), p, runner(), say_filter, s.n_processes)
    p.save()
    log(f"FALLSTUDIE fertig in {(time.time() - t) / 60:.0f} min")
    _case_report(p, study, [sums[i] for i in sorted(sums)], obj)


def cmd_optimieren(a):
    """Eine Größe im Bereich [von, bis] so wählen, dass das Ziel (unter Grenzen) am besten wird."""
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.core import cht_cases as cc
    p = project(Path(a.ordner)); geo = geometry(p); s = ChtSetup.from_dict(p.setup)
    if not (p.mesh_dir() / "constant").exists():
        sys.exit("Noch kein Netz – zuerst: sim.py netz")
    if a.openfoam:
        s.solver = "openfoam"
    if a.iterationen:
        s.iterations = a.iterationen
    fixed = json.loads(a.fest) if a.fest else {}
    obj = _objective(a)
    try:
        cc.validate_cases(s, [{**fixed, a.parameter: a.von}, {**fixed, a.parameter: a.bis}])
        log(f"OPTIMIERUNG {a.parameter} in [{a.von:g}, {a.bis:g}], {a.anzahl} Rechnungen")
        study, sums, best = cc.run_optimization(a.parameter, a.von, a.bis, obj, s, geo, p.geometry_dir(),
                                                p.mesh_dir(), p, runner(), say_filter, s.n_processes, a.anzahl, fixed)
    except cc.CaseError as exc:
        sys.exit(f"Fehler: {exc}")
    p.save()
    _case_report(p, study, sums, obj)
    log("BESTER FALL: " + cc.case_label(best))


def cmd_ergebnis(a):
    p = project(Path(a.ordner))
    run = a.lauf or (p.runs[-1] if p.runs else None)
    if not run:
        sys.exit("Noch kein Lauf.")
    rd = p.runs_dir() / run
    summ = json.loads((rd / "cht_ergebnis.json").read_text(encoding="utf-8"))
    report(p, rd, summ)


def cmd_zusammenfassung(a):
    """Kurzfassung des Laufs: Bewertung, Kernaussage, Kennzahlen (ganzes Modell), Handrechnung, Prüfungen,
    Änderung zum vorigen Lauf, nächster Schritt."""
    from cfd_studio.postprocessing.digest import digest
    p = project(Path(a.ordner))
    runs = [r for r in p.runs if (p.runs_dir() / r / "cht_ergebnis.json").exists()]
    run = a.lauf or (runs[-1] if runs else None)
    if not run:
        sys.exit("Noch kein Lauf.")
    if run not in runs:
        sys.exit(f"Fehler: Lauf „{run}“ gibt es nicht. Läufe: {', '.join(runs)}")
    rd = p.runs_dir() / run
    summ = json.loads((rd / "cht_ergebnis.json").read_text(encoding="utf-8"))
    i = runs.index(run)
    prev = None
    if i > 0:
        prev = (runs[i - 1], json.loads((p.runs_dir() / runs[i - 1] / "cht_ergebnis.json").read_text(encoding="utf-8")))
    print(digest(rd, summ, symmetry=p.symmetry != "none", prev=prev))


def cmd_messwerte(a):
    """Messwerte (CSV: Größe;Wert[;Unsicherheit]) als Referenz übernehmen und mit dem Lauf vergleichen."""
    from cfd_studio.postprocessing.cht_results import key_quantities, parse_measurements, validation_rows
    p = project(Path(a.ordner))
    run = a.lauf or (p.runs[-1] if p.runs else None)
    if not run:
        sys.exit("Noch kein Lauf.")
    summ = json.loads((p.runs_dir() / run / "cht_ergebnis.json").read_text(encoding="utf-8"))
    names = list(key_quantities(summ))
    values, tol, unknown = parse_measurements(Path(a.csv).read_text(encoding="utf-8-sig", errors="replace"), names)
    if not values:
        sys.exit("Fehler: keine Messwerte zugeordnet. Mögliche Größen: " + ", ".join(names)
                 + (". Nicht erkannt: " + ", ".join(unknown) if unknown else ""))
    half = p.symmetry != "none"
    whole = a.ganz or bool((p.references or {}).get("whole"))
    p.references = {"label": Path(a.csv).stem, "whole": whole, "values": values, **({"tolerances": tol} if tol else {})}
    p.save()
    if half and not whole:
        print("Hinweis: Halbmodell – die Messwerte gelten als Werte der Hälfte. Wurde am ganzen Bauteil gemessen, "
              "mit --ganz aufrufen.")
    rows = validation_rows(summ, p.references, half)
    print(f"\nVALIDIERUNG {run} gegen {Path(a.csv).name}")
    for r in rows:
        d = f"{r['deviation']:+.1f} K" if r["unit_dev"] == "K" else f"{r['deviation'] * 100:+.1f} %"
        print(f"  {r['name']}: Messung {r['measured']:.5g}, Rechnung {r['computed']:.5g}, Abweichung {d} – {r['verdict']}")
    ok = sum(r["verdict"] == "passt" for r in rows)
    print(f"  {ok} von {len(rows)} Größen innerhalb der Toleranz")
    if unknown:
        print("  Nicht zugeordnet: " + ", ".join(unknown))


def cmd_lastprofil(a):
    """Lastprofil (JSON {Fluid: [[t s, Strömungsfaktor, T_ein °C], …]}) ab einem stationären Lauf des eigenen Lösers."""
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.core.cht_workflow import run_transient
    p = project(Path(a.ordner))
    src = a.lauf or (p.runs[-1] if p.runs else None)
    if not src:
        sys.exit("Noch kein Lauf.")
    prof = json.loads(Path(a.json).read_text(encoding="utf-8"))
    summ = json.loads((p.runs_dir() / src / "cht_ergebnis.json").read_text(encoding="utf-8"))
    s = ChtSetup.from_dict(summ["setup"])
    rd = p.new_run_dir(); p.save()
    try:
        out = run_transient(p.runs_dir() / src, rd, s, [], 0.0, a.schritte, say_filter, profile=prof)
    except ValueError as exc:
        sys.exit(f"Fehler: {exc}")
    p.save()
    tr = out["transient"]
    crit = tr.get("critical") or {}
    log(f"LASTPROFIL {rd.name} ab {src}, {tr['duration']:.0f} s")
    if crit:
        log(f"  größte Temperaturspreizung {crit['spread']:.1f} K bei t = {crit['time']:.0f} s "
            f"({crit['t_min']:.1f} … {crit['t_max']:.1f} °C), höchste Temperatur bei t = {crit['peak_time']:.0f} s")
    for n, h in tr["history"].items():
        if n != "time":
            log(f"  {n}: max {max(h['max']):.1f} °C, Ende {h['max'][-1]:.1f} °C")


def cmd_cad(a):
    """CAD-Daten der zerlegten Baugruppe (Maße, Volumen, Masse, Öffnungen)."""
    from cfd_studio.postprocessing.cad_data import cad_text
    from cfd_studio.solver.cht_case import ChtSetup
    p = project(Path(a.ordner))
    print(cad_text(geometry(p), ChtSetup.from_dict(p.setup) if p.setup else None))


def cmd_vergleich(a):
    """Alle Läufe des Projekts nebeneinander (Vorgaben, Austrittstemperaturen, Wärmestrom, Druckverlust …)."""
    from cfd_studio.postprocessing.cht_results import compare_rows, evaluate
    p = project(Path(a.ordner))
    runs = []
    for r in p.runs:
        f = p.runs_dir() / r / "cht_ergebnis.json"
        if f.exists():
            summ = json.loads(f.read_text(encoding="utf-8"))
            runs.append((r, summ, evaluate(p.runs_dir() / r, summ, symmetry=p.symmetry != "none")))
    if len(runs) < 1:
        sys.exit("Noch kein Lauf mit Ergebnis.")
    head, rows = compare_rows(runs)
    print("LÄUFE IM VERGLEICH" + (" (Halbmodell: Leistungen gelten für die gerechnete Hälfte)" if p.symmetry != "none" else ""))
    print(" | ".join(head))
    for r in rows:
        print(" | ".join(r))


def cmd_bericht(a):
    """PDF-Bericht des Laufs (Eingaben, Ergebnisse, Bauteile, festgehaltene Bilder, Bewertung)."""
    from cfd_studio.postprocessing.report import build_cht_report
    p = project(Path(a.ordner))
    run = a.lauf or (p.runs[-1] if p.runs else None)
    if not run:
        sys.exit("Noch kein Lauf.")
    text = Path(a.kommentar).read_text(encoding="utf-8") if a.kommentar else None
    from cfd_studio.postprocessing.report_template import ReportTemplate, load_template
    tpl = None
    if a.vorlage:
        tpl = ReportTemplate.from_dict(json.loads(Path(a.vorlage).read_text(encoding="utf-8")))
    elif not a.ohne_vorlage:
        tpl = load_template()
    if a.word:
        from cfd_studio.postprocessing.report import build_cht_report_docx
        out = Path(a.word)
        build_cht_report_docx(p.runs_dir() / run, out, p.name, symmetry=p.symmetry != "none", geometry=geometry(p),
                              commentary=text, template=tpl)
        print(f"BERICHT (Word): {out}")
        if not a.pdf:
            return
    out = Path(a.pdf) if a.pdf else p.path.parent / f"Bericht_{run}.pdf"
    try:
        build_cht_report(p.runs_dir() / run, out, p.name, symmetry=p.symmetry != "none", geometry=geometry(p),
                         commentary=text, template=tpl)
    except ValueError as exc:
        sys.exit(f"Fehler: {exc}")
    print(f"BERICHT: {out}")


def cmd_festigkeit(a):
    """Thermische Spannungen mit CalculiX aus dem CFD-Lauf. Alle berührenden Teile fest verbunden;
    --schweissen: Alu-Alu und Stahl-Stahl als Schweißnaht (Wärmeeinflusszone)."""
    from cfd_studio.solver.cht_case import ChtSetup
    from cfd_studio.fem.study import FemSettings, FemJoint, run_study, new_work_dir
    from cfd_studio.fem.workflow import node_temperatures, touching_pairs
    from cfd_studio.fem.materials import MECH_MATERIALS
    from cfd_studio.fem import study as S
    p = project(Path(a.ordner)); geo = geometry(p); s = ChtSetup.from_dict(p.setup)
    run = a.lauf or p.runs[-1]
    rd = p.runs_dir() / run
    region = {b: so.name for so in s.solids for b in so.bodies}
    mat = {b: (so.material if so.material in MECH_MATERIALS else "gasket" if so.material.startswith("gasket") else "steel")
           for so in s.solids for b in so.bodies}
    clip = None
    select = [{"key": b.key, "name": b.name, "bounds": list(b.bounds)} for b in geo.bodies if b.key in region]
    if a.ausschnitt:
        ax = "xyz".index(a.ausschnitt[0]); lo, hi = float(a.ausschnitt[1]), float(a.ausschnitt[2])
        clip = [ax, lo, hi]
        select = [x for x in select if x["bounds"][ax] < hi / 1000 and x["bounds"][ax + 3] > lo / 1000]
    settings = FemSettings(run, a.element, {x["key"]: mat.get(x["key"], "steel") for x in select}, [], clip,
                           t_ref=20.0, threads=4, increments=1)
    if a.schweissen:
        orig = S.build_connections
        def build(mesh, fits):
            settings.joints = [FemJoint(x, y, "welded") for x, y, _ in touching_pairs(mesh)
                               if mat.get(x) == mat.get(y) and mat.get(x) in ("aluminium", "steel", "stainless")]
            return orig(mesh, fits)
        S.build_connections = build
    work = new_work_dir(rd)
    t = time.time()
    res = run_study(p.step_path(), select, tuple(geo.symmetry) if geo.symmetry else None, settings, work, runner(),
                    lambda mesh: node_temperatures(mesh, rd, region, say=log), say=lambda m: None if m.startswith("@@") else log(m))
    log(f"FESTIGKEIT fertig in {(time.time() - t) / 60:.1f} min → {work}")
    print(fem_table(res, work))


def cmd_fem_uebergabe(a):
    """Temperaturfeld, Bauteil- und Werkstoffliste für das FEM-Programm in einen Ordner schreiben (uebergabe.json)."""
    from cfd_studio.postprocessing import cht_results, fem_handover
    p = project(Path(a.ordner)); geo = geometry(p)
    run = a.lauf or p.runs[-1]
    rd = p.runs_dir() / run
    summary = json.loads((rd / "cht_ergebnis.json").read_text(encoding="utf-8"))
    out = Path(a.ziel) if a.ziel else rd / "fem_uebergabe"
    try:
        m = fem_handover.export_handover(rd, summary, out, p.geometry_dir(), geo, p.step_path(), force=a.trotzdem)
    except fem_handover.HandoverError as exc:
        raise SystemExit(f"FEM-Übergabe nicht möglich: {exc}")
    print(f"FEM-Übergabe: {len(m['dateien']) + 1} Dateien in {out}")
    for b in m["koerper"]:
        print(f"  {b['name']:24s} {b['werkstoff_name']:28s} {b['t_min']:6.1f} … {b['t_max']:6.1f} °C  ({b['zellen']} Zellen)")
    for w in m["warnungen"]:
        print("  HINWEIS:", w)


def fem_table(res: dict, work: Path) -> str:
    """Ergebnistabelle der Festigkeitsrechnung (Text für Kommandozeile und KI-Assistent)."""
    work = Path(work)
    lines = [f"  {'Bauteil':34s} {'σ max':>7s} {'σ 95%':>7s} {'T max':>6s}  {'Sicherheit':>10s}"]
    for b, v in sorted((res or {}).get("bodies", {}).items()):
        lines.append(f"  {v.get('name', b)[:34]:34s} {v['sigma_max']:7.0f} {v['sigma_p95']:7.0f} {v['t_max']:6.0f}  "
                     f"{v['safety']:10.2f}" + ("  (in Schweißzone)" if v.get("safety_in_haz") else ""))
    lines.append("  Spannungen in MPa, T in °C; Sicherheit = Dehngrenze bei örtlicher Temperatur / Spannung (Spitze).")
    images = sorted((work / "bilder").glob("*.png")) or sorted(work.glob("*.png"))
    lines.append("Bilder: " + (", ".join(x.relative_to(work).as_posix() for x in images) or "keine"))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    x = sub.add_parser("teile"); x.add_argument("step")
    x = sub.add_parser("neu"); x.add_argument("ordner"); x.add_argument("step")
    x.add_argument("--symmetrie", default="none"); x.add_argument("--deckel", nargs="*"); x.add_argument("--ignorieren", nargs="*")
    x = sub.add_parser("zeige"); x.add_argument("ordner")
    x = sub.add_parser("setup"); x.add_argument("ordner"); x.add_argument("json")
    x = sub.add_parser("beschreibung"); x.add_argument("ordner"); x.add_argument("datei", nargs="?")
    x.add_argument("--max-zeichen", type=int, default=14000)
    x = sub.add_parser("antwort"); x.add_argument("ordner"); x.add_argument("datei")
    x = sub.add_parser("netz"); x.add_argument("ordner"); x.add_argument("--nachbereitung", action="store_true")
    x = sub.add_parser("netzbilder"); x.add_argument("ordner")
    x = sub.add_parser("rechnen"); x.add_argument("ordner"); x.add_argument("--openfoam", action="store_true"); x.add_argument("--kaltstart", action="store_true")
    x.add_argument("--cfdstudio", action="store_true", help="eigener Löser statt OpenFOAM (nur für Vergleiche)")
    x.add_argument("--iterationen", type=int)
    for name in ("fallstudie", "optimieren"):
        x = sub.add_parser(name); x.add_argument("ordner")
        if name == "fallstudie":
            x.add_argument("json")
        else:
            x.add_argument("parameter"); x.add_argument("von", type=float); x.add_argument("bis", type=float)
            x.add_argument("--anzahl", type=int, default=8); x.add_argument("--fest")
        x.add_argument("--openfoam", action="store_true"); x.add_argument("--iterationen", type=int)
        x.add_argument("--ziel", default="Wärmestrom [W]"); x.add_argument("--min", action="store_true")
        x.add_argument("--grenze", action="append")
    x = sub.add_parser("lastprofil"); x.add_argument("ordner"); x.add_argument("json"); x.add_argument("lauf", nargs="?")
    x.add_argument("--schritte", type=int, default=40)
    x = sub.add_parser("messwerte"); x.add_argument("ordner"); x.add_argument("csv"); x.add_argument("lauf", nargs="?")
    x.add_argument("--ganz", action="store_true", help="Halbmodell: Messwerte gelten für das ganze Bauteil")
    x = sub.add_parser("ergebnis"); x.add_argument("ordner"); x.add_argument("lauf", nargs="?")
    x = sub.add_parser("zusammenfassung"); x.add_argument("ordner"); x.add_argument("lauf", nargs="?")
    x = sub.add_parser("cad"); x.add_argument("ordner")
    x = sub.add_parser("vergleich"); x.add_argument("ordner")
    x = sub.add_parser("bericht"); x.add_argument("ordner"); x.add_argument("lauf", nargs="?")
    x.add_argument("--kommentar"); x.add_argument("--pdf"); x.add_argument("--word")
    x.add_argument("--vorlage", help="Berichtsvorlage (JSON) statt der gespeicherten")
    x.add_argument("--ohne-vorlage", action="store_true")
    x = sub.add_parser("festigkeit"); x.add_argument("ordner"); x.add_argument("lauf", nargs="?")
    x.add_argument("--element", type=float, default=6.0); x.add_argument("--ausschnitt", nargs=3)
    x.add_argument("--schweissen", action="store_true")
    x = sub.add_parser("fem-uebergabe"); x.add_argument("ordner"); x.add_argument("lauf", nargs="?"); x.add_argument("--ziel")
    x.add_argument("--trotzdem", action="store_true", help="auch eine als nicht belastbar bewertete Rechnung übergeben")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd.replace("-", "_")](a)


if __name__ == "__main__":
    main()
