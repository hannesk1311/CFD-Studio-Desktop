"""Fenster „Festigkeit rechnen (FEM)“: Einstellungen für die Festigkeitsrechnung nach einem CFD-Lauf –
wie in SolidWorks Simulation „Temperaturen aus Flow Simulation übernehmen“.

Eigenes Fenster (nicht im schwebenden Eigenschaftenbereich), damit es unabhängig vom Analysebaum bleibt.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from cfd_studio.fem.materials import HAZ_OF, HAZ_WIDTH_MM, MECH_MATERIALS
from cfd_studio.fem.study import JOINTS, FemJoint, FemSettings, mech_key, suggest_size


def _dspin(lo, hi, value, decimals, suffix="", step=None) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setValue(value)
    if suffix:
        s.setSuffix(" " + suffix)
    if step:
        s.setSingleStep(step)
    return s


class FemDialog(QDialog):
    """``bodies``: [(key, Name, CFD-Werkstoff, Bereich)], ``pairs``: [(a, b, Fläche m²)] berührender Bauteile,
    ``bounds``: Hüllquader des Modells in m, ``previous``: letzte Einstellungen (vorbelegen)."""

    def __init__(self, run: str, bodies: list[tuple[str, str, str, str]], pairs: list[tuple[str, str, float]],
                 bounds, half: bool, previous: FemSettings | None = None, threads: int = 4, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Festigkeit rechnen (FEM)")
        self.resize(820, 760)
        self.run = run
        self.bodies = bodies
        self.pairs = pairs
        self.bounds = [float(x) for x in bounds]
        names = {k: n for k, n, _m, _r in bodies}
        prev = previous
        lay = QVBoxLayout(self)
        intro = QLabel(
            f"<b>Wärmespannungen nach dem Lauf {run}</b><br>"
            "Die Temperaturen der Festkörper kommen aus diesem Lauf. Gerechnet wird mit CalculiX, wie viel sich "
            "die Bauteile dabei dehnen und welche Spannungen entstehen, weil sie sich gegenseitig behindern. "
            "Last ist nur die Wärme (kein Innendruck, keine Schraubenkräfte). Spannungsfrei ist das Bauteil bei "
            "der Bezugstemperatur (Montage)." + (" Halbmodell wie in der CFD-Rechnung." if half else ""))
        intro.setWordWrap(True)
        lay.addWidget(intro)

        form = QFormLayout()
        self.size = _dspin(0.5, 50.0, prev.size_mm if prev else 8.0, 1, "mm", 0.5)
        self.size.setToolTip("Kantenlänge der Tetraeder. Kleiner = genauer, aber mehr Speicher und Rechenzeit. "
                             "Dünne Rippen brauchen etwa 2–3 Elemente über die Dicke für genaue Spitzen.")
        self.size_hint = QLabel("")
        row = QHBoxLayout()
        row.addWidget(self.size)
        row.addWidget(self.size_hint, 1)
        form.addRow("Elementgröße", row)

        self.clip_on = QCheckBox("Nur einen Ausschnitt rechnen")
        self.clip_on.setToolTip("Lange Bauteile: nur den Bereich rechnen, der interessiert (z. B. das heiße "
                                "Eintrittsende). Die Schnittflächen bleiben frei – Spannungen direkt an der "
                                "Schnittfläche nicht bewerten.")
        self.clip_axis = QComboBox()
        for i, a in enumerate("xyz"):
            self.clip_axis.addItem(f"entlang {a}", i)
        ext = [self.bounds[3 + i] - self.bounds[i] for i in range(3)]
        long_axis = max(range(3), key=lambda i: ext[i])
        self.clip_lo = _dspin(-1e5, 1e5, 0.0, 1, "mm")
        self.clip_hi = _dspin(-1e5, 1e5, 0.0, 1, "mm")
        if prev and prev.clip:
            self.clip_on.setChecked(True)
            self.clip_axis.setCurrentIndex(int(prev.clip[0]))
            self.clip_lo.setValue(float(prev.clip[1]))
            self.clip_hi.setValue(float(prev.clip[2]))
        else:
            self.clip_axis.setCurrentIndex(long_axis)
            self._reset_clip()
        crow = QHBoxLayout()
        crow.addWidget(self.clip_on)
        crow.addWidget(self.clip_axis)
        crow.addWidget(QLabel("von"))
        crow.addWidget(self.clip_lo)
        crow.addWidget(QLabel("bis"))
        crow.addWidget(self.clip_hi)
        crow.addStretch()
        form.addRow("Bereich", crow)

        self.ref_on = QCheckBox("Feiner vernetzen in")
        self.ref_on.setToolTip("Nur dort kleinere Elemente, wo die Spannungen interessieren (z. B. an einer "
                               "Schweißnaht oder einer Passung) – genauere Spitzen ohne das ganze Netz zu verfeinern.")
        self.ref_axis = QComboBox()
        for i, a in enumerate("xyz"):
            self.ref_axis.addItem(f"entlang {a}", i)
        self.ref_lo = _dspin(-1e5, 1e5, 0.0, 1, "mm")
        self.ref_hi = _dspin(-1e5, 1e5, 0.0, 1, "mm")
        self.ref_size = _dspin(0.3, 50.0, 3.0, 1, "mm", 0.5)
        self.ref_size.setToolTip("Elementgröße im feineren Bereich (kleiner als die Elementgröße oben)")
        if prev and prev.refine:
            self.ref_on.setChecked(True)
            self.ref_axis.setCurrentIndex(int(prev.refine[0]))
            self.ref_lo.setValue(float(prev.refine[1]))
            self.ref_hi.setValue(float(prev.refine[2]))
            self.ref_size.setValue(float(prev.refine[3]))
        else:
            self.ref_axis.setCurrentIndex(long_axis)
            mid = 0.5 * (self.bounds[long_axis] + self.bounds[3 + long_axis]) * 1000.0
            self.ref_lo.setValue(round(mid - 20.0, 1))
            self.ref_hi.setValue(round(mid + 20.0, 1))
            self.ref_size.setValue(max(round((prev.size_mm if prev else 8.0) / 2.0 * 2) / 2, 0.5))
        rrow = QHBoxLayout()
        rrow.addWidget(self.ref_on)
        rrow.addWidget(self.ref_axis)
        rrow.addWidget(QLabel("von"))
        rrow.addWidget(self.ref_lo)
        rrow.addWidget(QLabel("bis"))
        rrow.addWidget(self.ref_hi)
        rrow.addWidget(QLabel("Elemente"))
        rrow.addWidget(self.ref_size)
        rrow.addStretch()
        form.addRow("Örtlich feiner", rrow)
        self.t_ref = _dspin(-50.0, 400.0, prev.t_ref if prev else 20.0, 0, "°C")
        self.t_ref.setToolTip("Temperatur, bei der die Baugruppe spannungsfrei ist – meist die Montagetemperatur.")
        form.addRow("Bezugstemperatur", self.t_ref)
        self.threads = QSpinBox()
        self.threads.setRange(1, 64)
        self.threads.setValue(prev.threads if prev else threads)
        form.addRow("Kerne", self.threads)
        lay.addLayout(form)

        lay.addWidget(QLabel("<b>Bauteile und Werkstoffe</b>"))
        self.body_table = QTableWidget(len(bodies), 3)
        self.body_table.setHorizontalHeaderLabels(["Bauteil", "Werkstoff (Festigkeit)", "Temperatur aus"])
        self.body_table.verticalHeader().hide()
        self.body_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.body_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.body_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        for r, (key, name, cfd_mat, region) in enumerate(bodies):
            it = QTableWidgetItem(name)
            it.setData(Qt.UserRole, key)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.body_table.setItem(r, 0, it)
            combo = QComboBox()
            for k, m in MECH_MATERIALS.items():
                if k in HAZ_OF.values():          # Schweißzone wird über die Verbindung „geschweißt“ gewählt
                    continue
                combo.addItem(f"{m.name} (Rp0,2 {m.yield_20:.0f} MPa)", k)
            want = (prev.materials.get(key) if prev else None) or mech_key(cfd_mat)
            combo.setCurrentIndex(max(combo.findData(want), 0))
            self.body_table.setCellWidget(r, 1, combo)
            reg = QTableWidgetItem(region)
            reg.setFlags(reg.flags() & ~Qt.ItemIsEditable)
            self.body_table.setItem(r, 2, reg)
        self.body_table.setMinimumHeight(min(60 + 30 * len(bodies), 230))
        lay.addWidget(self.body_table, 2)

        lay.addWidget(QLabel("<b>Verbindungen zwischen berührenden Bauteilen</b>"))
        known = {frozenset((j.a, j.b)): j for j in (prev.joints if prev else [])}
        self.joint_table = QTableWidget(len(pairs), 5)
        self.joint_table.setHorizontalHeaderLabels(["Bauteile", "Fläche", "Verbindung", "Spiel", "Reibwert μ"])
        self.joint_table.verticalHeader().hide()
        self.joint_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, 5):
            self.joint_table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        for r, (a, b, area) in enumerate(pairs):
            it = QTableWidgetItem(f"{names.get(a, a)} ↔ {names.get(b, b)}")
            it.setData(Qt.UserRole, (a, b))
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.joint_table.setItem(r, 0, it)
            ai = QTableWidgetItem(f"{area * 1e4:.1f} cm²")
            ai.setFlags(ai.flags() & ~Qt.ItemIsEditable)
            self.joint_table.setItem(r, 1, ai)
            j = known.get(frozenset((a, b)))
            kind = QComboBox()
            for k, text in JOINTS.items():
                kind.addItem(text, k)
            kind.setCurrentIndex(max(kind.findData(j.kind if j else "bonded"), 0))
            clr = _dspin(0.0, 10.0, j.clearance if j else 0.2, 3, "mm", 0.05)
            clr.setToolTip("Spiel der Passung im kalten Zustand (Durchmesser-Spiel ÷ 2 = Spalt je Seite)")
            mu = _dspin(0.0, 1.0, j.friction if j else 0.3, 2, "", 0.05)
            mu.setToolTip("Reibwert: Aluminium/Stahl trocken etwa 0,3–0,5; 0 = reibungsfrei (rechnet oft schlechter)")
            self.joint_table.setCellWidget(r, 2, kind)
            self.joint_table.setCellWidget(r, 3, clr)
            self.joint_table.setCellWidget(r, 4, mu)
            kind.currentIndexChanged.connect(lambda _i, r=r: self._joint_state(r))
            self._joint_state(r)
        self.joint_table.setMinimumHeight(min(60 + 30 * len(pairs), 230))
        lay.addWidget(self.joint_table, 2)
        hint = QLabel(
            "„fest verbunden“: die Flächen bleiben aneinander (Klebung, Presssitz ohne Gleiten) – "
            "ergibt die höchsten Spannungen. „geschweißt“: wie fest verbunden; zusätzlich wird bei Aluminium "
            f"je {HAZ_WIDTH_MM:g} mm neben der Naht die geringere Festigkeit der Wärmeeinflusszone "
            "(Rp0,2 ≈ 65 statt 170 MPa) bewertet. „Kontakt mit Reibung“: die Teile liegen nur an und dürfen abheben "
            "oder rutschen (gesteckt). „Passung mit Spiel“: zwischen den Teilen ist ein Spalt, der sich beim "
            "Erwärmen schließen kann. Kontakte rechnen deutlich länger als feste Verbindungen. "
            "Schweißen geht nur bei gleichem Werkstoff (nicht Stahl mit Aluminium).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#555")
        lay.addWidget(hint)
        lay.addWidget(self._ccx_hint())

        buttons = QDialogButtonBox()
        self.ok = buttons.addButton("Festigkeit rechnen", QDialogButtonBox.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        for w in (self.clip_on, self.clip_axis):
            (w.toggled if isinstance(w, QCheckBox) else w.currentIndexChanged).connect(self._clip_state)
        self.clip_axis.currentIndexChanged.connect(lambda _i: self._reset_clip())
        self.ref_on.toggled.connect(self._ref_state)
        self._ref_state()
        for w in (self.size, self.clip_lo, self.clip_hi):
            w.valueChanged.connect(self._update_hint)
        self._clip_state()

    @staticmethod
    def _ccx_hint() -> QWidget:
        lab = QLabel("Braucht CalculiX (ccx) im selben Linux wie OpenFOAM (WSL). Mit OpenFOAM direkt unter "
                     "Windows geht die Festigkeitsrechnung nicht. Einmalig installieren im "
                     "Ubuntu-Fenster: <code>sudo apt-get update &amp;&amp; sudo apt-get install -y calculix-ccx</code>"
                     " – Prüfen unter Extras → Systemprüfung.")
        lab.setWordWrap(True)
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lab.setStyleSheet("color:#555")
        return lab

    def _reset_clip(self) -> None:
        ax = int(self.clip_axis.currentData())
        self.clip_lo.setValue(round(self.bounds[ax] * 1000.0, 1))
        self.clip_hi.setValue(round(self.bounds[3 + ax] * 1000.0, 1))

    def _clip_state(self, *_a) -> None:
        on = self.clip_on.isChecked()
        for w in (self.clip_axis, self.clip_lo, self.clip_hi):
            w.setEnabled(on)
        self._update_hint()

    def _ref_state(self, *_a) -> None:
        for w in (self.ref_axis, self.ref_lo, self.ref_hi, self.ref_size):
            w.setEnabled(self.ref_on.isChecked())

    def _refine(self) -> list | None:
        if not self.ref_on.isChecked() or self.ref_size.value() >= self.size.value():
            return None
        return [int(self.ref_axis.currentData()), self.ref_lo.value(), self.ref_hi.value(), self.ref_size.value()]

    def _joint_state(self, r: int) -> None:
        kind = self.joint_table.cellWidget(r, 2).currentData()
        self.joint_table.cellWidget(r, 3).setEnabled(kind == "fit")
        self.joint_table.cellWidget(r, 4).setEnabled(kind in ("contact", "fit"))

    def _clip(self) -> list | None:
        if not self.clip_on.isChecked():
            return None
        return [int(self.clip_axis.currentData()), self.clip_lo.value(), self.clip_hi.value()]

    def _update_hint(self, *_a) -> None:
        sug = suggest_size(self.bounds, clip=self._clip())
        self.size_hint.setText(f"Vorschlag {sug:g} mm. Dünne Teile (Rippen, Bleche) vernetzt gmsh "
                               "automatisch feiner – die Knotenzahl steht nach dem Vernetzen im Protokoll.")
        self.size_hint.setWordWrap(True)

    def settings(self) -> FemSettings:
        materials = {self.body_table.item(r, 0).data(Qt.UserRole): self.body_table.cellWidget(r, 1).currentData()
                     for r in range(self.body_table.rowCount())}
        joints = []
        for r in range(self.joint_table.rowCount()):
            a, b = self.joint_table.item(r, 0).data(Qt.UserRole)
            kind = self.joint_table.cellWidget(r, 2).currentData()
            if kind != "bonded":
                joints.append(FemJoint(a, b, kind, self.joint_table.cellWidget(r, 3).value(),
                                       self.joint_table.cellWidget(r, 4).value()))
        return FemSettings(self.run, self.size.value(), materials, joints, self._clip(), refine=self._refine(),
                           t_ref=self.t_ref.value(), threads=self.threads.value())
