"""macOS must load exactly one ONNX runtime when Rust OCR and RapidOCR coexist."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import native_ocr

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == 'darwin', 'macOS ONNX binding')
class SharedRuntimeTests(unittest.TestCase):
    def test_incompatible_extension_never_loads_a_second_runtime(self):
        with patch.object(native_ocr, '_load_recognizer_class', return_value=object), \
                patch.object(native_ocr, '_find_onnxruntime_library', side_effect=AssertionError):
            with self.assertRaises(ImportError):
                native_ocr.open_recognizer(ROOT)

    @unittest.skipUnless(importlib.util.find_spec('_planet_ocr'), 'Rust extension not built')
    def test_shared_runtime_in_fresh_process(self):
        # Inspect dyld rather than depending on the Objective-C warning being enabled.
        # A subprocess also bounds a potential GIL/mutex deadlock to the test timeout.
        result = subprocess.run([sys.executable, '-c', '''
import ctypes
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import numpy as np
from PIL import Image
import map_name, tracker, native_ocr
from _planet_ocr import Recognizer

engine = native_ocr.open_recognizer(tracker.RESOURCES)
map_name._get_engine()
with Image.open("tests/fixtures/exp-bar-edge-8vs3.png") as pic:
    assert engine.read_exp(pic.convert("RGB"), tracker.EXP_TABLE[162], allow_fast=False)[0] == (226519981, 81.09)
dyld = ctypes.CDLL(None)
dyld._dyld_get_image_name.restype = ctypes.c_char_p
images = [dyld._dyld_get_image_name(i).split(b"/")[-1] for i in range(dyld._dyld_image_count())]
assert sum(name.startswith(b"onnxruntime_pybind11_state") for name in images) == 1
assert not any(name.startswith(b"libonnxruntime.") for name in images)

entered, release = Event(), Event()
def infer(data, h, w):
    assert len(data) == h*w*3*4
    entered.set()
    assert release.wait(5)
    return np.array([[[0, 1, 0]]], dtype=np.float32)
reader = Recognizer.shared((infer, "7"), None)
with ThreadPoolExecutor(max_workers=2) as pool:
    reading = pool.submit(reader.text, bytes(3*48*48), 48, 48)
    assert entered.wait(5)
    history = pool.submit(reader.last_scored_readings)
    release.set()
    assert reading.result() == ("7", 1.0)
    assert history.result() == []
'''], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('MATStreamingSessionDelegate is implemented in both', result.stderr)
