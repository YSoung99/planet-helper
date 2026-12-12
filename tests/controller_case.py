"""Shared Qt fixture. Keep all writes isolated until the last widget is closed."""
from contextlib import contextmanager
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import tracker
from mac_app import Controller


class QtCase(unittest.TestCase):
    controller_type = Controller

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def controller(self):
        c = self.controller_type(self.app, start_worker=False, restore=False)
        c.timer.stop()
        try:
            yield c
        finally:
            self._cleanup_controller(c)

    def _cleanup_controller(self, c):
        if c.info_dialog is not None:
            c.info_dialog.close()
        c.stop.set()
        c._shutdown_probes()
        c.key_repeat.shutdown()
        c.start_captures.close()
        c.window.hide()
        c.window.deleteLater()
        self.app.processEvents()


class ControllerCase(QtCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(tracker, 'BASE', Path(folder)))
        self.c = self.enterContext(self.controller())
