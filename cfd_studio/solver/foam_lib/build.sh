#!/bin/bash
# Baut libcfdsCondensation in den Zwischenspeicher des Linux-Benutzers (nie in der Programminstallation).
#   $1 Quellordner (Linux-Pfad)   $2 Prüfsumme der Quellen   $3 Datei, in die der Pfad der Bibliothek kommt
# Rückgabe 96: kein Compiler, 95: Übersetzen fehlgeschlagen.
src="$1"; key="$2"; out="$3"

if [ -z "$WM_PROJECT_VERSION" ] || [ -z "$WM_OPTIONS" ] || ! command -v wmake >/dev/null || ! command -v g++ >/dev/null \
   || ! command -v make >/dev/null; then
    echo "CFDS-FEHLER: Kondensation braucht den Compiler in WSL: sudo apt-get install -y openfoam2506-default g++ make"
    exit 96
fi

base="$HOME/.cache/cfdstudio/foam"
dest="$base/$key-$WM_PROJECT_VERSION-$WM_OPTIONS"
lib="$dest/libcfdsCondensation.so"

if [ ! -f "$lib" ]; then
    mkdir -p "$base" "$dest" || exit 95
    tmp=$(mktemp -d "$base/bau.XXXXXX") || exit 95
    trap 'rm -rf "$tmp"' EXIT
    cp -r "$src/." "$tmp/" || exit 95
    rm -rf "$tmp/lnInclude" "$tmp/Make/$WM_OPTIONS"
    export CFDS_LIBDIR="$tmp/lib"
    echo "CFD Studio: Kondensationsbibliothek wird übersetzt …"
    (cd "$tmp" && wmake -s libso) || { echo "CFDS-FEHLER: Übersetzen der Kondensationsbibliothek fehlgeschlagen"; exit 95; }
    built="$tmp/lib/libcfdsCondensation.so"
    [ -f "$built" ] || { echo "CFDS-FEHLER: Bibliothek wurde nicht erzeugt"; exit 95; }
    # wmake meldet fehlende Symbole nicht - erst beim Laden im Löser fiele das auf
    missing=$(ldd -r "$built" 2>&1 | grep -E "undefined symbol|not found")
    if [ -n "$missing" ]; then
        echo "$missing" | head -20
        echo "CFDS-FEHLER: Bibliothek hat offene Symbole"
        exit 95
    fi
    mv -f "$built" "$lib.neu.$$" && mv -f "$lib.neu.$$" "$lib" || exit 95
fi

printf '%s\n' "$lib" > "$out" || exit 95
echo "CFD Studio: Kondensationsbibliothek $lib"
