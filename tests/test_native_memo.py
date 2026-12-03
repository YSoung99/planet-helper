"""LineReader re-uses a native OCR result for pixel-identical crops inside one verification burst."""
import unittest

from PIL import Image

import tracker


class CountingNative:
    def __init__(self, fast_wins=False):
        self.fast_wins = fast_wins
        self.calls = []
        self.last_scored_readings = None

    def read_exp(self, rgb, total, *, allow_fast=True):
        self.calls.append(allow_fast)
        won = allow_fast and self.fast_wins
        self.last_scored_readings = [] if won else [('EXP 1 [0.00%]', .95)]
        return (1, 0.0), .95, 'EXP 1 [0.00%]', ['EXP 1 [0.00%]']


def reader_for(engine, seconds):
    reader = tracker.LineReader(engine)
    reader.native_memo_seconds = seconds
    return reader


class NativeMemoTests(unittest.TestCase):
    def test_off_by_default_every_forced_read_runs_ocr(self):
        engine = CountingNative()
        reader = tracker.LineReader(engine)
        image = Image.new('RGB', (60, 12))
        for index in range(3):
            reader.read(image, float(index), force=True, level=170)
        self.assertEqual(len(engine.calls), 3)

    def test_identical_pixels_in_a_burst_run_ocr_once_with_same_results(self):
        engine = CountingNative()
        reader = reader_for(engine, 2.0)
        image = Image.new('RGB', (60, 12))
        first = reader.read(image, 10.0, force=True, level=170)
        readings, scored = list(reader.last_readings), list(engine.last_scored_readings)
        engine.last_scored_readings = None  # a later call on another crop would overwrite this
        second = reader.read(image, 10.3, force=True, level=170)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(first, second)
        self.assertFalse(second[3])  # still reported as a fresh read, not a cache hit
        self.assertEqual(reader.last_readings, readings)
        self.assertEqual(engine.last_scored_readings, scored)

    def test_changed_pixels_or_level_or_expired_burst_run_ocr_again(self):
        engine = CountingNative()
        reader = reader_for(engine, 2.0)
        image = Image.new('RGB', (60, 12))
        reader.read(image, 10.0, force=True, level=170)
        other = image.copy()
        other.putpixel((3, 3), (255, 255, 255))
        reader.read(other, 10.1, force=True, level=170)
        reader.read(other, 10.2, force=True, level=171)
        reader.read(other, 13.0, force=True, level=171)
        self.assertEqual(len(engine.calls), 4)

    def test_fast_and_medium_tiers_are_not_mixed(self):
        engine = CountingNative(fast_wins=True)
        reader = reader_for(engine, 2.0)
        image = Image.new('RGB', (60, 12))
        reader.read(image, 10.0, force=True, level=170)
        reader.read(image, 10.1, force=True, level=170, allow_fast=False)
        reader.read(image, 10.2, force=True, level=170, allow_fast=False)
        self.assertEqual(engine.calls, [True, False])

    def test_fast_tier_outcomes_are_still_counted_for_every_read(self):
        engine = CountingNative(fast_wins=False)
        reader = reader_for(engine, 2.0)
        image = Image.new('RGB', (60, 12))
        for index in range(reader.FAST_MISS_LIMIT):
            reader.read(image, 10.0 + index * .1, force=True, level=170)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(reader.fast_skip, reader.FAST_SKIP_READS)


if __name__ == '__main__':
    unittest.main()
