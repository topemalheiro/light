#!/bin/sh
# Build the ELSE objects Light's ELSE style uses, so vanilla Pd can load them for Light's
# headless checks (plugdata has ELSE built in, so this is only for checking).
#   sh tools/build_else.sh [OUT_DIR]     default: ~/.cache/light/else-pd (where Light looks)
# Then: pd -path OUT_DIR -lib OUT_DIR/pdluajit ...
# Needs: gcc, vanilla Pd's headers (/usr/include/pd), LuaJIT (Arch: luajit), and plugdata's
# pd-else and pd-lua sources next to this repo (plugdata's Libraries/).
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-${XDG_CACHE_HOME:-$HOME/.cache}/light/else-pd}
E=$HERE/../pd-else/Source       # ELSE source (plugdata's submodule)
L=$HERE/../pd-lua               # pdlua source (plugdata's submodule)
CF="-O2 -fPIC -shared -std=gnu11 -DHAVE_ALLOCA_H -I/usr/include/pd -I$E/Shared"
mkdir -p "$OUT/else"
# C objects: one source file each ([var] only needs the header Shared/else_alloca.h)
for o in var loop format loadbanger; do
    gcc $CF -o "$OUT/else/$o.pd_linux" "$E/Control/$o.c" -lm
done
gcc $CF -o "$OUT/else/lb.pd_linux" "$E/Extra/Aliases/lb.c" -lm        # [lb] is [loadbanger]
# [else/display] is a pdlua class here: build pdlua's LuaJIT flavour against the system
# LuaJIT, then copy the Lua files it loads when it runs
gcc -O2 -fPIC -shared -std=gnu11 -DLUA_USE_LINUX -DMAKE_LIB -DPDLUA_VERSION=plugdata \
    -I/usr/include/pd -I/usr/include/luajit-2.1 \
    -o "$OUT/pdluajit.pd_linux" "$L/luas/luajit.c" -lluajit-5.1 -lm -ldl
cp "$L/pd.lua" "$L/pdlua/tutorial/examples/pdx.lua" "$OUT/"
cp "$E/Control/display.pd_luajit" "$E/Extra/else_gui.lua" "$OUT/else/"
echo "built ELSE for vanilla Pd into $OUT"
