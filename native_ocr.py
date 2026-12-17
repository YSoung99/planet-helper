"""Python adapter for the optional cross-platform Rust recognizer (Linux & macOS)."""
import hashlib
from importlib.util import find_spec, module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace


def ocr_source_stamp(resources, *, python_version=None, machine=None):
    """Fingerprint native/ocr-rust sources and Python ABI so stale .so binaries are rebuilt."""
    import platform
    root = Path(resources) / 'native' / 'ocr-rust'
    digest = hashlib.sha256()
    found = False
    for rel in ('Cargo.toml', 'Cargo.lock', 'src/lib.rs'):
        path = root / rel
        if path.is_file():
            found = True
            digest.update(rel.encode('utf-8') + b'\0')
            digest.update(path.read_bytes())
    if not found:
        return None
    py_ver = python_version or f'{sys.version_info.major}.{sys.version_info.minor}'
    arch = machine or platform.machine()
    return {'source_sha256': digest.hexdigest(), 'python': py_ver, 'machine': arch}


def _rejected_ocr_sha256(resources):
    try:
        data = json.loads((Path(resources) / '.planet-ocr-rejected.json').read_text(encoding='utf-8'))
        digest = data.get('sha256') if isinstance(data, dict) else None
        return digest if isinstance(digest, str) and digest else None
    except (OSError, ValueError):
        return None


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _extension_candidates(resources):
    """Search the release folder, persistent install root, data dir, and PyInstaller bundle dirs."""
    roots = [Path(resources)]
    skip_root = os.environ.get('PLANET_HELPER_SKIP_ROOT_OCR') == '1'
    rejected_sha256 = _rejected_ocr_sha256(resources)
    if not skip_root:
        install_root = os.environ.get('PLANET_HELPER_INSTALL_ROOT')
        if install_root:
            roots.append(Path(install_root))
        data_dir = os.environ.get('PLANET_EXP_DATA_DIR')
        if data_dir:
            roots.append(Path(data_dir))
    if getattr(sys, 'frozen', False):
        exe_dir = Path(sys.executable).resolve().parent
        roots.extend((exe_dir, exe_dir.parent / 'Frameworks'))
    seen = set()
    for root in roots:
        resolved = root.resolve() if root.exists() else root
        if resolved in seen:
            continue
        seen.add(resolved)
        exact = root / '_planet_ocr.so'
        candidates = [exact] if exact.is_file() else [
            candidate for candidate in sorted(root.glob('_planet_ocr*.so')) if candidate.is_file()
        ]
        for candidate in candidates:
            if rejected_sha256 is not None:
                try:
                    if _file_sha256(candidate) == rejected_sha256:
                        continue
                except OSError:
                    continue
            yield candidate


def _load_recognizer_class(resources):
    try:
        from _planet_ocr import Recognizer
        return Recognizer
    except ModuleNotFoundError as exc:
        if exc.name != '_planet_ocr':
            raise
    for path in _extension_candidates(resources):
        spec = spec_from_file_location('_planet_ocr', str(path))
        if spec is None or spec.loader is None:
            continue
        module = module_from_spec(spec)
        sys.modules['_planet_ocr'] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop('_planet_ocr', None)
            raise
        return module.Recognizer
    raise ModuleNotFoundError("No module named '_planet_ocr'", name='_planet_ocr')


def _find_model(resources, filename):
    candidates = [Path(resources) / 'models' / filename]
    install_root = os.environ.get('PLANET_HELPER_INSTALL_ROOT')
    if install_root:
        candidates.append(Path(install_root) / 'models' / filename)
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def _runtime_library_patterns(platform=None):
    target = sys.platform if platform is None else platform
    if target == 'darwin':
        # Never pick libonnxruntime_providers_*.dylib when loading the C API runtime.
        return ('libonnxruntime.[0-9]*.dylib', 'libonnxruntime.dylib')
    if target.startswith('linux'):
        return ('libonnxruntime.so*',)
    return ('libonnxruntime.so*', 'libonnxruntime.[0-9]*.dylib', 'libonnxruntime.dylib')


