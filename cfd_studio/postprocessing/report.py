"""Technischer Bericht als PDF (Projektplan Schritt 12).

Inhalt: Aufgabe und Geometrie, Fluid und Randbedingungen, Netz (Einstellungen,
lokale Netze, Qualität), Solver und Konvergenz, Ergebnisse (gesamt und je
Öffnung), Prüfungen, 3D-Darstellungen. Alle Angaben stammen aus dem
Laufordner (``cfdstudio_setup.json``, ``cfdstudio_report.json``,
``log.solver``); der Bericht ist damit aus jedem gespeicherten Lauf
reproduzierbar.

Bilder werden offscreen erzeugt; scheitert das (z. B. ohne OpenGL), enthält
der Bericht einen Hinweis statt des Bildes.
"""

from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Flowable, Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from cfd_studio.core.validation_manager import ValidationReport, load_report
from cfd_studio.meshing.mesh_settings import KIND_LABELS, SnappySettings
from cfd_studio.postprocessing.case_results import energy_rows
from cfd_studio.solver.log_parser import parse_log

APP = "CFD Studio"
CHECK_LABELS = {
    "convergence": "Konvergenz", "mass_balance": "Massenbilanz", "mesh_quality": "Netzqualität",
    "compressibility": "Kompressibilität", "pressure_gradient": "Druckverlust",
    "bend_loss": "Bogenverlust", "developed_flow": "Ausgebildete Strömung", "energy_balance": "Energiebilanz",
}
STATUS_LABELS = {"converged": "konvergiert (Residuen)", "goal_converged": "konvergiert (Zielgröße stabil)",
                 "max_iterations": "Iterationsgrenze erreicht", "failed": "fehlgeschlagen",
                 "user_stopped": "vom Anwender beendet (Zwischenstand)",
                 "diverged": "divergiert"}
ROLE_LABELS = {"wall": "Wand", "inlet": "Einlass", "outlet": "Auslass"}


def _register_font() -> tuple[str, str]:
    """Unicode-Schrift (ζ, ω, ≈, →) – DejaVu wird von Matplotlib mitgeliefert."""
    try:
        import matplotlib

        base = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        pdfmetrics.registerFont(TTFont("CFDSans", str(base / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("CFDSans-Bold", str(base / "DejaVuSans-Bold.ttf")))
        return "CFDSans", "CFDSans-Bold"
    except Exception:  # noqa: BLE001 – Standardschrift als Rückfallebene
        return "Helvetica", "Helvetica-Bold"


def _de(x: float, digits: int = 4) -> str:
    return f"{x:.{digits}g}".replace(".", ",")


def _opening_rows(setup) -> list[list[str]]:
    """Tabelle der Randbedingungen, wenn ein Fluid mehr als Einlass/Auslass hat (sonst leer)."""
    from cfd_studio.solver.cht_case import FLOW_KINDS, PRESSURE_KINDS

    rows = [["Fluid", "Öffnung", "Art", "Vorgabe", "Temperatur"]]
    for f in setup.fluids:
        if f.openings is None:
            continue
        for c in f.openings:
            flow = c.kind in FLOW_KINDS
            kind = (f"{'Einlass' if c.direction == 'in' else 'Auslass'} {FLOW_KINDS[c.kind]}" if flow
                    else PRESSURE_KINDS.get(c.kind, c.kind))
            if c.kind == "mass_flow":
                value = f"{_de(c.value * 3600)} kg/h"
            elif c.kind == "volume_flow":
                value = f"{_de(c.value * 3600)} m³/h"
            elif c.kind == "velocity":
                value = f"{_de(c.value)} m/s"
            elif c.kind == "mach":
                value = f"Ma {_de(c.value)}"
            else:
                value = f"{_de(c.value / 1e5)} bar"
            if c.zeta:
                value += f", Lochplatte ζ = {_de(c.zeta)}"
            rows.append([f.name, c.name, kind, value, f"{_de(c.temperature)} °C"])
    return rows if len(rows) > 1 else []


def _decimal_comma(text: str) -> str:
    """Dezimalpunkt zwischen Ziffern durch Komma ersetzen (deutsche Schreibweise)."""
    return re.sub(r"(\d)\.(\d)", r"\1,\2", text)


def _int(n: float) -> str:
    return f"{n:,.0f}".replace(",", ".")


# --------------------------------------------------------------------------
# Bilder
# --------------------------------------------------------------------------

def residual_plot(log_path: Path, out: Path) -> Path | None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    log = parse_log(log_path)
    if not log.residuals:
        return None
    fig, ax = plt.subplots(figsize=(7.0, 3.2), dpi=150)
    for name, values in log.residuals.items():
        ax.semilogy(range(1, len(values) + 1), values, label=name, linewidth=1.2)
    ax.set_xlabel("Iteration")
    ax.set_ylabel("Anfangsresiduum")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(ncol=6, fontsize=7, loc="upper right")
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return out


def _render(case_dir: Path, density: float, out: Path, view: str, field: str) -> Path | None:
    try:
        from cfd_studio.postprocessing import visualization as vis

        return vis.render_image(case_dir, density, out, vis.View(view), field, size=(1400, 900))
    except Exception:  # noqa: BLE001
        return None


def _shows_heat_flux(energy: dict) -> bool:
    """Wandbild: Wärmestromdichte, wenn sie sich ergibt (nicht vorgegeben oder null ist)."""
    from cfd_studio.physics.thermal import ThermalSettings

    th = ThermalSettings.from_dict(energy.get("thermal") or {})
    return th.transfers_heat and (th.wall_mode != "heat_flux" or bool(th.wall_overrides))


def _profile_image(case_dir: Path, density: float, out: Path) -> Path | None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib.figure import Figure

        from cfd_studio.postprocessing import visualization as vis

        profile = vis.flow_profile(vis.load_case_result(case_dir, density), density)
        fig = Figure(figsize=(7.5, 4.6), dpi=150)
        vis.plot_profile(profile, fig)
        fig.savefig(out)
        return out
    except Exception:  # noqa: BLE001 – Bericht auch ohne Diagramm erstellen
        return None


def _geometry_image(step_file: Path, roles: dict[int, str], settings: SnappySettings | None,
                    out: Path) -> Path | None:
    try:
        import pyvista as pv

        from cfd_studio.geometry.cad_import import preview_mesh
        from cfd_studio.postprocessing import visualization as vis

        surface = preview_mesh(step_file, roles)
        plotter = pv.Plotter(off_screen=True, window_size=(1400, 900))
        try:
            vis.build_geometry_scene(plotter, surface, refinements=settings.refinements if settings else ())
            plotter.screenshot(str(out))
        finally:
            plotter.close()
        return out
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------
# Bericht
# --------------------------------------------------------------------------

def _cell_markup(text: str) -> str:
    """Zelltext für reportlab: eigene Auszeichnungen bleiben, ein „<“ oder „&“ aus Namen wird als Zeichen gesetzt."""
    text = re.sub(r"&(?!\w+;|#\d+;)", "&amp;", text)
    return re.sub(r"<(?!/?(?:b|i|sub|super|sup)>|font [^<>]*>|/font>|br ?/?>)", "&lt;", text)


def _kit():
    """Schrift, Absatzstile sowie Tabellen- und Bildbaustein (für alle Berichte)."""
    font, bold = _register_font()
    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], fontName=font, fontSize=9.5, leading=13)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10, textColor=colors.HexColor("#555555"))
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontName=bold, fontSize=17, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontName=bold, fontSize=12.5, spaceBefore=10,
                        spaceAfter=4, textColor=colors.HexColor("#1f4e79"))
    cell = ParagraphStyle("cell", parent=body, fontSize=8.5, leading=11, alignment=TA_LEFT)

    def table(rows, widths, header=True):
        from cfd_studio.core.units import convert_text

        data = [[Paragraph(_cell_markup(convert_text(str(c))), cell) for c in r] for r in rows]
        t = Table(data, colWidths=widths, hAlign="LEFT")
        style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c2cc")),
                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
        if header:
            style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5"))]
        t.setStyle(TableStyle(style))
        return t

    def image(path, width=170 * mm, caption=""):
        if path is None or not Path(path).exists():
            return Paragraph("<i>Bild nicht verfügbar (3D-Darstellung ohne Grafikausgabe).</i>", small)
        from reportlab.lib.utils import ImageReader

        w, h = ImageReader(str(path)).getSize()
        parts = [Image(str(path), width=width, height=width * h / w)]
        if caption:
            parts.append(Paragraph(caption, small))
        return KeepTogether(parts)

    return font, body, small, h1, h2, table, image


