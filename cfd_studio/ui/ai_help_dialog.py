"""Hilfe → „KI-Hilfe: Frage vorbereiten …“: Prompt mit Systemdaten erzeugen und kopieren."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from cfd_studio.core import ai_help


class AiHelpDialog(QDialog):
    def __init__(self, settings=None, log_text: str = "", parent=None):
        super().__init__(parent)
        self.settings = settings
        self.log_text = log_text
        self.setWindowTitle("KI-Hilfe: Frage vorbereiten")
        self.resize(820, 700)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Klappt etwas trotz Anleitung nicht, hilft oft eine KI (z. B. ChatGPT, Claude, Copilot). "
            "Dieses Fenster erstellt dafür eine fertige Frage: Sie beschreibt CFD Studio, deine Windows- und "
            "WSL-Umgebung und die bekannten Fehlerquellen. Den Text kopierst du selbst in die KI – "
            "CFD Studio verschickt nichts.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        lay.addWidget(QLabel("<b>Was klappt nicht?</b> (Was wolltest du tun, was ist passiert, genaue Meldung)"))
        self.problem = QPlainTextEdit()
        self.problem.setPlaceholderText("z. B.: Beim Vernetzen erscheint „OpenFOAM nicht gefunden“, obwohl ich "
                                        "Ubuntu installiert habe.")
        self.problem.setMaximumHeight(110)
        lay.addWidget(self.problem)
        self.with_checks = QCheckBox("Ergebnis der Systemprüfung einfügen (dauert einige Sekunden)")
        self.with_checks.setChecked(True)
        self.with_log = QCheckBox("Letzte Meldungen aus dem Protokoll einfügen")
        self.with_log.setChecked(bool(log_text.strip()))
        self.with_log.setEnabled(bool(log_text.strip()))
        lay.addWidget(self.with_checks)
        lay.addWidget(self.with_log)
        make = QPushButton("Frage erstellen")
        make.clicked.connect(self.build)
        lay.addWidget(make, 0, Qt.AlignLeft)
        self.preview = QPlainTextEdit()
        self.preview.setPlaceholderText("Hier erscheint die Frage. Du kannst sie vor dem Kopieren noch ändern.")
        lay.addWidget(self.preview, 1)
        note = QLabel("Benutzername, persönliche Ordner und E-Mail-Adressen werden durch Platzhalter ersetzt. "
                      "Bitte den Text vor dem Einfügen trotzdem kurz durchsehen.")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(mid);")
        lay.addWidget(note)
        row = QHBoxLayout()
        self.copy_btn = QPushButton("In Zwischenablage kopieren")
        self.copy_btn.clicked.connect(self.copy)
        save = QPushButton("Als Datei speichern …")
        save.clicked.connect(self.save)
        close = QPushButton("Schließen")
        close.clicked.connect(self.accept)
        row.addWidget(self.copy_btn)
        row.addWidget(save)
        row.addStretch()
        row.addWidget(close)
        lay.addLayout(row)
        self.status = QLabel("")
        lay.addWidget(self.status)

    def build(self, checks_items=None) -> str:
        checks = None
        if self.with_checks.isChecked():
            if checks_items is None:
                from cfd_studio.core.system_check import run_all

                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    checks_items = run_all(self.settings)
                except Exception as exc:  # noqa: BLE001 – Prüfung selbst fehlgeschlagen: das melden
                    checks = f"(Systemprüfung fehlgeschlagen: {exc})"
                finally:
                    QApplication.restoreOverrideCursor()
            if checks is None:
                checks = ai_help.checks_text(checks_items)
        text = ai_help.build_prompt(self.problem.toPlainText(), system=ai_help.system_text(), checks=checks,
                                    log=self.log_text if self.with_log.isChecked() else None)
        self.preview.setPlainText(text)
        self.status.setText("Frage erstellt – jetzt kopieren und in die KI einfügen.")
        return text

    def copy(self) -> None:
        if not self.preview.toPlainText().strip():
            self.build()
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.status.setText("Kopiert. Jetzt die KI öffnen (z. B. chatgpt.com oder claude.ai) und mit Strg+V einfügen.")

    def save(self) -> None:
        if not self.preview.toPlainText().strip():
            self.build()
        name, _ = QFileDialog.getSaveFileName(self, "Frage speichern", "KI_Frage_CFD_Studio.txt", "Text (*.txt)")
        if name:
            with open(name, "w", encoding="utf-8") as fh:
                fh.write(self.preview.toPlainText())
            self.status.setText(f"Gespeichert: {name}")


__all__ = ["AiHelpDialog"]
