"""Einstiegspunkt: ``python -m cfd_studio.app.main [Projektdatei]``."""

from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from cfd_studio.app.config import APP_NAME, APP_VERSION, load_settings
    from cfd_studio.ui.main_window import MainWindow

    argv = sys.argv if argv is None else argv
    if sys.platform == "win32":                  # eigenes Symbol in der Taskleiste (nicht das von Python)
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CFDStudio.App")
        except (AttributeError, OSError):
            pass
    app = QApplication(argv)
    from cfd_studio.ui import theme
    theme.apply(app)
    from cfd_studio.ui.widgets import DecimalPointFilter

    app._decimal_filter = DecimalPointFilter(app)       # Punkt und Komma gelten beide (siehe Klasse)
    app.installEventFilter(app._decimal_filter)
    from PySide6.QtCore import QLibraryInfo, QTranslator

    translator = QTranslator(app)                      # Standardknöpfe und -dialoge auf Deutsch
    if translator.load("qtbase_de", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    from PySide6.QtGui import QIcon

    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "resources" / "cfd_studio.png")))
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(APP_NAME)
    window = MainWindow(load_settings())
    window.show()
    window.show_assistant()          # KI-Assistent gleich rechts offen; mit „−“ ausblendbar
    if len(argv) > 1:
        window.open_project(Path(argv[1]))
    code = app.exec()
    # Fenster (mit Matplotlib- und VTK-Zeichenflächen) vor der QApplication
    # abbauen – umgekehrt kann Python beim Beenden abstürzen.
    del window
    return code


if __name__ == "__main__":
    raise SystemExit(main())