def _own_images(story, run_dir: Path, h2, image, title: str = "Eigene Darstellungen") -> None:
    """Vom Anwender festgehaltene Standbilder (Knopf „Für Bericht festhalten“)."""
    from cfd_studio.postprocessing.report_images import report_images

    imgs = report_images(run_dir)
    if not imgs:
        return
    story.append(PageBreak())
    story.append(Paragraph(title, h2))
    for path, caption in imgs:
        story.append(image(path, 165 * mm, _decimal_comma(caption)))
        story.append(Spacer(1, 8))


def _parameter_table(story: list, rows: list[list[str]] | None, table, body) -> None:
    """Punkt-, Flächen-, Volumenparameter und XY-Darstellungen des Projekts (Kopfzeile in ``rows[0]``)."""
    if rows:
        story.append(Spacer(1, 4))
        story.append(Paragraph("<b>Ergebnisparameter</b>", body))
        story.append(table(rows, [44 * mm, 52 * mm, 23 * mm, 28 * mm, 23 * mm]))


def build_report(case_dir: Path, out_pdf: Path, project_name: str = "", with_images: bool = True,
                 parameters: list[list[str]] | None = None) -> Path:
    case_dir, out_pdf = Path(case_dir), Path(out_pdf)
    meta = json.loads((case_dir / "cfdstudio_setup.json").read_text(encoding="utf-8"))
    report: ValidationReport = load_report(case_dir)
    if report.results is None:
        raise ValueError("Der Lauf enthält keine Ergebnisse")
    font, body, small, h1, h2, table, image = _kit()

    flow = meta.get("flow", {})
    setup = meta.get("setup", {})
    fluid = setup.get("fluid", flow.get("fluid", {}))
    r = report.results
    run_name = case_dir.name
    story = []

    # ----------------------------------------------------------- Kopf
    story.append(Paragraph(f"Strömungsberechnung – {escape(project_name or run_name)}", h1))
    story.append(Paragraph(
        f"Lauf {run_name} · erstellt {datetime.now():%d.%m.%Y %H:%M} · {APP} "
        f"{meta.get('generator_version', '')} · OpenFOAM ({meta.get('dialect', '').upper()})", small))
    story.append(Spacer(1, 6))
    verdict = "Alle Prüfungen bestanden." if report.passed else "Nicht alle Prüfungen bestanden – siehe Abschnitt 6."
    story.append(Paragraph(
        f"<b>Ergebnis:</b> Druckverlust (Totaldruck) <b>{_de(r.pressure_drop_total)} Pa</b>, "
        f"Volumenstrom {_de(r.flow_rate_inlet * 6e4)} l/min, Verlustbeiwert ζ = {_de(r.zeta_total, 3)}. "
        f"{verdict}", body))

    # ------------------------------------------------------ 1 Geometrie
    story.append(Paragraph("1  Geometrie", h2))
    roles = {int(k): v for k, v in meta.get("roles", {}).items()}
    step_file = Path(meta.get("step_file", ""))
    story.append(Paragraph(
        f"STEP-Datei: {step_file.name or '–'}. Bezugsdurchmesser (Einlass) D = "
        f"{_de(setup.get('diameter', 0) * 1000)} mm.", body))
    rows = [["Fläche", "Zuordnung"]] + [[f"F{k}", ROLE_LABELS.get(v, v)] for k, v in sorted(roles.items())
                                         if v != "wall"]
    rows.append(["alle übrigen", "Wand (Haftbedingung)"])
    story.append(table(rows, [30 * mm, 60 * mm]))
    settings = SnappySettings.from_dict(meta["mesh_settings"]) if meta.get("mesh_settings") else None
    tmp = Path(tempfile.mkdtemp(prefix="cfdstudio_report_"))
    if with_images and step_file.exists():
        story.append(Spacer(1, 4))
        story.append(image(_geometry_image(step_file, roles, settings, tmp / "geometry.png"), 120 * mm,
                           "Geometrie: Einlass blau, Auslass rot, lokale Netze orange."))

    # ------------------------------------------- 2 Fluid und Randbedingungen
    story.append(Paragraph("2  Fluid, Randbedingungen und Modell", h2))
    value = flow.get("inlet_value", 0.0)
    inlet_txt = {
        "velocity": f"Geschwindigkeit {_de(value)} m/s",
        "flow_rate": f"Volumenstrom {_de(value * 6e4)} l/min",
        "mass_flow": f"Massenstrom {_de(value)} kg/s",
        "pressure": f"Totaldruck {_de(value)} Pa über Auslassdruck (Volumenstrom aus der Rechnung)",
    }.get(flow.get("inlet_kind"), "–")
    turb = setup.get("turbulence", "auto")
    model = {"laminar": "laminar", "kOmegaSST": "k-ω SST, Spalding-Wandfunktion",
             "realizableKE": "k-ε realizable, Spalding-Wandfunktion"}.get(
        meta.get("resolved_turbulence", turb), turb)
    if turb == "auto":
        model = ("laminar" if r.reynolds < 2300 else "k-ω SST, Spalding-Wandfunktion") + " (automatisch)"
    rows = [["Größe", "Wert"],
            ["Fluid", fluid.get("name", "–")],
            ["Dichte ρ", f"{_de(fluid.get('density', 0))} kg/m³"],
            ["Dynamische Viskosität μ", f"{_de(fluid.get('dynamic_viscosity', 0) * 1000)} mPa·s"],
            ["Einlass", f"{inlet_txt}, senkrecht zur Einlassfläche, Turbulenzgrad "
                        f"{_de(flow.get('turbulence_intensity', 0.05) * 100, 2)} %"],
            ["Auslass", "statischer Druck 0 Pa, Rückströmung unterbunden"],
            ["Wand", "Haftbedingung, " + (f"Sandrauheit k_s = {_de(setup.get('wall_roughness', 0) * 1000, 3)} mm "
                                          "(Rauheits-Wandfunktion)" if setup.get("wall_roughness") else
                                          "hydraulisch glatt")],
            ["Strömungsmodell", f"stationär, inkompressibel, {model}"],
            ["Reynolds-Zahl (Einlass)", _int(r.reynolds)]]
    energy = report.energy
    if energy:
        th = energy.get("thermal") or {}
        rows += [["Wärmekapazität c_p / Wärmeleitfähigkeit λ",
                  f"{_de(fluid.get('cp', 0))} J/(kg·K) / {_de(fluid.get('conductivity', 0), 3)} W/(m·K)"],
                 ["Wärmeübertragung", "Energiegleichung auf dem Strömungsfeld (erzwungene Konvektion, konstante "
                                      "Stoffwerte, ohne Auftrieb); Wand: thermische Wandfunktion nach Jayatilleke"
                                      if turb != "laminar" and r.reynolds >= 2300 else
                                      "Energiegleichung auf dem Strömungsfeld (erzwungene Konvektion, konstante "
                                      "Stoffwerte, ohne Auftrieb)"],
                 ["Thermische Randbedingungen", _decimal_comma(energy_rows(energy)[0][1]) if th else "–"]]
    story.append(table(rows, [55 * mm, 115 * mm]))

    # ----------------------------------------------------------- 3 Netz
    story.append(Paragraph("3  Netz", h2))
    m = report.mesh or meta.get("mesh_quality") or {}
    rows = [["Größe", "Wert"]]
    if settings:
        d = setup.get("diameter", 0.0)
        level = f"Stufe {settings.global_level}" if settings.global_level else "benutzerdefiniert"
        rows += [["Verfahren", "snappyHexMesh, hexaederdominant mit Grenzschichtlagen"],
                 ["Globales Netz", f"{level}: Grundzelle D/{_de(settings.cells_per_diameter, 3)} = "
                                   f"{_de(settings.base_cell_size(d) * 1000, 3)} mm, Wandverfeinerung "
                                   f"{settings.surface_level} Stufe(n)"],
                 ["Grenzschicht", f"{settings.n_layers} Lagen, Wachstumsfaktor {_de(settings.expansion_ratio, 3)}"],
                 ["Engstellen", f"mind. {settings.gap_cells} Zellen über Spalt" if settings.gap_cells else "aus"]]
    if m:
        rows += [["Zellen", f"{_int(m.get('cells', 0))} (Hexaeder {_int(m.get('hexahedra', 0))}, Prismen "
                            f"{_int(m.get('prisms', 0))}, Polyeder {_int(m.get('polyhedra', 0))})"],
                 ["Nichtorthogonalität", f"max. {_de(m.get('max_non_ortho', 0), 3)}°, Mittel "
                                         f"{_de(m.get('avg_non_ortho', 0), 3)}°"],
                 ["Schiefe", f"max. {_de(m.get('max_skewness', 0), 3)}"]]
        if m.get("layer_coverage") is not None:
            rows.append(["Grenzschichtabdeckung", f"{_de(m['layer_coverage'], 3)} % der Wand"])
    story.append(table(rows, [55 * mm, 115 * mm]))
    if settings and settings.refinements:
        story.append(Spacer(1, 4))
        rows = [["Lokales Netz", "Art", "Stufe", "Bereich"]]
        for ref in settings.refinements:
            rows.append([ref.label, KIND_LABELS[ref.kind], str(ref.level), ref.describe()])
        story.append(table(rows, [32 * mm, 22 * mm, 14 * mm, 102 * mm]))

    # ------------------------------------------------- 4 Solver/Konvergenz
    story.append(Paragraph("4  Solver und Konvergenz", h2))
    story.append(Paragraph(
        f"SIMPLE-Verfahren (stationär), {report.iterations} Iterationen, "
        f"{STATUS_LABELS.get(report.solver_status, report.solver_status)}, Rechenzeit "
        f"{_de(report.wall_time_s, 3)} s mit {report.n_processes} Prozess(en). Letzte Residuen: "
        + ", ".join(f"{k} {v:.1e}" for k, v in report.final_residuals.items()) + ".", body))
    if with_images and (case_dir / "log.solver").exists():
        story.append(image(residual_plot(case_dir / "log.solver", tmp / "residuals.png"), 165 * mm))

    # ---------------------------------------------------- 5 Ergebnisse
    story.append(Paragraph("5  Ergebnisse", h2))
    rows = [["Größe", "Wert"],
            ["Volumenstrom Einlass", f"{_de(r.flow_rate_inlet * 6e4)} l/min ({_de(r.flow_rate_inlet * 3600)} m³/h)"],
            ["Massenstrom", f"{_de(r.mass_flow)} kg/s"],
            ["Mittlere Geschwindigkeit Einlass", f"{_de(r.mean_velocity_inlet)} m/s"],
            ["Maximale Geschwindigkeit", f"{_de(r.max_velocity)} m/s"],
            ["Druckverlust (Totaldruck, massenstromgewichtet)", f"{_de(r.pressure_drop_total)} Pa"],
            ["Statische Druckdifferenz (flächengemittelt)", f"{_de(r.pressure_drop_static)} Pa"],
            ["Verlustbeiwert ζ (bezogen auf ½ρŪ² am Einlass)", _de(r.zeta_total, 4)],
            ["Hydraulische Verlustleistung P = Q·Δp_t", f"{_de(r.flow_rate_inlet * r.pressure_drop_total)} W"],
            ["Massenbilanzfehler", f"{abs(r.mass_imbalance):.1e}"]]
    story.append(table(rows, [85 * mm, 85 * mm]))
    if r.openings:
        story.append(Spacer(1, 4))
        with_t = any(o.temperature is not None for o in r.openings)
        rows = [["Öffnung", "Volumenstrom", "Anteil", "Geschwindigkeit", "Totaldruck"] + (["Temperatur"] if with_t else [])]
        for o in r.openings:
            rows.append([f"{ROLE_LABELS[o.role]} F{o.face}", f"{_de(o.flow_rate * 6e4)} l/min",
                         f"{o.share * 100:.1f} %".replace(".", ","), f"{_de(o.mean_velocity, 3)} m/s",
                         f"{_de(o.p_total)} Pa"]
                        + ([f"{_de(o.temperature, 4)} °C" if o.temperature is not None else "–"] if with_t else []))
        widths = [34 * mm, 34 * mm, 22 * mm, 36 * mm, 34 * mm]
        if with_t:
            widths = [30 * mm, 30 * mm, 18 * mm, 30 * mm, 30 * mm, 32 * mm]
        story.append(table(rows, widths))
    if energy:
        story.append(Spacer(1, 4))
        story.append(Paragraph("<b>Wärmeübertragung</b>", body))
        rows = [["Größe", "Wert"]] + [[k, _decimal_comma(v)]
                                     for k, v in energy_rows(energy)[1 if energy.get("thermal") else 0:]]
        story.append(table(rows, [85 * mm, 85 * mm]))
    _parameter_table(story, parameters, table, body)
    if with_images:
        prof = _profile_image(case_dir, float(fluid.get("density", 1000.0)), tmp / "profile.png")
        if prof is not None:
            story.append(Spacer(1, 4))
            story.append(image(prof, 150 * mm, "Verlauf entlang der Strömung (Mittel über Stromlinien ab dem "
                                               "Einlass): Abfall des Totaldrucks zeigt den Ort der Verluste."))

    # ------------------------------------------------------ 6 Prüfungen
    story.append(Paragraph("6  Prüfungen", h2))
    rows = [["Prüfung", "Ergebnis", "Erläuterung"]]
    for c in report.checks:
        rows.append([CHECK_LABELS.get(c.name, c.name), "bestanden" if c.passed else "NICHT bestanden", c.message])
    story.append(table(rows, [32 * mm, 30 * mm, 108 * mm]))
    notes = [i.message for i in report.issues if i.severity.value != "info"]
    if notes:
        story.append(Spacer(1, 4))
        story.append(Paragraph("<b>Hinweise:</b> " + " ".join(notes), body))

    # -------------------------------------------------- 7 Darstellungen
    if with_images:
        story.append(PageBreak())
        story.append(Paragraph("7  Strömungsbild", h2))
        density = float(fluid.get("density", 1000.0))
        for view, field, caption in (
            ("longitudinal", "U_mag", "Geschwindigkeitsbetrag im Mittelschnitt"),
            ("wall", "p_pa", "Statischer Druck an der Wand"),
            ("streamlines", "U_mag", "Stromlinien ab dem Einlass, gefärbt nach Geschwindigkeit"),
            ("vectors", "U_mag", "Geschwindigkeitsvektoren im Längsschnitt (Ablösungen, Rückströmung)"),
        ) + ((("longitudinal", "T", "Temperatur im Mittelschnitt"),
               ("wall", "wallHeatFlux" if _shows_heat_flux(energy) else "T",
                "Wärmestromdichte an der Wand" if _shows_heat_flux(energy)
                else "Wandtemperatur")) if energy else ()):
            story.append(image(_render(case_dir, density, tmp / f"{view}_{field}.png", view, field), 150 * mm,
                               caption))
            story.append(Spacer(1, 6))

    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "Die Berechnung ist stationär und inkompressibel mit konstanten Stoffwerten; Ergebnisse gelten "
        "für die angegebenen Randbedingungen. Netzunabhängigkeit ist mit einer Netzstudie zu bestätigen. "
        "OpenFOAM® ist eine Marke der OpenCFD Ltd.; diese Software wird nicht von OpenCFD Ltd. unterstützt "
        "oder vertrieben.", small))

    _own_images(story, case_dir, h2, image)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(20 * mm, 10 * mm, f"{APP} – {project_name or run_name} – {run_name}")
        canvas.drawRightString(190 * mm, 10 * mm, f"Seite {doc.page}")
        canvas.restoreState()

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out_pdf), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm,
                            title=f"Strömungsberechnung {project_name}", author=APP)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out_pdf


