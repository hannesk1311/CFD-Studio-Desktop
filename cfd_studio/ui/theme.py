"""Helles Simulations-Theme für CFD Studio (SolidWorks-Stil).

Helles Grau, weiße Eingabefelder, ein Blauakzent für Auswahl und aktive
Zustände, Blau für Konturen und Umrisse. Alle Farben stehen hier, damit
Oberfläche, Diagramme und 3D-Ansicht dieselbe Palette verwenden.

Die Report-Exporte (PDF, PNG) bleiben bewusst hell; sie nutzen eigene Farben.
"""

from __future__ import annotations

from pathlib import Path

# --- Tokens (hell, SolidWorks-Stil) ----------------------------------------
BG_0 = "#ffffff"       # Eingabefelder, Listen, Ergebnisfläche
BG_1 = "#f0f0f0"       # Panels, Menüleiste, Statusleiste (SolidWorks-Grau)
BG_2 = "#e4e6e9"       # erhöhte Flächen: Buttons, Menüs, Tooltips
LINE = "#c4c8cd"       # Trennlinien, Rahmen
SEL = "#cde4f8"        # Auswahl in Listen (helles Blau)
TEXT = "#1e2227"       # Haupttext
TEXT_2 = "#55606b"     # Nebentext, Hinweise (Kontrast ≥ 6:1 auf BG_1)
TEXT_3 = "#9aa2ab"     # deaktiviert
ACCENT = "#2a6fc0"     # Auswahl, aktive Tabs, Standard-Button (SolidWorks-Blau)
FOCUS = "#2a6fc0"      # sichtbarer Tastaturfokus
CONTOUR = "#1f5fbf"    # Umrisse, Konturen, Floor
INK = "#ffffff"        # Text auf Akzentflächen
ERROR = "#b3261e"      # Fehlertext
VIEW_BG = "#eef1f4"    # 3D-Ansicht: helles Grau wie in SolidWorks

# Farben für Diagramme (Residuen je Feld, feste Zuordnung bleibt erhalten).
# Alle mindestens 3:1 gegen die weiße Zeichenfläche (Linien müssen lesbar sein).
SERIES = {
    "p": "#2f6fc4", "Ux": "#c96a12", "Uy": "#2f8f3a", "Uz": "#c8372e",
    "k": "#8a6d1f", "omega": "#a0449a", "epsilon": "#5f6670",
    "p_rgh": "#2f6fc4", "h": "#12848a", "e": "#12848a", "T": "#12848a",
}


def stylesheet() -> str:
    img = (Path(__file__).parent / "assets").as_posix()
    return f"""
QWidget {{ color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG_1}; }}
QToolTip {{ background: {BG_2}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px; }}

QMenuBar {{ background: {BG_1}; border-bottom: 1px solid {LINE}; }}
QMenuBar::item {{ padding: 5px 9px; background: transparent; color: {TEXT_2}; }}
QMenuBar::item:selected {{ background: {BG_2}; color: {TEXT}; }}
QMenu {{ background: {BG_2}; border: 1px solid {LINE}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; }}
QMenu::item:selected {{ background: {LINE}; color: {TEXT}; }}
QMenu::item:disabled {{ color: {TEXT_3}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 6px; }}

QDockWidget::title {{ background: {BG_1}; padding: 6px 8px; border-bottom: 1px solid {LINE};
    text-align: left; color: {TEXT_2}; }}

QPushButton {{ background: {BG_2}; border: 1px solid {LINE}; border-radius: 3px; padding: 5px 12px; }}
QPushButton:hover {{ border-color: {TEXT_2}; }}
QPushButton:pressed {{ background: {LINE}; }}
QPushButton:checked {{ background: {SEL}; border-color: {ACCENT}; }}
QPushButton:default {{ background: {ACCENT}; color: {INK}; border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {TEXT_3}; background: {BG_1}; border-color: {LINE}; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit, QTextBrowser {{
    background: {BG_0}; border: 1px solid {LINE}; border-radius: 3px; padding: 3px 5px;
    selection-background-color: {ACCENT}; selection-color: {INK}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QPlainTextEdit:focus, QTextEdit:focus, QTreeView:focus, QListWidget:focus, QTableView:focus,
QPushButton:focus, QTabBar:focus, QSlider:focus {{ border-color: {FOCUS}; }}
QComboBox::drop-down {{ border: 0; width: 18px; }}
QComboBox::down-arrow {{ image: url("{img}/arrow_down.svg"); width: 9px; height: 6px; }}
QAbstractSpinBox {{ padding-right: 16px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 16px;
    border: 0; border-left: 1px solid {LINE}; background: {BG_1}; margin: 1px; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin-bottom: 0; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin-top: 0; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {SEL}; }}
QAbstractSpinBox::up-arrow {{ image: url("{img}/arrow_up.svg"); width: 8px; height: 5px; }}
QAbstractSpinBox::down-arrow {{ image: url("{img}/arrow_down.svg"); width: 8px; height: 5px; }}
QComboBox QAbstractItemView {{ background: {BG_2}; border: 1px solid {LINE}; selection-background-color: {LINE}; }}

QTabWidget::pane {{ border: 0; border-top: 1px solid {LINE}; }}
QTabBar::tab {{ background: transparent; color: {TEXT_2}; padding: 6px 12px; border: 0;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {ACCENT}; }}
QTabBar::tab:hover:!selected {{ color: {TEXT}; }}
QToolButton#groupBtn {{ background: transparent; color: {TEXT_2}; border: 1px solid transparent;
    border-radius: 10px; padding: 3px 10px; margin: 3px 1px; }}
QToolButton#groupBtn:hover:!checked {{ background: {BG_2}; color: {TEXT}; }}
QToolButton#groupBtn:checked {{ background: {SEL}; color: {TEXT}; border-color: {ACCENT}; }}
QToolButton#groupBtn:focus {{ border-color: {FOCUS}; }}

QTreeView, QListWidget, QTableWidget, QTableView {{
    background: {BG_0}; border: 1px solid {LINE}; alternate-background-color: {BG_1};
    selection-background-color: {SEL}; selection-color: {TEXT}; gridline-color: {LINE}; outline: 0; }}
QTreeView::item:selected, QListWidget::item:selected, QTableView::item:selected {{
    background: {SEL}; color: {TEXT}; }}
QTreeView::item:hover:!selected, QListWidget::item:hover:!selected {{ background: {BG_1}; }}
QHeaderView::section {{ background: {BG_1}; color: {TEXT_2}; border: 0;
    border-bottom: 1px solid {LINE}; padding: 4px 6px; }}

QGroupBox {{ border: 1px solid {LINE}; border-radius: 3px; margin-top: 12px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {TEXT_2}; }}

QProgressBar {{ background: {BG_0}; border: 1px solid {LINE}; border-radius: 3px;
    text-align: center; color: {TEXT}; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}

QCheckBox, QRadioButton {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {TEXT_2};
    background: {BG_0}; border-radius: 2px; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{img}/check.svg"); }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {TEXT_3}; }}
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled {{ color: {TEXT_3}; background: {BG_1}; }}
QTreeView::item:disabled {{ color: {TEXT_3}; }}
QCheckBox::indicator:disabled {{ border-color: {LINE}; background: {BG_1}; }}
QCheckBox::indicator:checked:disabled {{ background: {TEXT_3}; border-color: {TEXT_3}; }}
QSlider::groove:horizontal {{ height: 3px; background: {LINE}; border-radius: 1px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 1px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 10px; height: 10px; margin: -4px 0;
    border-radius: 5px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {LINE}; border-radius: 4px;
    min-height: 24px; min-width: 24px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {TEXT_3}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QToolButton {{ border: 1px solid transparent; border-radius: 3px; padding: 3px; }}
QToolButton:hover {{ background: {BG_2}; border-color: {LINE}; }}
QToolButton:checked {{ background: {SEL}; border-color: {ACCENT}; }}
QSplitter::handle {{ background: {LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QStatusBar {{ background: {BG_1}; border-top: 1px solid {LINE}; color: {TEXT_2}; }}
"""


