#!/usr/bin/env bash
# OpenFOAM (ESI, openfoam.com) in Ubuntu unter WSL2 installieren.
# Aufruf im Ubuntu-Fenster:  bash openfoam_in_wsl_installieren.sh [Version, z. B. 2506]
# Ohne Version wird die neueste angebotene Version installiert.
set -euo pipefail

echo "==> System: $(lsb_release -ds 2>/dev/null || echo unbekannt)"
echo "==> Paketquelle von openfoam.com einrichten"
curl -fsSL https://dl.openfoam.com/add-debian-repo.sh | sudo bash
sudo apt-get update

if [ -n "${1:-}" ]; then
    PKG="openfoam${1}-default"
else
    PKG="$(apt-cache search --names-only '^openfoam[0-9]+-default$' | awk '{print $1}' | sort -V | tail -1)"
fi
if [ -z "$PKG" ] || ! apt-cache show "$PKG" >/dev/null 2>&1; then
    echo
    echo "FEHLER: openfoam.com bietet für $(lsb_release -ds 2>/dev/null) (noch) kein Paket ${PKG:-openfoamXXXX-default} an."
    echo "Angebotene OpenFOAM-Pakete:"
    apt-cache search --names-only '^openfoam' || true
    exit 1
fi
VERSION="${PKG#openfoam}"; VERSION="${VERSION%-default}"

echo "==> ${PKG} installieren (einige Minuten)"
sudo apt-get install -y "$PKG"
echo "==> CalculiX installieren (Festigkeitsrechnung nach CFD)"
sudo apt-get install -y calculix-ccx || echo "  CalculiX nicht installiert – später: sudo apt-get install -y calculix-ccx"

BASHRC="/usr/lib/openfoam/openfoam${VERSION}/etc/bashrc"
echo "==> Prüfen"
set +u
# shellcheck disable=SC1090
source "$BASHRC"
set -u
for tool in simpleFoam blockMesh snappyHexMesh surfaceFeatureExtract checkMesh decomposePar mpirun ccx; do
    printf '  %-22s %s\n' "$tool" "$(command -v "$tool" || echo FEHLT)"
done
echo
echo "Fertig: OpenFOAM v${VERSION}. CFD Studio findet die Installation selbst"
echo "(bashrc: $BASHRC)."
