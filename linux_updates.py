"""Manage versioned Linux installs while keeping the original data directory."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import mac_updates
import tracker

ASSET = 'planet-helper-linux.tar.gz'
STATE = '.planet-helper-versions.json'
VERSIONS = '.planet-helper-versions'
REJECTED_OCR_MARKER = '.planet-ocr-rejected.json'
DIRECTORY = re.compile(r'v\d+\.\d+\.\d+-[a-z0-9_]+\Z')


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


class InstallLayout:
    """One installation channel. Keep launcher locks and rollback slots independent."""
    def __init__(self, *, qml=False):
        self.qml = qml
        self.versions = '.planet-helper-qml-versions' if qml else VERSIONS
        self.state_file = self.versions + '.json'
        self.main = 'qml_proto/run_compact.py' if qml else 'linux_app.py'
        self.installer = 'install-linux-qml.sh' if qml else 'install-linux.sh'
        self.lock_file = 'qml-app.lock' if qml else 'app.lock'

    def entry(self, root, key):
        if key != '.' and (not isinstance(key, str) or not DIRECTORY.fullmatch(key)):
            raise ValueError('잘못된 설치 위치입니다.')
        path = root if key == '.' else root / self.versions / key
        if not (path / self.main).is_file() or not (path / '.venv/bin/python').is_file():
            raise ValueError('실행 가능한 플래닛 도우미 설치를 찾을 수 없습니다.')
        return path

    def state(self, root):
        try:
            active = json.loads((root / self.state_file).read_text())
        except FileNotFoundError:
            return {'current': '.', 'previous': None}
        return active

    def launch(self, root, key, args=()):
        app = self.entry(root, key)
        env = dict(os.environ, PLANET_EXP_DATA_DIR=str(root), PLANET_HELPER_INSTALL_ROOT=str(root))
        if self.qml:
            env['PLANET_HELPER_QML_INSTALL_ROOT'] = str(root)
        else:
            env.pop('PLANET_HELPER_QML_INSTALL_ROOT', None)
        if (app / REJECTED_OCR_MARKER).is_file():
            env['PLANET_HELPER_SKIP_ROOT_OCR'] = '1'
        executable = str(app / '.venv/bin/python')
        os.execve(executable, [executable, str(app / self.main), *args], env)

    def reset_to_checkout(self, root):
        """Point launcher state back to the git checkout '.' when install-linux.sh re-runs."""
        root = Path(root)
        if not (root / self.state_file).is_file():
            return False
        current = self.state(root).get('current')
        if current == '.':
            return False
        self._save(root, '.', current)
        return True

    def prune_old_versions(self, root):
        """Remove staged Linux releases other than current and previous."""
        root = Path(root)
        versions_dir = root / self.versions
        if not versions_dir.is_dir():
            return 0
        active = self.state(root)
        keep = {active.get('current'), active.get('previous')}
        removed = 0
        for path in list(versions_dir.iterdir()):
            if path.is_dir() and DIRECTORY.fullmatch(path.name) and path.name not in keep:
                try:
                    shutil.rmtree(path)
                    removed += 1
                except OSError:
                    pass
        return removed

    def switch(self, root, expected, target):
        current = self.state(root)
        if current['current'] != expected:
            raise ValueError('설치 버전이 이미 변경되었습니다.')
        self.entry(root, target)
        self._save(root, target, expected)

    def _save(self, root, target, expected):
        with tempfile.NamedTemporaryFile(mode='w', dir=root, prefix='.planet-switch-', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({'current': target, 'previous': expected}, stream)
        temporary.replace(root / self.state_file)
        self.prune_old_versions(root)

    def run(self):
        import fcntl

        operation, folder, *args = sys.argv[1:]
        root = Path(folder)
        if operation == 'reset-current':
            self.reset_to_checkout(root)
            raise SystemExit(0)
        with (root / self.lock_file).open('a') as lock:
            if operation == 'switch':
                expected, target = args
                for attempt in range(150):
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        time.sleep(.2)
                else:
                    raise SystemExit('Timed out waiting for Planet Helper to close')
                self.switch(root, expected, target)
                args = []
            elif operation == 'launch':
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise SystemExit(0)
            else:
                raise SystemExit('Unknown Planet Helper launcher operation')
            os.set_inheritable(lock.fileno(), True)
            self.launch(root, self.state(root)['current'], args)


_layout = InstallLayout()
entry = _layout.entry
state = _layout.state
launch = _layout.launch
reset_to_checkout = _layout.reset_to_checkout
prune_old_versions = _layout.prune_old_versions
switch = _layout.switch


class LinuxUpdateBackend:
    layout = _layout
    asset = ASSET
    launcher = Path(__file__).resolve()

    def __init__(self, root):
        self.root = Path(root)
        self.version = tracker.APP_VERSION

    def latest(self):
        return mac_updates.latest(self.version, ASSET)

    def can_rollback(self):
        try:
            name = self.layout.state(self.root)['previous']
            return name is not None and self.layout.entry(self.root, name).is_dir()
        except (OSError, ValueError, KeyError):
            return False

    def stage(self, release, rollback):
        previous = self.layout.state(self.root)
        if rollback:
            name = previous['previous']
            self.layout.entry(self.root, name)
            return previous['current'], name, None

        root = self.root / self.layout.versions
        root.mkdir(exist_ok=True)
        version = 'v' + '.'.join(map(str, mac_updates.version(release.tag)))
        destination = Path(tempfile.mkdtemp(dir=root, prefix=f'{version}-'))
        try:
            archive = destination / self.asset
            mac_updates.download_archive(release, archive)
            with tarfile.open(archive, 'r:gz') as tar:
                tar.extractall(destination, filter='data')
            archive.unlink()
            native_ext = self.root / '_planet_ocr.so'
            stamp_file = '.planet-ocr-stamp.json'
            copied_native = False
            if native_ext.is_file() and not (destination / '_planet_ocr.so').exists():
                import native_ocr
                dest_stamp = native_ocr.ocr_source_stamp(destination)
                root_stamp = None
                try:
                    root_stamp = json.loads((self.root / stamp_file).read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    pass
                # Copy directly when the destination has no Rust sources or its source/ABI stamp matches.
                if dest_stamp is None or root_stamp == dest_stamp:
                    try:
                        shutil.copy2(native_ext, destination / '_planet_ocr.so')
                        if dest_stamp is not None and (self.root / stamp_file).is_file():
                            shutil.copy2(self.root / stamp_file, destination / stamp_file)
                        copied_native = True
                    except OSError:
                        pass
            env = dict(os.environ, PLANET_HELPER_PYTHON=sys.executable)
            if self.layout.qml:
                env['PLANET_HELPER_SKIP_RUST_BUILD'] = '1'
            subprocess.run(['/bin/bash', str(destination / self.layout.installer), '--prepare'],
                           check=True, capture_output=True, timeout=600, env=env)
            # If cargo was unavailable to build a fresh extension, fall back to the root extension.
            if not copied_native and native_ext.is_file() and not (destination / '_planet_ocr.so').exists():
                try:
                    shutil.copy2(native_ext, destination / '_planet_ocr.so')
                except OSError:
                    pass
            self.layout.entry(self.root, destination.name)
            python = str(destination / '.venv/bin/python')
            checked = subprocess.run([python, '-c', 'import tracker; print(tracker.APP_VERSION)'],
                                     cwd=str(destination), check=True, capture_output=True,
                                     text=True, timeout=30)
            if (not mac_updates.version(release.tag)
                    or mac_updates.version(checked.stdout.strip()) != mac_updates.version(release.tag)):
                raise ValueError('릴리스와 앱의 버전이 일치하지 않습니다.')
            extension = destination / '_planet_ocr.so'
            if extension.is_file():
                try:
                    subprocess.run([python, '-c', 'import sys; sys.path.insert(0, "."); import _planet_ocr'],
                                   cwd=str(destination), check=True, capture_output=True, timeout=30)
                except (OSError, subprocess.SubprocessError):
                    try:
                        digest = _file_sha256(extension)
                        (destination / REJECTED_OCR_MARKER).write_text(
                            json.dumps({'sha256': digest}), encoding='utf-8')
                    except OSError:
                        pass
                    extension.unlink(missing_ok=True)
            return previous['current'], destination.name, destination
        except Exception:
            shutil.rmtree(destination)
            raise

    def restart(self, prepared):
        current, target, _ = prepared
        return subprocess.Popen([sys.executable, str(self.launcher),
                                 'switch', str(self.root), current, target],
                                start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                close_fds=True)

    def discard(self, prepared):
        if prepared[2] is not None:
            shutil.rmtree(prepared[2])


if __name__ == '__main__':
    _layout.run()
