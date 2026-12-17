#!/bin/bash
# Install or update Planet Helper from this checkout on Linux (KDE Plasma tested).
# Usage: clone the repository to ~/.local/share/planet-helper, then run ./install-linux.sh
set -eu
app_dir="$(cd "$(dirname "$0")" && pwd)"

if [ ! -x "$app_dir/.venv/bin/python" ]; then
    "${PLANET_HELPER_PYTHON:-python3}" -m venv "$app_dir/.venv"
fi
"$app_dir/.venv/bin/python" -m pip install --quiet --upgrade pip
"$app_dir/.venv/bin/python" -m pip install --quiet -r "$app_dir/requirements-linux.lock"

if [ "${PLANET_HELPER_SKIP_RUST_BUILD:-0}" != 1 ] && [ -d "$app_dir/native/ocr-rust" ]; then
    need_rust_build=0
    if [ ! -f "$app_dir/_planet_ocr.so" ]; then
        need_rust_build=1
    elif ! "$app_dir/.venv/bin/python" - "$app_dir" <<'PYSTAMP' >/dev/null 2>&1
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
import native_ocr
expected = native_ocr.ocr_source_stamp(root)
stamp_path = root / '.planet-ocr-stamp.json'
if expected is None:
    raise SystemExit(0)
actual = json.loads(stamp_path.read_text(encoding='utf-8'))
raise SystemExit(0 if actual == expected else 1)
PYSTAMP
    then
        need_rust_build=1
    fi
    if [ "$need_rust_build" = 1 ]; then
        cargo_bin="$(command -v cargo || true)"
        if [ -z "$cargo_bin" ] && [ -x "$HOME/.cargo/bin/cargo" ]; then
            cargo_bin="$HOME/.cargo/bin/cargo"
        fi
        if [ -n "$cargo_bin" ]; then
            echo "Rust NativeOCR 확장 빌드를 시도합니다..."
            if (cd "$app_dir/native/ocr-rust" && PYO3_PYTHON="$app_dir/.venv/bin/python" "$cargo_bin" build --release --locked) \
                    && [ -f "$app_dir/native/ocr-rust/target/release/lib_planet_ocr.so" ]; then
                cp "$app_dir/native/ocr-rust/target/release/lib_planet_ocr.so" "$app_dir/_planet_ocr.so"
                chmod 755 "$app_dir/_planet_ocr.so"
                "$app_dir/.venv/bin/python" - "$app_dir" <<'PYWRITE' || true
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
import native_ocr
stamp = native_ocr.ocr_source_stamp(root)
if stamp is not None:
    (root / '.planet-ocr-stamp.json').write_text(json.dumps(stamp), encoding='utf-8')
PYWRITE
                echo "Rust NativeOCR 확장 빌드 완료."
            else
                echo "경고: Rust OCR 빌드를 건너뛰고 Python RapidOCR로 실행합니다." >&2
            fi
        fi
    fi
fi

# Load the actual QML scene before changing the active slot. Preview mode
# never starts capture, touches measurement records or takes the app lock.
(
    preview="$(mktemp -d)"
    trap 'rm -f "$preview/hud.png"; rmdir "$preview"' EXIT
    QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software PLANET_HELPER_INSTALL_ROOT= \
        PLANET_EXP_DATA_DIR="$preview" "$app_dir/.venv/bin/python" "$app_dir/linux_app.py" --shot "$preview/hud.png"
    test -s "$preview/hud.png"
)
if [ "${1:-}" = --prepare ]; then
    exit 0
fi
"$app_dir/.venv/bin/python" "$app_dir/linux_updates.py" reset-current "$app_dir"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons"
install -m 644 "$app_dir/planet-helper-icon.png" "$HOME/.local/share/icons/planet-helper.png"
cat > "$HOME/.local/bin/planet-helper" <<EOF
#!/bin/bash
set -eu
app_dir="$app_dir"
cd "\$app_dir"
export PYTHONUNBUFFERED=1
export MALLOC_ARENA_MAX="\${MALLOC_ARENA_MAX:-2}"
if [ -f "\$app_dir/launch.log" ] && [ "\$(wc -c < "\$app_dir/launch.log" 2>/dev/null || echo 0)" -gt 1048576 ]; then
    mv -f "\$app_dir/launch.log" "\$app_dir/launch.log.prev"
fi
exec "\$app_dir/.venv/bin/python" "\$app_dir/linux_updates.py" launch "\$app_dir" "\$@" >>"\$app_dir/launch.log" 2>&1
EOF
chmod +x "$HOME/.local/bin/planet-helper"

cat > "$HOME/.local/share/applications/planet-helper.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=플래닛 도우미
Comment=Maple Planet EXP 측정기
Exec=$HOME/.local/bin/planet-helper
Icon=$HOME/.local/share/icons/planet-helper.png
Terminal=false
Categories=Game;Utility;
X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2
EOF

echo "설치 완료: 앱 메뉴에서 '플래닛 도우미'를 실행하세요."
