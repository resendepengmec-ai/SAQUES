#!/usr/bin/env bash
# Monta a versão portátil para Windows 10/11 x64 a partir do Linux (sem compilar nada):
# Python oficial para Windows (pacote NuGet "python") + wheels win_amd64 + código do app.
# Uso: packaging/build_portable.sh PASTA_DE_TRABALHO
set -euo pipefail
PYVER=3.13.17
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${1:?pasta de trabalho}"
VER=$(python3 -c "import sys; sys.path.insert(0,'$ROOT'); import saques; print(saques.__version__)")
OUT="$WORK/SAQUES"
rm -rf "$OUT" && mkdir -p "$OUT"/{runtime,app,dados} "$WORK/cache"

# 1) Python para Windows
NUP="$WORK/cache/python.$PYVER.nupkg"
[ -f "$NUP" ] || curl -sSfL -o "$NUP" "https://api.nuget.org/v3-flatcontainer/python/$PYVER/python.$PYVER.nupkg"
TMP=$(mktemp -d) && unzip -q "$NUP" -d "$TMP"
cp -r "$TMP"/tools/. "$OUT/runtime/" && rm -rf "$TMP"
( cd "$OUT/runtime" && rm -rf include libs Lib/test Lib/idlelib Lib/tkinter Lib/turtledemo Lib/ensurepip \
    DLLs/_tkinter.pyd DLLs/tcl*.dll DLLs/tk*.dll tcl Scripts )

# 2) Dependências (wheels win_amd64, versões fixadas em requirements.txt)
WH="$WORK/cache/wheels"; mkdir -p "$WH"
pip download -q --only-binary=:all: --platform win_amd64 --python-version 3.13 --implementation cp \
    --no-deps -d "$WH" numpy==2.5.3 PySide6-Essentials==6.12.1 shiboken6==6.12.1 pyqtgraph==0.14.0 \
    sounddevice==0.5.6 cffi==2.1.1 pycparser==3.12 colorama==0.4.6
SP="$OUT/runtime/Lib/site-packages"; mkdir -p "$SP"
for w in "$WH"/*.whl; do unzip -oq "$w" -d "$SP"; done
# Qt: remove ferramentas e módulos que o app não usa (reduz ~40%)
( cd "$SP/PySide6" && rm -f *.exe Qt6Quick*.dll Qt6Qml*.dll Qt6Designer*.dll Qt6Pdf*.dll Qt6VirtualKeyboard*.dll \
    Qt6ShaderTools.dll && rm -rf qml translations/qtwebengine* typesystems include glue scripts \
    QtQuick*.pyd QtQml.pyd QtDesigner.pyd QtPdf*.pyd *.pyi opengl32sw.dll Qt6LabsStyleKit*.dll Qt6Lottie.dll )
rm -rf "$SP"/pip "$SP"/pip-*
rm -f "$SP"/_sounddevice_data/portaudio-binaries/*32bit* "$SP"/_sounddevice_data/portaudio-binaries/*arm64*

# 3) Aplicação
cp -r "$ROOT/main.py" "$ROOT/saques" "$ROOT/assets" "$OUT/app/"
mkdir -p "$OUT/app/tools" && cp "$ROOT/tools/listar_dispositivos.py" "$OUT/app/tools/"
find "$OUT/app" -name __pycache__ -prune -exec rm -rf {} +

# 4) Lançadores (CRLF) e leia-me
crlf() { sed 's/$/\r/' > "$1"; }
crlf "$OUT/SAQUES.cmd" <<'EOF'
@echo off
set "SAQUES_DATA=%~dp0dados"
start "" "%~dp0runtime\pythonw.exe" "%~dp0app\main.py" %*
EOF
crlf "$OUT/SAQUES (modo console).cmd" <<'EOF'
@echo off
set "SAQUES_DATA=%~dp0dados"
"%~dp0runtime\python.exe" "%~dp0app\main.py" %*
pause
EOF
crlf "$OUT/Diagnostico do dispositivo.cmd" <<'EOF'
@echo off
set "SAQUES_DATA=%~dp0dados"
echo Conecte o SAQUES pela USB antes de continuar.
pause
"%~dp0runtime\python.exe" "%~dp0app\tools\listar_dispositivos.py"
pause
EOF
sed "s/@VER@/$VER/" "$ROOT/packaging/LEIA-ME.txt" | crlf "$OUT/LEIA-ME.txt"

( cd "$WORK" && rm -f "SAQUES-portatil-$VER-win64.zip" && zip -qr9 "SAQUES-portatil-$VER-win64.zip" SAQUES )
du -sh "$OUT" "$WORK/SAQUES-portatil-$VER-win64.zip"
