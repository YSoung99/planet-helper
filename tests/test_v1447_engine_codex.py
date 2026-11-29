"""Engine, HUD hint, potion rollback and update-safety regressions for 1.4.47."""
import io
import json
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PIL import Image
import numpy as np

import auto_hud
import linux_updates
import mac_updates
import native_ocr
import potions
import tracker


FIXTURES = Path(__file__).parent / 'fixtures'


class NativeCompatibilityTests(unittest.TestCase):
    def test_old_extension_never_claims_medium_only_support(self):
        class OldRecognizer:
            def experience(self, rgb, width, height, total):
                return 'legacy'
        engine = native_ocr.NativeOcr(OldRecognizer())
        image = Image.new('RGB', (20, 10))
        self.assertEqual(engine.read_exp(image, 100), 'legacy')
        with self.assertRaises(TypeError):
            engine.read_exp(image, 100, allow_fast=False)

    def test_adapter_forwards_allow_fast(self):
        recognizer = Mock()
        engine = native_ocr.NativeOcr(recognizer)
        image = Image.new('RGB', (20, 10))
        engine.read_exp(image, 100, allow_fast=False)
        recognizer.experience.assert_called_once_with(image.tobytes(), 20, 10, 100, False)


class RealOnnxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (tracker.RESOURCES / 'models/PP-OCRv6_rec_medium.onnx').is_file():
            raise unittest.SkipTest('Local ONNX models are not installed')
        try:
            cls.native = native_ocr.open_recognizer(tracker.RESOURCES)
        except ModuleNotFoundError as exc:
            if exc.name == '_planet_ocr':
                cls.native = None
            else:
                raise
        cls.python = tracker.create_ocr_engine(prefer_native=False)

    def test_classic_hud_native_and_two_tier_and_hint_timing(self):
        with Image.open(FIXTURES / 'classic-lv151.png') as source:
            image = source.convert('RGB')
        engines = [('TwoTierOcr', self.python)]
        if self.native is not None:
            engines.insert(0, ('NativeOcr', self.native))
        for name, engine in engines:
            with self.subTest(engine=name):
                locator = auto_hud.HudLocator(engine)
                first = locator.locate(image)
                self.assertEqual(first.level, 151)
                self.assertEqual(first.value, (13371271, 8.61))
                self.assertIsInstance(first.level_sig, bytes)
                with patch.object(locator, 'read_level', side_effect=AssertionError('hint reread level')):
                    start = time.perf_counter()
                    second = locator.locate(image, hint=first)
                    elapsed = (time.perf_counter() - start) * 1000
                self.assertEqual(second.value, first.value)
                print(f'\nREAL_ONNX {name} classic-lv151 level={first.level} value={first.value} hint_ms={elapsed:.3f}', flush=True)

    def test_edge_medium_only_exact_value(self):
        if self.native is None:
            self.skipTest('Native Rust extension _planet_ocr is not installed')
        with Image.open(FIXTURES / 'exp-bar-edge-8vs3.png') as source:
            image = source.convert('RGB')
        result = self.native.read_exp(image, tracker.EXP_TABLE[162], allow_fast=False)
        self.assertEqual(result[0], (226519981, 81.09))
        print(f'\nREAL_ONNX NativeOcr edge allow_fast=False result={result!r}', flush=True)

    def test_classic_preprocessing_matches_rapidocr_color_and_binary(self):
        if self.native is None:
            self.skipTest('Native Rust extension _planet_ocr is not installed')
        with Image.open(FIXTURES / 'classic-lv151.png') as source:
            image = source.convert('RGB')
        x, y, right, bottom = auto_hud.color_groups(image, 'orange')[0]
        anchor = image.crop((max(0, x - round((bottom - y) * 3.2)), y - 3, right + 2, bottom + 3))
        digits = image.crop((x - 2, y - 2, right + 2, bottom + 2))
        binary = Image.fromarray((np.asarray(digits).min(axis=2) > 185).astype('uint8') * 255)
        for crop in [anchor, digits, binary]:
            actual = auto_hud.recognize(self.native, crop)
            expected = auto_hud.recognize(self.python, crop)
            self.assertEqual(actual[0], expected[0])
            self.assertAlmostEqual(actual[1], expected[1], delta=.01)

    def test_two_recognizers_share_process_environment(self):
        if self.native is None:
            self.skipTest('Native Rust extension _planet_ocr is not installed')
        second = native_ocr.open_recognizer(tracker.RESOURCES)
        image = Image.new('RGB', (48, 16))
        self.assertIsInstance(second.recognizer.text(image.tobytes(), 48, 16)[0], str)
        self.assertIsInstance(self.native.recognizer.text(image.tobytes(), 48, 16)[0], str)

    def test_k_parser_python_parity(self):
        # Native parse_total/digit_value exercise these exact inputs in cargo tests.
        for raw in ['43458794[15.55k]', '43458794[15.55K]']:
            with self.subTest(raw=raw):
                self.assertIsNone(tracker.parse(raw))
                self.assertEqual(tracker.parse(raw, tracker.EXP_TABLE[162]), (43458794, 15.55))
                self.assertIsNone(tracker.parse(raw, 100_000_000))


