"""Linux QML launcher and isolated update channel."""
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import mac_updates
from linux_updates import InstallLayout, LinuxUpdateBackend, REJECTED_OCR_MARKER, DIRECTORY

REPO = 'YSoung99/planet-helper-qml'
ASSET = 'planet-helper-qml-linux.tar.gz'
_layout = InstallLayout(qml=True)
STATE = _layout.state_file
VERSIONS = _layout.versions
LOCK_FILE = _layout.lock_file
entry = _layout.entry
state = _layout.state
launch = _layout.launch
reset_to_checkout = _layout.reset_to_checkout
prune_old_versions = _layout.prune_old_versions
switch = _layout.switch


class QmlLinuxUpdateBackend(LinuxUpdateBackend):
    layout = _layout
    asset = ASSET
    launcher = Path(__file__).resolve()

    def latest(self):
        return mac_updates.latest(self.version, ASSET, repo=REPO)


if __name__ == '__main__':
    _layout.run()
