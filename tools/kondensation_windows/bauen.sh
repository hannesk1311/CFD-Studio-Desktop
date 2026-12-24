#!/bin/bash
# Übersetzt die Kondensationsbibliothek für OpenFOAM direkt unter Windows (Entwicklerwerkzeug, läuft in Linux/WSL).
# Das Ergebnis gehört nach cfd_studio/solver/foam_lib/windows/vXXXX/ und wird mit CFD Studio ausgeliefert. Dort in
# quellen.txt die neue Prüfsumme eintragen: python -c "from cfd_studio.solver.foam_lib import *; print(code_hash())"
#   $1 Quelltext OpenFOAM-vXXXX (mit src, wmake, META-INFO)      $2 Windows-Programmordner (platforms/win64…/bin)
#   $3 Zielordner      $4 Arbeitsordner (Linux-Dateisystem)      CXX: MinGW-Compiler (posix, msvcrt)
set -e
here=$(cd "$(dirname "$0")" && pwd)
lib="$here/../../cfd_studio/solver/foam_lib/cfdsCondensation"
of="$1"; bin="$2"; out="$3"; work="$4"
CXX="${CXX:-x86_64-w64-mingw32-g++-posix}"
api=$(sed -n 's/^api=//p' "$of/META-INFO/api-info")
[ -n "$api" ] && [ -f "$bin/libOpenFOAM.dll" ] || { echo "Quelltext oder Windows-Programme fehlen"; exit 1; }

[ -e "$of/src/finiteVolume/lnInclude/volFields.H" ] && [ -e "$of/src/OpenFOAM/lnInclude/fieldTypes.H" ] || (cd "$of" && PATH="$of/wmake:$PATH" WM_PROJECT_DIR="$of" WM_DIR="$of/wmake" wmakeLnIncludeAll -update src)

inc="-I$of/src/OpenFOAM/lnInclude -I$of/src/OSspecific/MSwindows/lnInclude"
for d in $(grep -o 'LIB_SRC)[^ ]*' "$lib/Make/options" | sed 's/LIB_SRC)//'); do inc="$inc -I$of/src$d"; done
libs=$(grep -o '^ *-l[A-Za-z]*' "$lib/Make/options" | tr -d '\n')
flags="-std=gnu++17 -m64 -pthread -DOPENFOAM=$api -DWM_DP -DWM_LABEL_SIZE=32 -DNoRepository -ftemplate-depth=1000 -O2 -Wa,-mbig-obj"

rm -rf "$work"; mkdir -p "$work" "$out"
pids=()
for f in $(grep '\.C$' "$lib/Make/files"); do
    $CXX $flags $inc -I"$lib" -c "$lib/$f" -o "$work/${f%.C}.o" & pids+=($!)
done
$CXX $flags -c "$here/laufzeit.C" -o "$work/laufzeit.o"
for p in "${pids[@]}"; do wait "$p"; done

# direkt gegen die DLLs des Pakets binden (auch C++-Laufzeit): fehlt dort ein Symbol, scheitert es hier
$CXX -shared -nodefaultlibs "$work"/*.o -o "$out/libcfdsCondensation.dll" -L"$bin" $libs -lOpenFOAM -lPstream \
    -Wl,--no-undefined -Wl,--enable-runtime-pseudo-reloc -Wl,--enable-auto-import -Wl,--enable-auto-image-base -Wl,--strip-all \
    -l:libstdc++-6.dll -lmingw32 -l:libgcc_s_seh-1.dll -lgcc -lmoldname -lmingwex -lmsvcrt -l:libwinpthread-1.dll \
    -ladvapi32 -lshell32 -luser32 -lkernel32 -lmingw32 -lgcc -lmingwex -lmsvcrt -lkernel32
${CXX%g++*}objdump -p "$out/libcfdsCondensation.dll" | grep "DLL Name"
ls -l "$out/libcfdsCondensation.dll"
