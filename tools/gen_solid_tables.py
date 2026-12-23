"""Erzeugt cfd_studio/core/solid_tables.json: temperaturabhängige Werte eingebauter Festkörper.

Nur Werkstoffe, für die eine Quelle vorliegt. Je Eintrag steht die Herkunft und der Prüfstand im Feld ``source``.

* stainless (Edelstahl 1.4301 ≙ AISI 304): λ(T) und c_p(T) 300 … 1000 K, Incropera, Tab. A.1, gelesen über
  engineeringtoolbox.com/stainless-steel-specific-heat-thermal-conductivity-vs-temperature-d_2225.html
* copper: λ bei 0, 127, 327, 527 °C aus engineeringtoolbox.com/thermal-conductivity-metals-d_858.html;
  c_p konstant 385 J/(kg·K) (dort keine Temperaturreihe).
* steel (unlegierter Stahl): EN 1993-1-2, Abschn. 3.4.1 – λ = 54 − 3,33·10⁻² θ (20 … 800 °C), 27,3 darüber;
  c_p = 425 + 0,773 θ − 1,69·10⁻³ θ² + 2,22·10⁻⁶ θ³ (20 … 600 °C), 666 + 13002/(738 − θ) (600 … 735 °C),
  545 + 17820/(θ − 731) (735 … 900 °C), 650 (900 … 1200 °C). Die c_p-Formeln sind über die Formelseiten von
  Dlubal (EN 1993-1-2 (3.2a–d)) bestätigt; die λ-Formel konnte ich online nicht gegenlesen.
"""
import json
from pathlib import Path


def steel() -> list[list[float]]:
    def cp(t):
        if t < 600:
            return 425 + 0.773 * t - 1.69e-3 * t * t + 2.22e-6 * t ** 3
        if t < 735:
            return 666 + 13002 / (738 - t)
        if t < 900:
            return 545 + 17820 / (t - 731)
        return 650.0

    def lam(t):
        return 54 - 3.33e-2 * t if t <= 800 else 27.3
    ts = [20, 50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700, 720, 750, 800, 850, 900]
    return [[t, round(lam(t), 3), round(cp(t), 1)] for t in ts]


DATA = {
    "stainless": {
        "source": "Incropera, Tab. A.1 (AISI 304) über engineeringtoolbox.com d_2225, 300 … 1000 K",
        "table": [[round(k - 273.15, 2), l, c] for k, l, c in
                  ((300, 14.9, 477), (400, 16.6, 515), (600, 19.8, 557), (800, 22.6, 582), (1000, 25.4, 611))],
    },
    "copper": {
        "source": "λ: engineeringtoolbox.com d_858 (0 … 527 °C); c_p konstant 385 J/(kg·K)",
        "table": [[0, 401, 385], [127, 392, 385], [327, 383, 385], [527, 371, 385]],
    },
    "steel": {
        "source": "EN 1993-1-2 (unlegierter Stahl); c_p über Dlubal bestätigt, λ-Formel nicht online gegengelesen",
        "table": steel(),
    },
}

if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "cfd_studio" / "core" / "solid_tables.json"
    target.write_text(json.dumps(DATA, ensure_ascii=False, indent=1), encoding="utf-8")
    print(target)
