"""KI-Assistent als Seitenleiste: Chat mit einem Sprachmodell, das die Simulationsschritte selbst aufruft.

Die Logik steckt in :mod:`cfd_studio.core.assistant`; hier nur Anzeige, Bestätigung langer Schritte,
Abbrechen und Einstellungen. Modellaufrufe und Rechenschritte laufen in einem Hintergrund-Thread,
die Oberfläche bleibt bedienbar.
"""

from __future__ import annotations

import html
import re
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTextBrowser, QVBoxLayout, QWidget,
)

from cfd_studio.core import assistant as asst

DEFAULT_URL = {"ollama": "http://localhost:11434", "openai": "http://localhost:5273/v1",
               "azure": "https://NAME.openai.azure.com/openai/v1"}


def _md(text: str) -> str:
    """Sehr einfache Darstellung: Fett, Code, Zeilenumbrüche."""
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    return t.replace("\n", "<br>")


NO_STEP = "Keine Baugruppe im Projekt – bitte im Hauptfenster eine STEP-Baugruppe importieren oder ein Projekt öffnen."


def _model_list(settings) -> list[str]:
    """Auswahlliste: zuletzt abgefragte Modelle, das eingestellte immer dabei."""
    names = list(getattr(settings, "ai_models", []) or [])
    if settings.ai_model and settings.ai_model not in names:
        names.insert(0, settings.ai_model)
    return names

