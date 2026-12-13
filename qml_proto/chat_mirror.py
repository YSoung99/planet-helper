"""Local, in-memory chat strips from the game's lower-left corner."""
import base64
from colorsys import rgb_to_hsv
from collections import deque
from dataclasses import dataclass
from io import BytesIO
import json
import threading
import time

import numpy as np
from PIL import Image
from PySide6.QtCore import QObject, Signal, Slot, Property

# Seeds, not channel IDs. Different game palettes can be taught from a sample.
CHANNELS = ('일반', '길드', '연합', '친구', '귓속말', '파티', '원정대')
# Alliance sampled from the game. Guild and friend colors are approximate.
DEFAULTS = ('ffffff', 'c084ff', 'bafd8e', 'ffa037', '00ff00', '80ffff', 'ff9999')
GUILD, FRIEND = CHANNELS.index('길드'), CHANNELS.index('친구')
NOTICES = ('74c3fc', '80cafa', 'ffff54', 'fffd39')
LIMIT = 60


def locate(image):
    """Find the white input field and scale. Positions are relative to the bottom edge."""
    w, h = image.size
    if w < 140 or h < 75:
        return
    # Sample inside the editable portion, away from the recipient and scrollbar.
    strip = np.asarray(image.crop((w//4, 0, w//2, h)).convert('RGB'))[:, ::4]
    white = (strip.min(axis=2) >= 220).mean(axis=1) > .78
    edges = np.flatnonzero(np.diff(white, prepend=False, append=False))
    for start, end in reversed(edges.reshape(-1, 2)):
        dist = h - start
        if not .22 * dist <= end - start <= .49 * dist or dist < 36:
            continue
        # New blue recipient button and old gray button have different row pitches.
        button = np.asarray(image.crop((int(dist*.08), int(start), int(dist*.97), int(end))).convert('RGB'))
        blue = (button[:, :, 2].astype(int) - button[:, :, 0] > 35).mean() > .22
        pitch = dist * (.237 if blue else .268)
        bottom = start - (.33 if blue else .475)*pitch
        if bottom < 3*pitch:
            continue
        return [(0, round(bottom-i*pitch), min(w, round((36.3 if blue else 33.5)*pitch)), round(bottom-(i-1)*pitch))
                for i in (3, 2, 1)]


def rgb(hexcode):
    return tuple(bytes.fromhex(hexcode))


def palette_hint(pixel):
    """Only broaden the two uncalibrated colors, never the notice yellows."""
    hue, saturation, value = rgb_to_hsv(*(v/255 for v in pixel))
    if value >= .76 and saturation >= .24:
        if 255 <= hue*360 <= 300:
            return GUILD
        if 22 <= hue*360 <= 42 and saturation >= .50:
            return FRIEND
    return None


def distance(a, b):
    return max(abs(x-y) for x, y in zip(a, b))


@dataclass(eq=False)
class Line:
    color: str
    ink: np.ndarray
    alpha: np.ndarray | None = None

    def matches(self, other):
        if not other or self.color != other.color:
            return False
        # Align moving rows on their actual ink, allowing for rounding at Retina scale.
        a, b = self.ink, other.ink
        if abs(a.shape[1]-b.shape[1]) > 3 or abs(a.shape[0]-b.shape[0]) > 2:
            return False
        if a.shape == b.shape and np.array_equal(a, b):
            return True
        resized = np.asarray(Image.fromarray(b).resize((a.shape[1], a.shape[0]), Image.Resampling.NEAREST))
        return np.count_nonzero(a ^ resized) <= .14 * np.count_nonzero(a | resized)

    def url(self):
        img = Image.new('RGB', (self.ink.shape[1]+6, self.ink.shape[0]+6), '#101419')
        img.paste(rgb(self.color), (3, 3, img.width-3, img.height-3), Image.fromarray(self.ink if self.alpha is None else self.alpha))
        data = BytesIO()
        img.save(data, format='PNG', compress_level=1)
        return 'data:image/png;base64,' + base64.b64encode(data.getvalue()).decode('ascii')


def read_line(row):
    """Reject whole colored broadcast banners before considering white badge lettering."""
    a = np.asarray(row.convert('RGB'))
    h, w = a.shape[:2]
    if h < 8 or w < 5*h:
        return
    r, g, b = a[h//5:4*h//5:2, ::4].astype(np.int16).transpose(2, 0, 1)
    banner = ((r > 140) & (r-g > 23) & (b-g > 5)) | ((r > 150) & (g > 120) & (g-b > 60))
    if banner.mean() > .27:
        return
    # Vote on the dominant bright glyph color near the start of the line.
    head = a[h//9:h-h//9, :min(w, 14*h):2]
    # Dim violet text may have no component above 232. Avoid collecting
    # arbitrary midtones in the moving game background.
    r0, g0, b0 = head.astype(np.int16).transpose(2, 0, 1)
    violet = (b0 >= 194) & (b0 >= r0) & (r0 > g0+10) & (b0 > g0+45)
    orange = (r0 >= 194) & (r0 > g0+28) & (g0 > b0+32)
    pixels = head[(head.max(axis=2) >= 232) | violet | orange]
    if len(pixels) < h:
        return
    colors = pixels.astype(np.uint32) @ np.array([65536, 256, 1], dtype=np.uint32)
    vals, counts = np.unique(colors, return_counts=True)
    j = counts.argmax()
    if counts[j] < max(8, h*h*.026):
        return
    color = f'{vals[j]:06x}'
    target = rgb(color)
    if any(distance(target, rgb(n)) < 19 for n in NOTICES):
        return
    error = np.abs(a.astype(np.int16) - np.asarray(target, dtype=np.int16)).max(axis=2)
    mask = error <= 19
    # Ignore stray bright pixels beyond the end of a line.
    cols = np.flatnonzero(mask.sum(axis=0) >= max(2, h//10))
    if not len(cols) or cols[0] > h*2:
        return
    gaps = np.flatnonzero(np.diff(cols) > h*2)
    last = cols[gaps[0]] if len(gaps) else cols[-1]
    if last-cols[0] < h*1.1:
        return
    span = slice(max(0, cols[0]-1), last+2)
    mask = mask[:, span]
    rows = np.flatnonzero(mask.sum(axis=1) >= 2)
    if not len(rows) or not h*.35 <= rows[-1]-rows[0]+1 <= h*.98 or mask.mean() > .55:
        return
    glyphs = slice(rows[0], rows[-1]+1)
    alpha = np.clip(300 - 4*error[glyphs, span], 0, 255).astype(np.uint8)
    return Line(color, mask[glyphs].copy(), alpha)


def read_frame(image):
    boxes = locate(image)
    if not boxes:
        return None
    return [read_line(image.crop(box)) for box in boxes]


class History:
    def __init__(self):
        self.items = deque(maxlen=LIMIT)
        self.previous = []
        self.samples = {}

    @staticmethod
    def channel(color, colors):
        d, index = min((distance(rgb(color), rgb(c)), i) for i, c in enumerate(colors))
        if d <= 32:
            return index
        hint = palette_hint(rgb(color))
        if hint is not None and colors[hint] == DEFAULTS[hint]:
            return hint
        return None

    def refilter(self, colors, enabled):
        kept = deque(maxlen=LIMIT)
        for item in self.items:
            index = self.channel(item['color'], colors)
            if index is not None and enabled[index]:
                kept.append(dict(item, channel=index))
        self.items = kept

    def append(self, frame, colors, enabled):
        # Keep empty slots for filtered broadcasts so repeated messages can scroll.
        for size in range(min(len(self.previous), len(frame)), -1, -1):
            if all(a is b or (a is not None and a.matches(b))
                   for a, b in zip(self.previous[len(self.previous)-size:], frame[:size])):
                break
        self.previous = frame
        changed = False
        for line in frame[size:]:
            if line is None:
                continue
            index = self.channel(line.color, colors)
            uri = line.url()
            if line.color not in self.samples:
                if len(self.samples) >= 10:
                    self.samples.pop(next(iter(self.samples)))
                self.samples[line.color] = uri
                changed = True
            if index is not None and enabled[index]:
                self.items.append({'channel': index, 'url': uri, 'color': line.color})
                changed = True
        return changed


class ChatMirror(QObject):
    changed = Signal()
    received = Signal(int, object, object, str)

    def __init__(self, controller, root):
        super().__init__(controller.window)
        self.controller = controller
        self.path = root / 'chat-filter.json'
        self.colors = list(DEFAULTS)
        self.enabled = [i < 5 for i in range(len(CHANNELS))]
        self.history = History()
        self.stop = None
        self.serial = 0
        self.source = None
        self.status = '채팅 미러링'
        self.received.connect(self.accept)
        try:
            prefs = json.loads(self.path.read_text())
            colors, enabled = prefs['colors'], prefs['enabled']
            if (type(enabled) is list and type(colors) is list and len(colors) == len(enabled) == len(CHANNELS)
                    and all(type(v) is bool for v in enabled)
                    and all(isinstance(v, str) and len(v) == 6 and len(rgb(v)) == 3 for v in colors)):
                self.enabled, self.colors = enabled, colors
        except (KeyError, ValueError, OSError, TypeError):
            pass

    @Property('QVariantMap', notify=changed)
    def state(self):
        unknown = any(self.history.channel(k, self.colors) is None for k in self.history.samples)
        return dict(active=self.stop is not None, status=self.status, colors=self.colors, names=list(CHANNELS), unknown=unknown,
                    enabled=self.enabled, lines=list(self.history.items),
                    samples=[dict(color=k, url=v) for k, v in reversed(self.history.samples.items())])

    @Slot(int, str)
    def configure(self, index, color):
        if index == -1 and not color:
            self.colors = list(DEFAULTS)
            self.enabled = [i < 5 for i in range(len(CHANNELS))]
        elif not 0 <= index < len(CHANNELS):
            return
        elif not color:
            self.enabled[index] = not self.enabled[index]
        elif color in self.history.samples:
            if color in self.colors:
                self.colors[self.colors.index(color)] = self.colors[index]
            self.colors[index] = color
            self.enabled[index] = True
        else:
            return
        from records_backup import atomic_write_json
        try:
            atomic_write_json(self.path, dict(colors=self.colors, enabled=self.enabled))
        except OSError:
            self.status = '설정 저장 실패'
        self.history.refilter(self.colors, self.enabled)
        if color and index >= 0 and self.enabled[index] and not any(item['color'] == color for item in self.history.items):
            self.history.items.append(dict(channel=index, color=color, url=self.history.samples[color]))
        self.changed.emit()

    @Slot()
    def clear(self):
        self.history.items.clear()
        self.history.samples.clear()
        self.changed.emit()

    @Slot()
    def toggle(self):
        if self.stop is not None:
            self.close()
            return
        if not self.controller.check_permission():
            self.status = '화면 기록 권한 필요'
            self.changed.emit()
            return
        self.stop = threading.Event()
        self.serial += 1
        self.status = '채팅창 찾는 중'
        self.changed.emit()
        threading.Thread(target=self.capture, args=(self.serial, self.stop), daemon=True, name='chat-reader').start()

    def close(self):
        self.serial += 1
        if self.stop:
            self.stop.set()
        self.stop = self.source = None
        self.status = '채팅 미러링'
        self.history = History()
        self.changed.emit()

    def capture(self, token, stop):
        client = roi = None
        try:
            while not stop.is_set():
                start = time.monotonic()
                try:
                    if client is None:
                        client = self.controller.capture_module().WindowCapture(**self.controller.CAPTURE_OPTIONS)
                    image = client.snapshot(roi=roi)
                    if roi is None:
                        w, h = image.info['content_points']
                        roi = dict(left=0, top=.70, width=.66, height=.30, reference_aspect=w/h)
                        image = image.crop((0, int(image.height*.70), round(image.width*.66), image.height))
                    frame = read_frame(image)
                    source = image.info.get('window_id')
                    message = '채팅' if frame is not None else '채팅창 찾는 중'
                    del image
                except Exception:
                    roi = frame = source = None
                    message = '게임 창 대기'
                if stop.is_set():
                    break
                try:
                    self.received.emit(token, source, frame, message)
                except RuntimeError:  # Qt owner was destroyed during capture.
                    return
                stop.wait(max(.04, (.30 if frame is not None else 1.5) - (time.monotonic()-start)))
        finally:
            if hasattr(client, 'close'):
                client.close()

    @Slot(int, object, object, str)
    def accept(self, token, source, frame, message):
        if token != self.serial or self.stop is None:
            return
        dirty = self.status != message
        self.status = message
        if source is not None and self.source != source:
            self.history = History()
            self.source = source
            dirty = True
        if frame is not None:
            dirty |= self.history.append(frame, self.colors, self.enabled)
        if dirty:
            self.changed.emit()
