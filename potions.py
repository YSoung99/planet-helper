"""Track quickslot potion / consumable usage with zero setup.

The bottom-right quickslot bar is a 2x4 grid of cells. ``locate_grid`` finds that grid from the black
cell outlines (any window size), ``Reader.scan`` reads the count strip of every cell and treats a cell
with a readable count as a potion candidate. Each candidate is identified by a perceptual signature of
its icon art (hotkey label and count digits masked out), so moving the potion to another hotkey keeps
the same identity. A candidate becomes a consumed potion once its count drops while measuring.

Optional name / unit-cost overrides are stored as slots carrying that signature (``sig``). Slots made
by the old manual region flow (icon template file + ROI) are migrated onto a signature the first time
their icon is found on the bar, so nothing the user configured is lost.
"""
from collections import OrderedDict, deque
from functools import lru_cache
from base64 import b64encode
import hashlib
from io import BytesIO
import math
import re
import threading
import time
from pathlib import Path

COUNT_RE = re.compile(r'\d{1,5}')
MIN_SCORE = 0.80
AUTO_MIN_SCORE = 0.90  # auto discovery reads art-heavy strips, so demand a clearly confident read
ICON_MATCH_THRESHOLD = 0.78
MAX_COUNT = 99_999
MAX_SLOTS = 8
CONFIRMATION_GAP = 12.0
LARGE_DROP_THRESHOLD = 50
SCAN_INTERVAL = 2.0
_CELL_CACHE_MAX = 8
GRID_ROWS, GRID_COLS = 2, 4
GRID_MIN_SCORE = 0.30
GRID_KEEP_RATIO = 0.75
GRID_RETRY_SECONDS = 10.0
MIGRATE_MIN_SCORE = 0.55
MIGRATE_MIN_MARGIN = 0.05
SIG_RE = re.compile(r'^[0-9a-f]{46}$')
# Bottom-right quickslot search region (normalized x0, y0, x1, y1).
QUICKSLOT_SEARCH = (0.68, 0.72, 1.0, 1.0)
ICON_FILE_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}\.png$')

_rec_engine = None
_rec_checked = False
_rec_lock = threading.Lock()
_dilate_kernel_3x3 = None
ROLLBACK_WINDOW = 30.0
# Depletion forecast: wait for a stable usage rate, then warn when a slot runs low.
ETA_MIN_USED = 5
ETA_MIN_SECONDS = 120.0
LOW_SUPPLY_MINUTES = 10


def _get_rec_engine():
    """Return (OCR engine, lock) reusing tracker's shared engine on BOTH Linux (NativeOcr) and macOS (TwoTierOcr).

    Sharing the already-loaded PP-OCRv6_rec_medium engine eliminates a second ~100MB ONNX session
    on both platforms while preserving full accuracy via 2px border trimming & matched upscaling.
    """
    global _rec_engine, _rec_checked
    import tracker
    shared = tracker.shared_ocr_engine()
    if shared is not None:
        if hasattr(shared, 'read_exp'):
            return shared, getattr(shared, 'lock', tracker._shared_ocr_lock)
        if hasattr(shared, 'medium') and hasattr(shared, 'medium_lock'):
            return shared.medium, shared.medium_lock
        return shared, tracker._shared_ocr_lock
    if _rec_checked:
        return _rec_engine, _rec_lock
    with _rec_lock:
        if not _rec_checked:
            model = tracker.RESOURCES / 'models' / 'PP-OCRv6_rec_medium.onnx'
            if not model.is_file():
                _rec_checked = True
                return None, _rec_lock
            try:
                import logging
                from rapidocr import RapidOCR, ModelType
                tracker.configure_rapidocr_sessions()
                engine = RapidOCR(params={
                    'Global.use_det': False, 'Global.use_cls': False, 'Global.log_level': 'error',
                    'Rec.model_type': ModelType.MEDIUM, 'Rec.model_path': str(model),
                    'EngineConfig.onnxruntime.enable_cpu_mem_arena': False,
                    'EngineConfig.onnxruntime.intra_op_num_threads': 1,
                    'EngineConfig.onnxruntime.inter_op_num_threads': 1,
                })
                logging.getLogger('RapidOCR').setLevel(logging.ERROR)
                _rec_engine = engine
                _rec_checked = True
            except Exception:
                return None, _rec_lock
        return _rec_engine, _rec_lock


def icon_dir(base=None):
    import tracker
    return Path(base or tracker.BASE) / 'records' / 'potion-icons'


def icon_path(filename, base=None):
    return icon_dir(base) / filename


def save_icon(image, base=None):
    """Save a cropped potion slot RGB image as PNG and return its filename."""
    folder = icon_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    name = f'potion-{time.time_ns()}.png'
    image.convert('RGB').save(folder / name)
    return name


def delete_icon(filename, base=None):
    if filename and ICON_FILE_RE.fullmatch(str(filename)):
        try:
            icon_path(filename, base).unlink(missing_ok=True)
        except OSError:
            pass


def valid_slot(entry):
    """Validate one persisted potion slot dict (supports icon-based and/or ROI-based slots)."""
    from window_capture import saved_roi

    if not isinstance(entry, dict):
        return False
    name = entry.get('name')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 24:
        return False
    cost = entry.get('unit_cost', 0)
    if isinstance(cost, bool) or not isinstance(cost, int) or not (0 <= cost <= 10**9):
        return False
    icon = entry.get('icon')
    has_icon = isinstance(icon, str) and bool(ICON_FILE_RE.fullmatch(icon))
    has_roi = saved_roi(entry.get('roi')) is not None
    sig = entry.get('sig')
    has_sig = isinstance(sig, str) and bool(SIG_RE.fullmatch(sig))
    if not (has_icon or has_roi or has_sig):
        return False
    ref_h = entry.get('reference_height')
    if ref_h is not None and (isinstance(ref_h, bool) or not isinstance(ref_h, (int, float)) or not (100 <= ref_h <= 10000)):
        return False
    return True


def clean_slots(entries):
    """Return a sanitized list of valid potion slot dicts."""
    from window_capture import saved_roi
    if not isinstance(entries, list):
        return []
    result = []
    for entry in entries[:MAX_SLOTS]:
        if valid_slot(entry):
            cleaned = {
                'name': ' '.join(entry['name'].split())[:24],
                'unit_cost': int(entry.get('unit_cost', 0)),
            }
            if isinstance(entry.get('icon'), str) and ICON_FILE_RE.fullmatch(entry['icon']):
                cleaned['icon'] = entry['icon']
            if isinstance(entry.get('sig'), str) and SIG_RE.fullmatch(entry['sig']):
                cleaned['sig'] = entry['sig']
            if entry.get('reference_height') is not None:
                cleaned['reference_height'] = int(round(entry['reference_height']))
            if (roi := saved_roi(entry.get('roi'))) is not None:
                cleaned['roi'] = roi
            result.append(cleaned)
    return result