class AssistantPanel(QWidget):
    said = Signal(str)
    delta = Signal(str)            # Stück der laufenden Antwort (Streaming, aus dem Arbeits-Thread)
    line = Signal(str)
    state = Signal(str)
    failed = Signal(str)
    stage = Signal(str)            # Stufenmeldung aus dem Arbeits-Thread
    progress = Signal(float, str)  # Anteil 0…1 (−1 unbestimmt, −2 ausblenden), Text – für die Statusleiste
    gui_call = Signal(str, object, object, object)   # Werkzeug, Argumente, Ordner, done-Rückruf (→ GUI-Thread)
    gui_stop = Signal()                               # laufenden Oberflächen-Schritt abbrechen (→ GUI-Thread)
    changed = Signal(str)          # ändernder Schritt fertig (aus dem Arbeits-Thread) -> Oberfläche neu laden

    def __init__(self, settings, save_settings=lambda: None, busy_check=lambda: None, open_project=None,
                 current_step=lambda: None, show_project=None, gui_conflict=lambda folder: None,
                 run_step=None, stop_step=None, step_busy=lambda: False, parent=None):
        super().__init__(parent)
        self._current_step = current_step       # STEP der im Hauptfenster geladenen Baugruppe
        self.settings = settings
        self._save_settings = save_settings
        self._open_project = open_project
        # show_project(datei) -> None (geladen) oder Hinweistext; lädt ohne Rückfrage
        self._show_project = show_project
        # gui_conflict(ordner) -> Text, wenn die Oberfläche ungespeicherte Änderungen an diesem Projekt hat
        self._gui_conflict = gui_conflict
        # run_step(werkzeug, args, ordner, done) startet den Schritt in der Oberfläche wie der Knopf (GUI-Thread);
        # done(ok, text) meldet das Ende. step_busy() sagt, ob die Oberfläche noch rechnet.
        self._run_step, self._stop_step, self._step_busy = run_step, stop_step, step_busy
        self._gui_started = threading.Event()
        self._opened_in_gui: Path | None = None   # Assistent-Projekt, das die Oberfläche gerade zeigt

        def check():
            if self.assistant.project_dir is not None:
                msg = self._gui_conflict(self.assistant.project_dir)
                if msg:
                    return msg
            return busy_check()

        self.assistant = asst.Assistant(asst.AiConfig.from_settings(settings), on_output=self.line.emit,
                                        busy_check=check, on_changed=self.changed.emit,
                                        on_stage=self.stage.emit, on_cancel=self.gui_stop.emit,
                                        gui_runner=self._gui_runner if run_step else None,
                                        on_delta=self.delta.emit)
        self._thread: threading.Thread | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.btn_new = QPushButton("Neues Gespräch")
        self.btn_new.clicked.connect(self.new_conversation)
        self.btn_settings = QPushButton("Einstellungen …")
        self.btn_settings.clicked.connect(self.edit_settings)
        for b in (self.btn_new, self.btn_settings):
            top.addWidget(b)
        self.model_box = QComboBox()
        self.model_box.setEditable(True)
        self.model_box.setToolTip("Sprachmodell wechseln (Liste über „Einstellungen → Modelle laden“ oder ↻)")
        self.model_box.setMinimumContentsLength(14)
        self._fill_model_box()
        self.model_box.activated.connect(lambda _i: self._model_chosen())
        self.model_box.lineEdit().editingFinished.connect(self._model_chosen)
        self.btn_reload = QPushButton("↻")
        self.btn_reload.setToolTip("Modelle beim Dienst abfragen")
        self.btn_reload.setFixedWidth(32)
        self.btn_reload.clicked.connect(self.reload_models)
        top.addWidget(QLabel("Modell:"))
        top.addWidget(self.model_box, 1)
        top.addWidget(self.btn_reload)
        self.think_box = QCheckBox("Denken")
        self.think_box.setToolTip("Modell überlegt vor jeder Antwort (nur Ollama). Aus ist meist deutlich schneller; "
                                  "an, wenn das Modell Werkzeuge nur als Text beschreibt statt sie auszuführen. "
                                  "Die Stufe (niedrig … hoch) steht unter Einstellungen.")
        self._think_on = "an"                     # Stufe, die „Denken“ beim Einschalten bekommt
        self._sync_think_box()
        self.think_box.toggled.connect(self._think_toggled)
        top.addWidget(self.think_box)
        top.addStretch(1)
        self.btn_hide = QPushButton("−")
        self.btn_hide.setToolTip("Assistent ausblenden – wieder öffnen über Extras → KI-Assistent (Strg+Umschalt+A)")
        self.btn_hide.setFixedWidth(32)
        self.btn_hide.clicked.connect(self.hide_dock)
        top.addWidget(self.btn_hide)
        lay.addLayout(top)
        self.step_label = QLabel(NO_STEP)
        self.step_label.setWordWrap(True)
        self.step_label.setStyleSheet("color: palette(mid);")
        lay.addWidget(self.step_label)

        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(False)
        lay.addWidget(self.chat, 3)

        self.show_output = QCheckBox("Programmausgabe zeigen")
        self.show_output.setChecked(True)
        lay.addWidget(self.show_output)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(3000)
        self.output.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 8pt;")
        self.output.setMaximumHeight(150)
        self.show_output.toggled.connect(self.output.setVisible)
        lay.addWidget(self.output, 1)

        self.confirm_bar = QFrame()
        self.confirm_bar.setFrameShape(QFrame.StyledPanel)
        cb = QHBoxLayout(self.confirm_bar)
        self.confirm_label = QLabel()
        self.confirm_label.setWordWrap(True)
        self.btn_yes = QPushButton("Ausführen")
        self.btn_no = QPushButton("Ablehnen")
        self.btn_yes.clicked.connect(lambda: self._resume(True))
        self.btn_no.clicked.connect(lambda: self._resume(False))
        cb.addWidget(self.confirm_label, 1)
        cb.addWidget(self.btn_yes)
        cb.addWidget(self.btn_no)
        self.confirm_bar.hide()
        lay.addWidget(self.confirm_bar)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Nachricht an den Assistenten (Strg+Enter sendet) – z. B. „Rechne die Baugruppe: "
                                      "Abgas 100 kg/h, 300 °C; Wasser 20 l/min, 60 °C“")
        self.input.setMaximumHeight(80)
        lay.addWidget(self.input)
        row = QHBoxLayout()
        self.btn_send = QPushButton("Senden")
        self.btn_send.clicked.connect(self.send)
        self.btn_cancel = QPushButton("Abbrechen")
        self.btn_cancel.clicked.connect(self.cancel)
        self.btn_cancel.setEnabled(False)
        self.btn_good = QPushButton("Als gutes Beispiel speichern")
        self.btn_good.setToolTip("Dieses Gespräch ist gut gelaufen: für späteres Nachtrainieren des Modells "
                                 "sammeln (bleibt auf diesem PC, ohne Geometrie).")
        self.btn_good.clicked.connect(self.save_example)
        self.btn_good.setEnabled(False)
        self.btn_open = QPushButton("Projekt in Oberfläche öffnen")
        self.btn_open.clicked.connect(self.open_in_gui)
        self.btn_open.setEnabled(False)
        row.addWidget(self.btn_send)
        row.addWidget(self.btn_cancel)
        row.addStretch(1)
        row.addWidget(self.btn_good)
        row.addWidget(self.btn_open)
        lay.addLayout(row)
        self.status = QLabel()
        self.status.setStyleSheet("color: palette(mid);")
        lay.addWidget(self.status)
        QShortcut(QKeySequence("Ctrl+Return"), self.input, activated=self.send)

        self.said.connect(self._on_said)
        self.delta.connect(self._on_delta)
        self._live_pos: int | None = None        # Anfang des Live-Absatzes im Chat (Streaming)
        self._live_text, self._live_dirty = "", False
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(60)        # Anzeige höchstens ~16× je Sekunde neu aufbauen
        self._live_timer.timeout.connect(self._flush_live)
        self.line.connect(self.output.appendPlainText)
        self.state.connect(self._on_state)
        self.failed.connect(self._on_failed)
        self.changed.connect(self._on_changed)
        self.stage.connect(self._on_stage)
        self.gui_call.connect(self._do_gui_call)
        self.gui_stop.connect(lambda: self._stop_step() if self._stop_step else None)
        self._stage = None
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)           # Balken und Restzeit laufen zwischen den Meldungen weiter
        self._tick_timer.timeout.connect(self._tick_progress)
        self._update_status()
        self._append("KI", "Hallo! Ich arbeite mit der Baugruppe, die im Hauptfenster geladen ist (mit Deckeln an allen "
                           "Öffnungen). Sag mir die "
                           "Betriebsdaten – ich führe dich durch Zerlegen, Werkstoffe, Netz, Rechnung und Ergebnis. "
                           "Lange Schritte starte ich erst, wenn du sie bestätigst.")

    # ---- Anzeige
    def _append(self, who: str, text: str):
        self._close_live()
        color = "#1D4ED8" if who == "Du" else ("#B45309" if who == "Programm" else "#0F766E")
        self.chat.append(f"<p><b style='color:{color}'>{who}:</b> {_md(text)}</p>")

    # ---- Streaming: laufende Antwort als Live-Absatz, am Ende durch die fertige Antwort ersetzt
    def _on_delta(self, piece: str):
        self._live_text += piece
        self._live_dirty = True
        if not self._live_timer.isActive():
            self._live_timer.start()

    def _remove_live_block(self):
        if self._live_pos is not None:
            c = QTextCursor(self.chat.document())
            c.setPosition(min(self._live_pos, self.chat.document().characterCount() - 1))
            c.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
            c.removeSelectedText()
            self._live_pos = None

    def _flush_live(self):
        if not self._live_dirty:
            return
        self._live_dirty = False
        text = self._live_text.strip()
        if not text:                             # nur Leerzeilen (z. B. nach dem Nachdenken): nichts zeigen
            return
        bar = self.chat.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self._remove_live_block()
        self._live_pos = self.chat.document().characterCount() - 1
        self.chat.append(f"<p><b style='color:#0F766E'>KI:</b> {_md(text)}</p>")
        if at_end:
            bar.setValue(bar.maximum())

    def _reset_live(self):
        self._live_timer.stop()
        self._live_pos, self._live_text, self._live_dirty = None, "", False

    def _close_live(self):
        """Live-Absatz stehen lassen, wie er ist (vor einer anderen Meldung, nach Fehler oder Abbruch)."""
        self._flush_live()
        self._reset_live()

    def _on_said(self, text: str):
        """Fertige Antwort: ersetzt den Live-Absatz (formatiert)."""
        self._remove_live_block()
        self._reset_live()
        self._append("KI", text)

    # ---- Denken (Schnellschalter, nur Ollama)
    def _sync_think_box(self):
        level = (getattr(self.settings, "ai_think", "") or asst.THINK_DEFAULT).strip().lower()
        if level != "aus":
            self._think_on = level
        self.think_box.blockSignals(True)
        self.think_box.setChecked(level != "aus")
        self.think_box.setEnabled(self.settings.ai_kind == "ollama")
        self.think_box.blockSignals(False)

    def _think_toggled(self, on: bool):
        self.settings.ai_think = self._think_on if on else "aus"
        self._save_settings()
        self.assistant.config.think = self.settings.ai_think
        self._update_status()

    def _update_status(self):
        cfg = self.assistant.config
        extra = f" · Denken: {cfg.think}" if cfg.kind == "ollama" else ""
        self.status.setText(f"Modell: {cfg.model} · {asst.KINDS.get(cfg.kind, cfg.kind)} · {cfg.base_url}{extra}")

    def hide_dock(self):
        """Seitenleiste schließen (das Gespräch bleibt erhalten, Rechnungen laufen weiter)."""
        dock = self.parentWidget()
        while dock is not None and not isinstance(dock, QDockWidget):
            dock = dock.parentWidget()
        (dock or self).hide()

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def heavy_running(self) -> bool:
        """Läuft gerade ein Rechenschritt des Assistenten? (Oberfläche soll dann nicht parallel rechnen)."""
        return self.assistant._proc is not None

    def _set_busy(self, busy: bool):
        for w in (self.btn_send, self.btn_new, self.btn_settings, self.input, self.model_box, self.btn_reload):
            w.setEnabled(not busy)
        self.btn_cancel.setEnabled(busy)
        self.btn_open.setEnabled(not busy and self.assistant.project_dir is not None)
        self.btn_good.setEnabled(not busy and any(m["role"] == "assistant" for m in self.assistant.history))

    # ---- Aktionen
    def save_example(self):
        try:
            f = self.assistant.save_example()
        except (asst.AssistantError, OSError) as e:
            self._append("Programm", str(e))
            return
        n = sum(1 for _ in f.open(encoding="utf-8"))
        self._append("Programm", f"Als gutes Beispiel gespeichert ({n} insgesamt) in {f}.")
        self.btn_good.setEnabled(False)          # dasselbe Gespräch nicht doppelt

    def sync_step(self):
        """STEP-Datei aus dem Projekt im Hauptfenster übernehmen (nicht während der Assistent arbeitet)."""
        if self.busy() or not self.confirm_bar.isHidden():
            return
        try:
            path = self._current_step()
        except Exception:                       # Hauptfenster gerade im Umbau – beim nächsten Mal
            return
        path = Path(path) if path else None
        if path == self.assistant.step_path:
            return
        if self._opened_in_gui is not None:
            # Die Oberfläche zeigt das Projekt des Assistenten: dessen STEP nicht als „neue Baugruppe“ werten
            if path is None or self._opened_in_gui in path.parents:
                return
            self._opened_in_gui = None          # Nutzer hat ein anderes Projekt geöffnet
        if path is None:
            self.assistant.step_path = None
            self.step_label.setText(NO_STEP)
            return
        self.assistant.set_step(path)
        self.step_label.setText(f"STEP aus dem Projekt: {path.name}")
        self._append("Programm", f"Baugruppe aus dem Projekt übernommen: {path.name}")

    def new_conversation(self):
        self.assistant.reset()
        self.assistant.step_path = None
        self._opened_in_gui = None
        self.step_label.setText(NO_STEP)
        self._reset_live()
        self.chat.clear()
        self.output.clear()
        self.confirm_bar.hide()
        self.btn_open.setEnabled(False)
        self.sync_step()

    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self.busy():
            return
        self.input.clear()
        self.sync_step()
        self._append("Du", text)
        self._run(lambda: self.assistant.send(text, self.said.emit))

    def _resume(self, ok: bool):
        self.confirm_bar.hide()
        self._append("Programm", ("Bestätigt: " if ok else "Abgelehnt: ") + self.assistant.describe_pending())
        self._run(lambda: self.assistant.resume(ok, self.said.emit))

    def cancel(self):
        self.assistant.cancel()
        self.status.setText("Wird abgebrochen …")

    def _run(self, fn):
        self._set_busy(True)
        self.status.setText("Der Assistent arbeitet …")

        def work():
            try:
                self.state.emit(fn())
            except asst.AssistantError as e:
                self.failed.emit(str(e))
            except Exception as e:                 # nichts darf den Thread still sterben lassen
                self.failed.emit(f"Unerwarteter Fehler: {e!r}")

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def _on_state(self, st: str):
        self._thread = None
        self._close_live()
        self._end_progress()
        self._set_busy(False)
        self._update_status()
        if st == "confirm":
            self.confirm_label.setText(f"<b>Langer Schritt:</b> {html.escape(self.assistant.describe_pending())} – "
                                       "jetzt ausführen?")
            self.confirm_bar.show()
            for w in (self.btn_send, self.input):
                w.setEnabled(False)

    def _on_failed(self, msg: str):
        self._thread = None
        self._close_live()
        self._end_progress()
        self._set_busy(False)
        self._update_status()
        self._append("Programm", msg)

    def open_in_gui(self):
        d = self.assistant.project_dir
        files = sorted(d.glob("*.cfdcht")) if d else []
        if files and self._open_project:
            self._opened_in_gui = d             # vor dem Laden: sync_step soll die STEP nicht umschalten
            self._open_project(files[0])
            self._append("Programm", "Projekt in der Oberfläche geöffnet. Nach jedem weiteren Schritt des "
                                     "Assistenten wird sie automatisch neu geladen.")

    # ---- Schritte in der Oberfläche (wie der Knopf)
    def _do_gui_call(self, tool: str, args, folder, done):
        """Im GUI-Thread: Schritt wie der Knopf starten; Fehler beim Start melden."""
        try:
            err = self._run_step(tool, args, folder, done)
        except Exception as e:  # noqa: BLE001 – der wartende Thread muss immer eine Antwort bekommen
            err = f"Der Schritt ließ sich nicht starten: {e!r}"
        self._gui_started.set()                 # ab jetzt zählt „Oberfläche rechnet nicht“ (nicht während Nachfragen)
        if err:
            done(False, err)

    def _gui_runner(self, tool: str, args: dict, folder) -> str:
        """Im Arbeits-Thread des Assistenten: Schritt in der Oberfläche auslösen und bis zum Ende warten."""
        import time

        ev, box = threading.Event(), {}
        self._gui_started = threading.Event()

        def done(ok: bool, text: str):
            box["ok"], box["text"] = ok, text
            ev.set()

        self.gui_call.emit(tool, args, folder, done)
        idle = 0
        while not ev.wait(1.0):
            if self.assistant._cancelled:
                self.gui_stop.emit()
            # Rechnet die Oberfläche nicht mehr, ohne dass ein Ende gemeldet wurde (z. B. Nachfrage abgelehnt)?
            idle = 0 if (tool in ("darstellung", "bericht") or self._step_busy() or not self._gui_started.is_set()) else idle + 1
            if idle >= 8:
                raise asst.AssistantError("Der Schritt wurde in der Oberfläche nicht gestartet oder ist ohne "
                                          "Ergebnis beendet worden – bitte das Programmfenster ansehen.")
        if not box["ok"]:
            raise asst.AssistantError(box["text"] or "Der Schritt ist fehlgeschlagen.")
        return box["text"]

    def _on_stage(self, line: str):
        from cfd_studio.geometry.cht_geometry import parse_stage
        from cfd_studio.ui.cht_panel import StageProgress

        st = parse_stage(line)
        if st is None:
            return
        if self._stage is None:
            self._stage = StageProgress()
        self._stage.start_stage(st)
        self._tick_timer.start()
        self._tick_progress(from_timer=False)

    def _tick_progress(self, from_timer: bool = True):
        from cfd_studio.ui.cht_panel import format_remaining

        if self._stage is None:
            return
        if from_timer and self.assistant._proc is None:   # kein Prozess des Assistenten mehr: alte Stufe nicht anzeigen
            self._end_progress()
            return
        frac, remaining, text = self._stage.state()
        if text:
            eta = format_remaining(remaining) if remaining is not None else ""
            self.progress.emit(frac, f"{text} – {eta}" if eta else text)

    def _end_progress(self):
        self._tick_timer.stop()
        if self._stage is not None:
            self._stage = None
            self.progress.emit(-2.0, "")

    def _on_changed(self, tool: str):
        """Nach neu/setup/netz/rechnen/festigkeit: Projekt des Assistenten in der Oberfläche (neu) anzeigen."""
        d = self.assistant.project_dir
        files = sorted(d.glob("*.cfdcht")) if d else []
        if not files or self._show_project is None:
            return
        self._opened_in_gui = d
        msg = self._show_project(files[0], tool)
        if msg:
            self._append("Programm", msg)
            self.assistant.history.append({"role": "user", "content": f"[Programm] {msg}"})
        else:
            self.output.appendPlainText(f"[Oberfläche aktualisiert nach „{tool}“]")

    def edit_settings(self):
        dlg = AiSettingsDialog(self.settings, self)
        if dlg.exec():
            dlg.apply_to(self.settings)
            self._save_settings()
            self.assistant.config = asst.AiConfig.from_settings(self.settings)
            self._fill_model_box()
            self._sync_think_box()
            self._update_status()

    # ---- Modellwahl
    def _fill_model_box(self):
        self.model_box.blockSignals(True)
        self.model_box.clear()
        self.model_box.addItems(_model_list(self.settings))
        self.model_box.setCurrentText(self.settings.ai_model)
        self.model_box.blockSignals(False)

    def _model_chosen(self):
        name = self.model_box.currentText().strip()
        if not name or name == self.settings.ai_model:
            return
        self.settings.ai_model = name
        self._save_settings()
        self.assistant.config = asst.AiConfig.from_settings(self.settings)
        self._update_status()
        self._append("Programm", f"Modell gewechselt: {name}")

    def reload_models(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            names = asst.list_models(self.assistant.config)
        except asst.AssistantError as e:
            self._append("Programm", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.settings.ai_models = names
        self._save_settings()
        self._fill_model_box()
        self._append("Programm", f"{len(names)} Modelle verfügbar – oben auswählen." if names else
                     "Der Dienst hat keine Modelle gemeldet.")


class AiSettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KI-Assistent: Einstellungen")
        self.resize(560, 0)
        lay = QVBoxLayout(self)
        intro = QLabel("Der Assistent braucht ein Sprachmodell. <b>Ollama</b> läuft lokal auf diesem PC (nichts verlässt "
                       "den Rechner). <b>OpenAI-kompatibel</b> passt z. B. für Microsoft Foundry Local oder LM Studio, "
                       "<b>Azure OpenAI</b> für den Firmendienst. In der Firma bitte mit der IT klären, was erlaubt ist.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.kind = QComboBox()
        for k, label in asst.KINDS.items():
            self.kind.addItem(label, k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(settings.ai_kind)))
        self.url = QLineEdit(settings.ai_base_url)
        self.model = QComboBox()
        self.model.setEditable(True)              # Liste vom Dienst, aber auch freie Eingabe
        self.model.addItems(_model_list(settings))
        self.model.setCurrentText(settings.ai_model)
        self.model.lineEdit().setPlaceholderText("z. B. qwen3:8b, gemini-3.5-flash, oder Name der Azure-Bereitstellung")
        self.models_loaded: list[str] = list(getattr(settings, "ai_models", []) or [])
        self.btn_models = QPushButton("Modelle laden")
        self.btn_models.setToolTip("Fragt beim Dienst ab, welche Modelle es gibt (Adresse und Schlüssel vorher eintragen).")
        self.btn_models.clicked.connect(self.load_models)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.btn_models)
        self.key = QLineEdit(settings.ai_api_key)
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("nur für Azure / gesicherte Dienste")
        self.key.setToolTip("Wird unverschlüsselt in der Einstellungsdatei im Benutzerordner gespeichert.")
        self.ctx = QSpinBox()
        self.ctx.setRange(2048, 262144)
        self.ctx.setSingleStep(4096)
        self.ctx.setValue(int(settings.ai_num_ctx or 16384))
        self.temp = QDoubleSpinBox()
        self.temp.setRange(-0.05, 1.5)
        self.temp.setSingleStep(0.05)
        self.temp.setDecimals(2)
        self.temp.setSpecialValueText("Standard des Modells")
        self.temp.setValue(float(getattr(settings, "ai_temperature", 0.2)))
        self.temp.setToolTip("Niedrig (0,1–0,3): Das Modell hält sich genauer an Feldnamen und Beispiele. "
                             "Bei Azure OpenAI wird immer der Standard des Modells verwendet.")
        self.think = QComboBox()
        for k, label in asst.THINK_LABELS.items():
            self.think.addItem(label, k)
        self.think.setCurrentIndex(max(0, self.think.findData(
            (getattr(settings, "ai_think", "") or asst.THINK_DEFAULT).strip().lower())))
        self.think.setToolTip("Ob das Modell vor jeder Antwort und jedem Werkzeugaufruf erst nachdenkt (Qwen3, "
                              "gpt-oss …). Die Überlegungen sieht man nicht, sie kosten aber viel Zeit. „Aus“ ist "
                              "meist deutlich schneller. gpt-oss lässt sich nicht ganz abschalten: dort „Niedrig“ "
                              "wählen. Kennt ein Modell die Einstellung nicht, wird sie weggelassen.")
        self.keep_alive = QComboBox()
        for k, label in asst.KEEP_ALIVE_CHOICES.items():
            self.keep_alive.addItem(label, k)
        keep = str(getattr(settings, "ai_keep_alive", asst.KEEP_ALIVE_DEFAULT))
        if self.keep_alive.findData(keep) < 0:     # von Hand eingetragener Wert bleibt erhalten
            self.keep_alive.addItem(keep or "Ollama-Standard", keep)
        self.keep_alive.setCurrentIndex(self.keep_alive.findData(keep))
        self.keep_alive.setToolTip("So lange bleibt das Modell nach einer Frage im Grafikspeicher. Danach lädt "
                                   "Ollama es bei der nächsten Frage neu, das dauert je nach Größe einige Sekunden.")
        self.stream = QCheckBox("Antwort laufend anzeigen (Streaming)")
        self.stream.setChecked(bool(getattr(settings, "ai_stream", True)))
        self.stream.setToolTip("Der Text erscheint Wort für Wort, während das Modell schreibt. Abschalten, falls "
                               "ein Dienst damit nicht zurechtkommt.")
        self.version = QLineEdit(settings.ai_api_version)
        self.version.setPlaceholderText("leer lassen bei …/openai/v1; sonst z. B. 2024-10-21")
        form.addRow("Art", self.kind)
        form.addRow("Adresse", self.url)
        form.addRow("Modell", model_row)
        form.addRow("API-Schlüssel", self.key)
        form.addRow("Kontextlänge (Ollama)", self.ctx)
        form.addRow("Temperatur", self.temp)
        form.addRow("Denken (Ollama)", self.think)
        form.addRow("Modell geladen halten (Ollama)", self.keep_alive)
        form.addRow("", self.stream)
        form.addRow("API-Version (Azure)", self.version)
        lay.addLayout(form)
        note = QLabel("Hinweis: Der API-Schlüssel wird unverschlüsselt in den Programmeinstellungen gespeichert.")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(mid);")
        lay.addWidget(note)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self._ollama_only()
        test = QPushButton("Verbindung testen")
        test.clicked.connect(self.test)
        lay.addWidget(test, 0, Qt.AlignLeft)
        self.result = QLabel()
        self.result.setWordWrap(True)
        lay.addWidget(self.result)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _kind_changed(self):
        k = self.kind.currentData()
        self.models_loaded = []                   # Liste gehörte zum vorigen Dienst
        current = self.model.currentText()
        self.model.clear()
        self.model.setCurrentText(current)
        if self.url.text().strip() in ("", *DEFAULT_URL.values()):
            self.url.setText(DEFAULT_URL[k])
        self._ollama_only()

    def _ollama_only(self):
        on = self.kind.currentData() == "ollama"
        self.think.setEnabled(on)
        self.keep_alive.setEnabled(on)

    def config(self) -> asst.AiConfig:
        return asst.AiConfig(kind=self.kind.currentData(), base_url=self.url.text().strip(),
                             model=self.model.currentText().strip(), api_key=self.key.text().strip(),
                             num_ctx=self.ctx.value(), api_version=self.version.text().strip(),
                             temperature=self.temp.value() if self.temp.value() >= 0 else -1.0, timeout_s=120,
                             think=self.think.currentData(), keep_alive=self.keep_alive.currentData(),
                             stream=self.stream.isChecked())

    def load_models(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            names = asst.list_models(self.config())
        except asst.AssistantError as e:
            self.result.setText(str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        current = self.model.currentText()
        self.models_loaded = names
        self.model.clear()
        self.model.addItems(names)
        self.model.setCurrentText(current if current else (names[0] if names else ""))
        self.result.setText(f"{len(names)} Modelle gefunden – bitte eines auswählen." if names else
                            "Der Dienst hat keine Modelle gemeldet (bei Ollama zuerst „ollama pull …“).")
        if names:
            self.model.showPopup()

    def test(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.result.setText(asst.test_connection(self.config()))
        except asst.AssistantError as e:
            self.result.setText(f"<span style='color:#B91C1C'>{html.escape(str(e))}</span>")
        finally:
            QApplication.restoreOverrideCursor()

    def apply_to(self, s):
        c = self.config()
        s.ai_kind, s.ai_base_url, s.ai_model, s.ai_api_key = c.kind, c.base_url, c.model, c.api_key
        s.ai_num_ctx, s.ai_api_version, s.ai_temperature = c.num_ctx, c.api_version, c.temperature
        s.ai_think, s.ai_keep_alive, s.ai_stream = c.think, c.keep_alive, c.stream
        s.ai_models = list(self.models_loaded)


def ask_close(panel: AssistantPanel, parent) -> bool:
    """Beim Schließen: laufenden Schritt abbrechen? True = schließen erlaubt."""
    if not panel.busy():
        return True
    r = QMessageBox.question(parent, "KI-Assistent", "Der Assistent arbeitet noch. Abbrechen und schließen?")
    if r == QMessageBox.Yes:
        panel.cancel()
        return True
    return False
