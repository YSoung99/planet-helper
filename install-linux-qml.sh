#!/bin/bash
# Install or update Planet Helper QML from this checkout on Linux (KDE Plasma tested).
# Usage: clone the repository to ~/.local/share/planet-helper-qml, then run ./install-linux-qml.sh
set -eu
app_dir="$(cd "$(dirname "$0")" && pwd)"

if [ ! -x "$app_dir/.venv/bin/python" ]; then
    "${PLANET_HELPER_PYTHON:-python3}" -m venv "$app_dir/.venv"
fi
"$app_dir/.venv/bin/python" -m pip install --quiet --upgrade pip
"$app_dir/.venv/bin/python" -m pip install --quiet -r "$app_dir/requirements-linux.lock"

if [ "${PLANET_HELPER_SKIP_RUST_BUILD:-0}" != 1 ] && [ ! -f "$app_dir/_planet_ocr.so" ]; then
    cargo_bin="$(command -v cargo || true)"
    if [ -z "$cargo_bin" ] && [ -x "$HOME/.cargo/bin/cargo" ]; then
        cargo_bin="$HOME/.cargo/bin/cargo"
    fi
    if [ -n "$cargo_bin" ] && [ -d "$app_dir/native/ocr-rust" ]; then
        echo "Rust NativeOCR 확장 빌드를 시도합니다..."
        if (cd "$app_dir/native/ocr-rust" && PYO3_PYTHON="$app_dir/.venv/bin/python" "$cargo_bin" build --release --locked) \
                && [ -f "$app_dir/native/ocr-rust/target/release/lib_planet_ocr.so" ]; then
            cp "$app_dir/native/ocr-rust/target/release/lib_planet_ocr.so" "$app_dir/_planet_ocr.so"
            chmod 755 "$app_dir/_planet_ocr.so"
            echo "Rust NativeOCR 확장 빌드 완료."
        else
            echo "경고: Rust OCR 빌드를 건너뛰고 Python RapidOCR로 실행합니다." >&2
        fi
    fi
fi

if [ "${1:-}" = --prepare ]; then
    QT_QPA_PLATFORM=offscreen "$app_dir/.venv/bin/python" -c '
import sys
root, qml = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)
sys.path.insert(0, qml)
import linux_app
from PySide6 import QtQml, QtQuick
import live_hud, run_compact
' "$app_dir" "$app_dir/qml_proto"
    exit 0
fi

"$app_dir/.venv/bin/python" "$app_dir/qml_proto/qml_linux_updates.py" reset-current "$app_dir"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons"
install -m 644 "$app_dir/planet-helper-icon.png" "$HOME/.local/share/icons/planet-helper-qml.png"

cat > "$HOME/.local/bin/planet-helper-qml" <<EOF
#!/bin/bash
set -eu
app_dir="$app_dir"
cd "\$app_dir"
export PYTHONUNBUFFERED=1
export MALLOC_ARENA_MAX="\${MALLOC_ARENA_MAX:-2}"
if [ -f "\$app_dir/launch-qml.log" ] && [ "\$(wc -c < "\$app_dir/launch-qml.log" 2>/dev/null || echo 0)" -gt 1048576 ]; then
    mv -f "\$app_dir/launch-qml.log" "\$app_dir/launch-qml.log.prev"
fi
exec "\$app_dir/.venv/bin/python" "\$app_dir/qml_proto/qml_linux_updates.py" launch "\$app_dir" "\$@" >>"\$app_dir/launch-qml.log" 2>&1
EOF
chmod +x "$HOME/.local/bin/planet-helper-qml"

cat > "$HOME/.local/share/applications/planet-helper-qml.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=플래닛 도우미 QML
Comment=Maple Planet EXP 측정기 (QML)
Exec=$HOME/.local/bin/planet-helper-qml
Icon=$HOME/.local/share/icons/planet-helper-qml.png
Terminal=false
Categories=Game;Utility;
X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2
EOF

echo "설치 완료: 앱 메뉴에서 '플래닛 도우미 QML'을 실행하세요."
