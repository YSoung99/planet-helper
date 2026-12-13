from pathlib import Path
import re

from PIL import Image
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

production = globals().get('production', False)
qml = Path(SPECPATH) / 'qml_proto' if production else Path(SPECPATH)
executable = 'PlanetHelper' if production else 'PlanetHelperQML'
source = qml.parent
version = re.search(r"^APP_VERSION = '([0-9.]+)'$", (source / 'tracker.py').read_text(), re.M)[1]
display_name = f'플래닛 도우미 {version}' if production else '플래닛 도우미 QML'
icon = Path(workpath) / 'PlanetHelperQML.icns'
with Image.open(source / 'planet-helper-icon.png') as image:
    image.save(icon)

data = collect_data_files('rapidocr', excludes=['models/**'])
data += [(str(path), '.') for path in sorted(qml.glob('*.qml'))]
data += [(str(source / name), '.') for name in ('exp_table.json', 'mac_update_swap.sh')]
data += [(str(source / 'models'), 'models'),
         (str(source / 'tests/fixtures/exp-bar-edge-8vs3.png'), 'tests/fixtures')]
binaries = [(str(source / 'native' / 'KeyRepeatHelper'), 'native')]
if (source / '_planet_ocr.so').is_file():
    binaries.append((str(source / '_planet_ocr.so'), '.'))

_KEEP_PYSIDE_BINDINGS = {
    'QtCore.abi3.so', 'QtGui.abi3.so', 'QtNetwork.abi3.so', 'QtOpenGL.abi3.so',
    'QtTest.abi3.so', 'QtWidgets.abi3.so', 'QtQml.abi3.so', 'QtQuick.abi3.so',
}
_KEEP_QT_FRAMEWORKS = {
    'QtCore', 'QtDBus', 'QtGui', 'QtNetwork', 'QtOpenGL', 'QtQml', 'QtQmlMeta',
    'QtQmlModels', 'QtQmlWorkerScript', 'QtQuick', 'QtQuickControls2',
    'QtQuickControls2Basic', 'QtQuickControls2BasicStyleImpl', 'QtQuickControls2Impl',
    'QtQuickLayouts', 'QtQuickShapes', 'QtQuickTemplates2', 'QtTest', 'QtWidgets',
}
_KEEP_QML_SUBDIRS = {
    'QtQml/Models', 'QtQml/WorkerScript',
    'QtQuick/Window', 'QtQuick/Layouts', 'QtQuick/Templates',
    'QtQuick/Shapes',
    'QtQuick/Controls/Basic', 'QtQuick/Controls/impl',
}
_KEEP_PLUGINS = {
    'platforms/libqcocoa.dylib', 'platforms/libqoffscreen.dylib',
    'styles/libqmacstyle.dylib',
    'imageformats/libqjpeg.dylib', 'imageformats/libqicns.dylib', 'imageformats/libqico.dylib',
}
_KEEP_TRANSLATIONS = {'qtbase_ko.qm', 'qt_ko.qm'}


def _keep_bundle_entry(dest):
    norm = dest.replace('\\', '/')
    # Native OCR calls the Python binding on macOS, including in frozen builds.
    if norm.startswith('onnxruntime/capi/libonnxruntime.') and norm.endswith('.dylib'):
        return False
    if not norm.startswith('PySide6/'):
        return True
    parts = norm.split('/')
    if len(parts) == 2 and parts[1].endswith('.abi3.so'):
        return parts[1] in _KEEP_PYSIDE_BINDINGS
    if len(parts) < 4 or parts[1] != 'Qt':
        return True
    section = parts[2]
    if section == 'lib' and parts[3].endswith('.framework'):
        return parts[3][:-len('.framework')] in _KEEP_QT_FRAMEWORKS
    if section == 'plugins':
        return '/'.join(parts[3:]) in _KEEP_PLUGINS
    if section == 'translations':
        return parts[-1] in _KEEP_TRANSLATIONS
    if section == 'qml':
        if parts[-1].endswith('.qmltypes') or 'designer' in parts[3:]:
            return False
        if norm.startswith('PySide6/Qt/qml/QtQuick/Shapes/DesignHelpers/'):
            return False
        if len(parts) == 5 and parts[3] in ('QtQml', 'QtQuick'):
            return True
        if len(parts) == 6 and parts[3] == 'QtQuick' and parts[4] == 'Controls':
            return True
        rel_qml = '/'.join(parts[3:])
        return any(rel_qml == keep or rel_qml.startswith(keep + '/') for keep in _KEEP_QML_SUBDIRS)
    return True


def _keep_toc_entry(entry):
    dest, src = entry[0], entry[1]
    if not _keep_bundle_entry(dest):
        return False
    if len(entry) >= 3 and entry[2] == 'SYMLINK':
        norm_src = src.replace('\\', '/')
        if norm_src.startswith('PySide6/') and not _keep_bundle_entry(norm_src):
            return False
    return True


rapidocr_hidden = [
    mod for mod in collect_submodules('rapidocr')
    if not any(unused in mod for unused in ('.paddle', '.torch', '.openvino'))
]

analysis = Analysis(
    [str(qml / 'run_compact.py')],
    pathex=[str(source), str(qml)],
    binaries=binaries,
    datas=data,
    hiddenimports=rapidocr_hidden + [
        'window_capture', 'native_ocr', 'AppKit', 'Foundation', 'Quartz', 'ScreenCaptureKit', 'mss.darwin',
    ],
    excludes=[
        'tkinter', '_tkinter', 'pytest', 'matplotlib', 'torch', 'paddle', 'openvino', 'tensorflow', 'IPython',
        'linux_app', 'linux_capture', 'linux_key_repeat', 'linux_updates', 'linux_repeat_core',
        'qml_linux_updates', 'build_linux_qml',
        'bench_widgets',
        'pydoc', 'doctest', 'pdb', 'lib2to3',
        'PySide6.QtOpenGLWidgets', 'PySide6.QtDBus',
        'PySide6.QtSvg', 'PySide6.QtSvgWidgets',
        'rapidocr.inference_engine.paddle', 'rapidocr.inference_engine.torch', 'rapidocr.inference_engine.openvino',
    ],
)
analysis.binaries = [entry for entry in analysis.binaries if _keep_toc_entry(entry)]
analysis.datas = [entry for entry in analysis.datas if _keep_toc_entry(entry)]
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True, name=executable,
    console=False, target_arch='arm64', strip=False, upx=False,
)
collection = COLLECT(exe, analysis.binaries, analysis.datas, name=executable, strip=False, upx=False)
app = BUNDLE(
    collection,
    name=f'{display_name}.app',
    icon=str(icon),
    bundle_identifier='local.codex.planethelper.autotrial' if production else 'local.codex.planethelper.qmltrial',
    info_plist={
        'CFBundleDisplayName': display_name,
        'CFBundleName': display_name,
        'CFBundleShortVersionString': version,
        'CFBundleVersion': '33' if production else '11',
        'NSHighResolutionCapable': True,
        'LSMinimumSystemVersion': '14.0',
        'NSScreenCaptureUsageDescription': '메이플스토리 월드의 경험치 숫자를 읽어 사냥 기록을 계산합니다.',
        'NSInputMonitoringUsageDescription': '연타를 켜면 게임에서 키를 누르고 있는지 확인합니다.',
        'NSAccessibilityUsageDescription': '연타를 켜면 선택한 키 입력을 게임 창에 반복 전달합니다.',
    },
)
