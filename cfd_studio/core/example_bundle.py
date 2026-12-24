"""Fertig gerechnete Beispielprojekte: ein ganzer Projektordner (Geometrie, Netz, Lauf) in einer kleinen Datei.

OpenFOAM schreibt Netze und Felder als Text; ein Projekt mit einer Million Zellen belegt so über 1 GB. Hier werden
die langen Zahlenlisten binär abgelegt (ganze Zahlen als Differenzen, Kommazahlen mit rund sechs gültigen Stellen)
und gleiche Dateien nur einmal gespeichert. ``unpack`` schreibt daraus wieder lesbare OpenFOAM-Dateien."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import numpy as np

INDEX = "inhalt.json"
PROJECT = "@PROJEKT@"                   # Platzhalter für den Projektordner in Textdateien
MIN_LIST = 200                         # kürzere Listen bleiben Text
_LIST = re.compile(rb"(?:^|\n)(\d+)\r?\n\(\r?\n")
_SKIP_DIRS = re.compile(r"^(processor\d+|startwerte|bilder|postProcessing_alt)$")
_SKIP_FILES = re.compile(r"^(log\..*|.*\.lock)$")


# ------------------------------------------------------------------ Zahlenlisten
def _delta(a: np.ndarray) -> np.ndarray:
    return np.diff(a.astype(np.int64), prepend=0).astype(np.int32)


def _short(a: np.ndarray) -> np.ndarray:
    """float32, unterste Bits auf null: relativ besser als 1e-6, lässt sich aber viel kleiner packen."""
    bits = np.asarray(a, np.float32).view(np.uint32)
    return ((bits + 4) & np.uint32(0xFFFFFFF8)).view(np.float32)


def _encode_body(body: bytes, n: int):
    """(Art, Felder) oder None, wenn die Liste keine der bekannten Formen hat."""
    first = body[:200].split(b"\n", 1)[0].strip()
    if re.fullmatch(rb"\d+\([\d ]+\)", first):                            # Flächen: 4(a b c d)
        v = np.array(body.translate(bytes.maketrans(b"()", b"  ")).split(), dtype=np.int64)
        sizes = np.array([ln.split(b"(", 1)[0] for ln in body.split(b"\n") if ln.strip()], dtype=np.int64)
        if len(sizes) != n or len(v) != n + sizes.sum():
            return None
        start = np.concatenate(([0], np.cumsum(sizes + 1)[:-1]))
        mask = np.ones(len(v), bool)
        mask[start] = False
        pts = v[mask]
        d = np.diff(pts, prepend=0)                                      # innerhalb der Fläche: Differenz zum Vorgänger
        lead = np.concatenate(([0], np.cumsum(sizes)[:-1]))
        d[lead] = np.diff(pts[lead], prepend=0)                          # erster Punkt: Differenz zur vorigen Fläche
        return "faces", {"n": sizes.astype(np.uint8 if sizes.max() < 256 else np.int32), "d": d.astype(np.int32)}
    if re.fullmatch(rb"-?\d+", first):
        v = np.array(body.split(), dtype=np.float64)
        if len(v) != n:
            return None
        if np.all(v == np.round(v)) and np.abs(v).max(initial=0) < 2 ** 31 and not re.search(rb"[.e]", body):
            return "int", {"d": _delta(v)}
        return "scalar", {"v": _short(v)}
    vec = first.startswith(b"(")
    if vec or re.fullmatch(rb"[-+.\deE]+", first):
        flat = body.translate(bytes.maketrans(b"()", b"  ")) if vec else body
        try:
            v = np.array(flat.split(), dtype=np.float64)
        except ValueError:
            return None
        if vec and len(v) == 3 * n:
            return "vector", {"v": _short(v)}
        if not vec and len(v) == n:
            return "scalar", {"v": _short(v)}
    return None


def _decode_body(kind: str, a: dict) -> bytes:
    if kind == "faces":
        sizes = a["n"].astype(np.int64)
        lead = np.concatenate(([0], np.cumsum(sizes)[:-1]))
        d = a["d"].astype(np.int64)
        firsts = np.cumsum(d[lead])
        run = np.cumsum(d)
        pts = run + np.repeat(firsts - run[lead], sizes)
        out = io.BytesIO()
        words = pts.astype(str)
        pos = 0
        parts = []
        for s in sizes.tolist():
            parts.append(f"{s}({' '.join(words[pos:pos + s])})")
            pos += s
        out.write("\n".join(parts).encode("ascii"))
        return out.getvalue() + b"\n"
    if kind == "int":
        return "\n".join(map(str, np.cumsum(a["d"].astype(np.int64)).tolist())).encode("ascii") + b"\n"
    v = a["v"].astype(np.float64)
    if kind == "scalar":
        return "\n".join(["%.7g" % x for x in v.tolist()]).encode("ascii") + b"\n"
    return "\n".join(["(%.7g %.7g %.7g)" % tuple(x) for x in v.reshape(-1, 3).tolist()]).encode("ascii") + b"\n"


def _planes(a: np.ndarray) -> bytes:
    """Bytes gleicher Wertigkeit hintereinander: packt deutlich besser."""
    return a.astype(a.dtype.newbyteorder("<")).tobytes() if a.dtype.itemsize == 1 else \
        a.astype(a.dtype.newbyteorder("<")).view(np.uint8).reshape(-1, a.dtype.itemsize).T.tobytes()


def _unplanes(b: bytes, dtype: str, n: int) -> np.ndarray:
    dt = np.dtype(dtype)
    return np.frombuffer(b, np.uint8).reshape(dt.itemsize, n).T.copy().view(dt.newbyteorder("<")).reshape(-1)


def encode(data: bytes) -> tuple[dict, bytes] | None:
    """OpenFOAM-Textdatei → (Bauplan, Bytes); None, wenn sich das nicht lohnt oder nicht passt."""
    if b"FoamFile" not in data[:2000] or b"binary" in data[:1000]:
        return None
    parts, blob, pos = [], io.BytesIO(), 0
    while True:
        m = _LIST.search(data, pos)
        if m is None:
            break
        n, start = int(m.group(1)), m.end()
        end = data.find(b"\n)", start - 1)
        got = _encode_body(data[start:end + 1], n) if n >= MIN_LIST and end > start else None
        if got is None:
            parts.append(["text", data[pos:start].decode("utf-8")])
            pos = start
            continue
        kind, arrays = got
        parts.append(["text", data[pos:start].decode("utf-8")])
        spec = {}
        for key, a in arrays.items():
            raw = _planes(a)
            spec[key] = [a.dtype.str.lstrip("<|"), len(a), blob.tell(), len(raw)]
            blob.write(raw)
        parts.append([kind, spec])
        pos = end + 1
    if not any(p[0] != "text" for p in parts):
        return None
    parts.append(["text", data[pos:].decode("utf-8")])
    return {"teile": parts}, blob.getvalue()


def decode(plan: dict, blob: bytes) -> bytes:
    out = []
    for kind, x in plan["teile"]:
        if kind == "text":
            out.append(x.encode("utf-8"))
        else:
            out.append(_decode_body(kind, {k: _unplanes(blob[o:o + ln], dt, n) for k, (dt, n, o, ln) in x.items()}))
    return b"".join(out)


# ------------------------------------------------------------------ Projektordner
def _wanted(rel: Path) -> bool:
    return not any(_SKIP_DIRS.match(p) for p in rel.parts[:-1]) and not _SKIP_FILES.match(rel.name)


def _neutral(data: bytes, folder: Path) -> bytes:
    """Pfad des Projektordners durch den Platzhalter ersetzen (auch JSON- und WSL-Schreibweise)."""
    text = str(folder)
    forms = {text.replace("\\", "\\\\"), text, text.replace("\\", "/")}
    if re.match(r"[A-Za-z]:", text):
        forms.add(f"/mnt/{text[0].lower()}{text[2:]}".replace("\\", "/"))
    for f in sorted(forms, key=len, reverse=True):
        data = data.replace(f.encode("utf-8"), PROJECT.encode())
    return data


def pack(folder: Path, target: Path, skip=lambda rel: False) -> dict:
    """Projektordner → Datei. ``skip(relativer Pfad)`` lässt weitere Dateien weg."""
    folder, target = Path(folder).resolve(), Path(target)
    index: dict = {"format": 1, "bytes": 0, "dateien": []}
    seen: dict[str, str] = {}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_LZMA) as z:
        for f in sorted(folder.rglob("*")):
            rel = f.relative_to(folder)
            if f.is_dir() or not _wanted(rel) or skip(rel):
                continue
            data = f.read_bytes()
            if len(data) < 5_000_000 and b"\0" not in data[:4096]:
                data = _neutral(data, folder)
            index["bytes"] += len(data)
            digest = hashlib.sha256(data).hexdigest()
            entry = {"pfad": rel.as_posix()}
            if digest not in seen:
                name = seen[digest] = f"d/{len(seen):05d}"
                got = encode(data)
                if got is None:
                    z.writestr(name, data)
                else:
                    z.writestr(name + ".plan", json.dumps(got[0], ensure_ascii=False))
                    z.writestr(name, got[1])
            entry["inhalt"] = seen[digest]
            index["dateien"].append(entry)
        z.writestr(INDEX, json.dumps(index, ensure_ascii=False))
    return index


def size(source: Path) -> int:
    """Platzbedarf des ausgepackten Projekts in Byte."""
    with zipfile.ZipFile(source) as z:
        return int(json.loads(z.read(INDEX))["bytes"])


def unpack(source: Path, folder: Path, progress=None) -> None:
    """Datei → Projektordner. ``progress(Anteil 0…1)``."""
    folder = Path(folder)
    with zipfile.ZipFile(source) as z:
        index = json.loads(z.read(INDEX))
        names = set(z.namelist())
        groups: dict[str, list[str]] = {}
        for e in index["dateien"]:
            groups.setdefault(e["inhalt"], []).append(e["pfad"])
        root = folder.resolve()
        native = json.dumps(str(root))[1:-1].encode("utf-8")
        for i, (name, paths) in enumerate(groups.items()):
            data = z.read(name)
            if name + ".plan" in names:
                data = decode(json.loads(z.read(name + ".plan")), data)
            for p in paths:
                target = (root / p).resolve()
                if root not in target.parents:
                    raise ValueError(f"Unzulässiger Pfad im Beispiel: {p}")
                target.parent.mkdir(parents=True, exist_ok=True)
                out = data
                if PROJECT.encode() in data[:5_000_000]:
                    path = native if target.suffix in (".json", ".cfdcht", ".cfdproj") else root.as_posix().encode("utf-8")
                    out = data.replace(PROJECT.encode(), path)
                target.write_bytes(out)
            if progress is not None:
                progress((i + 1) / len(groups))
