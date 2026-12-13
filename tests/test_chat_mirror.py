"""Synthetic strips only. Never commit chat captures."""
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest

from hypothesis import given, settings, strategies as st
from PIL import Image, ImageDraw
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'qml_proto'))
import chat_mirror as chat
from run_compact import HudModel


def strip(color, background='222532', length=12):
    image = Image.new('RGB', (720, 20), '#' + background)
    draw = ImageDraw.Draw(image)
    for i in range(length):
        x = i*10 + 8
        draw.rectangle((x, 3, x+4, 16), fill='#' + color)
    return image


def scene():
    image = Image.new('RGB', (780, 210), '#141619')
    image.info.update(content_points=(780, 210), window_id=7)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 125, 779, 154), fill='white')
    draw.rectangle((0, 125, 84, 154), fill='#244066')
    for i, row in enumerate((strip('ffffff'), strip('ffffff', 'c698ad'), strip('b0fa7d'))):
        image.paste(row, (0, 58+20*i))
    return image


class ChatFilter(unittest.TestCase):
    def test_alliance_green_and_guild_friend_shades(self):
        for channel, colors in [('연합', ['bafd8e', 'b0fa7d']),
                                ('길드', ['c084ff', '9966cc', 'c080f0', 'cc66ff']),
                                ('친구', ['ff9900', 'ffa500', 'ffbb55', 'e88d31'])]:
            for color in colors:
                with self.subTest(color=color):
                    line = chat.read_line(strip(color))
                    self.assertIsNotNone(line)
                    self.assertEqual(chat.History.channel(line.color, chat.DEFAULTS), chat.CHANNELS.index(channel))
        custom = list(chat.DEFAULTS)
        custom[chat.GUILD] = 'ff4499'
        self.assertIsNone(chat.History.channel('9966cc', custom))
        self.assertEqual(chat.History.channel('ff4499', custom), chat.GUILD)
        for color in chat.NOTICES:
            self.assertIsNone(chat.History.channel(color, chat.DEFAULTS))

    def test_banners_and_notice_text_are_rejected_even_with_white_badges(self):
        for color in chat.NOTICES:
            self.assertIsNone(chat.read_line(strip(color)))
        for background in ('c698ad', 'dbacc0', 'd9bd2d', 'dec442'):
            self.assertIsNone(chat.read_line(strip('ffffff', background)))
        self.assertIsNone(chat.read_frame(Image.new('RGB', (1200, 480), 'black')))
        self.assertEqual([line.color if line else None for line in chat.read_frame(scene())],
                         ['ffffff', None, 'b0fa7d'])

    @settings(max_examples=20, deadline=None)
    @given(st.sampled_from(chat.DEFAULTS), st.integers(1, 120))
    def test_broadcast_flood_never_evicts_visible_conversation(self, color, repeats):
        history = chat.History()
        line = chat.read_line(strip(color))
        self.assertEqual(line.color, color)
        def emit(rows):
            history.append(rows, chat.DEFAULTS, [True]*7)
        emit([None, None, line])
        emit([None, line, None])
        emit([line, None, None])
        for _ in range(repeats):
            emit([None]*3)
        self.assertEqual(len(history.items), 1)
        emit([None, None, line])
        self.assertEqual(len(history.items), 2)

    def test_scrolling_overlap_and_limit(self):
        history = chat.History()
        rows = [chat.read_line(strip(c)) for c in chat.DEFAULTS]
        for i in range(100):
            window = [rows[j%7] for j in range(i, i+3)]
            history.append(window, chat.DEFAULTS, [True]*7)
            history.append(window, chat.DEFAULTS, [True]*7)
        self.assertEqual([item['channel'] for item in history.items], [i%7 for i in range(42, 102)])

    def test_crop_jitter_color_drift_and_transient_occlusion_never_duplicate(self):
        import numpy as np

        a = chat.read_line(strip('f19e38', length=16))
        b = chat.read_line(strip('bafd8e', length=14))
        c = chat.read_line(strip('ffffff', length=18))
        d = chat.read_line(strip('c084ff', length=12))
        self.assertTrue(all((a, b, c, d)))

        # 1px edge crop jitter and slight RGB drift must still match the same line.
        a_trim_r = chat.Line('f39e38', a.ink[:, :-1].copy())
        a_trim_l = chat.Line('ef9d38', a.ink[:, 1:].copy())
        b_pad_bot = chat.Line('bafd8e', np.pad(b.ink, ((0, 1), (0, 0))))
        self.assertTrue(a.matches(a_trim_r))
        self.assertTrue(a.matches(a_trim_l))
        self.assertTrue(b.matches(b_pad_bot))
        # Distinct content in the same color must not be conflated.
        c_shorter = chat.read_line(strip('ffffff', length=12))
        self.assertFalse(c.matches(c_shorter))

        history = chat.History()
        history.append([a, b, c], chat.DEFAULTS, [True]*7)
        self.assertEqual(len(history.items), 3)
        # Edge jitter + color drift on stationary rows must add nothing.
        self.assertFalse(history.append([a_trim_r, b_pad_bot, c], chat.DEFAULTS, [True]*7))
        self.assertFalse(history.append([a_trim_l, b, c], chat.DEFAULTS, [True]*7))
        # Transient occlusion of middle or bottom row and recovery must add nothing.
        self.assertFalse(history.append([a, None, c], chat.DEFAULTS, [True]*7))
        self.assertFalse(history.append([a, b, c], chat.DEFAULTS, [True]*7))
        self.assertFalse(history.append([a, b, None], chat.DEFAULTS, [True]*7))
        self.assertFalse(history.append([a, b, c], chat.DEFAULTS, [True]*7))
        # Scrolling with a transiently occluded surviving row adds only the new row.
        self.assertTrue(history.append([b, None, d], chat.DEFAULTS, [True]*7))
        self.assertFalse(history.append([b, c, d], chat.DEFAULTS, [True]*7))
        self.assertEqual(len(history.items), 4)
        # Repeated identical messages still append normally.
        self.assertTrue(history.append([c, d, d], chat.DEFAULTS, [True]*7))
        self.assertEqual(len(history.items), 5)

        # Repeated identical message from [None, None, a] -> [None, a, a].
        h2 = chat.History()
        h2.append([None, None, a], chat.DEFAULTS, [True]*7)
        h2.append([None, a, a], chat.DEFAULTS, [True]*7)
        self.assertEqual(len(h2.items), 2)


class ChatControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mirror = chat.ChatMirror(SimpleNamespace(window=None), self.folder)
        self.mirror.stop = threading.Event()
        self.addCleanup(self.mirror.close)

    def test_preferences_never_contain_messages_and_old_frames_cannot_return(self):
        m = self.mirror
        self.assertEqual(m.enabled, [True]*5+[False]*2)
        lines = [chat.read_line(strip(c)) for c in (*chat.DEFAULTS, 'ff4499')]
        m.accept(0, 42, lines, '채팅')
        self.assertEqual(len(m.state['lines']), 5)
        self.assertTrue(m.state['unknown'])
        m.configure(1, 'ff4499')
        self.assertEqual(m.state['lines'][-1]['channel'], 1)
        m.configure(0, '')
        self.assertFalse(any(i['channel'] == 0 for i in m.state['lines']))
        self.assertNotIn('data:image', m.path.read_text())
        again = chat.ChatMirror(SimpleNamespace(window=None), self.folder)
        self.assertFalse(again.enabled[0])
        self.assertEqual(again.colors[1], 'ff4499')
        self.assertFalse(again.state['lines'])
        m.close()
        m.accept(0, 42, lines, '채팅')
        self.assertFalse(m.state['lines'] or m.state['samples'])

    def test_separate_source_clear_and_no_replay(self):
        m = self.mirror
        frame = chat.read_frame(scene())
        m.accept(0, 1, frame, '채팅')
        m.clear()
        m.accept(0, 1, frame, '채팅')
        self.assertFalse(m.state['lines'])
        m.accept(0, 2, frame, '채팅')
        self.assertEqual(len(m.state['lines']), 2)
        m.accept(0, 3, None, '대기')
        self.assertFalse(m.state['lines'])

    def test_live_toggle_drives_worker_and_panel(self):
        m = self.mirror
        m.close()
        original = Image.new('RGB', (1182, 700))
        original.paste(scene(), (0, 490))
        original.info.update(window_id=7, content_points=original.size)
        closed = threading.Event()
        class Capture:
            def snapshot(self, roi=None):
                return scene() if roi else original
            def close(self):
                closed.set()
        m.controller = SimpleNamespace(window=None, check_permission=lambda: True, CAPTURE_OPTIONS={},
                                       capture_module=lambda: SimpleNamespace(WindowCapture=Capture))
        model = HudModel()
        model.backend = SimpleNamespace(chat=m)
        model.set(live=True)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('hud', model)
        engine.rootContext().setContextProperty('variant', 'rail')
        engine.load(QUrl.fromLocalFile(str(ROOT/'qml_proto/CompactHud.qml')))
        win = engine.rootObjects()[0]
        win.findChild(QObject, 'chatToggle').clicked.emit()
        for _ in range(100):
            QTest.qWait(20)
            if m.state['lines']:
                break
        self.assertEqual(len(m.state['lines']), 2)
        win.findChild(QObject, 'chatExpand').clicked.emit()
        panel = win.findChild(QObject, 'chatPanel')
        self.assertTrue(panel.isVisible())
        panel.hide()
        win.findChild(QObject, 'chatToggle').clicked.emit()
        self.assertTrue(closed.wait(2))
        self.assertFalse(m.state['lines'])
        win.hide()
        del win, panel, engine

    def test_preview_feed_scales_strips_and_fades_only_overflowing_rows(self):
        m = self.mirror
        long_line = chat.read_line(strip('ffffff', length=50))
        short_line = chat.read_line(strip('bafd8e', length=10))
        self.assertTrue(long_line and short_line)
        m.accept(0, 1, [long_line, short_line, None], '채팅')

        model = HudModel()
        model.backend = SimpleNamespace(chat=m)
        model.set(live=True)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('hud', model)
        engine.rootContext().setContextProperty('variant', 'rail')
        engine.load(QUrl.fromLocalFile(str(ROOT / 'qml_proto/CompactHud.qml')))
        win = engine.rootObjects()[0]
        QTest.qWait(100)

        feed = win.findChild(QObject, 'chatPreviewFeed')
        self.assertIsNotNone(feed)
        self.assertEqual(feed.property('count'), 2)

        rows = sorted(
            (item for item in feed.property('contentItem').childItems()
             if item.findChild(QObject, 'chatStripImage') is not None),
            key=lambda item: item.property('y'),
        )
        self.assertEqual(len(rows), 2)
        long_row, short_row = rows

        long_img = long_row.findChild(QObject, 'chatStripImage')
        short_img = short_row.findChild(QObject, 'chatStripImage')
        long_label = long_row.findChild(QObject, 'chatChannelLabel')
        long_vp = long_row.findChild(QObject, 'chatStripViewport')
        short_vp = short_row.findChild(QObject, 'chatStripViewport')
        long_fade = long_row.findChild(QObject, 'chatRightFade')
        short_fade = short_row.findChild(QObject, 'chatRightFade')

        self.assertEqual(long_img.property('height'), 14)
        self.assertEqual(short_img.property('height'), 14)
        self.assertEqual(long_label.property('width'), 29)
        self.assertGreater(long_vp.property('contentWidth'), long_vp.property('width'))
        self.assertTrue(long_fade.property('visible'))
        self.assertLessEqual(short_vp.property('contentWidth'), short_vp.property('width'))
        self.assertFalse(short_fade.property('visible'))

        long_vp.setProperty('contentX', long_vp.property('contentWidth') - long_vp.property('width'))
        QTest.qWait(20)
        self.assertFalse(long_fade.property('visible'))

        win.hide()
        del win, engine
