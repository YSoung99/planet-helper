"""Properties of OCR evidence, optional classification and platform inputs."""
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from hypothesis import given, settings, strategies as st
from PIL import Image
from PySide6.QtWidgets import QApplication, QLabel, QWidget

import auto_hud
import buff_expiry
import exp_buffs
import goals
import jev
import key_repeat
import liquid_glass
import mac_updates
import map_name
import temporal_ocr
import tracker
import window_capture
from controller_menus import MenuAndSettingsMixin
from tests.test_native_memo import CountingNative

byte = st.integers(0, 255)
rgb = st.tuples(byte, byte, byte)
invalid = st.sampled_from([None, True, False, 'abc', [], {}, 10**400, -1, float('nan'), float('inf')])


class Evidence(unittest.TestCase):
    @given(rgb, rgb, st.integers(39, 80), st.integers(7, 12), st.sampled_from(['RGB', 'RGBA', 'L']))
    def test_contrast_is_spatial_not_chromatic(self, a, b, w, h, mode):
        image = Image.new('RGB', (w, h), a)
        image.putpixel((w-1, h-1), b)
        image = image.convert(mode)
        pixels = image.convert('RGB')
        delta = max(abs(x-y) for x, y in zip(pixels.getpixel((0, 0)), pixels.getpixel((w-1, h-1))))
        self.assertEqual(temporal_ocr.usable_image(image), w >= 40 and h >= 8 and delta >= 20)

    @given(st.integers(0, 9999), st.sampled_from(['%', '％', 'k', 'K', '×', 'X']),
           st.sampled_from(['[', '[(', '{']), st.sampled_from([']', ']]', ')}]']))
    def test_punctuation_preserves_all_digits(self, exp, mark, left, right):
        text = f'EXP {exp:,} {left}{exp/100:.2f}{mark}{right}'
        self.assertEqual(tracker.parse(text, 10000), (exp, exp/100))
        self.assertIsNone(tracker.parse(text+'0', 10000))
        if mark in 'kK' or left == '[(':
            self.assertIsNone(tracker.parse(text, 20000) if exp > 4 else tracker.parse(text))

    @given(st.lists(st.tuples(st.integers(0, 5), st.sampled_from([.84, .85, .99])), min_size=3, max_size=3))
    def test_vote_needs_exact_agreement_or_strict_progression(self, trace):
        frames = [dict(value=(v, v/100), score=score) for v, score in trace]
        selected, reason = temporal_ocr.decide(frames, 10000)
        good = [v for v, score in trace if score >= .85]
        if len(good) == 3 and good[0] < good[1] < good[2]:
            self.assertEqual((selected, reason), (1, 'progression_middle'))
        elif len(set(good)) == len(good):
            self.assertIsNone(selected)
        else:
            self.assertGreaterEqual(trace[selected][1], .85)
            self.assertGreaterEqual(good.count(trace[selected][0]), 2)

    @given(st.integers(1, 100), st.integers(1, 2), st.booleans())
    def test_cancel_or_changed_capture_context_discards_burst(self, source, at, cancel):
        first = dict(capture_context=source, value=(1, .01), score=1)
        calls = []
        def capture(force):
            calls.append(force)
            return dict(first, capture_context=source+int(len(calls) == at))
        chosen, evidence, _ = temporal_ocr.verify(first, capture, 10000, None,
            lambda: cancel and len(calls) == at-1, lambda delay: False)
        self.assertIsNone(chosen)
        self.assertEqual(evidence['reason'], 'cancelled' if cancel else 'source_changed')
        self.assertEqual(calls, [True]*(at-int(cancel)))

    @given(st.integers(10, 180), st.integers(1, 8), st.sampled_from(['level', 'window_id', 'ui_kind', 'size']))
    def test_hud_confirmation_never_crosses_sources(self, level, dt, key):
        roi = auto_hud.normalized((3, 4, 25, 30), (100, 100))
        hud = auto_hud.Hud(level, (0, 0), roi, roi, 1, (100, 100), 'classic')
        other = replace(hud, **{key: dict(level=level+1, window_id=2, ui_kind='new', size=(200, 200))[key]})
        gate = auto_hud.Confirmation()
        self.assertEqual([gate.accept(h, i*dt) for i, h in enumerate([hud, hud, other, other, other])],
                         [False, False, False, False, True])

    @given(st.integers(10, 180), st.integers(0, 5000), st.booleans(), st.booleans())
    def test_native_memo_requires_matching_pixels_level_and_age(self, level, ms, changed, leveled):
        engine = CountingNative()
        reader = tracker.LineReader(engine)
        reader.native_memo_seconds = 2
        image = Image.new('RGB', (80, 12))
        reader.read(image, 0, force=True, level=level)
        if changed:
            image.putpixel((0, 0), (1, 0, 0))
        reader.read(image, ms/1000, force=True, level=level+leveled)
        self.assertEqual(len(engine.calls), 1 + int(changed or leveled or ms > 2000))

    @given(st.integers(1, 8), st.integers(90, 100), st.booleans())
    def test_classic_digit_fallback_requires_unanimity(self, spaces, confidence, wrong):
        label = ('LV. 1'+' '*spaces+'5 1', confidence/100)
        with patch.object(auto_hud, 'recognize', side_effect=[('151', .95), ('150' if wrong else '151', .99)]):
            level = auto_hud._retry_level_ocr(None, None, None, None, label_reading=label)
        self.assertEqual(level, None if wrong else 151)

    @given(st.integers(1, 4096), st.integers(1, 2160), byte, byte)
    def test_normalized_crops_cover_original_and_stay_inside(self, w, h, u, v):
        x, y = u%w, v%h
        roi = auto_hud.normalized((x, y, x+1, y+1), (w, h))
        a, b, dx, dy = window_capture.pixel_rect(roi, w, h)
        self.assertTrue(0 <= a <= x < a+dx <= w and 0 <= b <= y < b+dy <= h)

    @given(invalid, st.sampled_from(['left', 'top', 'width', 'height', 'reference_aspect']))
    def test_damaged_roi_preserves_valid_slot_and_settings(self, bad, field):
        roi = dict(left=.1, top=.1, width=.2, height=.2, reference_aspect=1.6)
        roi[field] = bad
        slot = dict(name='HP', icon='potion.png', roi=roi)
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'log_error'):
            path = Path(folder)/'settings.json'
            path.write_text(json.dumps(dict(level=151, window_region=roi, meso_region=roi, potion_slots=[slot])))
            config, warning = tracker.load_settings(path)
        self.assertTrue(warning)
        self.assertEqual(config, dict(level=151, potion_slots=[dict(name='HP', icon='potion.png', unit_cost=0)]))

    @given(st.integers(0, 10), st.integers(0, 10))
    def test_floor_numbers_never_merge(self, a, b):
        known = f'소림사 · 장경각{a}층'
        found = map_name._fuzzy_match(f'소림사 · 장경각{b}총', [known], [])
        self.assertEqual(found, known if a == b else None)

    @given(st.integers(0, 10), st.one_of(invalid, st.floats(0, 1)))
    def test_only_confident_listed_answers_can_name_maps(self, index, score):
        reply = dict(answers=[dict(name='map', probabilities=[dict(value=str(index), probability=score)])])
        names = ['A', 'B']
        good = type(score) in (int, float) and map_name.JEV_MIN <= score <= 1 and index < 2
        self.assertEqual(map_name.parse_pick(reply, names), names[index] if good else None)

    @given(st.booleans(), st.booleans(), st.booleans(), st.integers(0, 59))
    def test_jev_scope_and_unavailable_retry(self, enabled, full, requested, delay):
        now = [0.]
        a = jev.Arbiter(lambda: enabled, full_screen_enabled=lambda: full, clock=lambda: now[0], runner=lambda f: f())
        def offline():
            raise jev.Unavailable()
        allowed = enabled and (full or not requested)
        self.assertEqual(a.submit('key', offline, full_screen=requested), allowed)
        self.assertEqual(a.calls, int(allowed))
        if allowed:
            now[0] = delay
            self.assertFalse(a.can_submit('key', priority=2))
            now[0] = jev.RETRY_SECONDS
            self.assertTrue(a.can_submit('key'))

    @given(st.integers(1, 12), st.booleans(), st.integers(1, 6))
    def test_buff_requires_consecutive_source_and_warns_once(self, dt, same, count):
        c = exp_buffs.Confirmation()
        c.observe(1, 0, {'buff': 'active'})
        c.observe(1 if same else 2, dt, {'buff': 'active'})
        self.assertEqual(c.current['buff'] == 'active', same and dt <= exp_buffs.MAX_GAP)
        watch = buff_expiry.ExpiryWatch()
        slots = [(buff_expiry.SECONDS, None)]*count
        self.assertEqual([watch.update(slots, i) for i in range(5)], [False, True, False, False, False])

    @given(st.integers(0, 2100), st.integers(0, 1100), st.integers(0, 1100), st.sampled_from([0, 6, 7]))
    def test_repeat_never_restores_arming(self, delay, low, high, trigger):
        cfg = dict(firstDelayMs=delay, minIntervalMs=low, maxIntervalMs=high, attackTriggerKeyCode=trigger)
        if 100 <= delay <= 2000 and 50 <= low <= high <= 1000 and trigger in (0, 6):
            self.assertEqual(key_repeat.validated_settings(dict(cfg, enabled=True)), cfg)
        else:
            with self.assertRaises(ValueError):
                key_repeat.validated_settings(cfg)

    @given(st.integers(-1, 1024**3+1), st.booleans(), st.booleans())
    def test_release_requires_exact_url_digest_and_positive_size(self, size, url_ok, digest_ok):
        name = mac_updates.ASSET
        url = f'https://github.com/{mac_updates.REPO}/releases/download/v1.2.3/{name}'
        asset = dict(name=name, size=size, digest='sha256:'+'0'*(64 if digest_ok else 63),
                     browser_download_url=url if url_ok else url+'x')
        result = mac_updates._release_asset(dict(tag_name='v1.2.3', assets=[asset]), name)
        self.assertEqual(result is not None, url_ok and digest_ok and 0 < size <= 1024**3)

    @given(st.integers(1, 120), st.integers(1, 200))
    def test_older_frame_cannot_reuse_a_future_read(self, t, earlier):
        reader = tracker.LineReader(CountingNative())
        image = Image.new('RGB', (40, 10))
        reader.read(image, t, level=170)
        self.assertFalse(reader.read(image, t-earlier, level=170)[-1])

    @given(st.integers(1, 200), st.sampled_from([None, 1000000]))
    def test_impossible_raw_values_are_withheld(self, exp, total):
        for value in [(-exp, 0), (exp, float('nan')), (float('inf'), 0), (exp, -1)]:
            self.assertFalse(temporal_ocr.consistent_value(value, total))
        self.assertIsNone(tracker._digit_reading('1'+',000'*1500+' [1.00%]', 10000))

    @given(st.integers(1, goals.MAX_GOAL))
    def test_editing_without_changes_keeps_the_exact_goal(self, goal):
        c = Mock()
        c.goal_alerts.goal = goal
        with patch('controller_menus.QInputDialog.getText', side_effect=lambda *args, text: (text, True)), \
                patch('controller_menus.QMessageBox.question', return_value=0):
            MenuAndSettingsMixin.goal_settings(c)
        c.set_goal.assert_called_once_with(goal)