@lru_cache(maxsize=32)
def icon_mask(width, height):
    """3-channel mask keeping pure potion art while ignoring top-left hotkey text and bottom digits."""
    import cv2
    import numpy as np

    mask = np.full((height, width), 255, dtype=np.uint8)
    # Ignore top-left hotkey label (A, Del, Shift, Home, etc.)
    mask[:int(height * 0.38), :int(width * 0.65)] = 0
    # Ignore bottom count digits
    mask[int(height * 0.58):, :] = 0
    return cv2.merge([mask, mask, mask])


def _prepare_search(frame):
    """Crop and prepare the bottom-right quickslot search area once per frame."""
    import cv2
    import numpy as np
    fw, fh = frame.size
    sx0 = int(fw * QUICKSLOT_SEARCH[0])
    sy0 = int(fh * QUICKSLOT_SEARCH[1])
    search_pil = frame.crop((sx0, sy0, fw, fh))
    if search_pil.mode != 'RGB':
        search_pil = search_pil.convert('RGB')
    search_rgb = np.asarray(search_pil)
    search_gray = cv2.cvtColor(search_rgb, cv2.COLOR_RGB2GRAY)
    hw, hh = max(8, search_gray.shape[1] // 2), max(8, search_gray.shape[0] // 2)
    search_gray_half = cv2.resize(search_gray, (hw, hh), interpolation=cv2.INTER_AREA)
    digest = hashlib.blake2b(search_gray_half.tobytes(), digest_size=16).digest()
    return search_rgb, search_gray_half, sx0, sy0, digest


def find_icon(frame, template_rgb, *, reference_height=None, threshold=ICON_MATCH_THRESHOLD, _search=None):
    """Locate `template_rgb` inside the bottom-right quickslot area, ignoring hotkey text & digits.

    Uses 2x downscaled grayscale masked coarse search followed by full-resolution RGB masked
    refinement around the top candidate peaks for ~5x lower CPU cost with identical accuracy.
    Returns (x, y, w, h, score) in full-frame pixel coordinates, or None when not found.
    """
    import cv2
    import numpy as np
    from PIL import Image

    fw, fh = frame.size
    if _search is None:
        search, search_gray_half, sx0, sy0, _ = _prepare_search(frame)
    elif len(_search) == 5:
        search, search_gray_half, sx0, sy0, _ = _search
    else:
        search, sx0, sy0 = _search
        search_gray_half = None
    sh_s, sw_s = search.shape[:2]

    tw, th = template_rgb.size
    if reference_height and reference_height > 0:
        ratio = fh / float(reference_height)
        if abs(ratio - 1.0) >= 0.04:
            tw = max(12, round(tw * ratio))
            th = max(12, round(th * ratio))
            template_rgb = template_rgb.resize((tw, th), Image.Resampling.LANCZOS)
    if tw >= sw_s or th >= sh_s or tw < 10 or th < 10:
        return None
    tmpl = np.asarray(template_rgb if template_rgb.mode == 'RGB' else template_rgb.convert('RGB'))
    mask3 = icon_mask(tw, th)
    if tw >= 24 and th >= 24 and search_gray_half is not None:
        tmpl_gray = cv2.cvtColor(tmpl, cv2.COLOR_RGB2GRAY)
        if float(tmpl_gray.std()) >= 15.0:
            htw, hth = max(8, tw // 2), max(8, th // 2)
            if htw < search_gray_half.shape[1] and hth < search_gray_half.shape[0]:
                tmpl_half = cv2.resize(tmpl_gray, (htw, hth), interpolation=cv2.INTER_AREA)
                mask_half = cv2.resize(mask3[:, :, 0], (htw, hth), interpolation=cv2.INTER_NEAREST)
                coarse = cv2.matchTemplate(search_gray_half, tmpl_half, cv2.TM_CCOEFF_NORMED, mask=mask_half)
                coarse = np.nan_to_num(coarse, nan=-1.0, posinf=-1.0, neginf=-1.0)
                work = coarse.copy()
                best = None
                for _ in range(12):
                    _, cval, _, cloc = cv2.minMaxLoc(work)
                    if cval < 0.35:
                        break
                    cx, cy = cloc
                    y0s, y1s = max(0, cy - max(4, hth // 2)), min(work.shape[0], cy + max(4, hth // 2) + 1)
                    x0s, x1s = max(0, cx - max(4, htw // 2)), min(work.shape[1], cx + max(4, htw // 2) + 1)
                    work[y0s:y1s, x0s:x1s] = -1.0
                    rx0 = max(0, cx * 2 - 6)
                    ry0 = max(0, cy * 2 - 6)
                    rx1 = min(sw_s, cx * 2 + tw + 6)
                    ry1 = min(sh_s, cy * 2 + th + 6)
                    if rx1 - rx0 < tw or ry1 - ry0 < th:
                        continue
                    fine = cv2.matchTemplate(search[ry0:ry1, rx0:rx1], tmpl, cv2.TM_CCOEFF_NORMED, mask=mask3)
                    fine = np.nan_to_num(fine, nan=-1.0, posinf=-1.0, neginf=-1.0)
                    _, fval, _, floc = cv2.minMaxLoc(fine)
                    if best is None or fval > best[4]:
                        best = (sx0 + rx0 + floc[0], sy0 + ry0 + floc[1], tw, th, float(fval))
                if best is not None and best[4] >= threshold:
                    return best
    res = cv2.matchTemplate(search, tmpl, cv2.TM_CCOEFF_NORMED, mask=mask3)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, best_val, _, best_loc = cv2.minMaxLoc(res)
    if best_val < threshold:
        return None
    bx, by = best_loc
    return (sx0 + bx, sy0 + by, tw, th, float(best_val))


def _box_digit_strip(frame, box):
    """Crop the digit strip from a pixel box (x, y, w, h); trims square icon boxes to lower 48%."""
    x, y, w, h = box
    x = max(0, min(x, frame.width - 1))
    y = max(0, min(y, frame.height - 1))
    w = min(w, frame.width - x)
    h = min(h, frame.height - y)
    if w < 10 or h < 8:
        return None
    if h >= w * 0.65:
        top = y + round(h * 0.52)
        h = max(8, (y + h) - top)
        y = top
    crop = frame.crop((x, y, x + w, y + h))
    return crop if crop.mode == 'RGB' else crop.convert('RGB')


def crop_digit_strip(frame, roi):
    """Crop the digit region for one quickslot ROI (auto-trimming square icon crops to lower half)."""
    from window_capture import pixel_rect

    return _box_digit_strip(frame, pixel_rect(roi, frame.width, frame.height))


# ---- automatic quickslot discovery -------------------------------------------------------------

@lru_cache(maxsize=64)
def _grid_template(pitch):
    """Signed template of the 2x4 cells: dark just outside every cell edge (+), light just inside it (-).

    Returns (template, origin_offset, cell_w, cell_h); cells sit `pitch` px apart (cell ~0.9 of pitch).
    """
    import cv2
    import numpy as np

    cw, ch = int(round(pitch * 0.90)), int(round(pitch * 0.91))
    band = 2
    margin = band + 1
    width = int(round((GRID_COLS - 1) * pitch)) + cw + 2 * margin
    height = int(round((GRID_ROWS - 1) * pitch)) + ch + 2 * margin
    outside = np.zeros((height, width), np.float32)
    inside = np.zeros_like(outside)
    for row in range(GRID_ROWS):
        for col in range(GRID_COLS):
            x0, y0 = margin + int(round(col * pitch)), margin + int(round(row * pitch))
            cv2.rectangle(outside, (x0 - band, y0 - band), (x0 + cw - 1 + band, y0 + ch - 1 + band), 1, -1)
            cv2.rectangle(inside, (x0, y0), (x0 + cw - 1, y0 + ch - 1), 1, -1)
            cv2.rectangle(inside, (x0 + band, y0 + band), (x0 + cw - 1 - band, y0 + ch - 1 - band), 0, -1)
            cv2.rectangle(outside, (x0, y0), (x0 + cw - 1, y0 + ch - 1), 0, -1)
    template = outside / outside.sum() - inside / inside.sum()
    return template.astype(np.float32), margin, cw, ch


def _dark_mask(frame, box):
    import numpy as np
    x0, y0, x1, y1 = box
    gray = np.asarray(frame.crop((x0, y0, x1, y1)).convert('L'))
    return (gray <= 40).astype(np.float32)


@lru_cache(maxsize=64)
def _grid_sparse_ops(pitch):
    """2D Abel-summation corner table for O(1)-per-corner integral-image correlation."""
    import numpy as np

    template, _, _, _ = _grid_template(pitch)
    th, tw = template.shape
    pad = np.zeros((th + 2, tw + 2), dtype=np.float64)
    pad[1:th + 1, 1:tw + 1] = template
    coeff = pad[:-1, :-1] - pad[:-1, 1:] - pad[1:, :-1] + pad[1:, 1:]
    ys, xs = np.nonzero(np.abs(coeff) > 1e-12)
    return th, tw, tuple(zip(ys.tolist(), xs.tolist(), coeff[ys, xs].astype(np.float32).tolist()))


def locate_grid(frame):
    """Find the bottom-right 2x4 quickslot grid; returns (x, y, pitch, cell_w, cell_h, score) or None.

    The black outline around every cell is the anchor, so the search works for any window size and for
    bars that are not flush with the screen edge. Coarse search at half resolution uses sparse
    integral-image correlation restricted to the valid bottom-right region, then full-res refine.
    """
    import cv2
    import numpy as np

    fw, fh = frame.size
    ox, oy = int(fw * 0.5), int(fh * 0.68)
    dark = _dark_mask(frame, (ox, oy, fw, fh))
    step = 2
    small = cv2.resize(dark, None, fx=1 / step, fy=1 / step, interpolation=cv2.INTER_AREA)
    integral = cv2.integral(small).astype(np.float32)
    sh, sw = small.shape
    min_rx_px, min_by_px = fw * 0.80, fh * 0.93
    best = None
    for pitch in range(max(6, int(fh * 0.040) // step), int(fh * 0.075) // step + 1):
        th, tw, ops = _grid_sparse_ops(pitch)
        if th >= sh or tw >= sw:
            continue
        rh, rw = sh - th + 1, sw - tw + 1
        x_start = max(0, int(np.ceil((min_rx_px - ox) / step - tw)))
        y_start = max(0, int(np.ceil((min_by_px - oy) / step - th)))
        if x_start >= rw or y_start >= rh:
            continue
        vrh, vrw = rh - y_start, rw - x_start
        response = np.zeros((vrh, vrw), dtype=np.float32)
        for ry, rx, coeff in ops:
            response += coeff * integral[y_start + ry:y_start + ry + vrh, x_start + rx:x_start + rx + vrw]
        _, value, _, loc = cv2.minMaxLoc(response)
        if best is None or value > best[0]:
            best = (value, pitch, (loc[0] + x_start, loc[1] + y_start))
    if best is None or best[0] < GRID_MIN_SCORE:
        return None
    _, coarse_pitch, (lx, ly) = best
    margin = 6
    best = None
    for pitch in (coarse_pitch * step + delta / 2 for delta in range(-4, 5)):
        template, off, cw, ch = _grid_template(pitch)
        th, tw = template.shape
        x0, y0 = max(0, ox + lx * step - margin), max(0, oy + ly * step - margin)
        x1, y1 = min(fw, ox + lx * step + tw + margin), min(fh, oy + ly * step + th + margin)
        if x1 - x0 < tw or y1 - y0 < th:
            continue
        response = cv2.matchTemplate(
            dark[y0 - oy:y1 - oy, x0 - ox:x1 - ox] if x0 >= ox and y0 >= oy else _dark_mask(frame, (x0, y0, x1, y1)),
            template, cv2.TM_CCORR)
        _, value, _, loc = cv2.minMaxLoc(response)
        if best is None or value > best[0]:
            best = (value, pitch, x0 + loc[0] + off, y0 + loc[1] + off, cw, ch)
    if best is None or best[0] < GRID_MIN_SCORE:
        return None
    value, pitch, gx, gy, cw, ch = best
    return gx, gy, pitch, cw, ch, float(value)


def grid_score(frame, grid):
    """Outline score of a previously located grid on this frame (cheap re-check)."""
    import cv2
    gx, gy, pitch, _, _, _ = grid
    template, off, _, _ = _grid_template(pitch)
    th, tw = template.shape
    x0, y0 = gx - off, gy - off
    if x0 < 0 or y0 < 0 or x0 + tw > frame.width or y0 + th > frame.height:
        return 0.0
    response = cv2.matchTemplate(_dark_mask(frame, (x0, y0, x0 + tw, y0 + th)), template, cv2.TM_CCORR)
    return float(response[0, 0])


def grid_cells(grid):
    """Row-major pixel boxes (x, y, w, h) of the quickslot cells."""
    gx, gy, pitch, cw, ch, _ = grid
    return [(gx + int(round(col * pitch)), gy + int(round(row * pitch)), cw, ch)
            for row in range(GRID_ROWS) for col in range(GRID_COLS)]


def cell_digit_strip(cell):
    """Count strip of one cell (RGB), or None when it holds no digit-like glyphs.

    Count digits are white strokes hugging a black outline, starting at the cell's left edge. A strip
    without such strokes in its left part (empty cell, skill art, the "줍기" button) is not read at all.
    Saturated icon art is whitened so a potion bottle next to the digits is not misread as text.
    """
    global _dilate_kernel_3x3
    import cv2
    import numpy as np
    from PIL import Image

    top = round(cell.height * 0.60)
    rgb_cell = cell if cell.mode == 'RGB' else cell.convert('RGB')
    strip = np.asarray(rgb_cell)[top:].copy()
    lh = int(strip.shape[0] * 0.6)
    lw = max(4, int(cell.width * 0.3))
    white = strip.min(axis=2) >= 200
    if int(white[:lh, :lw].sum()) < 10:
        return None
    black = strip.max(axis=2) <= 80
    if _dilate_kernel_3x3 is None:
        _dilate_kernel_3x3 = np.ones((3, 3), np.uint8)
    stroke = white & (cv2.dilate(black.astype(np.uint8), _dilate_kernel_3x3) > 0)
    if int(stroke[:lh, :lw].sum()) < 10:
        return None
    hsv = cv2.cvtColor(strip, cv2.COLOR_RGB2HSV)
    strip[(hsv[:, :, 1] >= 90) & (hsv[:, :, 2] >= 60)] = 255
    # Digits are left-aligned: dropping the right edge removes frame/art bits that read as stray letters.
    return Image.fromarray(strip[:, :int(strip.shape[1] * 0.93)])


SIG_VIVID_MIN = 0.06


def _block_bits(mask, grid=8, threshold=0.2):
    """Pack an 8x8 block-coverage bitmap of a boolean mask into 16 hex digits."""
    import cv2
    import numpy as np
    cover = cv2.resize(mask.astype(np.float32), (grid, grid), interpolation=cv2.INTER_AREA)
    return f"{int(''.join('1' if v >= threshold else '0' for v in (cover >= threshold).ravel()), 2):016x}"


def icon_signature(cell):
    """Hotkey- and count-independent identity of a cell's icon (46 hex digits).

    Layout: vivid-art block map (16) + hue histogram (12) + dark-outline block map with the hotkey label
    and the count digits masked out (16) + vivid fraction (2). Count digits and the white hotkey label are
    not saturated, so they never enter the vivid parts; the outline map is the fallback for white or gray
    items such as the white potion.
    """
    import cv2
    import numpy as np

    rgb = np.asarray(cell if cell.mode == 'RGB' else cell.convert('RGB'))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    vivid = (hsv[:, :, 1] >= 90) & (hsv[:, :, 2] >= 60)
    height, width = vivid.shape
    hist = np.bincount((hsv[:, :, 0][vivid].astype(int) * 12) // 180, minlength=12)[:12].astype(np.float32)
    hue = ''.join(f'{int(v):x}' for v in np.round(hist / max(1.0, hist.max()) * 15))
    dark = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) < 70
    dark[:int(height * 0.38), :int(width * 0.70)] = False  # hotkey label
    dark[int(height * 0.50):, :int(width * 0.85)] = False  # count digits
    fraction = f'{min(255, int(vivid.mean() * 255)):02x}'
    return _block_bits(vivid) + hue + _block_bits(dark) + fraction


def same_icon(a, b):
    """True when two signatures describe the same potion art (tolerates scaling noise, not other colors)."""
    if a == b:
        return True
    if not (SIG_RE.fullmatch(a or '') and SIG_RE.fullmatch(b or '')):
        return False
    vivid_a, vivid_b = int(a[44:], 16) / 255 >= SIG_VIVID_MIN, int(b[44:], 16) / 255 >= SIG_VIVID_MIN
    if vivid_a != vivid_b:
        return False
    if vivid_a:
        shape = bin(int(a[:16], 16) ^ int(b[:16], 16)).count('1')
        hue = sum(abs(int(x, 16) - int(y, 16)) for x, y in zip(a[16:28], b[16:28]))
        return shape <= 12 and hue <= 14
    outline_a, outline_b = int(a[28:44], 16), int(b[28:44], 16)
    if min(bin(outline_a).count('1'), bin(outline_b).count('1')) < 4:
        return False  # almost no art to compare: do not merge unrelated items
    return bin(outline_a ^ outline_b).count('1') <= 8


def _judge_potion(arbiter, crop, first, second):
    """Quietly break a 2-way OCR disagreement on a suspicious potion reading via JEV.

    Returns (value_or_None, pending_bool).
    """
    if arbiter is None or not arbiter.enabled() or first is None or second is None or first == second:
        return None, False
    readings = (first, second)
    digest = hashlib.blake2b(f'{crop.size}:'.encode() + crop.tobytes(), digest_size=16).digest()
    question = ('potion', digest, readings)
    found, picked = arbiter.answer(question)
    if found:
        return (None if picked is None else readings[picked]), False
    import jev
    arbiter.submit(
        question,
        lambda: jev.pick_reading(crop, [str(v) for v in readings], 'potion count'),
        label='포션 판독', priority=2,
    )
    return None, True


def _recognize_count(crop, ocr_fn=None, *, arbiter=None, prev_value=None, min_score=MIN_SCORE):
    """Internal count recognizer returning (value_or_None, pending_jev_bool)."""
    import numpy as np
    from PIL import Image, ImageOps

    engine_info = (None, None) if ocr_fn is not None else _get_rec_engine()
    engine, lock = engine_info
    is_native = engine is not None and hasattr(engine, 'read_exp')

    def run_ocr(img):
        if ocr_fn is not None:
            return ocr_fn(img)
        if engine is not None:
            arr = np.asarray(img if img.mode == 'RGB' else img.convert('RGB'))
            with lock:
                res = engine(arr) if is_native else engine(arr, use_det=False, use_rec=True)
            txts = getattr(res, 'txts', None)
            scores = getattr(res, 'scores', None)
            return list(zip(txts, scores)) if txts is not None and scores is not None else []
        import map_name
        return map_name.recognize_lines(img, detect=False, digits_only=True)

    # Trim 2px outer horizontal border of the quickslot tile to eliminate stray '|' / ')' artifacts.
    inner = crop.crop((2, 0, crop.width - 2, crop.height)) if crop.width >= 20 else crop
    scale = 2 if is_native else max(2, min(4, round(66 / max(1, inner.height))))
    enlarged = inner.resize((inner.width * scale, inner.height * scale), Image.Resampling.LANCZOS)
    padded_w = ImageOps.expand(enlarged, border=12, fill=(255, 255, 255))
    val_w = _parse_lines(run_ocr(padded_w), min_score)
    suspicious = (
        val_w is not None and prev_value is not None
        and (val_w == 0 or val_w > prev_value or (prev_value - val_w) >= LARGE_DROP_THRESHOLD or _is_digit_drop(prev_value, val_w))
    )
    if val_w is not None and not suspicious:
        return val_w, False
    padded_g = ImageOps.expand(enlarged, border=12, fill=(128, 128, 128))
    val_g = _parse_lines(run_ocr(padded_g), min_score)
    if val_w is None:
        return val_g, False
    if val_g is None or val_g == val_w:
        return val_w, False
    # Suspicious reading disagreed between white- and grey-padded OCR: let JEV quietly tie-break.
    if arbiter is not None and arbiter.enabled():
        return _judge_potion(arbiter, crop, val_w, val_g)
    # Conflicting passes are not independent confirmations. Only trust the
    # alternate reading when it agrees with a small, ordinary consumption.
    if 0 <= prev_value - val_g <= 10:
        return val_g, False
    return None, False


def recognize_count(crop, ocr_fn=None, *, arbiter=None, prev_value=None):
    """Read an integer potion count (0..99999) from a quickslot digit strip, or None."""
    return _recognize_count(crop, ocr_fn=ocr_fn, arbiter=arbiter, prev_value=prev_value)[0]


def _parse_lines(lines, min_score=MIN_SCORE):
    if not lines:
        return None
    text = ''.join(str(t) for t, _ in lines).strip().replace(',', '').replace(' ', '')
    scores = [float(s) for _, s in lines]
    if not scores or min(scores) < min_score:
        return None
    if not COUNT_RE.fullmatch(text):
        return None
    val = int(text)
    return val if 0 <= val <= MAX_COUNT else None


def _is_digit_drop(prev, value):
    """True when `value` looks like `prev` with a leading/trailing digit dropped (e.g. 250 -> 25)."""
    if prev is None or prev < 10 or value >= prev or (prev - value) < 10:
        return False
    prev_s, val_s = str(prev), str(value)
    return len(val_s) < len(prev_s) and (prev_s.startswith(val_s) or prev_s.endswith(val_s))


def format_minutes(minutes):
    """'0분', '12분', '1시간 5분' for a depletion forecast."""
    whole = max(0, math.floor(minutes))
    if whole < 60:
        return f'{whole}분'
    return f'{whole // 60}시간 {whole % 60}분'


def _slot_key(slot):
    """Stable identity key for a potion slot (never a list index that shifts during edits)."""
    icon = slot.get('icon')
    return ('icon', icon) if icon else ('name', slot['name'])


class SlotConfirmation:
    """Require 2 consecutive sightings (3 for sudden large drops, digit drops or 0) to confirm a slot count."""

    def __init__(self):
        self.current = None
        self.pending = None
        self.count = 0
        self.last_stamp = None

    def observe(self, value, stamp=None):
        if stamp is not None:
            if self.last_stamp is not None:
                if stamp <= self.last_stamp:
                    return None
                if stamp - self.last_stamp > CONFIRMATION_GAP:
                    self.pending, self.count = None, 0
            self.last_stamp = stamp
        if value is None or value < 0:
            self.pending, self.count = None, 0
            return None
        if value == self.current:
            self.pending, self.count = None, 0
            return value
        if value == self.pending:
            self.count += 1
        else:
            self.count = 1
        self.pending = value
        needed = 2
        if self.current is not None and (
            value == 0
            or (self.current - value) >= LARGE_DROP_THRESHOLD
            or _is_digit_drop(self.current, value)
        ):
            needed = 3
        if self.count >= needed:
            self.current, self.pending, self.count = value, None, 0
            return value
        return None


class LiveSlot:
    """Filter correlated OCR samples before posting changes to the session ledger."""

    def __init__(self, current=None):
        self.current = current
        self.last = self.accepted = None
        self.pending = None
        self.steps = 0
        self.baseline = None
        self.rebase = False

    def observe(self, value, stamp):
        self.rebase = False
        self.baseline = None
        if self.last is not None and stamp <= self.last:
            return None
        if self.last is not None and stamp - self.last > CONFIRMATION_GAP:
            self.pending = None
        self.last = stamp
        if value is None or value < 0 or value == self.current:
            self.pending = None
            if value is not None and value >= 0:
                self.accepted = stamp
            return None if (value is not None and value < 0) else value

        # The same cached pixels can recur indefinitely. A sudden jump needs
        # subsequent evidence of consumption, not just more copies of that image.
        if self.pending is None or not 0 <= self.pending - value <= 3:
            self.peak = self.pending = value
            self.steps = self.repeats = 0
            gap = stamp - self.accepted if self.accepted is not None else 0
            allowance = max(10, min(2 * gap, LARGE_DROP_THRESHOLD))
            self.discontinuity = self.current is not None and self.current - value > allowance
            return None
        if value != self.pending:
            self.steps += 1
            self.pending = value
            self.repeats = 0
        else:
            self.repeats += 1
        if self.discontinuity:
            if self.steps < 2:
                return None
            # A changed stack or missed interval isn't evidence of hundreds of uses.
            self.rebase = True
        elif self.current is not None and self.peak > self.current:
            if not self.steps or value <= self.current:
                if value <= self.current:
                    self.pending = None
                return None
        elif value == 0 and self.repeats < 2:
            return None
        elif not self.repeats and self.steps < 2:
            return None
        if self.steps and (self.rebase or self.current is None or self.peak > self.current):
            self.baseline = self.peak
        self.pending = None
        self.accepted = stamp
        self.current = value
        return value


def _quickslot_region_digest(frame):
    """Downscaled digest of the bottom-right quickslot search zone to skip unchanged empty retries."""
    import cv2
    import numpy as np

    fw, fh = frame.size
    ox, oy = int(fw * 0.5), int(fh * 0.68)
    gray = np.asarray(frame.crop((ox, oy, fw, fh)).convert('L'))
    small = cv2.resize(gray, (max(8, gray.shape[1] // 2), max(8, gray.shape[0] // 2)),
                       interpolation=cv2.INTER_AREA)
    return hashlib.blake2b(small.tobytes(), digest_size=16).digest()


class Reader:
    """Quickslot reader: auto-discovers counted cells (``scan``); legacy manual slots via ``read_slots``.

    Both paths skip matching & OCR when the relevant pixels are unchanged.
    """

    def __init__(self, ocr_fn=None, base=None, *, arbiter=None):
        self.ocr_fn = ocr_fn
        self.base = base
        self.arbiter = arbiter
        self._cache = {}       # slot_key -> (size, digest, value)
        self._templates = {}   # filename -> PIL RGB Image or None
        self._last_boxes = {}  # slot_key -> (frame_size, box, full_slot_digest)
        self._miss_cache = {}  # slot_key -> (frame_size, search_digest)
        self._last_values = {}  # slot_key -> last valid int reading
        # auto discovery state
        self._lock = threading.Lock()
        self._grid = None          # (frame_size, grid, score)
        self._grid_failed = None   # (frame_size, monotonic time of last failed search, region digest)
        self._cell_cache = {}      # cell index -> OrderedDict[(size, digest), value] (max _CELL_CACHE_MAX)
        self._cell_values = {}     # cell index -> last valid int reading
        self._identities = []      # discovery order: {'sig', 'number', 'value', 'cell'}
        self.capture_previews = False
        self._next_number = 1
        self._last_scan = None
        self._bindings = []        # (legacy icon filename, sig) waiting for the controller to persist
        self._bind_miss = {}       # legacy icon filename -> (frame size, cell digests) of the last failed try

    def reset(self):
        self._cache.clear()
        self._templates.clear()
        self._last_boxes.clear()
        self._miss_cache.clear()
        self._last_values.clear()
        self._cell_cache.clear()
        self._cell_values.clear()
        self._bind_miss.clear()
        self._last_scan = None

    def take_bindings(self):
        """Legacy-slot icon -> signature bindings found since the last call (to be saved in the settings)."""
        with self._lock:
            found, self._bindings = self._bindings, []
        return found

    def known_potions(self, slots=()):
        """[{'sig', 'name', 'auto', 'value'}] for every potion candidate seen so far (discovery order)."""
        names = self._name_resolver(slots)
        return [{'sig': item['sig'], 'name': names(item), 'auto': not self._slot_for(item['sig'], slots),
                 'value': item['value']} for item in list(self._identities)]

    def preview_icons(self, slots=()):
        names = self._name_resolver(slots)
        return {names(item): item['preview'] for item in self._identities if 'preview' in item}

    @staticmethod
    def _slot_for(sig, slots):
        for slot in slots:
            if slot.get('sig') and same_icon(slot['sig'], sig):
                return slot
        return None

    def _name_resolver(self, slots):
        reserved_numbers = sorted({int(match[1]) for slot in slots
                                   if (match := re.fullmatch(r'물약 ([1-9][0-9]*)', slot['name']))})

        def resolve(item):
            slot = self._slot_for(item['sig'], slots)
            if slot is not None:
                return slot['name']
            number = item['number']
            # Map discovery index to the nth free name. Skipping a reserved
            # label only once would alias the two cells on either side of it.
            for reserved in reserved_numbers:
                if reserved <= number:
                    number += 1
            return f'물약 {number}'
        return resolve

    def _identity_for(self, sig, cell_index, value):
        for item in self._identities:
            if same_icon(item['sig'], sig):
                item['value'], item['cell'] = value, cell_index
                return item
        item = {'sig': sig, 'number': self._next_number, 'value': value, 'cell': cell_index}
        self._next_number += 1
        self._identities.append(item)
        return item

    def _ensure_grid(self, frame):
        """Cached quickslot grid; re-searched only when its outlines vanished (throttled)."""
        cached = self._grid
        if cached is not None and cached[0] == frame.size:
            if grid_score(frame, cached[1]) >= max(GRID_MIN_SCORE, cached[2] * GRID_KEEP_RATIO):
                return cached[1]
            self._grid = None
        failed = self._grid_failed
        now = time.monotonic()
        if failed is not None and failed[0] == frame.size:
            if now - failed[1] < GRID_RETRY_SECONDS:
                return None
            digest = _quickslot_region_digest(frame)
            if len(failed) >= 3 and digest == failed[2]:
                self._grid_failed = (frame.size, now, digest)
                return None
        else:
            digest = None
        grid = locate_grid(frame)
        if grid is None:
            self._grid_failed = (frame.size, now, digest if digest is not None else _quickslot_region_digest(frame))
            return None
        self._grid_failed = None
        self._grid = (frame.size, grid, grid[5])
        return grid

    def scan(self, frame, slots=(), stamp=None):
        """Auto-discover potion candidates on the quickslot bar.

        Returns [(name, count)] for every cell with a readable count, or None when the previous scan
        was less than SCAN_INTERVAL ago (nothing new to report). Names come from user overrides
        (slots carrying a signature) or "물약 N" in discovery order.
        """
        if stamp is not None and self._last_scan is not None and 0 <= stamp - self._last_scan < SCAN_INTERVAL * 0.9:
            return None
        if stamp is not None:
            self._last_scan = stamp
        grid = self._ensure_grid(frame)
        if grid is None:
            return []
        counted = []  # (cell index, box, cell image, value)
        sigs = {}
        for index, box in enumerate(grid_cells(grid)):
            x, y, w, h = box
            cell = frame.crop((x, y, x + w, y + h))
            if cell.mode != 'RGB':
                cell = cell.convert('RGB')
            strip = cell_digit_strip(cell)
            if strip is None:
                self._cell_cache.pop(index, None)
                continue
            digest = hashlib.blake2b(strip.tobytes(), digest_size=16).digest()
            cache_key = (strip.size, digest)
            cell_lru = self._cell_cache.get(index)
            if cell_lru is not None and cache_key in cell_lru:
                cell_lru.move_to_end(cache_key)
                value = cell_lru[cache_key]
            else:
                # The previous count follows the icon, not the hotkey cell, so moving a potion is no "drop".
                sig = icon_signature(cell)
                sigs[index] = sig
                known = next((i for i in self._identities if same_icon(i['sig'], sig)), None)
                value, pending = _recognize_count(
                    strip, ocr_fn=self.ocr_fn, arbiter=self.arbiter,
                    prev_value=known['value'] if known else self._cell_values.get(index),
                    min_score=AUTO_MIN_SCORE,
                )
                if value is not None:
                    self._cell_values[index] = value
                if value is not None or not pending:
                    if cell_lru is None:
                        cell_lru = OrderedDict()
                        self._cell_cache[index] = cell_lru
                    cell_lru[cache_key] = value
                    cell_lru.move_to_end(cache_key)
                    if len(cell_lru) > _CELL_CACHE_MAX:
                        cell_lru.popitem(last=False)
            if value is not None:
                counted.append((index, box, cell, value))
        self._migrate_legacy(frame, slots, counted)
        names = self._name_resolver(slots)
        readings = []
        for index, _, cell, value in counted:
            sig = sigs.get(index)
            if sig is None:
                sig = icon_signature(cell)
            item = self._identity_for(sig, index, value)
            if self.capture_previews and 'preview' not in item:
                w, h = cell.size
                art = cell.crop((round(w * .12), round(h * .21), round(w * .90), round(h * .68)))
                art.thumbnail((36, 36))
                with BytesIO() as buffer:
                    art.save(buffer, format='PNG')
                    item['preview'] = 'data:image/png;base64,' + b64encode(buffer.getvalue()).decode('ascii')
            readings.append((names(item), value))
        return readings

    def _migrate_legacy(self, frame, slots, counted):
        """Bind old manual slots (icon template, no signature) to the counted cell that shows that icon."""
        import cv2
        import numpy as np
        from PIL import Image

        legacy = [slot for slot in slots if slot.get('icon') and not slot.get('sig')]
        if not legacy or not counted:
            return
        digests = tuple(hashlib.blake2b(cell.tobytes(), digest_size=8).digest() for _, _, cell, _ in counted)
        taken = set()
        for slot in legacy:
            icon = slot['icon']
            if self._bind_miss.get(icon) == (frame.size, digests):
                continue
            template = self._load_template(icon)
            if template is None:
                continue
            scores = []
            for _, (bx, by, bw, bh), cell, _ in counted:
                pad = max(4, bw // 8)
                region = np.asarray(frame.crop((max(0, bx - pad), max(0, by - pad),
                                                min(frame.width, bx + bw + pad), min(frame.height, by + bh + pad))).convert('RGB'))
                best = -1.0
                for factor in (0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 1.0, 1.05, 1.1):
                    # scale the stored template so it is about one cell wide, then try a few sizes around it
                    tw = max(10, round(bw * factor))
                    th = max(10, round(template.height * tw / max(1, template.width)))
                    if tw >= region.shape[1] or th >= region.shape[0]:
                        continue
                    tmpl = np.asarray(template.resize((tw, th), Image.Resampling.LANCZOS))
                    result = cv2.matchTemplate(region, tmpl, cv2.TM_CCOEFF_NORMED, mask=icon_mask(tw, th))
                    best = max(best, float(np.nan_to_num(result.max(), nan=-1.0)))
                scores.append(best)
            # The art must also have the same color mix (guards a lone counted cell of another potion).
            template_sig = icon_signature(template.resize(counted[0][2].size, Image.Resampling.LANCZOS))
            for pos, (_, _, cell, _) in enumerate(counted):
                cell_sig = icon_signature(cell)
                hue_gap = sum(abs(int(x, 16) - int(y, 16)) for x, y in zip(template_sig[16:28], cell_sig[16:28]))
                if hue_gap > 24:
                    scores[pos] = -1.0
            order = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
            top = order[0]
            runner_up = scores[order[1]] if len(order) > 1 else -1.0
            if (scores[top] < MIGRATE_MIN_SCORE or scores[top] - runner_up < MIGRATE_MIN_MARGIN
                    or counted[top][0] in taken):
                self._bind_miss[icon] = (frame.size, digests)
                continue
            taken.add(counted[top][0])
            sig = icon_signature(counted[top][2])
            slot['sig'] = sig  # visible to this scan's name resolution; the controller persists it
            with self._lock:
                self._bindings.append((icon, sig))

    def _load_template(self, filename):
        if filename in self._templates:
            return self._templates[filename]
        from PIL import Image
        path = icon_path(filename, self.base)
        try:
            with Image.open(path) as img:
                loaded = img.convert('RGB').copy()
        except OSError:
            loaded = None
        self._templates[filename] = loaded
        return loaded

    def _locate_slot_box(self, key, frame, slot, search_cache):
        """Return pixel box (x, y, w, h) for a slot via icon matching (with fast cache) or ROI."""
        icon_file = slot.get('icon')
        if icon_file:
            template = self._load_template(icon_file)
            if template is None:
                return None
            # Fast path: if the previously matched box still has identical pixels, reuse it directly.
            prev = self._last_boxes.get(key)
            if prev is not None and prev[0] == frame.size:
                bx, by, bw, bh = prev[1]
                if bx + bw <= frame.width and by + bh <= frame.height:
                    patch = frame.crop((bx, by, bx + bw, by + bh))
                    if patch.mode != 'RGB':
                        patch = patch.convert('RGB')
                    digest = hashlib.blake2b(patch.tobytes(), digest_size=16).digest()
                    if digest == prev[2]:
                        return prev[1]
                    # Check if the icon art at the same position still matches (only digits changed!).
                    import cv2
                    import numpy as np
                    tmpl = template
                    if tmpl.size != (bw, bh):
                        from PIL import Image
                        tmpl = tmpl.resize((bw, bh), Image.Resampling.LANCZOS)
                    res = cv2.matchTemplate(np.asarray(patch), np.asarray(tmpl),
                                            cv2.TM_CCOEFF_NORMED, mask=icon_mask(bw, bh))
                    score = float(np.nan_to_num(res[0, 0], nan=-1.0))
                    if score >= ICON_MATCH_THRESHOLD:
                        self._last_boxes[key] = (frame.size, prev[1], digest)
                        self._miss_cache.pop(key, None)
                        return prev[1]
            if not search_cache:
                search_cache.append(_prepare_search(frame))
            search_digest = search_cache[0][4]
            if self._miss_cache.get(key) == (frame.size, search_digest):
                return None
            found = find_icon(frame, template, reference_height=slot.get('reference_height'),
                              _search=search_cache[0])
            if found is None:
                self._last_boxes.pop(key, None)
                self._miss_cache[key] = (frame.size, search_digest)
                return None
            self._miss_cache.pop(key, None)
            box = found[:4]
            patch = frame.crop((box[0], box[1], box[0] + box[2], box[1] + box[3])).convert('RGB')
            digest = hashlib.blake2b(patch.tobytes(), digest_size=16).digest()
            self._last_boxes[key] = (frame.size, box, digest)
            return box
        roi = slot.get('roi')
        if roi is not None:
            from window_capture import pixel_rect
            try:
                return pixel_rect(roi, frame.width, frame.height)
            except (ValueError, RuntimeError):
                return None
        return None

    def read_slots(self, frame, slots):
        """Return list of (name, value_or_None) for each configured slot."""
        results = []
        search_cache = []
        for slot in slots:
            key = _slot_key(slot)
            box = self._locate_slot_box(key, frame, slot, search_cache)
            if box is None:
                results.append((slot['name'], None))
                continue
            crop = _box_digit_strip(frame, box)
            if crop is None:
                results.append((slot['name'], None))
                continue
            digest = hashlib.blake2b(crop.tobytes(), digest_size=16).digest()
            cached = self._cache.get(key)
            if cached is not None and cached[0] == crop.size and cached[1] == digest:
                results.append((slot['name'], cached[2]))
                continue
            val, pending = _recognize_count(
                crop, ocr_fn=self.ocr_fn, arbiter=self.arbiter,
                prev_value=self._last_values.get(key),
            )
            if val is not None:
                self._cache[key] = (crop.size, digest, val)
                self._last_values[key] = val
            elif not pending:
                self._cache[key] = (crop.size, digest, None)
            results.append((slot['name'], val))
        return results


class SessionPotions:
    """Track per-slot consumption and cost across a hunting session (restock- and misread-safe)."""

    def __init__(self, data=None):
        self.items = {}  # name -> dict(start, end, used, unit_cost, restocks)
        self._samples = {}
        self._last_seen = {}
        self.stale = set()
        self._recent_drops = {}  # name -> (stamp, before_drop, used_before_drop)
        self._restock_times = []  # monotonic stamps of confirmed restocks for meso cross-checking
        if isinstance(data, dict) and isinstance(data.get('items'), list):
            for entry in data['items']:
                if not isinstance(entry, dict):
                    continue
                name = entry.get('name')
                used = entry.get('used')
                cost = entry.get('unit_cost', 0)
                if (isinstance(name, str) and name and type(used) is int and used >= 0
                        and type(cost) is int and cost >= 0):
                    self.items[name] = {
                        'auto': entry.get('auto') is True,
                        'start': entry.get('start') if type(entry.get('start')) is int else None,
                        'end': entry.get('end') if type(entry.get('end')) is int else None,
                        'used': used,
                        'unit_cost': cost,
                        'restocks': entry.get('restocks', 0) if type(entry.get('restocks')) is int else 0,
                    }

    def observe(self, name, value, unit_cost=0, *, stamp=None, auto=False):
        """Record a confirmed slot count; returns True if usage or state changed.

        ``auto`` marks an auto-discovered candidate: it stays out of the summary until its count drops.
        """
        if value is None or value < 0:
            return False
        unit_cost = max(0, int(unit_cost or 0))
        entry = self.items.get(name)
        if entry is None:
            self.items[name] = {
                'auto': bool(auto), 'start': value, 'end': value, 'used': 0,
                'unit_cost': unit_cost, 'restocks': 0,
            }
            return True
        changed = False
        if entry.get('auto') and not auto:
            entry['auto'] = False  # the user named it since
        if entry['unit_cost'] != unit_cost:
            entry['unit_cost'] = unit_cost
            changed = True
        prev = entry['end']
        if prev is None:
            entry['start'] = entry['end'] = value
            return True
        if value < prev:
            drop = prev - value
            used_before_drop = entry['used']
            entry['used'] += drop
            entry['end'] = value
            if stamp is not None and (drop >= 10 or _is_digit_drop(prev, value)):
                recent = self._recent_drops.get(name)
                if recent is None or not 0 <= stamp - recent[0] <= ROLLBACK_WINDOW:
                    self._recent_drops[name] = (stamp, prev, used_before_drop)
            return True
        if value > prev:
            recent = self._recent_drops.pop(name, None)
            if recent is not None and stamp is not None:
                drop_stamp, before_drop, used_before_drop = recent
                dt = stamp - drop_stamp
                if (0 <= dt <= ROLLBACK_WINDOW and value <= before_drop
                        and (before_drop - value) <= max(15, int(dt * 2))):
                    # Reverted back to (or just below) pre-drop count shortly after a large/digit drop:
                    # roll back the OCR misread instead of inflating usage and counting a fake restock.
                    entry['used'] = used_before_drop + (before_drop - value)
                    entry['end'] = value
                    return True
            entry['restocks'] += 1
            entry['end'] = value
            if stamp is not None:
                self._restock_times.append(float(stamp))
                if len(self._restock_times) > 64:
                    del self._restock_times[:-64]
            return True
        return changed

    def observe_live(self, name, value, cost, stamp, elapsed, *, auto, rebase=False, baseline=None):
        if rebase and name in self.items:
            # Exclude only the unexplained jump. The subsequent small drops
            # confirmed the new stack and are still real observed usage.
            self.items[name]['end'] = baseline if baseline is not None else value
            self._recent_drops.pop(name, None)
        elif baseline is not None:
            self.observe(name, baseline, cost, stamp=stamp, auto=auto)
        changed = self.observe(name, value, cost, stamp=stamp, auto=auto)
        previous = self._last_seen.get(name)
        self._last_seen[name] = stamp
        samples = self._samples.setdefault(name, deque())
        used = self.items[name]['used']
        if (rebase or (previous is not None and stamp - previous > CONFIRMATION_GAP)
                or (samples and (elapsed < samples[-1][0] or used < samples[-1][1]))):
            samples.clear()
        if not samples or elapsed > samples[-1][0]:
            samples.append((elapsed, used))
        while len(samples) > 1 and samples[0][0] < elapsed - 300:
            samples.popleft()
        return changed or rebase or baseline is not None

    def refresh_freshness(self, now, running):
        self.stale = ({name for name in self.items
                       if now - self._last_seen.get(name, -math.inf) > CONFIRMATION_GAP}
                      if running else set())

    def rename(self, old, new):
        """Rename a tracked potion (keeps order and history); False when impossible."""
        if old == new or old not in self.items or new in self.items:
            return False
        self.items = {(new if name == old else name): item for name, item in self.items.items()}
        for mapping in (self._recent_drops, self._samples, self._last_seen):
            if old in mapping:
                mapping[new] = mapping.pop(old)
        if old in self.stale:
            self.stale.remove(old)
            self.stale.add(new)
        return True

    def has_restock_near(self, stamp, window=60.0):
        """True if any potion restock was confirmed within ``window`` seconds of ``stamp``."""
        if stamp is None or not self._restock_times:
            return False
        return any(abs(t - stamp) <= window for t in self._restock_times)

    def total_used(self):
        return sum(item['used'] for item in self.items.values())

    def total_cost(self):
        return sum(item['used'] * item['unit_cost'] for item in self.items.values())

    def minutes_left(self, active_seconds):
        """Use up to five minutes of confirmed per-slot history, or the saved session average."""
        if not active_seconds or active_seconds < ETA_MIN_SECONDS:
            return {}
        left = {}
        for name, item in self.items.items():
            if name in self.stale:
                continue
            seconds, used = active_seconds, item['used']
            samples = self._samples.get(name)
            if samples:
                start, baseline = samples[0]
                seconds = active_seconds - start
                used -= baseline
            if seconds >= ETA_MIN_SECONDS and used >= ETA_MIN_USED and item['end'] is not None:
                per_minute = used * 60.0 / seconds
                left[name] = item['end'] / per_minute
        return left

    def low_supply(self, active_seconds):
        """(name, minutes) of the slot that runs out first, when it is within the warning window."""
        left = self.minutes_left(active_seconds)
        if not left:
            return None
        name = min(left, key=left.get)
        return (name, left[name]) if left[name] <= LOW_SUPPLY_MINUTES else None

    def summary_text(self, active_seconds=None):
        """One-line display summary for the main panel."""
        if not self.items:
            return ''
        left = self.minutes_left(active_seconds)
        parts = []
        for name, item in self.items.items():
            if item.get('auto') and item['used'] <= 0:
                continue  # a counted cell that has not been consumed yet is only a candidate
            if item['used'] > 0:
                part = f"{name} {item['used']:,}개"
                if name in left:
                    part += f" (남음 {item['end']:,} · 약 {format_minutes(left[name])})"
                parts.append(part)
            elif name in self.stale:
                parts.append(f'{name} 확인 중')
            elif item['end'] is not None:
                parts.append(f"{name} 0개 (남음 {item['end']:,})")
        if not parts:
            return ''
        text = '포션 · ' + ' · '.join(parts)
        cost = self.total_cost()
        if cost > 0:
            import meso
            text += f' · 비용 -{meso.format_short(cost, signed=False)}'
            if active_seconds and active_seconds >= 60:
                hourly = cost * 3600.0 / active_seconds
                text += f' (시급 -{meso.format_short(hourly, signed=False)})'
        return text

    def as_dict(self):
        if not self.items:
            return None
        items = []
        for name, item in self.items.items():
            items.append({
                **({'auto': True} if item.get('auto') else {}),
                'name': name,
                'start': item['start'],
                'end': item['end'],
                'used': item['used'],
                'unit_cost': item['unit_cost'],
                'cost': item['used'] * item['unit_cost'],
                'restocks': item['restocks'],
            })
        return {
            'items': items,
            'total_used': self.total_used(),
            'total_cost': self.total_cost(),
        }