class PotionSafetyTests(unittest.TestCase):
    def test_intermediate_dips_preserve_original_rollback_checkpoint(self):
        session = potions.SessionPotions()
        for stamp, value in [(0, 250), (6, 25), (10, 24), (16, 249)]:
            session.observe('HP', value, stamp=stamp)
        self.assertEqual(session.items['HP']['used'], 1)
        self.assertEqual(session.items['HP']['restocks'], 0)
        self.assertEqual(session.items['HP']['end'], 249)

    def test_rollback_preserves_usage_before_first_misread(self):
        session = potions.SessionPotions()
        for stamp, value in [(0, 260), (2, 250), (40, 25), (44, 24), (50, 249)]:
            session.observe('HP', value, stamp=stamp)
        self.assertEqual(session.items['HP']['used'], 11)
        self.assertEqual(session.items['HP']['restocks'], 0)

    def test_second_large_dip_does_not_replace_checkpoint(self):
        session = potions.SessionPotions()
        for stamp, value in [(0, 250), (6, 125), (9, 25), (12, 24), (16, 249)]:
            session.observe('HP', value, stamp=stamp)
        self.assertEqual(session.items['HP']['used'], 1)
        self.assertEqual(session.items['HP']['restocks'], 0)

    def test_valid_icon_survives_malformed_roi(self):
        malformed = [{}, {'left': 0}, {'reference_aspect': float('nan')},
                     {'left': 0, 'top': 0, 'width': .1, 'height': .1, 'reference_aspect': True},
                     {'left': 0, 'top': 0, 'width': .1, 'height': .1, 'reference_aspect': -1},
                     [], 'invalid']
        for roi in malformed:
            with self.subTest(roi=roi):
                clean = potions.clean_slots([{'name': 'HP', 'icon': 'potion-test.png', 'roi': roi}])
                self.assertEqual(clean, [{'name': 'HP', 'unit_cost': 0, 'icon': 'potion-test.png'}])


class HintSignatureTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (400, 200))
        self.image.info['window_id'] = 123
        self.roi = auto_hud.normalized((80, 170, 110, 190), self.image.size)
        self.exp_roi = auto_hud.normalized((140, 170, 300, 190), self.image.size)
        total = tracker.EXP_TABLE[151]
        self.value = (round(total * .1), 10.0)
        self.hint = auto_hud.Hud(151, self.value, self.exp_roi, self.roi, 123,
                                self.image.size, 'classic',
                                auto_hud._level_signature(self.image, self.roi))
        self.locator = auto_hud.HudLocator(Mock())

    def test_identical_level_skips_read_level_but_verifies_exp(self):
        with patch.object(self.locator, 'read_level', side_effect=AssertionError('level OCR ran')), \
                patch('auto_hud._read_exp_line', return_value=(self.value, .95, '', ())) as read:
            result = self.locator.locate(self.image, hint=self.hint)
        read.assert_called_once()
        self.assertEqual(result.level_sig, self.hint.level_sig)

    def test_digits_and_lv_anchor_both_invalidate_signature(self):
        for pixel in [(90, 180), (45, 180)]:
            image = self.image.copy()
            image.putpixel(pixel, (255, 255, 255))
            with self.subTest(pixel=pixel), \
                    patch.object(self.locator, 'read_level', side_effect=auto_hud.HudNotFound) as read:
                with self.assertRaises(auto_hud.HudNotFound):
                    self.locator.locate(image, hint=self.hint)
                read.assert_called_once()

    def test_invalid_exp_and_changed_window_force_level_check(self):
        for changed_window in [False, True]:
            image = self.image.copy()
            if changed_window:
                image.info['window_id'] = 456
            with self.subTest(changed_window=changed_window), \
                    patch('auto_hud._read_exp_line', return_value=(None, 1, '', ())), \
                    patch.object(self.locator, 'read_level', side_effect=auto_hud.HudNotFound) as read:
                with self.assertRaises(auto_hud.HudNotFound):
                    self.locator.locate(image, hint=self.hint)
                read.assert_called_once()

    def test_legacy_positional_hud_gets_signature_after_level_check(self):
        legacy = auto_hud.Hud(151, self.value, self.exp_roi, self.roi, 123, self.image.size, 'classic')
        self.assertIsNone(legacy.level_sig)
        with patch.object(self.locator, 'read_level', return_value=(151, self.roi, 'classic')) as read, \
                patch('auto_hud._read_exp_line', return_value=(self.value, .95, '', ())):
            result = self.locator.locate(self.image, hint=legacy)
        read.assert_called_once()
        self.assertEqual(result.level_sig, self.hint.level_sig)


def release_payload(tag, asset_name=None, **extra):
    assets = []
    if asset_name:
        assets.append({'name': asset_name,
                       'browser_download_url': f'https://github.com/{mac_updates.REPO}/releases/download/{tag}/{asset_name}',
                       'digest': 'sha256:' + 'a' * 64, 'size': 123})
    return dict(tag_name=tag, assets=assets, **extra)


def response(payload):
    return io.BytesIO(json.dumps(payload).encode())


