import sys
import unittest

if not sys.platform.startswith('linux'):
    raise unittest.SkipTest('Linux-only (X11/evdev) tests')

import test_auto_hud
from linux_app import Controller


class ControllerTests(test_auto_hud.ControllerTests):
    controller_type = Controller