def build_series_report(series_dir: Path, out_pdf: Path, project_name: str = "") -> Path:
    """PDF-Bericht einer Kennlinie oder Netzstudie (mehrere Rechnungen in einem Ordner)."""
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.figure import Figure

    from cfd_studio.core.step_workflow import read_curve, read_study
    from cfd_studio.postprocessing.series_plots import plot_curve, plot_study

    series_dir, out_pdf = Path(series_dir), Path(out_pdf)
    curve, study = read_curve(series_dir), read_study(series_dir)
    if curve is None and study is None:
        raise ValueError("Der Ordner enthält weder eine Kennlinie noch eine Netzstudie")
    font, body, small, h1, h2, table, image = _kit()
    name = series_dir.name
    first = series_dir / (curve.points[0].run_dir if curve else study.levels[0].run_dir)
    try:
        meta = json.loads((first / "cfdstudio_setup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    flow = meta.get("flow", {})
    fluid = flow.get("fluid", {})
    kind = "Anlagenkennlinie" if curve else "Netzstudie"
    story = [Paragraph(f"{kind} – {escape(project_name or name)}", h1),
             Paragraph(f"{name} · erstellt {datetime.now():%d.%m.%Y %H:%M} · {APP}", small), Spacer(1, 6)]

    story.append(Paragraph("1  Fall", h2))
    rows = [["Größe", "Wert"], ["Geometrie", Path(meta.get("step_file", "–")).name],
            ["Fluid", fluid.get("name", "–")],
            ["Dichte / Viskosität", f"{_de(fluid.get('density', 0))} kg/m³ / "
                                     f"{_de(fluid.get('dynamic_viscosity', 0) * 1000)} mPa·s"]]
    th = flow.get("thermal")
    if th:
        from cfd_studio.physics.thermal import ThermalSettings

        rows.append(["Wärmeübertragung", _decimal_comma(ThermalSettings.from_dict(th).describe())])
    story.append(table(rows, [55 * mm, 115 * mm]))

    fig = Figure(figsize=(7.5, 5.0 if curve else 6.0), dpi=150)
    tmp = Path(tempfile.mkdtemp(prefix="cfdstudio_"))
    if curve:
        story.append(Paragraph("2  Punkte", h2))
        unit = {"velocity": "m/s", "flow_rate": "l/min", "mass_flow": "kg/s", "pressure": "Pa"}.get(
            curve.inlet_kind, "")
        factor = 6e4 if curve.inlet_kind == "flow_rate" else 1.0
        rows = [["Punkt", "Vorgabe", "Volumenstrom", "Δp Totaldruck", "ζ", "Status"]]
        for pt in curve.points:
            rows.append([pt.run_dir, f"{_de(pt.inlet_value * factor)} {unit}",
                         "–" if pt.flow_rate is None else f"{_de(pt.flow_rate * 6e4)} l/min",
                         "–" if pt.pressure_drop is None else f"{_de(pt.pressure_drop)} Pa",
                         "–" if pt.zeta is None else _de(pt.zeta, 4),
                         STATUS_LABELS.get(pt.status, pt.status)])
        story.append(table(rows, [22 * mm, 28 * mm, 30 * mm, 30 * mm, 18 * mm, 42 * mm]))
        story.append(Paragraph("3  Kennlinie", h2))
        if curve.exponent is not None:
            a_lmin = curve.coefficient * (1 / 6e4) ** curve.exponent
            story.append(Paragraph(
                f"<b>Δp = {_de(a_lmin)} · Q<super>{_de(curve.exponent, 3)}</super></b> (Q in l/min, Δp in Pa); "
                f"größte Abweichung der Punkte {_de(curve.fit_error * 100, 2)} %.", body))
        story.append(Paragraph(_decimal_comma(curve.message), small))
        if curve.pump:
            op = curve.operating_point()
            story.append(Paragraph(
                "<b>Betriebspunkt mit der eingegebenen Pumpenkennlinie:</b> "
                + (f"{_de(op[0] * 3600, 3)} m³/h ({_de(op[0] * 6e4)} l/min) bei {_de(op[1])} Pa."
                   + (" <b>Außerhalb der gerechneten Punkte – Wert extrapoliert, Punkt nachrechnen.</b>"
                      if curve.extrapolated(op[0]) else "")
                   if op else "kein Schnittpunkt im Bereich der Pumpenkennlinie."), body))
        plot_curve(curve, fig)
    else:
        story.append(Paragraph("2  Netze", h2))
        rows = [["Netz", "Faktor", "Zellen", "Δp Totaldruck", "ζ", "Wärmestrom", "Status"]]
        for i, lv in enumerate(sorted(study.levels, key=lambda lv: lv.cells), 1):
            rows.append([str(i), _de(lv.factor, 3), _int(lv.cells), f"{_de(lv.pressure_drop)} Pa", _de(lv.zeta, 4),
                         "–" if lv.heat_flow is None else f"{_de(lv.heat_flow)} W",
                         STATUS_LABELS.get(lv.status, lv.status)])
        story.append(table(rows, [14 * mm, 16 * mm, 24 * mm, 30 * mm, 18 * mm, 28 * mm, 40 * mm]))
        story.append(Paragraph("3  Bewertung", h2))
        verdict = "netzunabhängig" if study.passed else "Netzunabhängigkeit NICHT nachgewiesen"
        story.append(Paragraph(f"<b>Ergebnis: {verdict}.</b> " + _decimal_comma(study.message), body))
        story.append(Paragraph(
            "Verfahren: GCI nach Celik et al. (2008) bei monotoner Konvergenz (Grenze 5 %), halbe Spannweite "
            "nach Stern et al. (2001) bei Oszillation (Grenze ±2,5 %); zunehmende Änderung bei Verfeinerung gilt "
            "als netzabhängig.", small))
        plot_study(study, fig)
    fig.savefig(tmp / "series.png")
    story.append(Spacer(1, 4))
    story.append(image(tmp / "series.png", 160 * mm))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(20 * mm, 10 * mm, f"{APP} – {project_name or name} – {kind}")
        canvas.drawRightString(190 * mm, 10 * mm, f"Seite {doc.page}")
        canvas.restoreState()

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out_pdf), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title=f"{kind} {project_name}", author=APP)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out_pdf


