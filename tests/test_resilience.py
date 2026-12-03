import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import qt_controller
import tracker


class ResilienceTests(unittest.TestCase):
    def test_damaged_settings_allow_startup_with_a_visible_warning(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            path = Path(folder)/'settings.json'
            self.assertEqual(tracker.load_settings(path), ({}, None))
            for damaged in ('[]', 'null', '{"region":', '\ufffd'):
                with self.subTest(damaged=damaged):
                    path.write_text(damaged, encoding='utf-8')
                    config, warning = tracker.load_settings(path)
                    self.assertEqual(config, {})
                    self.assertTrue(warning)
                    self.assertIn('설정 읽기', (Path(folder)/'last-error.log').read_text())

    def test_invalid_roi_is_removed_without_losing_valid_level_or_position(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            path = Path(folder)/'settings.json'
            for region in ([], {'left': 0, 'top': 0, 'width': -1, 'height': 20},
                           {'left': 0, 'top': 0, 'width': '185', 'height': 23}):
                with self.subTest(region=region):
                    path.write_text(json.dumps({'region': region, 'level': 169, 'position': [-200, 20]}))
                    config, warning = tracker.load_settings(path)
                    self.assertNotIn('region', config)
                    self.assertEqual(config['position'], [-200, 20])
                    self.assertEqual(config['level'], 169)
                    self.assertTrue(warning)

    def test_failed_settings_replace_preserves_previous_settings(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            path = Path(folder)/'settings.json'
            path.write_text('{"level":169}')
            messages = []
            app = qt_controller.SharedController.__new__(qt_controller.SharedController)
            app.window = SimpleNamespace(x=lambda: 3, y=lambda: 542)
            app.region = {'left': 683, 'top': 1370, 'width': 185, 'height': 23}
            app.window_region, app.compact, app.always_on_top = None, True, True
            app.window_opacity, app.auto_hud = .9, True
            app.recent_recording = True
            app.burning = True
            app.jev_enabled = True
            app.session = tracker.Session(level=169)
            app.status = SimpleNamespace(set=messages.append)
            with patch.object(Path, 'replace', side_effect=PermissionError('read only destination')):
                app.save_config()
            self.assertEqual(json.loads(path.read_text()), {'level': 169})
            self.assertIn('저장 실패', messages[-1])
            app.save_config()
            config, warning = tracker.load_settings(path)
            self.assertIsNone(warning)
            self.assertEqual(config['region'], app.region)
            self.assertEqual(config['position'], [3, 542])
            self.assertTrue(config['burning'])
            self.assertTrue(config['jev_enabled'])

    def test_log_error_keeps_multiple_entries_traceback_and_size_bound(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'BASE', Path(folder)):
            log_path = Path(folder) / 'last-error.log'
            tracker.log_error('첫 오류', ValueError('no tb'))
            text = log_path.read_text(encoding='utf-8')
            self.assertIn('첫 오류: ValueError: no tb', text)
            self.assertNotIn('NoneType', text)

            try:
                raise RuntimeError('boom')
            except RuntimeError as exc:
                tracker.log_error('둘째 오류', exc)
            text = log_path.read_text(encoding='utf-8')
            self.assertIn('첫 오류: ValueError: no tb', text)
            self.assertIn('둘째 오류: RuntimeError: boom', text)
            self.assertIn('test_log_error_keeps_multiple_entries_traceback_and_size_bound', text)

            with patch.object(tracker, 'ERROR_LOG_MAX_BYTES', 1000), \
                    patch.object(tracker, 'ERROR_LOG_KEEP_BYTES', 600):
                for i in range(30):
                    tracker.log_error(f'오류 {i}', RuntimeError('x' * 40))
            self.assertLessEqual(log_path.stat().st_size, 1000)
            self.assertFalse((Path(folder) / 'last-error.log.tmp').exists())
            self.assertIn('오류 29: RuntimeError:', log_path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
