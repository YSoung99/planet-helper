"""Offline per-tick CPU benchmark for the live measurement pipeline.

Runs the real offscreen Controller with the real worker thread, probe pool and
200 ms poll(), but replaces window capture with saved full-window frames
(records/start-captures/*/*.png, read-only). Every thread is profiled with
a stack sampler, so waits do not count.

    QT_QPA_PLATFORM=offscreen python tools/bench_tick.py [--seconds 30] [--mode steady|changing]

Not measured: ScreenCaptureKit itself (WindowServer / GPU time outside this process).
User data is only read (settings.json, potion-icons, frames); everything written
goes to a temporary data directory.
"""
import argparse
import glob
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from unittest.mock import patch
from types import SimpleNamespace

USER_DATA = (
    Path.home() / 'Library/Application Support/Maple Planet Helper Auto Trial'
    if sys.platform == 'darwin'
    else Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'planet-helper'
)


class FileFrames:
    """Stands in for WindowCapture.snapshot(): serves saved full-window frames."""

    def __init__(self, paths, changing):
        self.frames = [Image.open(p).convert('RGB') for p in paths]
        self.changing = changing
        self.index = 0
        self.calls = 0

    def snapshot(self, roi=None, legacy_region=None, include_full=False):
        self.calls += 1
        full = self.frames[self.index % len(self.frames)]
        if self.changing and self.calls % 3 == 0:
            self.index += 1
        width, height = full.size
        if roi is None:
            image = full.copy()
        else:
            from window_capture import pixel_rect
            left, top, w, h = pixel_rect(roi, width, height)
            image = full.crop((left, top, left+w, top+h))
        image.info.update(capture_backend='sck-window', window_id=1, window_title='MapleStory Worlds',
                          window_bounds=(0, 0, width/2, height/2), content_points=(width/2, height/2),
                          window_region=roi)
        if include_full and roi is not None:
            image.info['full_game_image'] = full
        return image

    def close(self):
        pass


def pick_frames(count):
    folders = sorted(glob.glob(str(USER_DATA/'records/start-captures/*')))
    for folder in reversed(folders):
        paths = [p for p in sorted(glob.glob(folder+'/*.png')) if not p.endswith('-exp.png')]
        if len(paths) >= count:
            return paths[:count]
    raise SystemExit('no saved start-captures found')


class Sampler:
    """Statistical profiler (py-spy style): samples every thread's stack, drops idle waits.

    cProfile cannot profile several threads at once on Python 3.12+, and it distorts timing.
    A sample counts as busy unless its innermost frame is a known blocking wait.
    """
    IDLE = {'wait', 'sleep', 'get', '_worker', 'acquire', 'select', 'poll', 'wait_for', '_wait_for_tstate_lock'}
    GROUPS = {'worker': 'tracker.py', 'probe': 'concurrent', 'poll': 'qt_controller.py'}

    def __init__(self, interval=.002):
        self.interval = interval
        self.samples = []  # (thread name, [(file, func, line), ...] innermost first)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.ignore = None

    def start(self): self.thread.start()

    def finish(self):
        self.stop.set(); self.thread.join()

    def loop(self):
        names = {}
        while not self.stop.is_set():
            names.update({t.ident: t.name for t in threading.enumerate()})
            for ident, frame in sys._current_frames().items():
                if ident == self.thread.ident:
                    continue
                stack = []
                while frame is not None:
                    code = frame.f_code
                    stack.append((os.path.basename(code.co_filename), code.co_name, frame.f_lineno))
                    frame = frame.f_back
                if not stack or stack[0][1] in self.IDLE or stack[0][0] in ('threading.py', 'queue.py'):
                    continue
                self.samples.append((names.get(ident, str(ident)), stack))
            time.sleep(self.interval)


APP_FILES = {name.name for name in Path(__file__).resolve().parent.parent.glob('*.py')} - {'native_ocr.py'}


def classify(thread_name, stack):
    functions = {name for _, name, _ in stack}
    if thread_name == 'MainThread':
        return 'poll' if 'poll' in functions else 'qt-events' if 'processEvents' in functions else 'bench-idle'
    if 'read_hunt_activity' in functions or 'read_meso_frame' in functions or thread_name.startswith('probe'):
        return 'probe'
    if '_worker_run' in functions:
        return 'worker'
    return 'other:' + thread_name