class _Sec(Flowable):
    """Unsichtbare Kapitelmarke (zum Ausblenden und Neunummerieren der Kapitel nach Berichtsvorlage)."""

    def __init__(self, key: str):
        super().__init__()
        self.key = key

    def wrap(self, *_):
        return 0, 0

    def draw(self):
        pass


def _apply_sections(story: list, template) -> list:
    """Marken entfernen; bei Vorlage nicht gewählte Kapitel weglassen und die Nummern der übrigen neu vergeben."""
    import re

    out, skip, n = [], False, 0
    for item in story:
        if isinstance(item, _Sec):
            skip = template is not None and not template.enabled(item.key)
            continue
        if skip:
            continue
        if template is not None and isinstance(item, Paragraph) and item.style.name == "h2":
            m = re.match(r"^(\d+)\s+(.*)$", item.text, re.S)
            if m:
                n += 1
                item = Paragraph(f"{n}  {m.group(2)}", item.style)
        out.append(item)
    return out


def _template_head(template, kit_small, kit_body) -> list:
    """Firmenkopf: Logo links, Firmenname rechts, Vertraulichkeitsvermerk darunter."""
    if template is None or not (template.company or template.logo or template.confidential):
        return []
    from reportlab.lib.utils import ImageReader

    cells = [""]
    if template.logo and Path(template.logo).is_file():
        w, h = ImageReader(template.logo).getSize()
        height = 14 * mm
        cells[0] = Image(template.logo, width=height * w / h, height=height)
    name_style = ParagraphStyle("firma", parent=kit_body, fontSize=11, alignment=2)
    cells.append(Paragraph(f"<b>{escape(template.company)}</b>" if template.company else "", name_style))
    head = Table([cells], colWidths=[85 * mm, 87 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, 0), 0.6,
                                                                       colors.HexColor(template.accent))]))
    out = [head]
    if template.confidential:
        out.append(Paragraph(f"<font color='#b3261e'><b>{escape(template.confidential)}</b></font>", kit_small))
    out.append(Spacer(1, 4))
    return out


