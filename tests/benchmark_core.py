"""Run with python -m tests.benchmark_core in each checkout. Uses synthetic data only."""
import csv
import gc
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from timeit import Timer
import tracemalloc

from PIL import Image

import qt_controller
import segments
import temporal_ocr
import tracker


def measure(label, fn):
    result = fn()
    timer = Timer(fn)
    n = 1
    while timer.timeit(n) < .025:
        n *= 2
    us = median(timer.repeat(7, n)) * 1e6 / n
    print(f'{label:26} {us:10.2f} us  {result}')


def measure_restore():
    with TemporaryDirectory() as folder:
        path = Path(folder)/'20261212-000000.csv'
        with path.open('w', newline='', encoding='utf-8-sig') as stream:
            writer = csv.writer(stream)
            writer.writerow(['관측 시각', '현재 경험치', '퍼센트', '사냥 초', '총 획득 경험치', '상태'])
            writer.writerow(['2026-12-12 00:00:00', 0, 0, 0, 0, 'waiting'])
            for t in range(1, 43202):
                wall = f'2026-12-12 {t//3600:02d}:{t//60%60:02d}:{t%60:02d}'
                writer.writerow([wall, t*100, round(t*10000/tracker.EXP_TABLE[170], 2),
                                 float(t-1), t*100, 'hunting'])

        def restore():
            s = tracker.load_saved_session(path, 170, 45000)
            assert len(s.rows) == 43202 and s.last[0]-s.first[0] == 4320100 and len(s.minute_snapshots) == 720
            assert s.hunt_gain(360, 45000)[0] == 36000 and s.rate_estimate(45000)['cumulative'] == 6000

        restore()
        times = []
        for _ in range(7):
            gc.collect()
            start = perf_counter()
            restore()
            times.append(perf_counter()-start)
        gc.collect()
        tracemalloc.start()
        try:
            restore()
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        print(f'CSV replay 12h {median(times)*1000:.2f} ms, peak Python memory {peak/2**20:.2f} MiB')


def main():
    for length in (60, 360, 720):
        rng = Random(27)
        snapshots = [dict(index=i+1, one=float((60000 if i < length//2 else 30000)
                                              + rng.randint(-2000, 2000))) for i in range(length)]
        measure(f'find_changes {length} min', lambda: segments.find_changes(snapshots))
    s = tracker.Session(170)
    for t in range(722):
        s.accept((t, 0.0), t, baseline_verified=True)
    measure('12 minute chart', lambda: qt_controller.recent_minute_gains(s) if hasattr(tracker, 'CHART_MINUTES') else qt_controller.recent_minute_gains(s, 721))
    measure('rate 180s', lambda: s.rate_estimate(721)['recent'])
    frame = Image.new('RGB', (400, 30), 'green')
    frame.putpixel((300, 15), (255, 255, 255))
    measure('HUD contrast', lambda: temporal_ocr.usable_image(frame))
    measure_restore()


if __name__ == '__main__':
    main()
