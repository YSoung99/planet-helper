"""The production Linux launcher and update slots predate the QML HUD."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import linux_app
import linux_updates

ROOT = Path(__file__).resolve().parents[1]


class LinuxQmlTransitionTests(unittest.TestCase):
    def test_existing_launcher_uses_qml_with_original_records_and_arguments(self):
        qml = Mock()
        qml.main.return_value = 17
        with tempfile.TemporaryDirectory() as root, \
                patch.dict(os.environ, PLANET_HELPER_INSTALL_ROOT=root, PLANET_HELPER_QML_INSTALL_ROOT='trial'), \
                patch.object(linux_app.tracker, 'BASE', Path(root)), \
                patch.object(linux_app, 'refresh_desktop_icon'), \
                patch.object(sys, 'path', sys.path.copy()), \
                patch.object(sys, 'argv', ['linux_app.py', '--start-measurement']), \
                patch.dict(sys.modules, run_compact=qml):
            self.assertEqual(linux_app.main(), 17)
            qml.main.assert_called_once_with()
            self.assertEqual(sys.argv[1:], ['--start-measurement'])
            self.assertEqual(os.environ['PLANET_EXP_DATA_DIR'], root)
            self.assertEqual(os.environ['PLANET_HELPER_INSTALL_ROOT'], root)
            self.assertNotIn('PLANET_HELPER_QML_INSTALL_ROOT', os.environ)

    def test_diagnostics_and_widget_recovery_keep_their_argument_parser(self):
        for args in (['--offline-test-report=offline.json'], ['--auto-test-report', 'auto.json'],
                     ['--self-test-report', 'self.json'], ['--widgets', '--start-measurement']):
            with self.subTest(args=args), patch.object(sys, 'argv', ['linux_app.py', *args]), \
                    patch.object(linux_app, 'refresh_desktop_icon'), patch.object(linux_app, 'run_app') as run:
                linux_app.main()
                run.assert_called_once_with(linux_app.Controller)
                self.assertEqual(sys.argv[1:], [arg for arg in args if arg != '--widgets'])

    def test_update_and_rollback_to_pre_qml_checkout_share_production_root(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, PLANET_HELPER_QML_INSTALL_ROOT='trial'):
            root = Path(tmp)
            key = 'v1.4.64-stage'
            staged = root / linux_updates.VERSIONS / key
            for path in (root, staged):
                (path / '.venv/bin').mkdir(parents=True)
                (path / '.venv/bin/python').touch()
                (path / 'linux_app.py').touch()
            (staged / 'qml_proto').mkdir()
            (staged / 'qml_proto/run_compact.py').touch()
            linux_updates.switch(root, '.', key)
            backend = linux_updates.LinuxUpdateBackend(root)
            self.assertTrue(backend.can_rollback())
            for path in (staged, root):
                with patch.object(os, 'execve') as execute:
                    linux_updates.launch(root, linux_updates.state(root)['current'], ['--start-measurement'])
                exe, argv, env = execute.call_args.args
                self.assertEqual(argv, [exe, str(path / 'linux_app.py'), '--start-measurement'])
                self.assertEqual(env['PLANET_EXP_DATA_DIR'], str(root))
                self.assertEqual(env['PLANET_HELPER_INSTALL_ROOT'], str(root))
                self.assertNotIn('PLANET_HELPER_QML_INSTALL_ROOT', env)
                if path == staged:
                    current, previous, _ = backend.stage(None, rollback=True)
                    linux_updates.switch(root, current, previous)

    def test_installer_preview_renders_qml_without_creating_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'hud.png'
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                       PLANET_HELPER_INSTALL_ROOT='', PLANET_EXP_DATA_DIR=tmp)
            result = subprocess.run([sys.executable, str(ROOT / 'linux_app.py'), '--shot', str(image)],
                                    env=env, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(image.read_bytes()[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(list(Path(tmp).iterdir()), [image])
