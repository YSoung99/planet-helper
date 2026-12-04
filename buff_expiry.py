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

# Digit area inside a cell (fractions of the icon): lower-left, where the countdown is drawn.
DIGIT_BOX = (.04, .50, .80, .96)
# OpenCV 8-bit HSV (H 0-255 covers 360 degrees): orange/red/yellow digits (about 6-56 degrees).
ORANGE_HUE = (4, 40)
ORANGE_MIN_SAT = 150
ORANGE_MIN_VAL = 175
ORANGE_MIN_SHARE = .008   # real digits >= 1.0% of the cell, golden icon art <= 0.55%

SECONDS, NONE, EMPTY = 'seconds', 'none', 'empty'


def _cell_box(height, width, slot, dx=0, dy=0):
    size = round(SIZE * height)
    pitch = PITCH * height
    right = width - round(RIGHT_MARGIN * height) + dx - slot * pitch
    x0 = round(right - size)
    y0 = round(TOP * height) + dy
    return x0, y0, size


def _dark_border(hsv_value, box):
    x0, y0, size = box
    h, w = hsv_value.shape
    if x0 < 0 or y0 < 0 or x0 + size > w or y0 + size > h:
        return 0.0
    cell = hsv_value[y0:y0 + size, x0:x0 + size]
    ring = max(2, size // 24)
    edges = [cell[:ring], cell[-ring:], cell[:, :ring], cell[:, -ring:]]
    return sum(float((edge < 90).mean()) for edge in edges) / 4


def classify_cell(hsv_cell):
    """SECONDS when the digit area holds orange/red digit pixels, else NONE."""
    h, w = hsv_cell.shape[:2]
    left, top, right, bottom = DIGIT_BOX
    area = hsv_cell[round(h * top):round(h * bottom), round(w * left):round(w * right)]
    hue, sat, val = area[..., 0], area[..., 1], area[..., 2]
    orange = (hue >= ORANGE_HUE[0]) & (hue <= ORANGE_HUE[1]) & (sat >= ORANGE_MIN_SAT) & (val >= ORANGE_MIN_VAL)
    return SECONDS if orange.sum() >= ORANGE_MIN_SHARE * h * w else NONE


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
    hsv = cv2.cvtColor(np.asarray(crop), cv2.COLOR_RGB2HSV_FULL)
    # Boxes are computed in window coordinates, then shifted into the crop.
    shift_x, shift_y = region_x, region_y
    reach = max(1, round(SEARCH * height))
    best, best_score = (0, 0), -1.0
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            score = 0.0
            for slot in range(3):
                x0, y0, size = _cell_box(height, width, slot, dx, dy)
                score += _dark_border(hsv[..., 2], (x0 - shift_x, y0 - shift_y, size))
            if score > best_score:
                best, best_score = (dx, dy), score
    slots = []
    for slot in range(MAX_SLOTS):
        x0, y0, size = _cell_box(height, width, slot, *best)
        box = (x0 - shift_x, y0 - shift_y, size)
        if _dark_border(hsv[..., 2], box) < BORDER_MIN:
            slots.append((EMPTY, x0))
            continue
        cell = hsv[box[1]:box[1] + size, box[0]:box[0] + size]
        slots.append((classify_cell(cell), x0))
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
