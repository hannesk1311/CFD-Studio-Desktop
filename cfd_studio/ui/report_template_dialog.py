"""Dialog zur Berichtsvorlage: Firmenkopf, Logo, Titel, Fußzeile, Farbe und Kapitelauswahl."""

from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from cfd_studio.postprocessing.report_template import SECTIONS, ReportTemplate, load_template, save_template


class ReportTemplateDialog(QDialog):
    def __init__(self, parent=None, template: ReportTemplate | None = None):
        super().__init__(parent)
        self.setWindowTitle("Berichtsvorlage")
        t = template or load_template() or ReportTemplate()
        self.company = QLineEdit(t.company)
        self.logo = QLineEdit(t.logo)
        pick = QPushButton("Logo wählen …")
        pick.clicked.connect(self._pick_logo)
        logo_row = QHBoxLayout()
        logo_row.addWidget(self.logo)
        logo_row.addWidget(pick)
        self.title = QLineEdit(t.title)
        self.title.setPlaceholderText("Wärmetauscher-Berechnung")
        self.author = QLineEdit(t.author)
        self.confidential = QLineEdit(t.confidential)
        self.confidential.setPlaceholderText("z. B. Vertraulich – nur für den internen Gebrauch")
        self.footer = QLineEdit(t.footer)
        self.accent = QLineEdit(t.accent)
        color = QPushButton("Farbe …")
        color.clicked.connect(self._pick_color)
        col_row = QHBoxLayout()
        col_row.addWidget(self.accent)
        col_row.addWidget(color)
        form = QFormLayout()
        form.addRow("Firma", self.company)
        form.addRow("Logo (PNG/JPG)", logo_row)
        form.addRow("Titel", self.title)
        form.addRow("Bearbeiter", self.author)
        form.addRow("Vertraulichkeit", self.confidential)
        form.addRow("Fußzeile", self.footer)
        form.addRow("Überschriftenfarbe", col_row)
        box = QGroupBox("Kapitel im Bericht")
        bl = QVBoxLayout(box)
        self.checks = {}
        for key, name in SECTIONS.items():
            cb = QCheckBox(name)
            cb.setChecked(t.enabled(key))
            self.checks[key] = cb
            bl.addWidget(cb)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(box)
        lay.addWidget(buttons)

    def _pick_logo(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Logo", "", "Bilder (*.png *.jpg *.jpeg)")
        if f:
            self.logo.setText(f)

    def _pick_color(self) -> None:
        from PySide6.QtGui import QColor

        c = QColorDialog.getColor(QColor(self.accent.text() or "#1f4e79"), self)
        if c.isValid():
            self.accent.setText(c.name())

    def template(self) -> ReportTemplate:
        return ReportTemplate(company=self.company.text().strip(), logo=self.logo.text().strip(),
                              title=self.title.text().strip(), author=self.author.text().strip(),
                              confidential=self.confidential.text().strip(), footer=self.footer.text().strip(),
                              accent=self.accent.text().strip(),
                              sections=[k for k, c in self.checks.items() if c.isChecked()])

    def _save(self) -> None:
        t = self.template()
        try:
            t.validate()
            save_template(t)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Berichtsvorlage", str(exc))
            return
        self.accept()
