"""Berichtsvorlage: Firmenkopf (Logo, Name), Titel, Vertraulichkeitsvermerk, Fußzeile, Farbe und die
Kapitel, die im Bericht stehen sollen. Die Vorlage liegt als JSON neben den Programmeinstellungen und gilt
für PDF- und Word-Bericht."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Schlüssel → Anzeigename der Kapitel in der Reihenfolge des Berichts
SECTIONS = {
    "eingaben": "Eingaben (Fluide, Werkstoffe, Randbedingungen, Netz)",
    "ergebnisse": "Ergebnisse (Kennwerte, Prüfungen, Vergleich mit Messung)",
    "maxtemp": "Maximaltemperaturen je Bauteil",
    "flaechen": "Oberflächenparameter je Bauteil",
    "netzstudie": "Netzunabhängigkeit",
    "yplus": "Wand y⁺",
    "bilder": "Darstellungen (Bilder)",
    "anhang_a": "Anhang A: Bauteile und Geometrie",
    "anhang_b": "Anhang B: Bewertung (KI-Assistent)",
}


@dataclass
class ReportTemplate:
    company: str = ""                  # Firmenname im Kopf
    logo: str = ""                     # Pfad zu PNG/JPG
    title: str = ""                    # Titel statt „Wärmetauscher-Berechnung“
    author: str = ""                   # Bearbeiter
    confidential: str = ""             # z. B. „Vertraulich – nur für den internen Gebrauch“
    footer: str = ""                   # Fußzeile links (leer: Programmname und Projekt)
    accent: str = "#1f4e79"            # Farbe der Kapitelüberschriften (#rrggbb)
    sections: list = field(default_factory=lambda: list(SECTIONS))

    def enabled(self, key: str) -> bool:
        return key in self.sections

    def validate(self) -> None:
        import re

        if not re.fullmatch(r"#[0-9a-fA-F]{6}", self.accent or ""):
            raise ValueError("Farbe muss die Form #rrggbb haben")
        unknown = [k for k in self.sections if k not in SECTIONS]
        if unknown:
            raise ValueError("Unbekannte Kapitel: " + ", ".join(unknown))
        if self.logo and not Path(self.logo).is_file():
            raise ValueError(f"Logo „{self.logo}“ nicht gefunden")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ReportTemplate":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)


def template_path() -> Path:
    from cfd_studio.app.config import settings_path

    return settings_path().with_name("berichtsvorlage.json")


def load_template(path: Path | None = None) -> ReportTemplate | None:
    """Gespeicherte Vorlage oder None (dann Standardbericht)."""
    p = Path(path) if path else template_path()
    try:
        return ReportTemplate.from_dict(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def save_template(t: ReportTemplate, path: Path | None = None) -> Path:
    t.validate()
    p = Path(path) if path else template_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(t.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return p
