"""Keep update checks and package preparation off the measurement/UI thread."""
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

import mac_updates
import tracker


class UpdatePanel:
    def __init__(self, controller, backend, *, auto_check=True):
        self.controller = controller
        self.backend = backend
        self.version = backend.version
        self.results = queue.SimpleQueue()
        self.release = None
        self._in_flight = 0
        self._prompting = False

        self.dialog = QDialog(controller.window)
        self.dialog.setWindowTitle('플래닛 도우미 업데이트')
        layout = QVBoxLayout(self.dialog)
        self.status = QLabel(f'현재 버전 {self.version}')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.check_button = QPushButton('업데이트 확인')
        self.install_button = QPushButton('업데이트')
        self.rollback_button = QPushButton('이전 버전으로 롤백')
        for button in (self.check_button, self.install_button, self.rollback_button):
            row.addWidget(button)
        self.check_button.clicked.connect(self.check)
        self.install_button.clicked.connect(lambda: self.change_version(rollback=False))
        self.rollback_button.clicked.connect(lambda: self.change_version(rollback=True))
        self.local_button = None
        if hasattr(backend, 'stage_local'):
            self.local_button = QPushButton('업데이트 앱 선택…')
            self.local_button.clicked.connect(self.choose_local_app)
            row.addWidget(self.local_button)

        self.timer = QTimer(controller.window)
        self.timer.timeout.connect(self.receive_result)
        self.periodic = QTimer(controller.window)
        self.periodic.timeout.connect(self.check)
        if auto_check:
            self.periodic.start(30 * 60 * 1000)
            QTimer.singleShot(0, self.check)
        self.refresh_buttons()

    @property
    def busy(self):
        return self._in_flight > 0 or self._prompting

    @busy.setter
    def busy(self, value):
        if value:
            self._in_flight = max(1, self._in_flight)
        else:
            self._in_flight = 0
            self._prompting = False

    def show(self):
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def refresh_buttons(self):
        self.check_button.setEnabled(not self.busy)
        self.install_button.setEnabled(not self.busy and self.release is not None)
        self.rollback_button.setEnabled(not self.busy and self.backend.can_rollback())
        if self.local_button is not None:
            self.local_button.setEnabled(not self.busy)

    def start(self, operation, task):
        if self._in_flight > 0:
            return
        self._in_flight += 1
        self.refresh_buttons()
        if not self.timer.isActive():
            self.timer.start(250)

        def work():
            try:
                self.results.put((operation, task(), None))
            except Exception as exc:
                self.results.put((operation, None, exc))

        threading.Thread(target=work, name=f'app-{operation}', daemon=True).start()

    def check(self):
        if not self.busy:
            self.status.setText('GitHub 업데이트 확인 중…')
            self.start('check', self.backend.latest)

    def change_version(self, *, rollback):
        if self.busy:
            return
        release = self.release
        if (rollback and not self.backend.can_rollback()) or (not rollback and release is None):
            return
        title = '이전 버전으로 롤백' if rollback else f'{release.tag} 업데이트'
        text = '설치가 완료되면 앱을 다시 엽니다.'
        if self.controller.running:
            text = '진행 중인 측정을 저장하고 업데이트 후 이어서 진행합니다.'
        self._prompting = True
        self.refresh_buttons()
        try:
            answer = QMessageBox.question(self.dialog, title, text)
        finally:
            self._prompting = False
            self.refresh_buttons()
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.status.setText(f'{title} 준비 중…')

        self.start('stage', lambda: self.backend.stage(release, rollback))

    def choose_local_app(self):
        if self.busy:
            return
        path, _ = QFileDialog.getOpenFileName(self.dialog, 'QML 업데이트', '', 'macOS 앱 (*.app)')
        if not path:
            return
        if QMessageBox.question(self.dialog, 'QML 업데이트',
                                '현재 측정과 기록을 저장하고 앱을 교체한 뒤 다시 엽니다.') == QMessageBox.StandardButton.Yes:
            self.status.setText('업데이트 앱 검증 중…')
            self.start('stage', lambda: self.backend.stage_local(Path(path)))

    def receive_result(self):
        try:
            operation, value, error = self.results.get_nowait()
        except queue.Empty:
            if self._in_flight == 0 and self.timer.isActive():
                self.timer.stop()
            return
        self._in_flight = max(0, self._in_flight - 1)
        if self._in_flight == 0 and self.results.empty() and self.timer.isActive():
            self.timer.stop()
        if error:
            tracker.log_error('업데이트 확인' if operation == 'check' else '앱 교체 준비', error)
            kind = type(error).__name__
            reason = f'업데이트를 확인할 수 없습니다 ({kind}).' if operation == 'check' else f'앱을 교체할 수 없습니다 ({kind}).'
            self.status.setText(reason)
        elif operation == 'check':
            self.release, message = value
            self.status.setText(f'현재 버전 {self.version} · {message}')
            update_button = getattr(self.controller, 'update_button', None)
            if update_button is not None:
                update_button.setText('새 업데이트' if self.release else '업데이트')
            if update_button is not None and hasattr(self.controller, 'options_button'):
                import display_panel
                display_panel.sync_update_indicator(self.controller)
        else:
            self.apply(value)
        self.refresh_buttons()

    def apply(self, prepared):
        import records_backup
        stop_event = getattr(self.controller, 'stop', None)
        if stop_event is not None and stop_event.is_set():
            self.backend.discard(prepared)
            return
        handoff = None
        session = getattr(self.controller, 'session', None)
        if (getattr(self.controller, 'running', False) and session is not None
                and session.first is not None and not session.blocked):
            repeat_state = getattr(getattr(self.controller, 'key_repeat', None), 'state', None)
            repeat_enabled = bool(isinstance(repeat_state, dict) and repeat_state.get('enabled', False))
            try:
                boot_id = tracker.current_boot_id()
            except OSError as exc:
                tracker.log_error('부팅 ID 확인', exc)
                boot_id = None
            handoff = {
                'session_id': session.session_id,
                'baseline': list(session.first),
                'running_before_update': True,
                'boot_id': boot_id,
                'phase': 'waiting' if session.started is None else 'hunting',
                'repeat_enabled': repeat_enabled,
            }
        checkpoint = tracker.BASE / 'pending-update.json'
        process = None
        failure = '앱을 교체할 수 없습니다.'
        try:
            if handoff is not None:
                failure = '측정 이어받기 정보 저장에 실패해 앱 교체를 중단했습니다.'
                handoff['snapshot_monotonic'] = time.monotonic()
                records_backup.atomic_write_json(checkpoint, handoff)
                failure = '앱을 교체할 수 없습니다.'
            # The helper waits for this process to exit before moving either app.
            process = self.backend.restart(prepared)
            if self.controller.shutdown():
                return
            self.status.setText('측정 기록 저장에 실패해 앱 교체를 중단했습니다.')
        except (OSError, ValueError) as exc:
            tracker.log_error('앱 교체', exc)
            self.status.setText(failure)
        try:
            if process is not None:
                process.terminate()
                process.wait()
        finally:
            try:
                checkpoint.unlink(missing_ok=True)
            except OSError as exc:
                tracker.log_error('업데이트 이어받기 파일 정리', exc)
            finally:
                self.backend.discard(prepared)