def _footer_fn(template, project_name: str, font: str):
    text = (template.footer if template is not None and template.footer else f"{APP} – {project_name}")
    conf = template.confidential if template is not None else ""

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(18 * mm, 9 * mm, text + (f" · {conf}" if conf else ""))
        canvas.drawRightString(192 * mm, 9 * mm, f"Seite {doc.page}")
        canvas.restoreState()
    return footer


def build_cht_report(run_dir: Path, out_pdf: Path, project_name: str = "", symmetry: bool = False,
                     mesh_study: tuple | None = None, reference: dict | None = None,
                     images: list[tuple[Path, str]] | None = None,
                     max_rows: list[tuple[str, ...]] | None = None,
                     surface_rows: list[tuple[str, ...]] | None = None,
                     geometry=None, commentary: str | None = None, template=None,
                     parameters: list[list[str]] | None = None) -> Path:
    """Bericht einer gekoppelten Wärmetauscher-Rechnung (Baugruppe mit Fluiden und Festkörpern).
    ``template``: :class:`~cfd_studio.postprocessing.report_template.ReportTemplate` (Firmenkopf, Titel, Kapitel);
    ohne Vorlage der Standardbericht."""
    from cfd_studio.core.cht_workflow import read_cht
    from cfd_studio.postprocessing import cht_results
    from cfd_studio.solver.cht_case import ChtSetup, material_label

    run_dir, out_pdf = Path(run_dir), Path(out_pdf)
    s = read_cht(run_dir)
    if s is None:
        raise ValueError("Der Lauf enthält keine Ergebnisse")
    d = cht_results.evaluate(run_dir, s, symmetry=symmetry)
    d["reference"] = reference or {}
    font, body, small, h1, h2, table, image = _kit()
    if template is not None:
        template.validate()
        h2 = ParagraphStyle("h2", parent=h2, textColor=colors.HexColor(template.accent))
    title = (template.title if template is not None and template.title else "Wärmetauscher-Berechnung")
    by = f" · Bearbeiter {escape(template.author)}" if template is not None and template.author else ""
    story = _template_head(template, small, body) + [
             Paragraph(f"{escape(title)} – {escape(project_name or run_dir.name)}", h1),
             Paragraph(f"Lauf {run_dir.name} · erstellt {datetime.now():%d.%m.%Y %H:%M}{by} · {APP} · "
                       f"Löser: {s.get('solver') or 'CFD Studio (Strömung OpenFOAM, gekoppelte Energie)'}", small),
             Spacer(1, 6)]
    x = d.get("exchanger") or {}
    if x:
        txt = f"<b>Ergebnis:</b> übertragener Wärmestrom <b>{_de(x['heat_flow'])} W</b>"
        if symmetry:
            txt += f" (Halbmodell; ganzes Bauteil {_de(x['heat_flow_full'])} W)"
        if x.get("kA"):
            txt += f", kA = {_de(x['kA'], 3)} W/K"
        if x.get("effectiveness"):
            txt += f", ε = {_de(x['effectiveness'], 3)}"
        from cfd_studio.core.units import convert_text

        story.append(Paragraph(_decimal_comma(convert_text(txt)) + ".", body))
    setup = ChtSetup.from_dict(s["setup"]) if s.get("setup") else None
    if setup is not None:
        story.append(_Sec("eingaben"))
        story.append(Paragraph("1  Eingaben", h2))
        rows = [["Fluid", "Art", "Vorgabe am Einlass", "Eintrittstemperatur", "Auslassdruck"]]
        for f in setup.fluids:
            unit = "kg/h" if f.flow_kind == "mass_flow" else "m³/h"
            rows.append([f.name, "Gas" if f.kind == "gas" else "Flüssigkeit",
                         f"{_de(f.flow_value * 3600)} {unit}", f"{_de(f.t_inlet)} °C", f"{_de(f.p_outlet / 1e5)} bar"])
        story.append(table(rows, [30 * mm, 25 * mm, 40 * mm, 35 * mm, 30 * mm]))
        story.append(Spacer(1, 4))
        if rows := _opening_rows(setup):
            story.append(table(rows, [28 * mm, 40 * mm, 34 * mm, 34 * mm, 24 * mm]))
            story.append(Spacer(1, 4))
        rows = [["Festkörper", "Werkstoff", "λ [W/(m·K)]", "Teile"]]
        for so in setup.solids:
            rows.append([so.name, material_label(so.material), _de(so.props()[0]), str(len(so.bodies))])
        story.append(table(rows, [35 * mm, 60 * mm, 30 * mm, 20 * mm]))
        story.append(Spacer(1, 4))
        if setup.walls:
            from cfd_studio.solver.cht_case import WALL_KINDS

            rows = [["Wand-Randbedingung", "Art", "Werte", "Flächen"]]
            for w in setup.walls:
                rows.append([w.name, WALL_KINDS[w.kind], _decimal_comma(w.describe()),
                             ", ".join(s.get("body_names", {}).get(t.replace("__aussen", ""), t.replace("__aussen", ""))
                                       if not t.startswith("fluid:") else f"Fluid {t[6:]}" for t in w.targets)])
            story.append(table(rows, [35 * mm, 38 * mm, 55 * mm, 42 * mm]))
            story.append(Paragraph("Nicht aufgeführte Außenflächen sind adiabat.", small))
        else:
            story.append(Paragraph("Alle Außenflächen adiabat (keine Wärmeabgabe an die Umgebung).", small))
        story.append(Paragraph(
            f"Netz: Grundzelle {_de(setup.cell_size * 1000)} mm, "
            f"Verfeinerung an Flächen Stufe {setup.surface_level}"
            + (f", {setup.layers} Grenzschichtzellen" if setup.layers else "") + ". "
            + ("Löser OpenFOAM chtMultiRegionSimpleFoam." if s.get("solver") == "chtMultiRegionSimpleFoam" else
               "Löser CFD Studio" + (", temperaturabhängige Stoffwerte je Zelle" if setup.temperature_dependent else
                                     ", Stoffwerte bei mittlerer Temperatur")
               + (", Kondensation gerechnet" if setup.condensation else "") + ".")
            + (" Halbmodell mit Symmetrieebene; Wärmeströme und Massenströme gelten für die Hälfte."
               if symmetry else ""), small))
    story.append(_Sec("ergebnisse"))
    story.append(Paragraph("2  Ergebnisse", h2))
    rows, last = [["Größe", "Wert", "Bemerkung"]], None
    section_rows, note_rows = [], []
    for sec, label, value, note in cht_results.result_rows(s, d):
        if sec != last:
            section_rows.append(len(rows))
            rows.append([f"<b>{sec}</b>", "", ""])
            last = sec
        if label == "⚠":                     # Hinweis über die ganze Breite
            note_rows.append(len(rows))
            rows.append([f"<font color='#b3261e'>⚠ {_decimal_comma(value)}</font>", "", ""])
            continue
        rows.append([label, _decimal_comma(value), _decimal_comma(note)])
    t = table(rows, [62 * mm, 38 * mm, 70 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, r), (-1, r), colors.HexColor("#f1f4f7")) for r in section_rows]
                          + [("SPAN", (0, r), (-1, r)) for r in section_rows + note_rows]))
    story.append(t)
    _parameter_table(story, parameters, table, body)
    if max_rows:
        story.append(_Sec("maxtemp"))
        story.append(Paragraph("3  Maximaltemperaturen je Bauteil", h2))
        rows = [["Bauteil / Fluid", "Werkstoff", "T max", "T mittel", "Richtwert", "Bewertung"]]
        rows += [[_decimal_comma(c) for c in r[:6]] for r in max_rows]
        story.append(table(rows, [52 * mm, 34 * mm, 18 * mm, 20 * mm, 20 * mm, 28 * mm]))
        story.append(Paragraph("Richtwert: übliche obere Dauertemperatur des Werkstoffs, nur zur Orientierung.",
                               small))
    if surface_rows:
        story.append(_Sec("flaechen"))
        story.append(Paragraph("Oberflächenparameter je Bauteil und Nachbar", h2))
        rows = [["Bauteil", "Nachbar", "Fläche", "T mittel", "T max", "Wärmestrom", "W.-Stromdichte"]]
        rows += [[_decimal_comma(c) for c in r] for r in surface_rows]
        story.append(table(rows, [42 * mm, 30 * mm, 18 * mm, 18 * mm, 18 * mm, 20 * mm, 24 * mm]))
    if mesh_study:                       # (Name, Kopf, Zeilen, Text) der Netzstudie, zu der der Lauf gehört
        name, header, mrows, text = mesh_study
        story.append(_Sec("netzstudie"))
        story.append(Paragraph(f"Netzunabhängigkeit ({name})", h2))
        story.append(Paragraph(_decimal_comma(text), small))
        story.append(table([header] + [[_decimal_comma(c) for c in r] for r in mrows],
                           [44 * mm, 18 * mm, 18 * mm, 18 * mm, 22 * mm, 20 * mm, 34 * mm]))
        story.append(Paragraph("GCI nach Celik et al. (2008), Grenze 5 %; bei oszillierender Konvergenz halbe "
                               "Spannweite, Grenze 2,5 %. Temperaturen bewertet als Änderung gegenüber dem Eintritt.",
                               small))
    yp = cht_results.yplus_statistics(run_dir, s)
    if yp:
        story.append(_Sec("yplus"))
        story.append(Paragraph("Wand y⁺ (Grenzschichtauflösung)", h2))
        rows = [["Fluid", "y⁺ min", "y⁺ Mittel", "y⁺ max", "< 5", "5 … 30", "> 30"]]
        for x in yp:
            sh = x["shares"]
            rows.append([x["fluid"], f"{x['min']:.3g}", f"{x['mean']:.3g}", f"{x['max']:.3g}",
                         f"{(sh['< 1'] + sh['1 … 5']) * 100:.0f} %", f"{sh['5 … 30'] * 100:.0f} %",
                         f"{(sh['30 … 300'] + sh['> 300']) * 100:.0f} %"])
        story.append(table([[_decimal_comma(c) for c in r] for r in rows],
                           [30 * mm, 20 * mm, 22 * mm, 20 * mm, 20 * mm, 22 * mm, 20 * mm]))
        lay = getattr(setup, "layers", 0) if setup is not None else 0
        story.append(Paragraph(
            "Anteile der Wandfläche. y⁺ ≲ 5: Grenzschicht aufgelöst; 30 … 300: Wandfunktion; 5 … 30: "
            "Übergangsbereich (am ungenauesten). "
            + (f"Netz mit {lay} Grenzschichtzellen." if lay else "Netz ohne Grenzschichtzellen."), small))
    story.append(_Sec("bilder"))
    if images:
        story.append(PageBreak())
        story.append(Paragraph(f"{4 if max_rows else 3}  Darstellungen", h2))
        for path, caption in images:
            story.append(image(path, 165 * mm, caption))
            story.append(Spacer(1, 6))
    _own_images(story, run_dir, h2, image, f"{(4 if max_rows else 3) + (1 if images else 0)}  Eigene Darstellungen")
    if geometry is not None:
        from cfd_studio.postprocessing import cad_data

        story.append(_Sec("anhang_a"))
        story.append(PageBreak())
        story.append(Paragraph("Anhang A  Bauteile und Geometrie", h2))
        t = cad_data.totals(geometry, setup)
        story.append(Paragraph(
            _decimal_comma(f"Gesamtmaße {t['size_mm'][0]:.0f} × {t['size_mm'][1]:.0f} × {t['size_mm'][2]:.0f} mm, "
                           f"{t['bodies']} Bauteile, Festkörpervolumen {t['solid_volume_cm3']:.0f} cm³, "
                           f"Fluidvolumen {t['fluid_volume_cm3']:.0f} cm³"
                           + (f", Masse {t['mass_kg']:.2f} kg" if t["mass_kg"] else "") + "."), body))
        head, rows = cad_data.body_table(geometry, setup)
        story.append(table([head] + [[_decimal_comma(c) for c in r] for r in rows],
                           [14 * mm, 38 * mm, 36 * mm, 20 * mm, 30 * mm, 16 * mm, 18 * mm]))
        story.append(Paragraph("Ø Innenkugel: Durchmesser der größten Kugel im Bauteil; bei dünnen Wänden, Blechen "
                               "und Rohren entspricht er der Wandstärke.", small))
        story.append(Spacer(1, 6))
        head, rows = cad_data.fluid_table(geometry)
        story.append(table([head] + [[_decimal_comma(c) for c in r] for r in rows],
                           [26 * mm, 24 * mm, 30 * mm, 90 * mm]))
    if commentary and commentary.strip():
        story.append(_Sec("anhang_b"))
        story.append(Paragraph("Anhang B  Bewertung und Empfehlungen (KI-Assistent)", h2))
        story.append(Paragraph("Vom KI-Assistenten auf Basis der obigen Zahlen verfasst; vor Verwendung fachlich "
                               "prüfen. Die Zahlen des Berichts stammen aus der Rechnung, nicht aus diesem Text.",
                               small))
        for para in [x for x in commentary.strip().split("\n") if x.strip()]:
            story.append(Paragraph(_decimal_comma(escape(para)), body))
    story = _apply_sections(story, template)
    doc = SimpleDocTemplate(str(out_pdf), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title=f"{title} {project_name}",
                            author=(template.author if template is not None and template.author else APP))
    if template is not None:
        footer = _footer_fn(template, project_name, font)
        doc.build(story, onFirstPage=footer, onLaterPages=footer)
    else:
        doc.build(story)
    return out_pdf


