import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication

import potions
import record_history
import tracker
from mac_app import Controller


class PotionCoreTests(unittest.TestCase):
    def test_reserved_slot_names_do_not_merge_candidates(self):
        reader = potions.Reader()
        resolve = reader._name_resolver([{'name': '물약 1'}, {'name': '물약 3'}])
        self.assertEqual([resolve({'number': n, 'sig': ''}) for n in (1, 2)], ['물약 2', '물약 4'])

    def test_stack_discontinuity_keeps_subsequent_confirmed_usage(self):
        ledger = potions.SessionPotions()
        slot = potions.LiveSlot()
        for stamp, raw in enumerate([98, 98, 3, 3, 3, 2, 1, 0, 0, 0]):
            value = slot.observe(raw, stamp*2)
            if value is not None:
                ledger.observe_live('HP', value, 620, stamp*2, stamp*2, auto=False,
                                    rebase=slot.rebase, baseline=slot.baseline)
        self.assertEqual(ledger.items['HP']['end'], 0)
        self.assertEqual(ledger.total_used(), 3)
        self.assertEqual(ledger.total_cost(), 1860)
        self.assertEqual(ledger.items['HP']['restocks'], 0)

    def test_live_refill_and_fast_continuous_consumption(self):
        ledger = potions.SessionPotions()
        slot = potions.LiveSlot()
        for stamp, raw in enumerate([20, 20, 19, 18, 17, 517, 517, 516, 515, 515]):
            value = slot.observe(raw, stamp*2)
            if value is not None:
                ledger.observe_live('HP', value, 620, stamp*2, stamp*2, auto=False,
                                    rebase=slot.rebase, baseline=slot.baseline)
        self.assertEqual(ledger.items['HP']['end'], 515)
        self.assertEqual(ledger.total_used(), 5)
        self.assertEqual(ledger.items['HP']['restocks'], 1)

    def test_slot_confirmation_requires_two_sightings_and_three_for_large_drop_or_zero(self):
        conf = potions.SlotConfirmation()
        self.assertIsNone(conf.observe(557, 1.0))
        self.assertEqual(conf.observe(557, 3.0), 557)
        # Small normal consumption (-2): 2 sightings
        self.assertIsNone(conf.observe(555, 5.0))
        self.assertEqual(conf.observe(555, 7.0), 555)
        # Sudden drop to 0 or >= 50: needs 3 sightings
        self.assertIsNone(conf.observe(500, 9.0))
        self.assertIsNone(conf.observe(500, 11.0))
        self.assertEqual(conf.observe(500, 13.0), 500)
        self.assertIsNone(conf.observe(0, 15.0))
        self.assertIsNone(conf.observe(0, 17.0))
        self.assertEqual(conf.observe(0, 19.0), 0)

    def test_depletion_forecast_waits_for_a_stable_rate_and_flags_low_supply(self):
        state = potions.SessionPotions()
        for count in (100, 98, 96):
            state.observe('엘릭서', count, 0, stamp=1.0)
        self.assertEqual(state.minutes_left(600), {})  # 4 used: too few for a rate
        state.observe('엘릭서', 50, 0, stamp=2.0)
        self.assertEqual(state.minutes_left(60), {})  # under two minutes of hunting
        # 50 used in 10 minutes = 5/min, 50 left -> 10 minutes
        self.assertAlmostEqual(state.minutes_left(600)['엘릭서'], 10.0)
        self.assertEqual(state.low_supply(600), ('엘릭서', 10.0))
        self.assertIsNone(state.low_supply(1200))  # 2.5/min -> 20 minutes
        self.assertIn('엘릭서 50개 (남음 50 · 약 10분)', state.summary_text(active_seconds=600))
        self.assertEqual(potions.format_minutes(75.9), '1시간 15분')
        self.assertEqual(potions.format_minutes(-1), '0분')

    def test_session_potions_counts_decreases_and_ignores_restocks(self):
        sp = potions.SessionPotions()
        self.assertTrue(sp.observe('쭈쭈바', 557, unit_cost=2300))
        self.assertTrue(sp.observe('쭈쭈바', 540, unit_cost=2300))
        self.assertEqual(sp.total_used(), 17)
        # Restocked from 540 -> 940: used stays 17, restocks becomes 1
        self.assertTrue(sp.observe('쭈쭈바', 940, unit_cost=2300))
        self.assertEqual(sp.total_used(), 17)
        self.assertEqual(sp.items['쭈쭈바']['restocks'], 1)
        # Use 3 more -> total 20
        self.assertTrue(sp.observe('쭈쭈바', 937, unit_cost=2300))
        self.assertEqual(sp.total_used(), 20)
        self.assertEqual(sp.total_cost(), 46_000)
        text = sp.summary_text(active_seconds=1800)
        self.assertIn('쭈쭈바 20개', text)
        self.assertIn('비용 -4.6만', text)
        # Round trip serialization
        restored = potions.SessionPotions(sp.as_dict())
        self.assertEqual(restored.total_used(), 20)
        self.assertEqual(restored.total_cost(), 46_000)

    def test_reader_caches_identical_crops_and_trims_square_slot_crops(self):
        frame = Image.new('RGB', (1000, 600), (30, 40, 50))
        # Square quickslot icon ROI (50x50) -> crop_digit_strip trims to lower 48%
        roi = {'left': 0.85, 'top': 0.85, 'width': 0.05, 'height': 50 / 600, 'reference_aspect': 1000 / 600}
        strip = potions.crop_digit_strip(frame, roi)
        self.assertIsNotNone(strip)
        self.assertLess(strip.height, 30)

        calls = []
        def fake_ocr(img):
            calls.append(img.size)
            return [('322', 0.96)]

        reader = potions.Reader(ocr_fn=fake_ocr)
        slots = [{'name': '엘릭서', 'unit_cost': 0, 'roi': roi}]
        self.assertEqual(reader.read_slots(frame, slots), [('엘릭서', 322)])
        self.assertEqual(reader.read_slots(frame, slots), [('엘릭서', 322)])
        self.assertEqual(len(calls), 1)  # second read skipped OCR via hash cache

        # Pixel change inside the slot invalidates the cache.
        changed = frame.copy()
        ImageDraw.Draw(changed).rectangle((855, 540, 890, 555), fill=(255, 255, 255))
        self.assertEqual(reader.read_slots(changed, slots), [('엘릭서', 322)])
        self.assertEqual(len(calls), 2)

    def test_settings_validation_and_history_tooltip_include_potions(self):
        roi = {'left': 0.85, 'top': 0.88, 'width': 0.04, 'height': 0.04, 'reference_aspect': 16 / 9}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            path.write_text(json.dumps({
                'potion_slots': [
                    {'name': '쭈쭈바', 'unit_cost': 2300, 'roi': roi},
                    {'name': '', 'unit_cost': 100, 'roi': roi},  # invalid
                ]
            }), encoding='utf-8')
            clean, warning = tracker.load_settings(path)
            self.assertIsNone(warning)
            self.assertEqual(len(clean['potion_slots']), 1)
            self.assertEqual(clean['potion_slots'][0]['name'], '쭈쭈바')

        row = dict(
            active=1800, idle=0, gap=0, gap_gain=0, per_minute=5000, blocked=False,
            stop_reason='', changes=[], meso=500_000, meso_trade=0, meso_large_changes=0,
            meso_seconds=1800,
            potions={'items': [{'name': '쭈쭈바', 'used': 50, 'unit_cost': 2300, 'cost': 115_000}],
                     'total_used': 50, 'total_cost': 115_000},
        )
        tip = record_history.row_details(row, '')
        self.assertIn('쭈쭈바 50개', tip)
        self.assertIn('물약비 제외 순수익 +385,000', tip)

    def test_icon_matching_tracks_potion_across_different_hotkeys_and_skips_when_absent(self):
        # Draw a distinctive potion icon (red flask + gold cap in the center)
        def make_icon(hotkey_text, count_text):
            tile = Image.new('RGB', (52, 50), (220, 220, 220))
            d = ImageDraw.Draw(tile)
            d.ellipse((14, 16, 44, 42), fill=(220, 30, 40), outline=(40, 10, 10))
            d.rectangle((24, 6, 34, 18), fill=(240, 180, 40), outline=(50, 30, 10))
            d.text((2, 2), hotkey_text, fill=(255, 255, 255))
            d.text((4, 34), count_text, fill=(255, 255, 255))
            return tile

        with tempfile.TemporaryDirectory() as tmp:
            # Save template taken from hotkey 'Del' with count '557'
            template_tile = make_icon('Del', '557')
            icon_file = potions.save_icon(template_tile, base=tmp)
            slot = {'name': '쭈쭈바', 'unit_cost': 2300, 'icon': icon_file, 'reference_height': 600}
            self.assertTrue(potions.valid_slot(slot))

            # Place the SAME potion icon on a DIFFERENT position & hotkey ('PgUp', count '412')!
            frame = Image.new('RGB', (1000, 600), (25, 35, 45))
            moved_tile = make_icon('PgUp', '412')
            frame.paste(moved_tile, (820, 520))
            reader = potions.Reader(ocr_fn=lambda img: [('412', 0.96)], base=tmp)
            self.assertEqual(reader.read_slots(frame, [slot]), [('쭈쭈바', 412)])
            # Verify it located the moved coordinates (820, 520), not any fixed ROI.
            self.assertEqual(reader._last_boxes[('icon', icon_file)][1][:2], (820, 520))

            # If the potion is removed from the quickslot bar, reader returns None cleanly.
            empty = Image.new('RGB', (1000, 600), (25, 35, 45))
            self.assertEqual(reader.read_slots(empty, [slot]), [('쭈쭈바', None)])


class PotionControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_controller_registers_tracks_and_displays_potion_usage(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = Controller(self.app, start_worker=False, restore=False)
            c.timer.stop()
            try:
                c.toggle_display()
                self.assertTrue(c.potion_label.isHidden())
                roi = {'left': 0.85, 'top': 0.88, 'width': 0.04, 'height': 0.04, 'reference_aspect': 16 / 9}
                with patch('PySide6.QtWidgets.QInputDialog.getText', return_value=('쭈쭈바', True)), \
                        patch('PySide6.QtWidgets.QInputDialog.getInt', return_value=(2300, True)):
                    c.apply_potion_slot(roi)
                self.assertEqual(len(c.potion_slots), 1)
                self.assertTrue(c.potion_label.isHidden())  # nothing to show until a measurement is running
                c.running = True
                for stamp, cnt in ((10.0, 557), (12.0, 557), (14.0, 547), (16.0, 547)):
                    c.potion_results.put((c.generation, 20, stamp, [('쭈쭈바', cnt)]))
                    c.apply_potion_results(stamp)
                self.assertEqual(c.session.potions.total_used(), 10)
                self.assertIn('쭈쭈바 10개', c.potion_label.text())
                self.assertIn('비용 -2.3만', c.potion_label.text())
                menu = c.build_context_menu(); self.addCleanup(menu.deleteLater)
                gains = next(a for a in menu.actions() if a.text() == '메소·버프').menu()
                self.assertIn('포션 이름·가격 설정…', [a.text() for a in gains.actions()])
                self.assertIn('포션 수동 추가 (고급 · 영역 지정)…', [a.text() for a in gains.actions()])
            finally:
                c.key_repeat.shutdown(); c.start_captures.close(); c._shutdown_probes()
                c.window.hide(); c.window.deleteLater(); self.app.processEvents()


    def test_controller_warns_when_a_potion_slot_is_about_to_run_out(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = Controller(self.app, start_worker=False, restore=False)
            c.timer.stop()
            try:
                roi = {'left': 0.85, 'top': 0.88, 'width': 0.04, 'height': 0.04, 'reference_aspect': 16 / 9}
                with patch('PySide6.QtWidgets.QInputDialog.getText', return_value=('쭈쭈바', True)), \
                        patch('PySide6.QtWidgets.QInputDialog.getInt', return_value=(2300, True)):
                    c.apply_potion_slot(roi)
                c.running = True
                c.session.started = 0.0
                # One use every 12s. After five minutes, 50 left at 5/min.
                for stamp in range(0, 303, 2):
                    count = 75 - stamp // 12
                    c.potion_results.put((c.generation, 20, stamp, [('쭈쭈바', count)]))
                    c.apply_potion_results(stamp)
                self.assertEqual(c.session.potions.total_used(), 25)
                self.assertIn('남음 50 · 약 10분', c.potion_label.text())
                self.assertEqual(c.potion_label.property('tone'), 'low')
                self.assertIn('⚠ 쭈쭈바 10분', c.compact_meso.text())
                self.assertIn('뒤 바닥', c.compact_meso.toolTip())
                # Conflicting cells cannot refresh a stale warning.
                for stamp in range(304, 324, 2):
                    c.potion_results.put((c.generation, 20, stamp, [('쭈쭈바', 5), ('쭈쭈바', 50)]))
                    c.apply_potion_results(stamp)
                self.assertEqual(c.potion_label.property('tone'), '')
                self.assertNotIn('⚠', c.compact_meso.text())
                self.assertIn('물약 -', c.compact_meso.text())
                self.assertEqual(c.session.potions.total_used(), 25)
            finally:
                c.key_repeat.shutdown(); c.start_captures.close(); c._shutdown_probes()
                c.window.hide(); c.window.deleteLater(); self.app.processEvents()


FIXTURE = Path(__file__).parent / 'fixtures' / 'quickslot-bar-2648x1374.png'
CELL_COLORS = {'red': (225, 40, 50), 'blue': (40, 70, 220), 'green': (60, 190, 70), 'gold': (230, 190, 40)}


def synthetic_bar(size=(1600, 900), cells=None):
    """2x4 quickslot bar: cells = {index: (color_name, count_or_None)}; None means skill art without a count."""
    fw, fh = size
    frame = Image.new('RGB', size, (70, 110, 60))
    d = ImageDraw.Draw(frame)
    pitch = round(fh * 0.0582)
    cell = round(pitch * 0.89)
    left = fw - 12 - 3 * pitch - cell
    top = fh - 6 - pitch - cell
    d.rectangle((left - 8, top - 8, fw - 4, fh - 2), fill=(15, 15, 15))
    for index in range(8):
        x, y = left + (index % 4) * pitch, top + (index // 4) * pitch
        d.rectangle((x, y, x + cell - 1, y + cell - 1), fill=(185, 185, 185))
        color, count = cells.get(index, (None, None))
        if color:
            d.ellipse((x + cell * 0.42, y + cell * 0.22, x + cell * 0.92, y + cell * 0.70), fill=CELL_COLORS[color],
                      outline=(10, 10, 10))
        if count is not None:
            # white strokes with a black outline hugging the left edge, like the game's count digits
            gx, gy = x + 2, y + round(cell * 0.62)
            for glyph in range(1 + count % 3):
                d.rectangle((gx + glyph * 9, gy, gx + glyph * 9 + 7, gy + 13), fill=(0, 0, 0))
                d.rectangle((gx + glyph * 9 + 1, gy + 1, gx + glyph * 9 + 3, gy + 12), fill=(255, 255, 255))
    return frame


class ScriptedOcr:
    """Fake digit OCR returning the next scripted value on every call (white+grey pass count as one reading)."""

    def __init__(self, values):
        self.values = list(values)

    def __call__(self, image):
        return [(str(self.values.pop(0)), 0.98)]


class PotionAutoDiscoveryTests(unittest.TestCase):
    def test_discovery_reads_counted_cells_and_ignores_skills(self):
        # Skills carry art but no count; only the two cells with count strokes are candidates.
        frame = synthetic_bar(cells={0: ('gold', None), 1: ('green', None), 5: ('red', 3), 6: ('blue', 4)})
        reader = potions.Reader(ocr_fn=ScriptedOcr([50, 536]), base=None)
        self.assertEqual(reader.scan(frame, stamp=10.0), [('물약 1', 50), ('물약 2', 536)])
        self.assertEqual([p['name'] for p in reader.known_potions()], ['물약 1', '물약 2'])

    def test_no_bar_means_no_potions_and_scan_is_rate_limited(self):
        reader = potions.Reader(ocr_fn=ScriptedOcr([]), base=None)
        self.assertEqual(reader.scan(Image.new('RGB', (1600, 900), (70, 110, 60)), stamp=1.0), [])
        frame = synthetic_bar(cells={5: ('red', 3)})
        reader = potions.Reader(ocr_fn=ScriptedOcr([50]), base=None)
        self.assertEqual(reader.scan(frame, stamp=10.0), [('물약 1', 50)])
        self.assertIsNone(reader.scan(frame, stamp=11.0))  # inside SCAN_INTERVAL: nothing new
        self.assertEqual(reader.scan(frame, stamp=12.5), [('물약 1', 50)])  # unchanged pixels: OCR not called again

    def test_same_icon_moved_to_another_cell_keeps_its_identity(self):
        reader = potions.Reader(ocr_fn=ScriptedOcr([50, 536, 536, 50]), base=None)
        first = synthetic_bar(cells={5: ('red', 3), 6: ('blue', 4)})
        self.assertEqual(reader.scan(first, stamp=10.0), [('물약 1', 50), ('물약 2', 536)])
        swapped = synthetic_bar(cells={5: ('blue', 4), 6: ('red', 3)})
        self.assertEqual(reader.scan(swapped, stamp=20.0), [('물약 2', 536), ('물약 1', 50)])
        boxes = potions.grid_cells(potions.locate_grid(first))
        sig_red, sig_blue = (potions.icon_signature(first.crop((x, y, x + w, y + h))) for x, y, w, h in boxes[5:7])
        self.assertFalse(potions.same_icon(sig_red, sig_blue))

    def test_grid_is_found_at_other_window_sizes(self):
        for size in ((1280, 720), (1920, 1080), (2648, 1374)):
            grid = potions.locate_grid(synthetic_bar(size=size, cells={5: ('red', 3)}))
            self.assertIsNotNone(grid, size)
            self.assertAlmostEqual(grid[2], size[1] * 0.0582, delta=2.0)

    def test_decrease_is_usage_and_increase_is_restock_for_auto_potions(self):
        sp = potions.SessionPotions()
        conf = potions.SlotConfirmation()
        stamp = 0.0
        for count in (100, 100, 97, 97, 197, 197):
            stamp += 2.0
            confirmed = conf.observe(count, stamp)
            if confirmed is not None:
                sp.observe('물약 1', confirmed, 0, stamp=stamp, auto=True)
        self.assertEqual(sp.total_used(), 3)
        self.assertEqual(sp.items['물약 1']['restocks'], 1)
        self.assertTrue(sp.has_restock_near(stamp))

    def test_unused_auto_candidates_stay_out_of_the_summary(self):
        sp = potions.SessionPotions()
        sp.observe('물약 1', 536, 0, stamp=1.0, auto=True)
        self.assertEqual(sp.summary_text(600), '')
        sp.observe('물약 1', 530, 0, stamp=3.0, auto=True)
        self.assertIn('물약 1 6개', sp.summary_text(600))
        self.assertTrue(sp.rename('물약 1', '맑은물'))
        self.assertIn('맑은물 6개', sp.summary_text(600))

    def test_old_manual_slot_is_migrated_onto_the_icon_found_on_the_bar(self):
        frame = synthetic_bar(cells={5: ('red', 3), 6: ('blue', 4)})
        boxes = potions.grid_cells(potions.locate_grid(frame))
        with tempfile.TemporaryDirectory() as tmp:
            icon = potions.save_icon(frame.crop((boxes[6][0], boxes[6][1], boxes[6][0] + 46, boxes[6][1] + 46)), base=tmp)
            legacy = {'name': '마나 엘릭서', 'unit_cost': 620, 'icon': icon, 'reference_height': 900}
            slots = [legacy]
            reader = potions.Reader(ocr_fn=ScriptedOcr([50, 536]), base=tmp)
            # the red potion stays automatic; the blue one inherits the old name and price
            self.assertEqual(reader.scan(frame, slots, stamp=10.0), [('물약 1', 50), ('마나 엘릭서', 536)])
            bindings = reader.take_bindings()
            self.assertEqual(bindings, [(icon, slots[0]['sig'])])
            self.assertEqual(slots[0]['unit_cost'], 620)
            self.assertTrue(potions.valid_slot(slots[0]))
            # persisted settings keep the signature, and the name survives without the old icon file
            saved = potions.clean_slots(slots)
            self.assertEqual(saved[0]['sig'], slots[0]['sig'])
            self.assertTrue(potions.valid_slot({'name': '쭈쭈바', 'unit_cost': 0, 'sig': slots[0]['sig']}))
            fresh = potions.Reader(ocr_fn=ScriptedOcr([50, 536]), base=tmp)
            sig_only = [{'name': saved[0]['name'], 'unit_cost': 620, 'sig': saved[0]['sig']}]
            self.assertEqual(fresh.scan(frame, sig_only, stamp=10.0), [('물약 1', 50), ('마나 엘릭서', 536)])

    @patch.object(tracker, 'shared_ocr_engine', return_value=None)  # other tests may leave a stub engine behind
    def test_real_screenshot_bar_finds_both_potions_and_no_skills(self, _engine):
        if potions._get_rec_engine()[0] is None:
            self.skipTest('OCR model unavailable')
        frame = Image.open(FIXTURE).convert('RGB')
        grid = potions.locate_grid(frame)
        self.assertEqual(grid[:2], (2316, 1211))
        self.assertEqual(len(potions.grid_cells(grid)), 8)
        reader = potions.Reader(base=None)
        self.assertEqual(reader.scan(frame, stamp=10.0), [('물약 1', 50), ('물약 2', 536)])
        self.assertEqual({p['cell'] for p in reader._identities}, {5, 6})

    def test_scan_multiframe_lru_cache_avoids_repeat_ocr_and_computes_sig_once(self):
        # 3 distinct frames (background tint cycling) with same potion counts -> only 3 OCR rounds, then 0.
        import numpy as np
        frames = []
        for bg in ((185, 185, 185), (170, 175, 180), (195, 190, 185)):
            f = synthetic_bar(cells={5: ('red', 3), 6: ('blue', 4)})
            arr = np.asarray(f).copy()
            for bx, by, bw, bh in potions.grid_cells(potions.locate_grid(f))[5:7]:
                sub = arr[by:by + bh, bx:bx + bw]
                gray_bg = (sub[:, :, 0] == 185) & (sub[:, :, 1] == 185) & (sub[:, :, 2] == 185)
                sub[gray_bg] = bg
            frames.append(Image.fromarray(arr))

        ocr_calls = 0
        def counting_ocr(_img):
            nonlocal ocr_calls
            ocr_calls += 1
            return [('50', 0.98)]

        reader = potions.Reader(ocr_fn=counting_ocr, base=None)
        with patch.object(potions, 'icon_signature', wraps=potions.icon_signature) as sig_spy:
            for i in range(9):
                res = reader.scan(frames[i % 3], stamp=float(i * 3))
                self.assertEqual(res, [('물약 1', 50), ('물약 2', 50)])
            # 3 frames x 2 counted cells = 6 OCR calls total across 9 scans (0 calls on cycles 2 and 3)
            self.assertEqual(ocr_calls, 6)
            # icon_signature is called at most once per counted cell per scan (9 * 2 = 18)
            self.assertEqual(sig_spy.call_count, 18)

        # Real digit change (50 -> 49) still triggers OCR and updates reading.
        changed = synthetic_bar(cells={5: ('red', 8), 6: ('blue', 4)})
        reader.ocr_fn = lambda _img: [('49', 0.98)]
        self.assertEqual(reader.scan(changed, stamp=100.0), [('물약 1', 49), ('물약 2', 50)])

        reader.reset()
        self.assertEqual(reader._cell_cache, {})


class PotionAutoControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_auto_potions_show_candidates_then_usage_without_any_registration(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)):
            c = Controller(self.app, start_worker=False, restore=False)
            c.timer.stop()
            try:
                self.assertEqual(c.potion_slots, [])
                c.running = True
                for stamp, count in ((10.0, 536), (12.0, 536)):
                    c.potion_results.put((c.generation, 20, stamp, [('물약 1', count), ('물약 2', 50)]))
                    c.apply_potion_results(stamp)
                self.assertEqual(c.potion_label.text(), '포션 자동 인식 · 2개')
                self.assertEqual(c.session.potions.total_used(), 0)
                for stamp, count in ((14.0, 530), (16.0, 530)):
                    c.potion_results.put((c.generation, 20, stamp, [('물약 1', count), ('물약 2', 50)]))
                    c.apply_potion_results(stamp)
                self.assertEqual(c.session.potions.total_used(), 6)
                self.assertIn('물약 1 6개', c.potion_label.text())
                self.assertNotIn('물약 2', c.potion_label.text())
                menu = c.build_context_menu(); self.addCleanup(menu.deleteLater)
                gains = next(a for a in menu.actions() if a.text() == '메소·버프').menu()
                self.assertIn('포션 이름·가격 설정…', [a.text() for a in gains.actions()])
            finally:
                c.key_repeat.shutdown(); c.start_captures.close(); c._shutdown_probes()
                c.window.hide(); c.window.deleteLater(); self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