# (label, group, function names that must be on the stack; first is the file hint)
STAGES = [
    ('worker: HUD tracking/capture (AutomaticCapture.read)', 'worker', ('auto_hud.py', 'read')),
    ('worker: frame check (np.asarray/orange/usable_image)', 'worker', ('tracker.py', '_worker_run', 'take_frame', 'usable_image')),
    ('worker: EXP OCR (LineReader.read)', 'worker', ('tracker.py', 'read')),
    ('worker: temporal verify()', 'worker', ('temporal_ocr.py', 'verify')),
    ('worker: preview/details image.copy', 'worker', ('tracker.py', 'copy')),
    ('probe: character_hud.inspect', 'probe', ('character_hud.py', 'inspect')),
    ('probe: hunt_activity.read', 'probe', ('hunt_activity.py', 'read')),
    ('probe: potions.read_slots', 'probe', ('potions.py', 'read_slots')),
    ('probe: meso Reader.read', 'probe', ('meso.py', 'read')),
    ('probe: exp_buffs', 'probe', ('exp_buffs.py', 'read')),
    ('poll: update_window_stats', 'poll', ('qt_controller.py', 'update_window_stats')),
    ('poll: update_rate_display', 'poll', ('qt_controller.py', 'update_rate_display')),
    ('poll: refit_if_clipped', 'poll', ('display_panel.py', 'refit_if_clipped')),
    ('poll: apply_* results', 'poll', ('qt_controller.py', 'apply_')),
    ('poll: save_audit/observation', 'poll', ('tracker.py', 'save_audit')),
]


