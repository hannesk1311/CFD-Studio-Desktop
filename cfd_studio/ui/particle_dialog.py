"""Einstellungen der Lagrange-Partikel (Ruß, Staub) eines Fluids."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox, QSpinBox,
    QVBoxLayout,
)

from cfd_studio.solver import particles as pt
from cfd_studio.ui.widgets import CompactDoubleSpinBox

INTRO = ("Partikel werden im fertig gerechneten Strömungsfeld verfolgt (Einwegkopplung): Sie werden am Einlass "
         "eingebracht, vom Gas mitgerissen und an der Wand abgeschieden. Das Gas und der Wärmeübergang ändern "
         "sich dadurch nicht, und die Ablagerung wächst nicht als Schicht. Gerechnet wird mit dem "
         "OpenFOAM-Löser nach der Strömung (nur eigener Löser, nicht chtMultiRegionSimpleFoam).")


def summary_text(d: dict | None) -> str:
    """Kurztext für den Knopf in der Fluidtabelle."""
    ps = pt.normalize(d)
    if ps is None:
        return "aus"
    return f"an: {len(ps['diameters_um'])} Größe(n), {ps['loading']:g} mg/m³"


class ParticleDialog(QDialog):
    def __init__(self, parent=None, settings: dict | None = None, fluid_name: str = ""):
        super().__init__(parent)
        self.setWindowTitle(f"Partikel (Lagrange) – {fluid_name}" if fluid_name else "Partikel (Lagrange)")
        d = {**pt.DEFAULTS, **(settings or {})}
        self.enabled = QCheckBox("Partikel mitrechnen")
        self.enabled.setChecked(bool(d["enabled"]))
        self.sizes = QLineEdit(", ".join(f"{x:g}" for x in d["diameters_um"]))
        self.sizes.setToolTip("Durchmesser in µm, durch Komma getrennt. Jede Größenklasse bekommt gleich viel Masse "
                              "und wird getrennt ausgewertet.")
        self.density = CompactDoubleSpinBox()
        self.density.setRange(10.0, 20000.0)
        self.density.setDecimals(0)
        self.density.setSuffix(" kg/m³")
        self.density.setValue(d["density"])
        self.loading = CompactDoubleSpinBox()
        self.loading.setRange(1e-3, 1e6)
        self.loading.setDecimals(2)
        self.loading.setSuffix(" mg/m³")
        self.loading.setValue(d["loading"])
        self.loading.setToolTip("Partikelmasse je m³ Gas am Einlass. Bestimmt nur die Massenströme (g/h); der "
                                "Abscheidegrad in % hängt nicht davon ab.")
        self.parcels = QSpinBox()
        self.parcels.setRange(100, 200000)
        self.parcels.setSingleStep(500)
        self.parcels.setValue(int(d["parcels"]))
        self.parcels.setToolTip("Rechenpakete insgesamt (je Paket viele gleiche Partikel). Mehr Pakete glätten "
                                "die Statistik, kosten aber Rechenzeit.")
        self.wall = QComboBox()
        self.wall.addItem("haftet an der Wand (Ablagerung)", "stick")
        self.wall.addItem("prallt ab", "rebound")
        self.wall.setCurrentIndex(max(0, self.wall.findData(d["wall"])))
        self.restitution = CompactDoubleSpinBox()
        self.restitution.setRange(0.0, 1.0)
        self.restitution.setDecimals(2)
        self.restitution.setSingleStep(0.05)
        self.restitution.setValue(d["restitution"])
        self.restitution.setToolTip("Stoßzahl beim Abprallen (1 = ohne Energieverlust).")
        self.dispersion = QCheckBox("turbulente Dispersion (bei turbulenter Strömung)")
        self.dispersion.setChecked(bool(d["dispersion"]))
        self.dispersion.setToolTip("Zufällige Geschwindigkeitsschwankung der Partikel nach der turbulenten kinetischen "
                                   "Energie. Ohne sie werden kleine Partikel in turbulenter Strömung zu wenig an die "
                                   "Wand getragen.")
        form = QFormLayout()
        for label, w in (("", self.enabled), ("Durchmesser [µm]", self.sizes), ("Partikeldichte", self.density),
                         ("Beladung am Einlass", self.loading), ("Rechenpakete", self.parcels),
                         ("Verhalten an der Wand", self.wall), ("Stoßzahl", self.restitution), ("", self.dispersion)):
            form.addRow(label, w)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(buttons)
        self.wall.currentIndexChanged.connect(self._state)
        self._state()
        self.resize(520, self.sizeHint().height())

    def _state(self, *_a) -> None:
        self.restitution.setEnabled(self.wall.currentData() == "rebound")

    def _sizes(self) -> list[float]:
        out = []
        for part in self.sizes.text().replace(";", ",").split(","):
            part = part.strip().replace(",", ".")
            if part:
                out.append(float(part.replace(",", ".")))
        return out

    def result_settings(self) -> dict:
        return {"enabled": self.enabled.isChecked(), "diameters_um": self._sizes(), "density": self.density.value(),
                "loading": self.loading.value(), "parcels": self.parcels.value(), "wall": self.wall.currentData(),
                "restitution": self.restitution.value(), "dispersion": self.dispersion.isChecked()}

    def _accept(self) -> None:
        try:
            s = self.result_settings()
        except ValueError:
            QMessageBox.warning(self, "Partikel", "Die Durchmesser müssen Zahlen sein, z. B. „2, 10, 50“.")
            return
        errs = pt.problems(s)
        if errs:
            QMessageBox.warning(self, "Partikel", "\n".join(errs))
            return
        self.accept()