def apply(app) -> None:
    """Fusion-Stil, dunkle Palette und Stylesheet auf die ganze Anwendung."""
    from PySide6.QtGui import QColor, QPalette

    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.Window: BG_1, QPalette.WindowText: TEXT,
        QPalette.Base: BG_0, QPalette.AlternateBase: BG_1,
        QPalette.Text: TEXT, QPalette.ToolTipBase: BG_2, QPalette.ToolTipText: TEXT,
        QPalette.Button: BG_2, QPalette.ButtonText: TEXT,
        QPalette.Highlight: ACCENT, QPalette.HighlightedText: INK,
        QPalette.Link: CONTOUR, QPalette.PlaceholderText: TEXT_3,
        QPalette.Mid: TEXT_2, QPalette.Midlight: LINE, QPalette.Dark: BG_0,
        QPalette.Shadow: BG_0, QPalette.BrightText: ERROR,
    }
    for role, hex_ in roles.items():
        pal.setColor(role, QColor(hex_))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(TEXT_3))
    app.setPalette(pal)
    from cfd_studio.ui import command_manager, property_manager, view_toolbar

    app.setStyleSheet(stylesheet() + property_manager.stylesheet() + command_manager.stylesheet()
                      + view_toolbar.stylesheet())


def style_chart(chart, axes) -> None:
    """QtCharts-Diagramm (Residuen) auf das Theme umstellen."""
    from PySide6.QtGui import QBrush, QColor, QPen

    chart.setBackgroundBrush(QBrush(QColor(BG_1)))
    chart.setBackgroundPen(QPen(QColor(LINE)))
    chart.setPlotAreaBackgroundVisible(True)
    chart.setPlotAreaBackgroundBrush(QBrush(QColor(BG_0)))
    chart.setPlotAreaBackgroundPen(QPen(QColor(LINE)))
    chart.setTitleBrush(QBrush(QColor(TEXT)))
    chart.legend().setLabelColor(QColor(TEXT_2))
    for ax in axes:
        ax.setLabelsColor(QColor(TEXT_2))
        ax.setTitleBrush(QBrush(QColor(TEXT_2)))
        ax.setGridLineColor(QColor(LINE))
        ax.setMinorGridLineColor(QColor(BG_2))
        ax.setLinePenColor(QColor(LINE))


def style_plotter(plotter) -> None:
    """Interaktive PyVista-Ansicht hell, Beschriftungen dunkel.

    Nur diese Instanz; Exportpfade setzen ihren eigenen Hintergrund.
    """
    try:
        plotter.set_background(VIEW_BG)
    except Exception:  # noqa: BLE001 – ältere PyVista-Versionen
        pass
    try:
        plotter.theme.font.color = TEXT
    except Exception:  # noqa: BLE001
        pass
