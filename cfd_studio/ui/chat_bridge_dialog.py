"""Chat-Brücke: Baugruppe als Text in einen Chat ohne Dateizugriff (z. B. Copilot) und die Antwort zurück."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from cfd_studio.core.copilot_bridge import BridgeError

INTRO = ("So nutzt du einen Chat, der keine STEP-Dateien lesen kann (z. B. Microsoft Copilot im Browser): "
         "Das Programm hat die Datei bereits gelesen. Du kopierst nur die Beschreibung in den Chat, nennst dort deine "
         "Betriebsdaten und holst die Antwort zurück. Die CAD-Datei selbst verlässt den Rechner nicht, im Chat landen "
         "nur Bauteilnamen, Maße und Öffnungen. Vertrauliche Daten gehören nur in einen Chat, den eure IT dafür freigegeben hat.")


class ChatBridgeDialog(QDialog):
    """``describe_text``: Text für den Chat. ``apply``: bekommt die Chat-Antwort, wirft :class:`BridgeError` bei
    Fehlern und liefert sonst eine Erfolgsmeldung."""

    def __init__(self, parent, describe_text: str, apply):
        super().__init__(parent)
        self.setWindowTitle("Chat-Brücke (Copilot)")
        self.resize(820, 700)
        self._apply = apply
        lay = QVBoxLayout(self)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        lay.addWidget(intro)

        lay.addWidget(QLabel(f"<b>1. Beschreibung</b> ({len(describe_text)} Zeichen) – in den Chat einfügen:"))
        self.description = QPlainTextEdit(describe_text)
        self.description.setReadOnly(True)
        self.description.setMinimumHeight(180)
        lay.addWidget(self.description, 2)
        row = QHBoxLayout()
        self.copy_btn = QPushButton("In die Zwischenablage kopieren")
        self.copy_btn.clicked.connect(self._copy)
        self.save_btn = QPushButton("Als Textdatei speichern …")
        self.save_btn.clicked.connect(self._save)
        row.addWidget(self.copy_btn)
        row.addWidget(self.save_btn)
        row.addStretch(1)
        lay.addLayout(row)

        lay.addWidget(QLabel("<b>2. Antwort des Chats</b> – hier einfügen (Text drumherum ist egal, das Programm "
                             "sucht den JSON-Block):"))
        self.reply = QPlainTextEdit()
        self.reply.setPlaceholderText("Antwort des Chats hier einfügen …")
        self.reply.setMinimumHeight(140)
        lay.addWidget(self.reply, 2)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row2 = QHBoxLayout()
        self.apply_btn = QPushButton("Prüfen und übernehmen")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._do_apply)
        self.close_btn = QPushButton("Schließen")
        self.close_btn.clicked.connect(self.accept)
        row2.addStretch(1)
        row2.addWidget(self.apply_btn)
        row2.addWidget(self.close_btn)
        lay.addLayout(row2)

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.description.toPlainText())
        self.status.setText("<span style='color:#2e7d32'>Beschreibung kopiert.</span>")

    def _save(self) -> None:
        f, _ = QFileDialog.getSaveFileName(self, "Beschreibung speichern", "beschreibung.txt", "Text (*.txt)")
        if f:
            Path(f).write_text(self.description.toPlainText(), encoding="utf-8", newline="\n")
            self.status.setText(f"<span style='color:#2e7d32'>Gespeichert: {f}</span>")

    def _do_apply(self) -> None:
        text = self.reply.toPlainText().strip()
        if not text:
            self.status.setText("<span style='color:#b71c1c'>Bitte zuerst die Antwort des Chats einfügen.</span>")
            return
        try:
            msg = self._apply(text)
        except BridgeError as exc:
            self.status.setText("<span style='color:#b71c1c'>" + str(exc).replace("\n", "<br>") + "</span>")
            return
        self.status.setText("<span style='color:#2e7d32'>" + msg.replace("\n", "<br>") + "</span>")
