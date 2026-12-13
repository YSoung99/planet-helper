"""Warn when any buff icon shows orange countdown digits (under one minute left).

The game draws minutes in pale blue and seconds in an orange-to-red gradient on each icon, so the
warning needs no icon templates: it only looks at the digit colour of every cell in the icon row.
"""
SCAN_INTERVAL = 2.0
NAME_TTL = 120.0
STALE_AFTER = 10.0   # hide the chip when scans stop (window gone, measurement stopped)
MAX_SLOTS = 8

# Icon row geometry as fractions of the game window height (measured on 2648x1374 captures).
PITCH = 77.75 / 1374
SIZE = 77 / 1374
TOP = 210 / 1374
RIGHT_MARGIN = 6 / 1374
SEARCH = 4 / 1374       # +/- shift tried when locating the row
BORDER_MIN = .30        # share of dark outline pixels that marks a cell as an icon
INNER_STD_MIN = 15.0    # uniform dark game background lacks icon detail

# Digit area inside a cell (fractions of the icon): lower-left, where the countdown is drawn.
DIGIT_BOX = (.04, .50, .80, .96)
# OpenCV 8-bit HSV (H 0-255 covers 360 degrees): orange/red/yellow digits (about 6-56 degrees).
ORANGE_HUE = (4, 40)
ORANGE_MIN_SAT = 150
ORANGE_MIN_VAL = 175
ORANGE_MIN_SHARE = .008   # real digits >= 1.0% of the cell, golden icon art <= 0.55%
ORANGE_MAX_SHARE = .075   # solid orange background/icon art exceeds digit stroke coverage

SECONDS, NONE, EMPTY = 'seconds', 'none', 'empty'


def _cell_box(height, width, slot, dx=0, dy=0):
    size = round(SIZE * height)
    pitch = PITCH * height
    right = width - round(RIGHT_MARGIN * height) + dx - slot * pitch
    x0 = round(right - size)
    y0 = round(TOP * height) + dy
    return x0, y0, size


def classify_cell(hsv_cell):
    """SECONDS when the digit area holds orange/red digit pixels, else NONE."""
    h, w = hsv_cell.shape[:2]
    left, top, right, bottom = DIGIT_BOX
    area = hsv_cell[round(h * top):round(h * bottom), round(w * left):round(w * right)]
    hue, sat, val = area[..., 0], area[..., 1], area[..., 2]
    orange = (hue >= ORANGE_HUE[0]) & (hue <= ORANGE_HUE[1]) & (sat >= ORANGE_MIN_SAT) & (val >= ORANGE_MIN_VAL)
    share = float(orange.sum()) / (h * w)
    return SECONDS if ORANGE_MIN_SHARE <= share <= ORANGE_MAX_SHARE else NONE


