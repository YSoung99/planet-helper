"""Local, in-memory chat strips from the game's lower-left corner."""
import base64
from colorsys import rgb_to_hsv
from collections import deque
from dataclasses import dataclass
from io import BytesIO
import json
import threading
import time

import cv2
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


_NOTICE_RGB = tuple(tuple(bytes.fromhex(n)) for n in NOTICES)
_ALPHA_LUT = np.clip(300 - 4 * np.arange(256, dtype=np.int16), 0, 255).astype(np.uint8)


def _rgb_array(image):
    if isinstance(image, np.ndarray):
        return image
    return np.asarray(image if image.mode == 'RGB' else image.convert('RGB'))


def _find_input_box(arr, y_start, h, w):
    strip = arr[y_start:, w//4:w//2:4]
    white_mask = cv2.inRange(strip, (220, 220, 220), (255, 255, 255))
    col_sums = cv2.reduce(white_mask, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S).ravel()
    white = col_sums > (255 * 0.78 * strip.shape[1])
    # Preserve exact > .78 boundary when strip.shape[1] divides cleanly, or verify:
    edges = np.flatnonzero(np.diff(white, prepend=False, append=False))
    for start, end in reversed(edges.reshape(-1, 2)):
        abs_start = y_start + int(start)
        abs_end = y_start + int(end)
        dist = h - abs_start
        if not .22 * dist <= abs_end - abs_start <= .49 * dist or dist < 36:
            continue
        # New blue recipient button and old gray button have different row pitches.
        button = arr[abs_start:abs_end, int(dist*.08):int(dist*.97)]
        b_btn = button[:, :, 2]
        r_btn = button[:, :, 0]
        blue = ((b_btn > 35) & (r_btn < b_btn - 35)).mean() > .22
        pitch = dist * (.237 if blue else .268)
        bottom = abs_start - (.33 if blue else .475)*pitch
        if bottom < 3*pitch:
            continue
        return [(0, round(bottom-i*pitch), min(w, round((36.3 if blue else 33.5)*pitch)), round(bottom-(i-1)*pitch))
                for i in (3, 2, 1)]
    return None


def locate(image):
    """Find the white input field and scale. Positions are relative to the bottom edge."""
    arr = _rgb_array(image)
    h, w = arr.shape[:2]
    if w < 140 or h < 75:
        return
    # Sample inside the editable portion, away from the recipient and scrollbar.
    # Input box is normally in the lower portion of the ROI; check there first.
    if h >= 160:
        found = _find_input_box(arr, h // 2, h, w)
        if found is not None:
            return found
    return _find_input_box(arr, 0, h, w)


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


def _dilate1(mask):
    v = mask.copy()
    v[1:] |= mask[:-1]
    v[:-1] |= mask[1:]
    out = v.copy()
    out[:, 1:] |= v[:, :-1]
    out[:, :-1] |= v[:, 1:]
    return out


@dataclass(eq=False)
class Line:
    color: str
    ink: np.ndarray
    alpha: np.ndarray | None = None

    def _count(self):
        cnt = getattr(self, '_cnt', None)
        if cnt is None:
            cnt = int(np.count_nonzero(self.ink))
            self._cnt = cnt
        return cnt

    def _dilated(self):
        dil = getattr(self, '_dil', None)
        if dil is None:
            dil = _dilate1(self.ink)
            self._dil = dil
        return dil

    def matches(self, other):
        if not other or distance(rgb(self.color), rgb(other.color)) > 20:
            return False
        # Align moving rows by integer translation instead of resizing, so a 1-2px
        # crop jitter at the text edge never shifts the whole line out of phase.
        a, b = self.ink, other.ink
        ha, wa = a.shape
        hb, wb = b.shape
        min_h = min(ha, hb)
        if abs(ha - hb) > max(3, min_h // 5) or abs(wa - wb) > max(4, min_h // 3):
            return False
        if a.shape == b.shape and np.array_equal(a, b):
            return True
        cnt_a = self._count()
        cnt_b = other._count()
        total = cnt_a + cnt_b
        if total == 0:
            return True
        dy_lo = max(-3, min(0, ha - hb) - 1)
        dy_hi = min(3, max(0, ha - hb) + 1)
        dx_lo = max(-6, min(0, wa - wb) - 2)
        dx_hi = min(6, max(0, wa - wb) + 2)
        # Try likely edge-crop offsets first before scanning the small window.
        priority = []
        for dy in (0, ha - hb):
            for dx in (0, wa - wb):
                if dy_lo <= dy <= dy_hi and dx_lo <= dx <= dx_hi and (dy, dx) not in priority:
                    priority.append((dy, dx))
        shifts = priority + [
            (dy, dx)
            for dy in range(dy_lo, dy_hi + 1)
            for dx in range(dx_lo, dx_hi + 1)
            if (dy, dx) not in priority
        ]
        candidates = []
        for dy, dx in shifts:
            y0a, y0b = max(0, dy), max(0, -dy)
            x0a, x0b = max(0, dx), max(0, -dx)
            h = min(ha - y0a, hb - y0b)
            w = min(wa - x0a, wb - x0b)
            if h <= 0 or w <= 0:
                continue
            inter = int(np.count_nonzero(a[y0a:y0a+h, x0a:x0a+w] & b[y0b:y0b+h, x0b:x0b+w]))
            strict_err = 1.0 - inter / max(1, total - inter)
            if strict_err <= .16:
                return True
            if strict_err <= .28:
                candidates.append((strict_err, dy, dx, y0a, y0b, x0a, x0b, h, w))
        if not candidates:
            return False
        da, db = self._dilated(), other._dilated()
        for _, _, _, y0a, y0b, x0a, x0b, h, w in sorted(candidates)[:6]:
            pa = a[y0a:y0a+h, x0a:x0a+w]
            pb = b[y0b:y0b+h, x0b:x0b+w]
            cov_a = int(np.count_nonzero(pa & db[y0b:y0b+h, x0b:x0b+w]))
            cov_b = int(np.count_nonzero(pb & da[y0a:y0a+h, x0a:x0a+w]))
            if ((cnt_a - cov_a) + (cnt_b - cov_b)) / total <= .03:
                return True
        return False

    def url(self):
        img = Image.new('RGB', (self.ink.shape[1]+6, self.ink.shape[0]+6), '#101419')
        img.paste(rgb(self.color), (3, 3, img.width-3, img.height-3), Image.fromarray(self.ink if self.alpha is None else self.alpha))
        data = BytesIO()
        img.save(data, format='PNG', compress_level=1)
        return 'data:image/png;base64,' + base64.b64encode(data.getvalue()).decode('ascii')


def read_line(row):
    """Reject whole colored broadcast banners before considering white badge lettering."""
    a = _rgb_array(row)
    h, w = a.shape[:2]
    if h < 8 or w < 5*h:
        return
    sub = a[h//5:4*h//5:2, ::4]
    r = sub[:, :, 0]
    if np.count_nonzero(r > 140) > .27 * r.size:
        g, b = sub[:, :, 1], sub[:, :, 2]
        banner = ((r > 140) & (g < r - 23) & (b > 5) & (g < b - 5)) | ((r > 150) & (g > 120) & (b < g - 60))
        if banner.mean() > .27:
            return
    # Vote on the dominant bright glyph color near the start of the line.
    head = a[h//9:h-h//9, :min(w, 14*h):2]
    # Dim violet text may have no component above 232. Avoid collecting
    # arbitrary midtones in the moving game background.
    r0, g0, b0 = head[:, :, 0], head[:, :, 1], head[:, :, 2]
    cands = (r0 >= 194) | (g0 >= 232) | (b0 >= 194)
    px = head[cands]
    if len(px) < h:
        return
    pr, pg, pb = px[:, 0], px[:, 1], px[:, 2]
    keep = (
        (pr >= 232) | (pg >= 232) | (pb >= 232)
        | ((pb >= 194) & (pb >= pr) & (pr > 10) & (pg < pr - 10) & (pg < pb - 45))
        | ((pr >= 194) & (pg < pr - 28) & (pg > 32) & (pb < pg - 32))
    )
    pixels = px[keep]
    if len(pixels) < h:
        return
    colors = (pixels[:, 0].astype(np.uint32) << 16) | (pixels[:, 1].astype(np.uint32) << 8) | pixels[:, 2]
    vals, counts = np.unique(colors, return_counts=True)
    j = counts.argmax()
    if counts[j] < max(8, h*h*.026):
        return
    val = int(vals[j])
    color = f'{val:06x}'
    tr, tg, tb = (val >> 16) & 255, (val >> 8) & 255, val & 255
    for nr, ng, nb in _NOTICE_RGB:
        if max(abs(tr - nr), abs(tg - ng), abs(tb - nb)) < 19:
            return
    mask_u8 = cv2.inRange(
        a,
        (max(0, tr - 19), max(0, tg - 19), max(0, tb - 19)),
        (min(255, tr + 19), min(255, tg + 19), min(255, tb + 19)),
    )
    # Ignore stray bright pixels beyond the end of a line.
    col_sums = cv2.reduce(mask_u8, 0, cv2.REDUCE_SUM, dtype=cv2.CV_32S).ravel()
    cols = np.flatnonzero(col_sums >= 255 * max(2, h // 10))
    if not len(cols) or cols[0] > h*2:
        return
    gaps = np.flatnonzero(np.diff(cols) > h*2)
    last = cols[gaps[0]] if len(gaps) else cols[-1]
    if last-cols[0] < h*1.1:
        return
    span = slice(max(0, cols[0]-1), last+2)
    mask_span = mask_u8[:, span]
    row_sums = cv2.reduce(mask_span, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S).ravel()
    rows = np.flatnonzero(row_sums >= 510)
    if not len(rows) or not h*.35 <= rows[-1]-rows[0]+1 <= h*.98:
        return
    if int(row_sums.sum()) > 255 * 0.55 * mask_span.size:
        return
    glyphs = slice(rows[0], rows[-1]+1)
    diff = cv2.absdiff(a[glyphs, span], np.array((tr, tg, tb), dtype=np.uint8))
    error = np.maximum(np.maximum(diff[:, :, 0], diff[:, :, 1]), diff[:, :, 2])
    alpha = _ALPHA_LUT[error]
    return Line(color, (mask_span[glyphs] > 0).copy(), alpha)


def read_frame(image):
    arr = _rgb_array(image)
    boxes = locate(arr)
    if not boxes:
        return None
    return [read_line(arr[y0:y1, x0:x1]) for x0, y0, x1, y1 in boxes]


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
        # Priority order (verified by exhaustive 3-slot model checking):
        # 1. Exact overlap with at least one matching non-None anchor.
        # 2. Occlusion-tolerant overlap with at least one matching non-None anchor.
        # 3. Pure-None exact overlap (e.g. broadcast flood [None]*3 -> [None, None, line]).
        # 4. No overlap (size = 0).
        prev = self.previous
        limit = min(len(prev), len(frame))
        matched = False
        next_prev = list(frame)
        new_lines = list(frame)
        for size in range(limit, 0, -1):
            pairs = list(zip(prev[len(prev)-size:], frame[:size]))
            if (any(a is not None and b is not None for a, b in pairs)
                    and all((a is None and b is None) or (a is not None and a.matches(b)) for a, b in pairs)):
                matched = True
                new_lines = list(frame[size:])
                break
        if not matched:
            for size in range(limit, 0, -1):
                pairs = list(zip(prev[len(prev)-size:], frame[:size]))
                anchors = 0
                ok = True
                for a, b in pairs:
                    if a is not None and b is not None:
                        if not a.matches(b):
                            ok = False
                            break
                        anchors += 1
                if ok and anchors > 0:
                    matched = True
                    next_prev = [b if b is not None else a for a, b in pairs] + list(frame[size:])
                    # Preserve newly uncovered rows without duplicating rows already in prev.
                    if size < len(frame):
                        uncovered = [b for a, b in pairs if a is None and b is not None]
                        new_lines = uncovered + list(frame[size:])
                    else:
                        new_lines = [pairs[-1][1]] if pairs[-1][0] is None and pairs[-1][1] is not None else []
                    break
        if not matched:
            for size in range(limit, 0, -1):
                pairs = list(zip(prev[len(prev)-size:], frame[:size]))
                if all(a is None and b is None for a, b in pairs):
                    matched = True
                    new_lines = list(frame[size:])
                    break
        self.previous = next_prev
        changed = False
        for line in new_lines:
            if line is None:
                continue
            index = self.channel(line.color, colors)
            uri = line.url()
            if not any(distance(rgb(line.color), rgb(known)) <= 16 for known in self.samples):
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
        last_sig = last_frame = last_source = None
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
                    source = image.info.get('window_id')
                    arr = _rgb_array(image)
                    # Stationary chat fast-path: skip full locate+read_line when the cropped pixels are unchanged.
                    sig = (arr.shape, arr[::4, ::8].tobytes())
                    if source == last_source and last_sig is not None and sig == last_sig and last_frame is not None:
                        frame = last_frame
                    else:
                        frame = read_frame(arr)
                        last_sig, last_frame, last_source = sig, frame, source
                    message = '채팅' if frame is not None else '채팅창 찾는 중'
                    del image, arr
                except Exception:
                    roi = frame = source = None
                    last_sig = last_frame = last_source = None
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
