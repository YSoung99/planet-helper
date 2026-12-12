import sys
import unittest

if not sys.platform.startswith('linux'):
    raise unittest.SkipTest('Linux-only (X11/evdev) tests')

import test_hud_information
from linux_app import Controller


class InformationControllerTests(test_hud_information.InformationControllerTests):
    controller_type = Controller
