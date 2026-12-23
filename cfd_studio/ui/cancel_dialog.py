"""Abfrage beim Abbrechen (rote Stopp-Knöpfe): Ergebnis speichern, verwerfen oder weiterrechnen."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

SAVE, DISCARD, CONTINUE = "save", "discard", "continue"


def ask_cancel(parent, solver_running: bool, what: str = "Berechnung") -> str:
    """Rückgabe ``save`` (Löser sauber beenden, Stand auswerten), ``discard`` (sofort abbrechen,
    kein Ergebnis) oder ``continue`` (nichts tun)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle("Abbrechen")
    if solver_running:
        box.setText(f"{what} abbrechen?")
        box.setInformativeText(
            "„Ergebnis speichern“: Die laufende Rechnung endet sauber bei der aktuellen Iteration; der Stand "
            "wird wie ein normales Ergebnis ausgewertet (bei Wärmetauschern folgt noch die Wärmerechnung).\n"
            "„Verwerfen“: sofort abbrechen, der Lauf erhält kein Ergebnis.")
        b_save = box.addButton("Ergebnis speichern", QMessageBox.AcceptRole)
    else:
        box.setText(f"{what} abbrechen?")
        box.setInformativeText("Gerade läuft kein Strömungslöser (z. B. Vernetzung oder Vorbereitung) – ein "
                               "Zwischenergebnis gibt es noch nicht.")
        b_save = None
    b_discard = box.addButton("Verwerfen" if solver_running else "Abbrechen", QMessageBox.DestructiveRole)
    b_cont = box.addButton("Weiterrechnen", QMessageBox.RejectRole)
    box.setDefaultButton(b_cont)
    box.exec()
    clicked = box.clickedButton()
    if b_save is not None and clicked is b_save:
        return SAVE
    if clicked is b_discard:
        return DISCARD
    return CONTINUE


__all__ = ["ask_cancel", "SAVE", "DISCARD", "CONTINUE"]