def slot_at(center_x, width, height):
    """Index (from the right) of the icon cell that contains window x-coordinate center_x."""
    return int((width - round(RIGHT_MARGIN * height) - center_x) // (PITCH * height))


def scan(frame):
    """Classify every icon cell of the top-right row, from the rightmost cell leftwards.

    Returns a list of (state, x0) with state SECONDS / NONE / EMPTY (no icon outline in that slot)."""
    import cv2
    import numpy as np

    width, height = frame.size
    region_x = max(0, width - round((MAX_SLOTS * PITCH + .02) * height))
    region_y = max(0, round((TOP - .02) * height))
    region_h = round((SIZE + .04) * height)
    crop = frame.crop((region_x, region_y, width, min(height, region_y + region_h)))
    if crop.mode != 'RGB':
        crop = crop.convert('RGB')
    rgb = np.asarray(crop)
    # In OpenCV RGB2HSV_FULL, V is identically max(R, G, B); compute full HSV only on icon digit boxes.
    v = np.maximum(np.maximum(rgb[..., 0], rgb[..., 1]), rgb[..., 2])
    integral = cv2.integral((v < 90).astype(np.uint8))
    ch, cw = v.shape
    size = round(SIZE * height)
    ring = max(2, size // 24)
    pitch = PITCH * height
    right_origin = width - round(RIGHT_MARGIN * height)
    y_origin = round(TOP * height)
    reach = max(1, round(SEARCH * height))

    def rect_sum(y0, x0, y1, x1):
        return integral[y1, x1] - integral[y0, x1] - integral[y1, x0] + integral[y0, x0]

    dys = np.arange(-reach, reach + 1, dtype=np.int32)
    dxs = np.arange(-reach, reach + 1, dtype=np.int32)
    yy, xx = np.meshgrid(y_origin - region_y + dys, dxs, indexing='ij')
    inv_edge = 0.25 / (ring * size)
    scores = np.zeros(yy.shape, dtype=np.float64)
    for slot in range(3):
        x0_base = round(right_origin - slot * pitch - size) - region_x
        x0 = x0_base + xx
        y0 = yy
        valid = (x0 >= 0) & (y0 >= 0) & (x0 + size <= cw) & (y0 + size <= ch)
        if not np.any(valid):
            continue
        vx0 = np.where(valid, x0, 0)
        vy0 = np.where(valid, y0, 0)
        edge_sum = (
            rect_sum(vy0, vx0, vy0 + ring, vx0 + size)
            + rect_sum(vy0 + size - ring, vx0, vy0 + size, vx0 + size)
            + rect_sum(vy0, vx0, vy0 + size, vx0 + ring)
            + rect_sum(vy0, vx0 + size - ring, vy0 + size, vx0 + size)
        )
        scores += np.where(valid, edge_sum * inv_edge, 0.0)
    # Match original row-major (dy, dx) strict '>' tie-breaking with argmax.
    best_idx = int(np.argmax(scores))
    bdx = int(dxs[best_idx % len(dxs)])
    bdy = int(dys[best_idx // len(dxs)])

    slots = []
    inset = max(2, size // 12)
    left_f, top_f, right_f, bottom_f = DIGIT_BOX
    dy0, dy1 = round(size * top_f), round(size * bottom_f)
    dx0, dx1 = round(size * left_f), round(size * right_f)
    cell_area = float(size * size)
    for slot in range(MAX_SLOTS):
        x0_win, y0_win, _ = _cell_box(height, width, slot, bdx, bdy)
        bx, by = x0_win - region_x, y0_win - region_y
        if bx < 0 or by < 0 or bx + size > cw or by + size > ch:
            slots.append((EMPTY, x0_win))
            continue
        border = (
            int(rect_sum(by, bx, by + ring, bx + size))
            + int(rect_sum(by + size - ring, bx, by + size, bx + size))
            + int(rect_sum(by, bx, by + size, bx + ring))
            + int(rect_sum(by, bx + size - ring, by + size, bx + size))
        ) * inv_edge
        if border < BORDER_MIN:
            slots.append((EMPTY, x0_win))
            continue
        inner = v[by + inset:by + size - inset, bx + inset:bx + size - inset]
        if inner.size == 0 or float(inner.std()) < INNER_STD_MIN:
            slots.append((EMPTY, x0_win))
            continue
        digit_rgb = rgb[by + dy0:by + dy1, bx + dx0:bx + dx1]
        hsv = cv2.cvtColor(digit_rgb, cv2.COLOR_RGB2HSV_FULL)
        hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        orange = (hue >= ORANGE_HUE[0]) & (hue <= ORANGE_HUE[1]) & (sat >= ORANGE_MIN_SAT) & (val >= ORANGE_MIN_VAL)
        share = float(orange.sum()) / cell_area
        state = SECONDS if ORANGE_MIN_SHARE <= share <= ORANGE_MAX_SHARE else NONE
        slots.append((state, x0_win))
    return slots


class ExpiryWatch:
    """Turns scans into one alert per expiry event; the icon order changes on recasts, so only counts are compared."""

    def __init__(self):
        self.previous = 0
        self.level = 0          # orange cells already announced
        self.stamp = None       # time of the last scan
        self.names = []
        self.cells = []
        self.recent = {}        # kind -> (slot, stamp) of the last bright icon match

    def note_match(self, kind, slot, stamp):
        self.recent[kind] = (slot, stamp)

    def update(self, slots, stamp):
        """slots: scan() result. Returns True when a new warning just fired."""
        cells = [index for index, (state, _) in enumerate(slots) if state == SECONDS]
        count = len(cells)
        confirmed = min(self.previous, count)
        fired = False
        if confirmed > self.level:
            self.level = confirmed
            fired = True
        elif self.previous == 0 and count == 0:
            self.level = 0
        else:
            self.level = min(self.level, max(self.previous, count))
        self.previous = count
        self.stamp = stamp
        self.cells = cells
        if self.level:
            from exp_buffs import LABELS
            self.names = [LABELS[kind] for kind, (slot, seen) in self.recent.items()
                          if slot in cells and stamp - seen <= NAME_TTL]
        else:
            self.names = []
        return fired

    @property
    def active(self):
        return self.level > 0

    def text(self, now):
        if not self.active or self.stamp is None or now - self.stamp > STALE_AFTER:
            return ''
        if self.names:
            return f'⏳ {" · ".join(self.names)} 1분 미만'
        return '⏳ 버프 1분 미만'
