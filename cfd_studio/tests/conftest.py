"""Gemeinsame Einstellungen der Tests."""

import os
import sys
from pathlib import Path

import pytest

# Ohne Bildschirm („offscreen“) findet Qt unter Windows keine Schriften; Breiten und Zeilenumbrüche stimmen dann nicht
_FONTS = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
if sys.platform == "win32" and _FONTS.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONTS))


@pytest.fixture(autouse=True)
def _keine_rueckfrage(monkeypatch):
    """Eine echte Rückfrage (etwa beim Schließen eines Fensters) hielte den Testlauf für immer an.

    Tests, die eine bestimmte Antwort brauchen, ersetzen ``QMessageBox.question`` selbst.
    """
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets:
        monkeypatch.setattr(widgets.QMessageBox, "question", lambda *a, **k: widgets.QMessageBox.Discard)


@pytest.fixture(scope="session", autouse=True)
def _qt_geordnet_beenden():
    """Baut Qt am Ende geordnet ab.

    Bleibt das dem Beenden von Python überlassen, stürzt der Prozess nach den Tests ab (Bus error,
    Segmentation fault) und meldet einen Fehler, obwohl alle Tests bestanden sind.
    """
    yield
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets else None
    if app is None:
        return
    from PySide6.QtCore import QCoreApplication, QEvent
    import shiboken6

    # Offene Fenster fragen beim Schließen nach ungespeicherten Änderungen – hier klickt niemand
    widgets.QMessageBox.question = lambda *a, **k: widgets.QMessageBox.Discard

    # Menüs zählen auch zu den obersten Fenstern. Sie gehören aber ihrem Eltern-Widget: Einzeln gelöscht,
    # greift z. B. eine QToolBar danach auf ihr verschwundenes Überlaufmenü zu und der Prozess stürzt ab.
    for w in [w for w in app.topLevelWidgets() if w.parent() is None]:
        w.close()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    shiboken6.delete(app)
