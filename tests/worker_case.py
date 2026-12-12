"""Run one two-tier OCR cycle with a controlled pair of readers."""
import queue
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import tracker


def read_worker_event(session, medium, fast):
    class Stop:
        done = False

        def is_set(self):
            return self.done

        def wait(self, delay):
            if delay == .15:
                return False
            self.done = True
            return True

    image = Image.new('RGB', (180, 27), '#404040')
    image.putpixel((2, 2), (255, 255, 255))
    fake = SimpleNamespace(
        running=True, generation=1, region={'left': 0, 'top': 0, 'width': 180, 'height': 27},
        engine=tracker.TwoTierOcr(medium, fast),
        stop=Stop(), events=queue.Queue(), scan_seconds=0, target_seconds=1, session=session,
    )
    process = SimpleNamespace(nice=lambda value: None, cpu_times=lambda: (0, 0))
    with (tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'BASE', Path(tmp)),
          patch('psutil.Process', return_value=process), patch('psutil.cpu_percent', return_value=0),
          patch.object(tracker, 'capture_image', return_value=image)):
        tracker.App.worker(fake)
        return fake.events.get_nowait()
