"""Render / benchmark the CURRENT Qt Widgets compact view with 250 ms fake updates.

Mirrors how scratchpad shots.py builds the panel (tests.test_refmix_design.RefmixDesignTests),
so tracker.BASE points at a temp dir and the real user data dir is never touched.

  python qml_proto/bench_widgets.py --shot out.png          # offscreen, 2x
  python qml_proto/bench_widgets.py --demo --seconds 60     # on-screen window, fake data
"""
import argparse
import math
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

p = argparse.ArgumentParser()
p.add_argument('--demo', action='store_true')
p.add_argument('--shot')
p.add_argument('--seconds', type=float, default=0)
p.add_argument('--pos', default='400,60')
args = p.parse_args()
if args.shot:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_SCALE_FACTOR', '2')

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import tracker
from mac_app import Controller

app = QApplication.instance() or QApplication(sys.argv[:1])
temp = tempfile.TemporaryDirectory()
patch.object(tracker, 'BASE', Path(temp.name)).start()
c = Controller(app, start_worker=False, restore=False)
c.timer.stop()
c.session.level = 171
c.session.total = tracker.EXP_TABLE[171]
c.session.started = 1.0
c.session.last = (round(c.session.total * 0.129), 12.9)
c.session.first = (c.session.last[0] - 216_000_000, 0.0)
c.running = True
if not c.compact:
    c.toggle_display()

rate = {'status': 'ready', 'cumulative': 8_557_654, 'recent': 9_124_330, 'recent_status': 'ready',
        'recent_seconds': 180, 'duration': 2237, 'asof': 2238, 'age': 1}
patch.object(type(c.session), 'rate_estimate', lambda self, now: rate).start()
c.potion_slots = [{'name': '파워 엘릭서', 'unit_cost': 3000}]
c.session.potions.observe('파워 엘릭서', 160, 3000, stamp=1)
c.session.potions.observe('파워 엘릭서', 31, 3000, stamp=2)
patch.object(type(c.session), 'active_elapsed', lambda self, now=None: 2237.0).start()
c.goal_alerts.set_goal(300_000_000, 0)
c.goal_alerts.goal_fired = True


def refresh(t=0.0):
    """Same kind of work the app does per update: rate, level outlook, potion chip, goal chip."""
    rate['cumulative'] = 8_557_654 + int(180_000 * math.sin(t / 3))
    rate['recent'] = 9_124_330 + int(90_000 * math.sin(t / 5))
    gained = 216_000_000 + int(t * 500_000)
    c.session.last = (c.session.first[0] + gained, min(99.0, 12.9 + t * 0.02))
    c.rate_display_key = c.rate_inputs_key = None
    c.update_rate_display(2238.0 + t)
    c.update_potion_display(2238.0 + t)
    c._goal_key = None
    c.update_goal_alerts(5.0, gained)


refresh()
c.window.move(*(int(v) for v in args.pos.split(',')))
c.window.show()
app.processEvents()

if args.demo:
    clock = QTimer()
    elapsed = [0.0]

    def tick():
        elapsed[0] += 0.25
        refresh(elapsed[0])
    clock.timeout.connect(tick)
    clock.start(250)
if args.shot:
    def shoot():
        image = c.window.grab()
        image.save(args.shot)
        print(f'saved {args.shot} {image.width()}x{image.height()} dpr={image.devicePixelRatio()}'
              f' logical={c.window.width()}x{c.window.height()}')
        app.quit()
    QTimer.singleShot(1500 if args.demo else 700, shoot)
elif args.seconds:
    QTimer.singleShot(int(args.seconds * 1000), app.quit)
code = app.exec()
c.key_repeat.shutdown()
c.start_captures.close()
sys.exit(code)
