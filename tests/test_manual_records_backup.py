"""Local manual snapshots and their controller feedback."""
import json
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import controller_menus
import records_backup
import tracker


class ManualBackupTests(unittest.TestCase):
    finished = '20261201-110000-1'
    active = '20261201-120000-2'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.records = self.base / 'records'
        self.records.mkdir()
        self.backups = self.base / records_backup.BACKUP_FOLDER
        (self.records / 'memos.json').write_text('{}', encoding='utf-8')
        self.write_record(self.active)

    def write_record(self, session_id):
        (self.records / f'{session_id}.csv').write_text('fixture\n', encoding='utf-8')
        (self.records / f'{session_id}.json').write_text('{}', encoding='utf-8')

    def test_repeated_snapshots_keep_the_format_and_survive_daily_retention(self):
        self.write_record(self.finished)
        exclusions = {self.active}
        first, count = records_backup.manual_backup(self.base, exclude_sessions=exclusions)
        second, new_count = records_backup.manual_backup(self.base, exclude_sessions=exclusions)
        self.assertNotEqual(first, second)
        self.assertEqual((count, new_count), (1, 1))
        for path in (first, second):
            with zipfile.ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(json.loads(archive.read('planet-helper-backup.json'))['format'], 1)
                self.assertCountEqual(archive.namelist(), (
                    'planet-helper-backup.json',
                    f'records/{self.finished}.csv',
                    f'records/{self.finished}.json',
                    'records/memos.json',
                ))
        added, skipped, _ = records_backup.import_zip(first, self.base / 'restored')
        self.assertEqual((added, skipped), (1, 0))
        records_backup.auto_backup(self.base, keep=1, today=datetime(2026, 12, 1))
        newest = records_backup.auto_backup(self.base, keep=1, today=datetime(2026, 12, 2))
        self.assertCountEqual(self.backups.iterdir(), (first, second, newest))

    def test_no_finished_session_creates_no_zip(self):
        self.assertIsNone(records_backup.manual_backup(self.base, exclude_sessions={self.active}))
        self.assertFalse(self.backups.exists())

    def test_export_error_leaves_no_partial_zip(self):
        with patch.object(zipfile.ZipFile, 'write', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                records_backup.manual_backup(self.base)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_controller_reports_outcomes_with_cloud_configured(self):
        controller = controller_menus.MenuAndSettingsMixin()
        controller.window = Mock()
        controller.status = Mock()
        controller.cloud_remote = 'test:remote'
        controller.cloud_work = Mock()
        controller.start_cloud_sync = Mock()
        controller.running = True
        controller.session = SimpleNamespace(session_id=self.active)
        with (patch.object(tracker, 'BASE', self.base),
              patch.object(tracker, 'log_error'),
              patch.object(controller_menus, 'QMessageBox') as messages,
              patch.object(controller_menus, 'QTimer') as timer,
              patch.object(controller_menus.threading, 'Thread') as thread):
            def finish_backup():
                thread.call_args.kwargs['target']()
                timer.return_value.timeout.connect.call_args.args[0]()

            controller.backup_records_now()
            finish_backup()
            self.assertIn('완료 기록이 없어요', messages.information.call_args.args[-1])
            self.write_record(self.finished)
            controller.backup_records_now()
            finish_backup()
            archive, = self.backups.iterdir()
            self.assertIn(str(archive), messages.information.call_args.args[-1])
            self.assertIn('기록 1개', messages.information.call_args.args[-1])
            with patch.object(records_backup, 'manual_backup', side_effect=OSError('disk full')):
                controller.backup_records_now()
                finish_backup()
            self.assertIn('disk full', messages.warning.call_args.args[-1])
            controller.cloud_work.assert_not_called()
            controller.start_cloud_sync.assert_not_called()


if __name__ == '__main__':
    unittest.main()