class MacUpdateBackend:
    def __init__(self):
        self.app = Path(sys.executable).parent.parent.parent
        self.version = mac_updates.app_version(self.app)

    def can_rollback(self):
        return mac_updates.previous(self.app).is_dir()

    def latest(self):
        return mac_updates.latest(self.version)

    def stage(self, release, rollback):
        staging = mac_updates.prepare(self.app)
        try:
            stage = Path(staging.name)
            if rollback:
                backup = mac_updates.previous(self.app)
                candidate = stage / mac_updates.app_name(mac_updates.app_version(backup))
                mac_updates.verify(backup)
                subprocess.run(['/usr/bin/ditto', str(backup), str(candidate)],
                               check=True, capture_output=True, timeout=180)
                mac_updates.verify(candidate)
            else:
                candidate = mac_updates.download(release, stage)
            return staging, candidate
        except Exception:
            staging.cleanup()
            raise

    def restart(self, prepared):
        staging, candidate = prepared
        stage = Path(staging.name)
        helper = stage / 'swap.sh'
        target = self.app.with_name(candidate.name)
        if target != self.app and target.exists():
            raise ValueError(f'{target.name}이 이미 있습니다.')
        shutil.copyfile(tracker.RESOURCES / 'mac_update_swap.sh', helper)
        return subprocess.Popen(['/bin/sh', str(helper), str(os.getpid()), str(self.app),
                                 str(candidate), str(mac_updates.previous(self.app)),
                                 str(stage), str(tracker.BASE), str(target)],
                                start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def discard(self, prepared):
        prepared[0].cleanup()