class ReleaseLookupTests(unittest.TestCase):
    def test_platform_release_is_highest_verified_stable(self):
        newest = release_payload('v1.4.47', linux_updates.ASSET)
        releases = [release_payload('v1.4.48', mac_updates.ASSET, prerelease=True),
                    release_payload('v1.4.49', mac_updates.ASSET, draft=True),
                    release_payload('v1.4.44', mac_updates.ASSET),
                    release_payload('v1.4.46', mac_updates.ASSET), newest]
        with patch('mac_updates.urlopen', side_effect=[response(newest), response(releases)]) as request:
            result, _ = mac_updates.latest('1.4.43')
        self.assertEqual(result.tag, 'v1.4.46')
        self.assertTrue(request.call_args_list[1].args[0].full_url.endswith('/releases?per_page=10'))

    def test_already_current_platform_does_not_block_on_linux_tag(self):
        newest = release_payload('v1.4.47', linux_updates.ASSET)
        with patch('mac_updates.urlopen', side_effect=[response(newest), response([
                newest, release_payload('v1.4.46', mac_updates.ASSET)])]):
            self.assertEqual(mac_updates.latest('1.4.46'), (None, '설치할 새 버전이 없습니다.'))

    def test_no_verifiable_platform_asset_reports_missing(self):
        newest = release_payload('v1.4.47', linux_updates.ASSET)
        bad = release_payload('v1.4.46', mac_updates.ASSET)
        bad['assets'][0]['digest'] = 'invalid'
        with patch('mac_updates.urlopen', side_effect=[response(newest), response([newest, bad])]):
            self.assertIn('검증 가능한 설치 파일이 없습니다.', mac_updates.latest('1.4.40')[1])

    def test_latest_valid_asset_does_not_need_list_request(self):
        with patch('mac_updates.urlopen', return_value=response(release_payload('v1.4.47', mac_updates.ASSET))) as request:
            self.assertEqual(mac_updates.latest('1.4.46')[0].tag, 'v1.4.47')
        self.assertEqual(request.call_count, 1)

    def test_list_http_error_preserves_latest_behavior(self):
        newest = release_payload('v1.4.47', linux_updates.ASSET)
        error = HTTPError('', 403, '', {}, None)
        self.addCleanup(error.close)
        with patch('mac_updates.urlopen', side_effect=[response(newest), error]):
            self.assertIn('검증 가능한 설치 파일이 없습니다.', mac_updates.latest('1.4.40')[1])


class LinuxStageTests(unittest.TestCase):
    def stage(self, app_version, *, extension=False, abi_failure=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        if extension:
            (root / '_planet_ocr.so').write_bytes(b'incompatible extension')

        def archive(release, path):
            with tarfile.open(path, 'w:gz') as tar:
                for name in ['linux_app.py', 'install-linux.sh']:
                    info = tarfile.TarInfo(name)
                    info.size = 1
                    tar.addfile(info, io.BytesIO(b'\n'))

        def run(command, **kwargs):
            if command[0] == '/bin/bash':
                destination = Path(command[1]).parent
                python = destination / '.venv/bin/python'
                python.parent.mkdir(parents=True)
                python.touch()
                return SimpleNamespace(stdout='')
            self.assertEqual(kwargs['cwd'], str(Path(command[0]).parents[2]))
            self.assertEqual(kwargs['timeout'], 30)
            if 'tracker.APP_VERSION' in command[-1]:
                return SimpleNamespace(stdout=app_version + '\n')
            if abi_failure:
                raise subprocess.CalledProcessError(1, command)
            return SimpleNamespace(stdout='')

        backend = linux_updates.LinuxUpdateBackend(root)
        release = mac_updates.Release('v1.4.47', '', '', 1)
        with patch('mac_updates.download_archive', side_effect=archive), \
                patch('linux_updates.subprocess.run', side_effect=run) as subprocess_run:
            try:
                prepared = backend.stage(release, False)
            except ValueError:
                self.assertEqual(list((root / linux_updates.VERSIONS).iterdir()), [])
                raise
        return prepared, subprocess_run

    def test_version_mismatch_removes_staged_install(self):
        with self.assertRaisesRegex(ValueError, '릴리스와 앱의 버전이 일치하지 않습니다.'):
            self.stage('1.4.46')

    def test_invalid_version_output_is_rejected(self):
        with self.assertRaises(ValueError):
            self.stage('unparseable')

    def test_valid_release_without_native_extension(self):
        prepared, run = self.stage('1.4.47')
        self.assertTrue(prepared[2].is_dir())
        self.assertEqual(run.call_count, 2)

    def test_copied_extension_abi_failure_removes_only_extension(self):
        prepared, run = self.stage('1.4.47', extension=True, abi_failure=True)
        self.assertFalse((prepared[2] / '_planet_ocr.so').exists())
        self.assertTrue((prepared[2] / 'linux_app.py').exists())
        self.assertEqual(run.call_count, 3)

    def test_compatible_extension_is_kept(self):
        prepared, _ = self.stage('v1.4.47', extension=True)
        self.assertTrue((prepared[2] / '_planet_ocr.so').is_file())


if __name__ == '__main__':
    unittest.main()
