"""Tests for cross-platform macOS arm64 + Linux Rust NativeOcr support (v1.4.48)."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import build_macos
import native_ocr
import tracker

FIXTURES = Path(__file__).parent / 'fixtures'


class CrossPlatformRuntimeDiscoveryTests(unittest.TestCase):
    def test_find_onnxruntime_library_selects_darwin_dylib_and_ignores_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / 'onnxruntime'
            capi = pkg / 'capi'
            capi.mkdir(parents=True)
            (capi / 'libonnxruntime_providers_shared.dylib').write_bytes(b'prov')
            (capi / 'libonnxruntime.1.31.1.dylib').write_bytes(b'core')
            spec = SimpleNamespace(origin=str(pkg / '__init__.py'))
            with patch.object(native_ocr, 'find_spec', return_value=spec):
                found = native_ocr._find_onnxruntime_library(root / 'res', platform='darwin')
            self.assertEqual(found, capi / 'libonnxruntime.1.31.1.dylib')

            # Unversioned fallback when versioned dylib is absent.
            (capi / 'libonnxruntime.1.31.1.dylib').unlink()
            (capi / 'libonnxruntime.dylib').write_bytes(b'fallback')
            with patch.object(native_ocr, 'find_spec', return_value=spec):
                found_plain = native_ocr._find_onnxruntime_library(root / 'res', platform='darwin')
            self.assertEqual(found_plain, capi / 'libonnxruntime.dylib')

    def test_find_onnxruntime_library_discovers_frozen_bundle_frameworks(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / 'App.app' / 'Contents'
            macos_dir = bundle / 'MacOS'
            frameworks = bundle / 'Frameworks'
            capi = frameworks / 'onnxruntime' / 'capi'
            macos_dir.mkdir(parents=True)
            capi.mkdir(parents=True)
            (capi / 'libonnxruntime.1.31.1.dylib').write_bytes(b'core')
            (frameworks / '_planet_ocr.so').write_bytes(b'ext')
            fake_exe = macos_dir / 'PlanetHelper'
            fake_exe.write_bytes(b'bin')
            with patch.object(sys, 'frozen', True, create=True), \
                    patch.object(sys, 'executable', str(fake_exe)), \
                    patch.object(native_ocr, 'find_spec', return_value=None):
                found = native_ocr._find_onnxruntime_library(frameworks, platform='darwin')
                candidates = list(native_ocr._extension_candidates(macos_dir))
            self.assertEqual(found.resolve(), (capi / 'libonnxruntime.1.31.1.dylib').resolve())
            self.assertIn((frameworks / '_planet_ocr.so').resolve(), [p.resolve() for p in candidates])

    def test_find_onnxruntime_library_selects_linux_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / 'onnxruntime'
            capi = pkg / 'capi'
            capi.mkdir(parents=True)
            (capi / 'libonnxruntime.so.1.31.1').write_bytes(b'so')
            spec = SimpleNamespace(origin=str(pkg / '__init__.py'))
            with patch.object(native_ocr, 'find_spec', return_value=spec):
                found = native_ocr._find_onnxruntime_library(root / 'res', platform='linux')
            self.assertEqual(found, capi / 'libonnxruntime.so.1.31.1')

    def test_create_ocr_engine_tries_native_on_darwin_and_falls_back_cleanly(self):
        sentinel = object()
        with patch.object(tracker.sys, 'platform', 'darwin'), \
                patch('native_ocr.open_recognizer', return_value=sentinel) as open_rec:
            self.assertIs(tracker.create_ocr_engine(prefer_native=True), sentinel)
        open_rec.assert_called_once_with(tracker.RESOURCES)

        # Missing _planet_ocr falls back silently to TwoTierOcr without logging an error.
        import rapidocr  # import while real sys.platform is unchanged (avoids _scproxy on Linux)
        with patch.object(rapidocr, 'RapidOCR', return_value=object()), \
                patch.object(tracker.sys, 'platform', 'darwin'), \
                patch('native_ocr.open_recognizer', side_effect=ModuleNotFoundError("No module named '_planet_ocr'", name='_planet_ocr')), \
                patch.object(tracker, 'log_error') as log_err, \
                patch.object(tracker, 'TwoTierOcr', return_value='fallback'):
            self.assertEqual(tracker.create_ocr_engine(prefer_native=True), 'fallback')
        log_err.assert_not_called()

    def test_macos_spec_and_build_script_reference_rust_extension(self):
        root = Path(__file__).resolve().parents[1]
        spec_text = (root / 'PlanetEXP.spec').read_text(encoding='utf-8')
        self.assertIn('PlanetHelperQML.spec', spec_text)
        spec_text = (root / 'qml_proto' / 'PlanetHelperQML.spec').read_text(encoding='utf-8')
        self.assertIn('_planet_ocr.so', spec_text)
        self.assertIn('native_ocr', spec_text)
        self.assertTrue(callable(build_macos.build_rust_ocr))
        cargo_cfg = (root / 'native' / 'ocr-rust' / '.cargo' / 'config.toml').read_text(encoding='utf-8')
        self.assertIn('aarch64-apple-darwin', cargo_cfg)
        self.assertIn('dynamic_lookup', cargo_cfg)


class RetinaNativeOcrTests(unittest.TestCase):
    def test_native_ocr_handles_retina_2x_exp_bar_edge_fixture(self):
        if not (tracker.RESOURCES / 'models/PP-OCRv6_rec_medium.onnx').is_file():
            self.skipTest('Local ONNX models are not installed')
        try:
            native = native_ocr.open_recognizer(tracker.RESOURCES)
        except ModuleNotFoundError as exc:
            if exc.name == '_planet_ocr':
                self.skipTest('Native Rust extension _planet_ocr is not installed')
            raise
        with Image.open(FIXTURES / 'exp-bar-edge-8vs3.png') as source:
            rgb = source.convert('RGB')
        retina = rgb.resize((rgb.width * 2, rgb.height * 2), Image.Resampling.BICUBIC)
        result = native.read_exp(retina, tracker.EXP_TABLE[162], allow_fast=False)
        self.assertEqual(result[0], (226519981, 81.09))
        print(f'\nRETINA_2X NativeOcr edge allow_fast=False result={result!r}', flush=True)


if __name__ == '__main__':
    unittest.main()