def build_cht_report_docx(run_dir: Path, out_docx: Path, project_name: str = "", symmetry: bool = False,
                          reference: dict | None = None, images: list[tuple[Path, str]] | None = None,
                          max_rows: list[tuple[str, ...]] | None = None, geometry=None,
                          commentary: str | None = None, template=None,
                          parameters: list[list[str]] | None = None) -> Path:
    """Bericht als Word-Datei (.docx) mit Firmenkopf, Eingaben, Ergebnissen, Maximaltemperaturen, Bildern,
    Bauteiltabelle und Bewertung. Inhalt wie der PDF-Bericht, die Tabellen sind aber vereinfacht; Kapitel und
    Kopf richten sich nach der Berichtsvorlage."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt, RGBColor

    from cfd_studio.core.cht_workflow import read_cht
    from cfd_studio.postprocessing import cht_results
    from cfd_studio.solver.cht_case import ChtSetup, material_label

    run_dir, out_docx = Path(run_dir), Path(out_docx)
    s = read_cht(run_dir)
    if s is None:
        raise ValueError("Der Lauf enthält keine Ergebnisse")
    if template is not None:
        template.validate()
    d = cht_results.evaluate(run_dir, s, symmetry=symmetry)
    d["reference"] = reference or {}

    def on(key):
        return template is None or template.enabled(key)

    doc = docx.Document()
    for sec in doc.sections:
        sec.left_margin = sec.right_margin = Mm(20)
    accent = RGBColor.from_string((template.accent if template else "#1f4e79").lstrip("#").upper())
    n = [0]

    def heading(text: str, numbered: bool = True) -> None:
        if numbered:
            n[0] += 1
            text = f"{n[0]}  {text}"
        h = doc.add_heading(text, level=2)
        for r in h.runs:
            r.font.color.rgb = accent

    def grid(rows: list[list[str]], widths_mm: list[float] | None = None) -> None:
        t = doc.add_table(rows=len(rows), cols=len(rows[0]))
        t.style = "Light Grid Accent 1"
        for i, row in enumerate(rows):
            for j, c in enumerate(row):
                cell = t.cell(i, j)
                cell.text = _decimal_comma(str(c))
                for par in cell.paragraphs:
                    for r in par.runs:
                        r.font.size = Pt(8.5)
                        r.bold = i == 0
        doc.add_paragraph()

    if template is not None and (template.logo or template.company):
        head = doc.add_paragraph()
        if template.logo and Path(template.logo).is_file():
            head.add_run().add_picture(template.logo, height=Mm(14))
        if template.company:
            r = head.add_run("   " + template.company)
            r.bold = True
            r.font.size = Pt(12)
    if template is not None and template.confidential:
        p = doc.add_paragraph()
        r = p.add_run(template.confidential)
        r.bold = True
        r.font.color.rgb = RGBColor(0xB3, 0x26, 0x1E)
    title = template.title if template is not None and template.title else "Wärmetauscher-Berechnung"
    doc.add_heading(f"{title} – {project_name or run_dir.name}", level=1)
    by = f" · Bearbeiter {template.author}" if template is not None and template.author else ""
    meta = doc.add_paragraph(f"Lauf {run_dir.name} · erstellt {datetime.now():%d.%m.%Y %H:%M}{by} · {APP}")
    for r in meta.runs:
        r.font.size = Pt(8.5)
    x = d.get("exchanger") or {}
    if x:
        doc.add_paragraph(_decimal_comma(f"Übertragener Wärmestrom {_de(x['heat_flow'])} W"
                                         + (f" (Halbmodell; ganzes Bauteil {_de(x['heat_flow_full'])} W)"
                                            if symmetry else "")
                                         + (f", ε = {_de(x['effectiveness'], 3)}" if x.get("effectiveness") else "")
                                         + "."))
    setup = ChtSetup.from_dict(s["setup"]) if s.get("setup") else None
    if setup is not None and on("eingaben"):
        heading("Eingaben")
        rows = [["Fluid", "Art", "Vorgabe am Einlass", "Eintrittstemperatur", "Auslassdruck"]]
        for f in setup.fluids:
            unit = "kg/h" if f.flow_kind == "mass_flow" else "m³/h"
            rows.append([f.name, "Gas" if f.kind == "gas" else "Flüssigkeit", f"{_de(f.flow_value * 3600)} {unit}",
                         f"{_de(f.t_inlet)} °C", f"{_de(f.p_outlet / 1e5)} bar"])
        grid(rows)
        if rows := _opening_rows(setup):
            grid(rows)
        rows = [["Festkörper", "Werkstoff", "λ [W/(m·K)]", "Teile"]]
        for so in setup.solids:
            rows.append([so.name, material_label(so.material), _de(so.props()[0]), str(len(so.bodies))])
        grid(rows)
    if on("ergebnisse"):
        heading("Ergebnisse")
        rows = [["Größe", "Wert", "Bemerkung"]]
        for sec, label, value, note in cht_results.result_rows(s, d):
            if label == "⚠":
                rows.append([f"⚠ {value}", "", ""])
            else:
                rows.append([f"{sec}: {label}", value, note])
        grid(rows)
        if parameters:
            doc.add_paragraph("Ergebnisparameter").runs[0].bold = True
            grid(parameters)
    if max_rows and on("maxtemp"):
        heading("Maximaltemperaturen je Bauteil")
        grid([["Bauteil / Fluid", "Werkstoff", "T max", "T mittel", "Richtwert", "Bewertung"]]
             + [list(r[:6]) for r in max_rows])
    yp = cht_results.yplus_statistics(run_dir, s) if on("yplus") else []
    if yp:
        heading("Wand y⁺ (Grenzschichtauflösung)")
        grid([["Fluid", "y⁺ min", "y⁺ Mittel", "y⁺ max", "Bewertung"]]
             + [[x["fluid"], f"{x['min']:.3g}", f"{x['mean']:.3g}", f"{x['max']:.3g}", x["rating"]] for x in yp])
    if images and on("bilder"):
        heading("Darstellungen")
        for path, caption in images:
            if path is not None and Path(path).exists():
                doc.add_picture(str(path), width=Mm(165))
                doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                cp = doc.add_paragraph(caption)
                for r in cp.runs:
                    r.font.size = Pt(8)
    if geometry is not None and on("anhang_a"):
        from cfd_studio.postprocessing import cad_data

        heading("Anhang A  Bauteile und Geometrie", numbered=False)
        head, rows = cad_data.body_table(geometry, setup)
        grid([head] + [list(r) for r in rows])
    if commentary and commentary.strip() and on("anhang_b"):
        heading("Anhang B  Bewertung und Empfehlungen (KI-Assistent)", numbered=False)
        doc.add_paragraph("Vom KI-Assistenten auf Basis der obigen Zahlen verfasst; vor Verwendung fachlich prüfen. "
                          "Die Zahlen des Berichts stammen aus der Rechnung, nicht aus diesem Text.")
        for para in [x for x in commentary.strip().split("\n") if x.strip()]:
            doc.add_paragraph(_decimal_comma(para))
    if template is not None and (template.footer or template.confidential):
        for sec in doc.sections:
            sec.footer.paragraphs[0].text = " · ".join(x for x in (template.footer, template.confidential) if x)
    doc.core_properties.author = template.author if template is not None and template.author else APP
    doc.core_properties.title = f"{title} {project_name}"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx))
    return out_docx
