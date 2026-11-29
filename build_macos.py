"""Rebuild with the local environment pinned in requirements-macos.lock."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from PIL import Image

# Self-signed identity kept in this Mac's login keychain. A fixed certificate keeps
# macOS privacy permissions across updates; ad-hoc signatures change every build.
SIGN_IDENTITY = 'Planet Helper Signing'

BASE = Path(__file__).resolve().parent


def build_rust_ocr(base=BASE):
    """Build native/ocr-rust into _planet_ocr.so when a Rust toolchain is installed."""
    cargo = shutil.which('cargo') or str(Path.home() / '.cargo' / 'bin' / 'cargo')
    if not Path(cargo).is_file():
        print('경고: cargo가 없어 Rust OCR 확장을 건너뛰고 Python OCR 폴백으로 패키징합니다.', file=sys.stderr)
        return None
    rust_dir = Path(base) / 'native' / 'ocr-rust'
    env = dict(os.environ, PYO3_PYTHON=sys.executable, MACOSX_DEPLOYMENT_TARGET='14.0')
    subprocess.run([cargo, 'build', '--release', '--locked'], cwd=rust_dir, env=env, check=True)
    built = rust_dir / 'target' / 'release' / 'lib_planet_ocr.dylib'
    destination = Path(base) / '_planet_ocr.so'
    shutil.copy2(built, destination)
    destination.chmod(0o755)
    print(f'Rust NativeOCR 확장 빌드 완료: {destination}')
    return destination


def main():
    subprocess.run(['/bin/zsh', str(BASE / 'native' / 'build.sh')], check=True)
    build_rust_ocr(BASE)
    with Image.open(BASE / 'planet-helper-icon.png') as icon:
        icon.save(BASE / 'PlanetEXP.icns', sizes=[(16, 16), (32, 32), (64, 64),
                                                  (128, 128), (256, 256), (512, 512), (1024, 1024)])
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                    '--distpath', str(BASE.parent / 'dist'), '--workpath', str(BASE.parent / 'build'),
                    str(BASE / 'PlanetEXP.spec')], cwd=BASE, check=True)
    version = re.search(r"^APP_VERSION = '([0-9.]+)'$", (BASE / 'tracker.py').read_text(), re.M)[1]
    app = BASE.parent / 'dist' / f'플래닛 도우미 {version}.app'
    identities = subprocess.run(['/usr/bin/security', 'find-identity', '-p', 'codesigning'],
                                capture_output=True, text=True, check=True).stdout
    if f'"{SIGN_IDENTITY}"' in identities:
        subprocess.run(['/usr/bin/codesign', '--force', '--deep', '--sign', SIGN_IDENTITY, str(app)], check=True)
    else:
        print(f'경고: "{SIGN_IDENTITY}" 인증서가 없어 임시 서명으로 남깁니다. 업데이트 후 권한을 다시 물을 수 있습니다.',
              file=sys.stderr)
    subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)], check=True)


if __name__ == '__main__':
    main()