def matches(stack, hint):
    file_hint, *functions = hint
    for filename, name, _ in stack:
        if filename == file_hint and (not functions or any(name == f or (f.endswith('_') and name.startswith(f)) for f in functions)):
            return True
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=30)
    parser.add_argument('--mode', choices=('steady', 'changing'), default='changing')
    parser.add_argument('--warmup', type=float, default=20, help='seconds of start-up (HUD discovery) excluded from the numbers')
    parser.add_argument('--interval', type=float, default=.002, help='sampler period; 0 disables sampling (clean process-CPU number)')
    parser.add_argument('--top', type=int, default=0, help='print the N hottest source lines per group')
    parser.add_argument('--fixture', action='store_true',
                        help='replay the repository Lv.168 frame without reading any user settings or captures')
    args = parser.parse_args()

    paths = ([Path(__file__).resolve().parents[1]/'tests/fixtures/new-lv168-1756x988.png']
             if args.fixture else pick_frames(3))
    print('frames:', [Path(p).parent.name+'/'+Path(p).name for p in paths], 'mode:', args.mode)
    data = Path(tempfile.mkdtemp(prefix='bench-tick-'))
    try:
        if not args.fixture and (USER_DATA/'settings.json').is_file():
            shutil.copy(USER_DATA/'settings.json', data/'settings.json')
        if not args.fixture and (USER_DATA/'records/potion-icons').is_dir():
            (data/'records').mkdir()
            shutil.copytree(USER_DATA/'records/potion-icons', data/'records/potion-icons')
        import tracker
        from PySide6.QtWidgets import QApplication
        if sys.platform == 'darwin':
            from mac_app import Controller
        else:
            from linux_app import Controller
        application = QApplication.instance() or QApplication([])
        source = FileFrames(paths, args.mode == 'changing')

        class FakeCaptureModule:
            WindowCapture = staticmethod(lambda **_: source)

        class FakeMss:
            def __enter__(self): return self
            def __exit__(self, *_): return False

        with patch.object(tracker, 'BASE', data):
            controller = Controller(application, start_worker=False, restore=False, start_repeat=False)
            controller.timer.stop()
            controller.capture_module = lambda: FakeCaptureModule
            controller.recent_permission = True
            controller.save_config = lambda: None  # never touch settings
            controller.engine = tracker.create_ocr_engine()  # warm outside the measured window
            controller.running = True
            controller.session = tracker.Session(level=controller.session.level)
            controller.generation += 1

            import psutil
            worker = threading.Thread(target=controller.worker, name='worker', daemon=True)
            sampler = Sampler(args.interval or .002)
            with patch.dict(sys.modules, {'mss': SimpleNamespace(MSS=FakeMss)}):
                started = time.monotonic()
                cpu_started = time.process_time()
                before = {t.id: t.user_time+t.system_time for t in psutil.Process().threads()}
                worker.start()
                if args.interval: sampler.start()
                ticks = 0
                measuring = False
                while not measuring or time.monotonic()-started < args.seconds:
                    tick = time.monotonic()
                    if not measuring and tick-started >= args.warmup:
                        measuring = True
                        sampler.samples.clear()
                        started = time.monotonic(); cpu_started = time.process_time(); ticks = 0; source.calls = 0
                        before = {t.id: t.user_time+t.system_time for t in psutil.Process().threads()}
                    controller.poll()
                    ticks += 1
                    application.processEvents()
                    time.sleep(max(0, .2-(time.monotonic()-tick)))
                wall = time.monotonic()-started
                process_cpu = time.process_time()-cpu_started
                if args.interval: sampler.finish()
                controller.stop.set()
                worker.join(10)

        print('status:', controller.status.get(), '| first:', controller.session.first, '| rows:', len(controller.session.rows), '| detected level:', controller.session.level)
        interval = sampler.interval
        groups = {}
        for name, stack in sampler.samples:
            groups.setdefault(classify(name, stack), []).append(stack)
        print(f'\nwall {wall:.1f}s, poll ticks {ticks}, capture calls {source.calls}')
        print(f'process CPU (all threads): {process_cpu:.2f}s = {process_cpu/wall*100:.1f}% of one core')
        print('(sampled busy time is wall-clock of non-waiting stacks, 2 ms sampling; it approximates CPU)')
        print(f'\n{"thread group":<14}{"busy s":>9}{"ms per wall s":>16}')
        for group in ('worker', 'probe', 'poll', 'qt-events'):
            busy = len(groups.get(group, ())) * interval
            print(f'{group:<14}{busy:>9.2f}{busy/wall*1000:>16.1f}')
        for group in groups:
            if group.startswith('other'):
                print(f'{group:<14}{len(groups[group])*interval:>9.2f}')
        deltas = sorted(((t.user_time+t.system_time-before.get(t.id, 0)) for t in psutil.Process().threads()), reverse=True)
        print('native thread CPU during run (s), top 8:', ', '.join(f'{d:.1f}' for d in deltas[:8]))
        print(f'\n{"stage (inclusive)":<56}{"ms/s":>8}{"ms/tick":>9}')
        for label, group, hint in STAGES:
            count = sum(1 for stack in groups.get(group, ()) if matches(stack, hint))
            busy = count * interval
            per = 'tick' if group == 'poll' else ''
            print(f'{label:<56}{busy/wall*1000:>8.1f}{busy/max(ticks,1)*1000 if group=="poll" else float("nan"):>9.2f}')
        print(f'(poll ticks are 200 ms apart; the worker loops every {controller.target_seconds:.2f}s, probes every 2s)')
        if args.top:
            from collections import Counter
            for group in ('worker', 'probe', 'poll', 'qt-events'):
                counter = Counter()
                for stack in groups.get(group, ()):
                    # first frame that belongs to the app (not a library or the native adapter)
                    inner = next(((f, n, l) for f, n, l in stack if f in APP_FILES), stack[0])
                    counter[inner] += 1
                print(f'\n--- {group}: hottest innermost lines ---')
                for (filename, name, line), count in counter.most_common(args.top):
                    print(f'{count*interval/wall*1000:8.1f} ms/s  {filename}:{line} {name}')
        try:
            controller.key_repeat.shutdown(); controller.start_captures.close()
        except Exception:
            pass
    finally:
        shutil.rmtree(data, ignore_errors=True)
    sys.stdout.flush()
    os._exit(0)


if __name__ == '__main__':
    main()
