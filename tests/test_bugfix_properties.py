"""Property-based regression tests for every bug fixed across chat, buff, potion, HUD, and optimization paths."""
from pathlib import Path
import sys
import unittest

import cv2
from hypothesis import given, settings, strategies as st
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
QML_DIR = ROOT / 'qml_proto'
if str(QML_DIR) not in sys.path:
    sys.path.insert(0, str(QML_DIR))

import buff_expiry
import chat_mirror as chat
import potions


def _synthetic_strip(color, length=14):
    image = Image.new('RGB', (720, 20), '#222532')
    draw = ImageDraw.Draw(image)
    for i in range(length):
        x = i * 10 + 8
        draw.rectangle((x, 3, x + 4, 16), fill='#' + color)
    return image


class ChatMirrorPropertyTests(unittest.TestCase):
    @settings(max_examples=40, deadline=None)
    @given(
        base_color=st.sampled_from(chat.DEFAULTS),
        dr=st.integers(-6, 6),
        dg=st.integers(-6, 6),
        db=st.integers(-6, 6),
        trim_l=st.integers(0, 2),
        trim_r=st.integers(0, 2),
        pad_top=st.integers(0, 1),
        pad_bot=st.integers(0, 1),
    )
    def test_edge_jitter_and_color_drift_never_duplicate_stationary_rows(
        self, base_color, dr, dg, db, trim_l, trim_r, pad_top, pad_bot,
    ):
        line = chat.read_line(_synthetic_strip(base_color, length=16))
        self.assertIsNotNone(line)
        r, g, b = chat.rgb(line.color)
        drifted_hex = f'{max(0, min(255, r + dr)):02x}{max(0, min(255, g + dg)):02x}{max(0, min(255, b + db)):02x}'
        cropped = line.ink[:, trim_l:line.ink.shape[1] - trim_r if trim_r else None]
        jittered_ink = np.pad(cropped, ((pad_top, pad_bot), (0, 0)))
        jittered = chat.Line(drifted_hex, jittered_ink)
        self.assertTrue(line.matches(jittered))

        history = chat.History()
        history.append([None, None, line], chat.DEFAULTS, [True] * 7)
        self.assertEqual(len(history.items), 1)
        self.assertFalse(history.append([None, None, jittered], chat.DEFAULTS, [True] * 7))
        self.assertEqual(len(history.items), 1)
        # Micro color drift must not bloat the calibration sample list.
        self.assertEqual(len(history.samples), 1)

    @settings(max_examples=25, deadline=None)
    @given(
        c1=st.integers(0, len(chat.DEFAULTS) - 1),
        c2=st.integers(0, len(chat.DEFAULTS) - 1),
    )
    def test_distinct_channel_colors_never_match_each_other(self, c1, c2):
        if c1 == c2:
            return
        l1 = chat.read_line(_synthetic_strip(chat.DEFAULTS[c1], length=14))
        l2 = chat.read_line(_synthetic_strip(chat.DEFAULTS[c2], length=14))
        self.assertFalse(l1.matches(l2))

    @settings(max_examples=30, deadline=None)
    @given(
        occluded_slot=st.integers(0, 2),
        repeats=st.integers(1, 5),
    )
    def test_transient_single_slot_occlusion_never_duplicates_on_recovery(self, occluded_slot, repeats):
        rows = [
            chat.read_line(_synthetic_strip(chat.DEFAULTS[0], length=12)),
            chat.read_line(_synthetic_strip(chat.DEFAULTS[2], length=15)),
            chat.read_line(_synthetic_strip(chat.DEFAULTS[3], length=18)),
        ]
        history = chat.History()
        history.append(rows, chat.DEFAULTS, [True] * 7)
        self.assertEqual(len(history.items), 3)
        occluded = list(rows)
        occluded[occluded_slot] = None
        for _ in range(repeats):
            self.assertFalse(history.append(occluded, chat.DEFAULTS, [True] * 7))
        self.assertFalse(history.append(rows, chat.DEFAULTS, [True] * 7))
        self.assertEqual(len(history.items), 3)