class Display(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @settings(max_examples=50, deadline=None)
    @given(st.lists(st.tuples(st.integers(1, 15), st.integers(1, 10)), min_size=1, max_size=10),
           st.integers(0, 720))
    def test_folded_chips_are_lowest_priority_and_visible_chips_fit(self, sizes, width):
        parent = QWidget()
        layout = liquid_glass.ChipRowLayout(parent)
        chips = []
        for length, priority in sizes:
            chip = QLabel('가'*length)
            layout.add_chip(chip, priority)
            chips.append(chip)
        layout.set_overflow_chip(QLabel())
        shown, hidden, pill = layout._plan(width)
        ranking = sorted(range(len(chips)), key=lambda i: sizes[i][1])
        self.assertEqual(hidden, [chips[i] for i in ranking[len(shown):]])
        self.assertEqual(shown, [chip for chip in chips if chip not in hidden])
        total = sum(w.sizeHint().width() for w in shown)+pill
        self.assertLessEqual(total+6*max(0, len(shown)+bool(pill)-1), width)

    @given(st.integers(0, 120), st.booleans())
    def test_opacity_does_not_discard_valid_display_choices(self, percent, compact):
        with tempfile.TemporaryDirectory() as folder, patch.object(tracker, 'log_error'):
            path = Path(folder)/'settings.json'
            path.write_text(json.dumps(dict(level=170, compact=compact, window_opacity=percent/100)))
            read, warning = tracker.load_settings(path)
        self.assertEqual((read['level'], read['compact']), (170, compact))
        self.assertEqual(read.get('window_opacity'), percent/100 if 20 <= percent <= 100 else None)
        self.assertEqual(warning is None, 20 <= percent <= 100)
