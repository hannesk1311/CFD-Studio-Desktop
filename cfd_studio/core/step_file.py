"""STEP-Dateien erkennen und übernehmen – auch mit der Endung ``.txt``.

STEP ist reiner Text (ISO 10303-21). Manche Wege (E-Mail-Filter, Chat-Programme, Firmen-Rechner)
lassen nur ``.txt`` durch; die Datei heißt dann z. B. ``Flansch.txt`` oder ``Modell.txt.STEP``.
Entscheidend ist deshalb der Inhalt: eine STEP-Datei beginnt mit ``ISO-10303-21;``.
Eingelesen wird immer eine Kopie mit der Endung ``.step``, denn der CAD-Kern erkennt das Format
an der Endung.
"""
from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

#: Dateidialog-Filter für alle Importe
DIALOG_FILTER = "STEP-Dateien (*.step *.stp *.STEP *.STP *.txt *.TXT);;Alle Dateien (*)"
STEP_SUFFIXES = (".step", ".stp")
#: Textdateien, in denen eine STEP-Datei stecken darf
TEXT_SUFFIXES = (".txt", ".text")

_MAGIC = b"ISO-10303-21"
_END = b"END-ISO-10303-21"
_SNIFF = 4096


class NotStepError(ValueError):
    """Die Datei ist keine STEP-Datei."""


def step_stem(source: Path) -> str:
    """Name ohne Endungen: aus ``Modell.txt.STEP`` wird ``Modell``."""
    stem = Path(source).stem
    while Path(stem).suffix.lower() in TEXT_SUFFIXES + STEP_SUFFIXES:
        stem = Path(stem).stem
    return stem


def _head(path: Path) -> bytes:
    with Path(path).open("rb") as fh:
        return fh.read(_SNIFF)


def has_step_content(path: Path) -> bool:
    """True, wenn die Datei (nach Leerraum/BOM) mit ``ISO-10303-21`` beginnt – oder Text davor steht, der
    beim Kopieren aus einem Chat dazukommt (bis 4 KB)."""
    try:
        return _MAGIC in _head(path).upper()
    except OSError:
        return False


def is_step_file(path: Path) -> bool:
    """STEP-Endung oder Textdatei mit STEP-Inhalt; für Endungen wie ``.txt.STEP`` zählt die letzte."""
    path = Path(path)
    if not path.is_file():
        return False
    if path.suffix.lower() in STEP_SUFFIXES + TEXT_SUFFIXES:
        return has_step_content(path)
    return False


def check_step(path: Path) -> None:
    """Wirft :class:`NotStepError` mit deutscher Meldung, wenn ``path`` keine STEP-Datei ist."""
    path = Path(path)
    if not path.is_file():
        raise NotStepError(f"Datei nicht gefunden: {path}")
    if path.suffix.lower() not in STEP_SUFFIXES + TEXT_SUFFIXES:
        raise NotStepError("Bitte eine STEP-Datei (*.step, *.stp) oder eine Textdatei (*.txt) mit STEP-Inhalt wählen")
    if not has_step_content(path):
        raise NotStepError(f"„{path.name}“ enthält keine STEP-Daten (es fehlt die Kopfzeile „ISO-10303-21;“). "
                           "Bei einer Textdatei: den vollständigen Inhalt der STEP-Datei einfügen, von "
                           "„ISO-10303-21;“ bis „END-ISO-10303-21;“.")


def _clean_bytes(data: bytes) -> bytes:
    """Text vor ``ISO-10303-21`` und nach ``END-ISO-10303-21;`` abschneiden (Reste aus Chat/Mail)."""
    start = data.upper().find(_MAGIC)
    if start < 0:
        raise NotStepError("Keine STEP-Daten gefunden (Kopfzeile „ISO-10303-21;“ fehlt).")
    end = data.upper().rfind(_END)
    if end < 0:
        raise NotStepError("Die STEP-Daten sind unvollständig: die Schlusszeile „END-ISO-10303-21;“ fehlt. "
                           "Beim Kopieren oder Einfügen wurde vermutlich gekürzt.")
    stop = data.find(b";", end)
    return data[start: stop + 1 if stop >= 0 else len(data)] + b"\n"


def copy_as_step(source: Path, target: Path) -> Path:
    """``source`` als STEP-Datei nach ``target`` (Endung ``.step``) kopieren.

    Bytes bleiben unverändert (Umlaute in Bauteilnamen), nur überstehender Text vor/nach den
    STEP-Daten wird entfernt. Große Dateien werden ohne Umweg über den Speicher kopiert, wenn nichts
    zu entfernen ist."""
    source, target = Path(source), Path(target)
    check_step(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() == target.resolve():
        return target
    size = source.stat().st_size
    with source.open("rb") as fh:
        head = fh.read(_SNIFF)
        fh.seek(max(0, size - _SNIFF))
        tail = fh.read()
    clean_start = head.lstrip(b"\xef\xbb\xbf \t\r\n").upper().startswith(_MAGIC) and head.startswith(_MAGIC)
    clean_end = tail.rstrip().upper().endswith(_END + b";")
    if clean_start and clean_end:
        shutil.copyfile(source, target)
    else:
        target.write_bytes(_clean_bytes(source.read_bytes()))
    return target


@contextmanager
def as_step_path(path: Path):
    """Pfad mit Endung ``.step`` für den CAD-Kern; bei fremder Endung eine temporäre Kopie."""
    path = Path(path)
    if path.suffix.lower() in STEP_SUFFIXES:
        yield path
        return
    tmp = Path(tempfile.mkdtemp(prefix="cfdstudio_step_"))
    try:
        yield copy_as_step(path, tmp / "modell.step")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