def _find_onnxruntime_library(resources, platform=None):
    runtime = find_spec('onnxruntime')
    dirs = []
    if runtime is not None and runtime.origin is not None:
        dirs.append(Path(runtime.origin).parent / 'capi')
    base = Path(resources)
    dirs.extend((base / 'onnxruntime' / 'capi', base))
    if getattr(sys, 'frozen', False):
        exe_dir = Path(sys.executable).resolve().parent
        frameworks = exe_dir.parent / 'Frameworks'
        dirs.extend((
            exe_dir,
            exe_dir / 'onnxruntime' / 'capi',
            frameworks,
            frameworks / 'onnxruntime' / 'capi',
        ))
    patterns = _runtime_library_patterns(platform)
    seen = set()
    for folder in dirs:
        resolved = folder.resolve() if folder.exists() else folder
        if resolved in seen or not folder.is_dir():
            continue
        seen.add(resolved)
        for pattern in patterns:
            matches = sorted(p for p in folder.glob(pattern) if p.is_file())
            if matches:
                return matches[0]
    if runtime is None or runtime.origin is None:
        raise ImportError('ONNX Runtime is unavailable')
    raise ImportError('ONNX Runtime shared library is unavailable')


def _shared_session(model):
    """Use RapidOCR's ORT binding, retaining the native CPU and memory policy."""
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    options.inter_op_num_threads = options.intra_op_num_threads = 1
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    session = ort.InferenceSession(str(model), sess_options=options, providers=['CPUExecutionProvider'])
    name = session.get_inputs()[0].name
    dictionary = session.get_modelmeta().custom_metadata_map['character']

    def infer(data, height, width):
        tensor = np.frombuffer(data, dtype=np.float32).reshape(1, 3, height, width)
        return session.run(None, {name: tensor})[0]

    return infer, dictionary


def open_recognizer(resources):
    Recognizer = _load_recognizer_class(resources)
    medium = _find_model(resources, 'PP-OCRv6_rec_medium.onnx')
    fast = _find_model(resources, 'en_PP-OCRv4_rec_mobile.onnx')
    has_fast = fast.is_file()
    if sys.platform == 'darwin':
        # macOS wheels embed ORT in the pybind module. Loading the C API dylib
        # alongside it would register the same Objective-C classes twice.
        if not hasattr(Recognizer, 'shared'):
            raise ImportError('Rebuild the macOS OCR extension for shared ONNX Runtime')
        try:
            recognizer = Recognizer.shared(_shared_session(medium), _shared_session(fast) if has_fast else None)
        except Exception as exc:
            raise RuntimeError(f'Cannot initialize shared ONNX Runtime: {exc}') from exc
    else:
        library = _find_onnxruntime_library(resources)
        recognizer = Recognizer(str(library), str(medium), str(fast) if has_fast else None)
    return NativeOcr(recognizer, has_fast=has_fast)


class NativeOcr:
    def __init__(self, recognizer, *, has_fast=False):
        self.recognizer = recognizer
        self.lock = threading.RLock()
        self._local = threading.local()
        if has_fast and hasattr(recognizer, 'text_fast'):
            self.fast_lock = self.lock
            self.fast = self._run_fast

    @property
    def last_scored_readings(self):
        return getattr(self._local, 'last_scored_readings', None)

    @last_scored_readings.setter
    def last_scored_readings(self, value):
        self._local.last_scored_readings = value

    def __call__(self, rgb):
        height, width, _ = rgb.shape
        with self.lock:
            text, score = self.recognizer.text(rgb.tobytes(), width, height)
        return SimpleNamespace(txts=(text,), scores=(score,))

    def _run_fast(self, rgb, **_kwargs):
        height, width, _ = rgb.shape
        with self.lock:
            result = self.recognizer.text_fast(rgb.tobytes(), width, height)
        if result is None:
            return SimpleNamespace(txts=(), scores=())
        text, score = result
        return SimpleNamespace(txts=(text,), scores=(score,))

    def read_exp(self, rgb, total, *, allow_fast=True, raw_bytes=None):
        payload = raw_bytes if raw_bytes is not None else rgb.tobytes()
        with self.lock:
            try:
                result = self.recognizer.experience(payload, rgb.width, rgb.height, total, allow_fast)
            except TypeError:
                # An older extension cannot promise a medium-only reading.
                if not allow_fast:
                    raise
                result = self.recognizer.experience(payload, rgb.width, rgb.height, total)
            getter = getattr(self.recognizer, 'last_scored_readings', None)
            scored = getter() if callable(getter) else None
            self.last_scored_readings = scored if isinstance(scored, list) else None
            return result