class BuffExpiryPropertyTests(unittest.TestCase):
    @settings(max_examples=25, deadline=None)
    @given(
        r=st.integers(0, 89),
        g=st.integers(0, 89),
        b=st.integers(0, 89),
    )
    def test_uniform_dark_background_is_always_empty(self, r, g, b):
        frame = Image.new('RGB', (1324, 687), (r, g, b))
        states = [state for state, _ in buff_expiry.scan(frame)]
        self.assertEqual(set(states), {buff_expiry.EMPTY})

    @settings(max_examples=30, deadline=None)
    @given(
        patch_w=st.integers(24, 52),
        patch_h=st.integers(20, 32),
        hue_rgb=st.sampled_from([(255, 140, 20), (245, 160, 10), (255, 110, 15)]),
    )
    def test_large_solid_orange_art_is_never_classified_as_seconds(self, patch_w, patch_h, hue_rgb):
        cell = np.zeros((80, 80, 3), dtype=np.uint8)
        cell[42:42 + patch_h, 6:6 + patch_w] = hue_rgb
        hsv = cv2.cvtColor(cell, cv2.COLOR_RGB2HSV_FULL)
        # Share > ORANGE_MAX_SHARE (7.5% of 6400 = 480 px); min patch here is 24*20 = 480 px
        if patch_w * patch_h > int(80 * 80 * buff_expiry.ORANGE_MAX_SHARE) + 10:
            self.assertEqual(buff_expiry.classify_cell(hsv), buff_expiry.NONE)

    @settings(max_examples=40, deadline=None)
    @given(
        seq=st.lists(st.integers(0, 8), min_size=1, max_size=30),
    )
    def test_expiry_watch_level_bounds_and_blip_suppression(self, seq):
        watch = buff_expiry.ExpiryWatch()
        prev_count = 0
        for i, count in enumerate(seq):
            slots = [(buff_expiry.SECONDS, 0)] * count + [(buff_expiry.NONE, 0)] * (8 - count)
            fired = watch.update(slots, float(i * 2))
            self.assertGreaterEqual(watch.level, 0)
            self.assertLessEqual(watch.level, 8)
            if prev_count == 0:
                self.assertFalse(fired)
            prev_count = count


class PotionAndOptimizationPropertyTests(unittest.TestCase):
    @settings(max_examples=40, deadline=None)
    @given(
        neg=st.integers(-10_000, -1),
        repeats=st.integers(1, 5),
    )
    def test_live_slot_and_confirmation_always_reject_negative_values(self, neg, repeats):
        slot = potions.LiveSlot(200)
        conf = potions.SlotConfirmation()
        for t in range(1, repeats + 1):
            self.assertIsNone(slot.observe(neg, float(t)))
            self.assertIsNone(conf.observe(neg, float(t)))
        self.assertEqual(slot.current, 200)
        self.assertIsNone(conf.current)

    @settings(max_examples=40, deadline=None)
    @given(
        start=st.integers(300, 5000),
        jump=st.integers(120, 290),
        repeats=st.integers(1, 10),
        d1=st.integers(1, 3),
        d2=st.integers(1, 3),
    )
    def test_live_slot_large_jump_repeats_never_confirm_and_rebase_retains_confirmed_drops(
        self, start, jump, repeats, d1, d2,
    ):
        low = start - jump
        if low < d1 + d2:
            return
        slot = potions.LiveSlot(start)
        slot.observe(start, 0.0)
        t = 2.0
        for _ in range(repeats):
            self.assertIsNone(slot.observe(low, t))
            t += 2.0
        self.assertEqual(slot.current, start)
        self.assertIsNone(slot.observe(low - d1, t))
        t += 2.0
        confirmed = slot.observe(low - d1 - d2, t)
        self.assertEqual(confirmed, low - d1 - d2)
        self.assertTrue(slot.rebase)
        self.assertEqual(slot.baseline, low)

        ledger = potions.SessionPotions()
        ledger.observe_live('HP', start, 100, 0.0, 0.0, auto=False)
        ledger.observe_live('HP', confirmed, 100, t, t, auto=False, rebase=slot.rebase, baseline=slot.baseline)
        self.assertEqual(ledger.items['HP']['used'], d1 + d2)
        self.assertEqual(ledger.items['HP']['end'], confirmed)

    @settings(max_examples=20, deadline=None)
    @given(
        pitch=st.integers(10, 32),
        seed=st.integers(0, 10_000),
    )
    def test_integral_sparse_grid_correlation_matches_opencv_matchTemplate(self, pitch, seed):
        rng = np.random.default_rng(seed)
        tmpl, _, _, _ = potions._grid_template(pitch)
        th, tw, ops = potions._grid_sparse_ops(pitch)
        img = (rng.random((th + 20, tw + 30)) < 0.3).astype(np.float32)
        ref = cv2.matchTemplate(img, tmpl, cv2.TM_CCORR)
        integral = cv2.integral(img).astype(np.float32)
        rh, rw = img.shape[0] - th + 1, img.shape[1] - tw + 1
        got = np.zeros((rh, rw), dtype=np.float32)
        for ry, rx, coeff in ops:
            got += coeff * integral[ry:ry + rh, rx:rx + rw]
        self.assertLess(float(np.max(np.abs(ref - got))), 1e-4)


if __name__ == '__main__':
    unittest.main()
