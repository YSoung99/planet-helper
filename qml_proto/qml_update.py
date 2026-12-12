"""Use the existing update handoff with a separate QML bundle identity and rollback slot."""
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import mac_updates
import tracker

REPO = 'YSoung99/planet-helper-qml'
BUNDLE_ID = 'local.codex.planethelper.qmltrial'
EXECUTABLE = 'PlanetHelperQML'
ASSET = 'planet-helper-qml-macos-arm64.zip'
ROLLBACK_NAME = '.플래닛 도우미 QML 시험판.previous.app'


def verify(app, expected_version=None):
    if app.is_symlink() or not app.is_dir():
        raise ValueError('QML 앱을 찾을 수 없습니다.')
    with (app / 'Contents' / 'Info.plist').open('rb') as stream:
        info = plistlib.load(stream)
    if info.get('CFBundleIdentifier') != BUNDLE_ID or info.get('CFBundleExecutable') != EXECUTABLE:
        raise ValueError('플래닛 도우미 QML만 업데이트할 수 있어요.')
    if expected_version and mac_updates.version(info.get('CFBundleShortVersionString', '')) != mac_updates.version(expected_version):
        raise ValueError('릴리스와 QML 앱의 버전이 일치하지 않습니다.')
    subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)],
                   check=True, capture_output=True, timeout=60)


class QmlUpdateBackend:
    def __init__(self, app=None):
        self.app = Path(app) if app is not None else Path(sys.executable).parent.parent.parent
        self.version = mac_updates.app_version(self.app)
        self.backup = self.app.with_name(ROLLBACK_NAME)

    def can_rollback(self):
        return self.backup.is_dir()

    def latest(self):
        return mac_updates.latest(self.version, asset_name=ASSET, repo=REPO)

    def stage_local(self, source):
        verify(source)
        staging = mac_updates.prepare(self.app)
        try:
            candidate = Path(staging.name) / self.app.name
            subprocess.run(['/usr/bin/ditto', str(source), str(candidate)],
                           check=True, capture_output=True, timeout=180)
            verify(candidate)
            return staging, candidate
        except Exception:
            staging.cleanup()
            raise

    def stage(self, release, rollback):
        if rollback:
            return self.stage_local(self.backup)
        staging = mac_updates.prepare(self.app)
        try:
            root = Path(staging.name)
            archive = root / ASSET
            mac_updates.download_archive(release, archive)
            subprocess.run(['/usr/bin/ditto', '-x', '-k', str(archive), str(root)],
                           check=True, capture_output=True, timeout=180)
            apps = list(root.glob('*.app'))
            if len(apps) != 1:
                raise ValueError('업데이트 묶음에 QML 앱이 하나 있어야 합니다.')
            verify(apps[0], release.tag)
            archive.unlink()
            return staging, apps[0]
        except Exception:
            staging.cleanup()
            raise

    def restart(self, prepared):
        staging, candidate = prepared
        stage = Path(staging.name)
        helper = stage / 'swap.sh'
        shutil.copyfile(tracker.RESOURCES / 'mac_update_swap.sh', helper)
        return subprocess.Popen(
            ['/bin/sh', str(helper), str(os.getpid()), str(self.app), str(candidate),
             str(self.backup), str(stage), str(tracker.BASE), str(self.app)],
            start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def discard(self, prepared):
        prepared[0].cleanup()


class UpdateController:
    """Let UpdatePanel retain its existing measurement checkpoint and shutdown semantics."""
    def __init__(self, live):
        self.live = live

    def __getattr__(self, name):
        return getattr(self.live.controller, name)

    def shutdown(self):
        return self.live.prepare_close()
