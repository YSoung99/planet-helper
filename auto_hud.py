"""Locate a Maple HUD using local pixels; never infer a level from EXP alone."""
import hashlib
import math
import re
import time
from collections import Counter
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps


class HudNotFound(ValueError):
    pass


class HudLevelChanged(ValueError):
    def __init__(self, old, new):
        self.old, self.level = old, new
        super().__init__(f'레벨 {old} → {new} 확인 · 현재 기록 보존 · 새 측정 필요')


@dataclass
class Hud:
    level: int
    value: tuple
    exp_roi: dict
    level_roi: dict
    window_id: object
    size: tuple
    ui_kind: str = 'unknown'
    level_sig: bytes | None = None


def _level_signature(image, level_roi):
    """Fingerprint the level digits and the LV anchor immediately to their left."""
    from window_capture import pixel_rect
    x, y, width, height = pixel_rect(level_roi, *image.size)
    margin = max(2, round(height * .15))
    box = (max(0, x - max(round(width * 1.8), round(height * 3.2))),
           max(0, y - margin), min(image.width, x + width + margin),
           min(image.height, y + height + margin))
    return hashlib.blake2b(image.crop(box).convert('RGB').tobytes(), digest_size=16).digest()


def normalized(box, size):
    x, y, right, bottom = box
    w, h = size
    return dict(left=x/w, top=y/h, width=(right-x)/w, height=(bottom-y)/h,
                reference_aspect=w/h)


def overlap(a, b):
    left, top = max(a['left'], b['left']), max(a['top'], b['top'])
    right = min(a['left']+a['width'], b['left']+b['width'])
    bottom = min(a['top']+a['height'], b['top']+b['height'])
    shared = max(0, right-left)*max(0, bottom-top)
    union = a['width']*a['height']+b['width']*b['height']-shared
    return shared/union if union else 0


class Confirmation:
    """Require three agreeing observations of this window, layout and level."""
    def __init__(self):
        self.previous = None
        self.count = 0
        self.at = 0

    def clear(self):
        self.previous = None
        self.count = 0

    def accept(self, hud, now):
        old = self.previous
        agrees = (old is not None and 0 < now-self.at <= 8
                  and old.window_id == hud.window_id and old.size == hud.size
                  and old.level == hud.level and overlap(old.exp_roi, hud.exp_roi) >= .65
                  and old.ui_kind == hud.ui_kind
                  and overlap(old.level_roi, hud.level_roi) >= .65
                  and old.value[0] <= hud.value[0] and old.value[1] <= hud.value[1])
        self.count = self.count+1 if agrees else 1
        self.previous, self.at = hud, now
        return self.count >= 3


def recognize(engine, image, scale=3):
    # Keep the same local recognition model as the production app.
    image = ImageOps.expand(image.resize((image.width*scale, image.height*scale),
                                        Image.Resampling.NEAREST), 16, fill=0)
    result = engine(np.asarray(image.convert('RGB')))
    texts = result.txts if result.txts is not None else ()
    scores = result.scores if result.scores is not None else ()
    return ''.join(texts).strip(), min(scores) if len(scores) else 0


_LV_PREFIX_RE = re.compile(r'^\s*L\s*V(?:[.:\s]|(?=[1-9]))', re.I)
_LV_FULL_RE = re.compile(r'\s*L\s*V(?:[.:\s]+|\s*)([1-9](?:\s*\d){0,2})\s*', re.I)


def _retry_level_ocr(engine, masked_anchor, masked_digits, digits, *, label_reading=None):
    """Require unanimous high-confidence LV anchor, masked digits, and 4x scaled digits."""
    label, label_score = recognize(engine, masked_anchor) if label_reading is None else label_reading
    masked, masked_score = recognize(engine, masked_digits)
    scaled, scaled_score = recognize(engine, digits, scale=4)
    match = _LV_FULL_RE.fullmatch(label)
    if match and min(label_score, masked_score, scaled_score) >= .90:
        level = ''.join(match[1].split())
        if level == ''.join(masked.split()) == ''.join(scaled.split()):
            return int(level)
    return None


def _mask_level_anchor(anchor, kind):
    """Isolate level glyph foreground pixels for retry OCR."""
    if kind == 'orange':
        return Image.fromarray((np.asarray(anchor).min(axis=2) > 185).astype('uint8')*255)
    return yellow_glyphs(anchor)


def classic_level_fallback(engine, anchor, digits, *, label_reading=None):
    """Retry low-confidence classic HUD digits with the orange plates removed."""
    digit_pixels = np.asarray(digits).min(axis=2)
    return _retry_level_ocr(
        engine,
        None if label_reading is not None else _mask_level_anchor(anchor, 'orange'),
        Image.fromarray((digit_pixels > 210).astype('uint8')*255),
        digits,
        label_reading=label_reading,
    )


def yellow_glyphs(image):
    """Isolate yellow new-UI level glyphs while preserving antialiased edges."""
    a = np.asarray(image.convert('RGB'), dtype=np.int16)
    rg = np.minimum(a[:, :, 0], a[:, :, 1])
    keep = (a[:, :, 2] < 110) & ((rg - a[:, :, 2]) > 40)
    return Image.fromarray(np.where(keep, rg, 0).astype('uint8'))


def new_level_fallback(engine, anchor, digits, *, label_reading=None):
    """Retry new-UI yellow HUD digits when hard binarization clips antialiased strokes."""
    return _retry_level_ocr(
        engine,
        None if label_reading is not None else _mask_level_anchor(anchor, 'yellow'),
        yellow_glyphs(digits),
        digits,
        label_reading=label_reading,
    )


def color_groups(image, kind):
    """Find digit plates or legacy yellow glyphs; dimensions follow HUD scale."""
    import cv2
    w, h = image.size
    start = math.floor(h*.90)
    a = np.asarray(image.crop((0, start, math.ceil(w*.30), h)).convert('RGB'))
    if kind == 'orange':
        mask = ((a[:, :, 0] > 160) & (a[:, :, 1] > 55) & (a[:, :, 1] < 200)
                & (a[:, :, 2] < 100) & (a[:, :, 0] > a[:, :, 1]*1.3))
    else:
        mask = (a[:, :, 0] > 170) & (a[:, :, 1] > 160) & (a[:, :, 2] < 110)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype('uint8'))
    parts = []
    for x, y, cw, ch, area in stats[1:]:
        if (.009*h <= ch <= .055*h and 2 <= cw <= .07*w
                and area >= 15 and y+start >= .93*h):
            parts.append([int(x), int(y+start), int(x+cw), int(y+start+ch)])
    parts.sort()
    groups = []
    for box in parts:
        bh = box[3]-box[1]
        for group in reversed(groups):
            gh = group[3]-group[1]
            if (0 <= box[0]-group[2] <= max(bh, gh)*.8
                    and abs(box[1]-group[1]) <= max(bh, gh)*.20
                    and min(bh, gh)/max(bh, gh) >= .65):
                group[0] = min(group[0], box[0]); group[1] = min(group[1], box[1])
                group[2] = max(group[2], box[2]); group[3] = max(group[3], box[3])
                break
        else:
            groups.append(box)
    return [g for g in groups if g[2]-g[0] <= w*.13]


class HudLocator:
    def __init__(self, engine, detector=None, *, engine_factory=None):
        self.engine = engine
        self.detector = detector
        self._engine_factory = engine_factory

    def _engine(self):
        if self.engine is None and callable(self._engine_factory):
            self.engine = self._engine_factory()
        return self.engine

    def read_level(self, image):
        import tracker
        engine = self._engine()
        levels = []
        w, h = image.size
        for kind in ('orange', 'yellow'):
            for x, y, right, bottom in color_groups(image, kind)[:10]:
                dh = bottom-y
                # A level must have a visible LV anchor directly to its left.
                anchor_box = (max(0, x-round(dh*3.2)), max(0, y-3),
                              min(w, right+2), min(h, bottom+3))
                anchor = image.crop(anchor_box).convert('RGB')
                anchored, anchor_score = recognize(engine, anchor)
                box = (max(0, x-2), max(0, y-2), min(w, right+2), min(h, bottom+2))
                if not _LV_PREFIX_RE.match(anchored):
                    lv_width = max(0, x - anchor_box[0])
                    if lv_width < 4:
                        continue
                    masked_anchor = _mask_level_anchor(anchor, kind)
                    if int((np.asarray(masked_anchor)[:, :lv_width] > 80).sum()) < 8:
                        continue
                    label, label_score = recognize(engine, masked_anchor)
                    if label_score < .90 or not _LV_FULL_RE.fullmatch(label):
                        continue
                    digits = image.crop(box).convert('RGB')
                    level = (classic_level_fallback if kind == 'orange' else new_level_fallback)(
                        engine, anchor, digits, label_reading=(label, label_score))
                    if level in tracker.EXP_TABLE:
                        levels.append((level, normalized(box, image.size),
                                       'classic' if kind == 'orange' else 'new'))
                    continue
                digits = image.crop(box).convert('RGB')
                a = np.asarray(digits)
                if kind == 'orange':
                    binary = Image.fromarray((a.min(axis=2) > 185).astype('uint8')*255)
                else:
                    binary = Image.fromarray(((a[:, :, 0] > 170) & (a[:, :, 1] > 160)
                                             & (a[:, :, 2] < 110)).astype('uint8')*255)
                readings = [(''.join(raw.split()), score) for raw, score in
                            (recognize(engine, digits), recognize(engine, binary))]
                votes = Counter(int(raw) for raw, score in readings
                                if score >= .90 and re.fullmatch(r'[1-9]\d{0,2}', raw)
                                and int(raw) in tracker.EXP_TABLE)
                # The wider crop can corroborate a crisp digit reading when
                # one of the two digit-only variants falls below the cutoff.
                match = _LV_FULL_RE.fullmatch(anchored)
                anchored_level = ''.join(match[1].split()) if match else None
                if (anchor_score >= .90 and anchored_level and len(votes) == 1
                        and all(raw == anchored_level for raw, _ in readings)):
                    votes[int(anchored_level)] += 1
                if not votes or votes.most_common(1)[0][1] < 2:
                    level = (classic_level_fallback if kind == 'orange' else new_level_fallback)(
                        engine, anchor, digits)
                    if level in tracker.EXP_TABLE:
                        votes[level] = 2
                if votes and votes.most_common(1)[0][1] >= 2:
                    levels.append((votes.most_common(1)[0][0], normalized(box, image.size),
                                   'classic' if kind == 'orange' else 'new'))
        unique = {(level, style) for level, _, style in levels}
        if len(unique) != 1:
            raise HudNotFound('레벨 표시 확인 중 · LV와 숫자가 보이게 해 주세요')
        return levels[0]

    def _detector(self):
        if self.detector is None:
            import map_name
            if map_name.available():
                self.detector = map_name.detect_boxes
                return self.detector
            import logging
            from rapidocr import RapidOCR, ModelType
            import tracker
            tracker.configure_rapidocr_sessions()
            model = tracker.RESOURCES/'models'/'PP-OCRv6_det_tiny.onnx'
            if not model.is_file():
                raise HudNotFound('자동 탐색 모델을 찾을 수 없어요')
            self.detector = RapidOCR(params={
                'Global.use_det': True, 'Global.use_cls': False, 'Global.use_rec': False,
                'Global.log_level': 'error',
                'Det.model_type': ModelType.TINY, 'Det.model_path': str(model),
                'Det.limit_type': 'max', 'Det.limit_side_len': 1600,
                'EngineConfig.onnxruntime.enable_cpu_mem_arena': False,
                'EngineConfig.onnxruntime.intra_op_num_threads': 2,
                'EngineConfig.onnxruntime.inter_op_num_threads': 1})
            logging.getLogger('RapidOCR').setLevel(logging.ERROR)
        return self.detector

    def locate(self, image, *, hint=None):
        if (hint is not None and hint.level_sig is not None
                and (image.info.get('window_id'), image.size) == (hint.window_id, hint.size)
                and _level_signature(image, hint.level_roi) == hint.level_sig):
            checked = self._verify_hint(image, hint, hint.level, hint.level_roi,
                                        hint.ui_kind, hint.level_sig)
            if checked is not None:
                return checked
        level, level_roi, ui_kind = self.read_level(image)
        level_sig = _level_signature(image, level_roi)
        # Fast periodic recheck path: when window, size, level and UI style still match a
        # previously confirmed HUD, verify its existing exp_roi directly (~20ms) instead of
        # re-running full-band PP-OCRv6_det_tiny (~1.3s CPU spike every 30s).
        if (hint is not None
                and (image.info.get('window_id'), image.size, level, ui_kind)
                == (hint.window_id, hint.size, hint.level, hint.ui_kind)):
            checked = self._verify_hint(image, hint, level, level_roi, ui_kind, level_sig)
            if checked is not None:
                return checked
        # The classic EXP row is anchored to the bottom of the HUD. Keep
        # changing scenery above it out of text detection when possible.
        bands = (.93, .85) if ui_kind == 'classic' else (.85,)
        for band in bands:
            found = self._find_exp(image, level, level_roi, ui_kind, band)
            if len(found) == 1:
                found[0].level_sig = level_sig
                return found[0]
            if len(found) > 1:
                raise HudNotFound('경험치 후보가 여러 곳이에요 · 수동 영역을 지정해 주세요')
        raise HudNotFound('경험치 위치 확인 중 · 하단 표시를 확인해 주세요')

    def _verify_hint(self, image, hint, level, level_roi, ui_kind, level_sig):
        import tracker
        from temporal_ocr import consistent_value
        from window_capture import pixel_rect
        try:
            px, py, pw, ph = pixel_rect(hint.exp_roi, *image.size)
            value, score, _, _ = _read_exp_line(
                self._engine(), image.crop((px, py, px+pw, py+ph)), time.monotonic(), level)
            if value is not None and score >= .85 and consistent_value(value, tracker.EXP_TABLE[level], level):
                return Hud(level, value, hint.exp_roi, level_roi,
                           image.info.get('window_id'), image.size, ui_kind, level_sig=level_sig)
        except (ValueError, RuntimeError):
            pass
        return None

    def _find_exp(self, image, level, level_roi, ui_kind, band):
        import tracker
        from temporal_ocr import consistent_value
        from window_capture import pixel_rect
        w, h = image.size
        start = math.floor(h*band)
        result = self._detector()(np.asarray(image.crop((0, start, w, h)).convert('RGB')))
        candidates = []
        for points in ([] if result.boxes is None else result.boxes):
            if not np.isfinite(points).all():
                continue
            x = max(0, math.floor(float(points[:, 0].min()))-6)
            y = max(start, math.floor(float(points[:, 1].min()))+start-3)
            right = min(w, math.ceil(float(points[:, 0].max()))+6)
            bottom = min(h, math.ceil(float(points[:, 1].max()))+start+3)
            cw, ch = right-x, bottom-y
            if (y >= h*.90 and w*.035 <= cw <= w*.55 and h*.007 <= ch <= h*.065
                    and 3 <= cw/ch <= 35):
                candidates.append((x, y, right, bottom))
        # The detector can split the number and percentage into adjacent boxes.
        # Join only neighboring fragments on the same text row, then verify the
        # resulting complete line with the unchanged strict EXP parser.
        fragments = list(candidates)
        for first in fragments:
            for second in fragments:
                if first[0] >= second[0]:
                    continue
                fh, sh = first[3]-first[1], second[3]-second[1]
                gap = second[0]-first[2]
                if (-min(first[2]-first[0], second[2]-second[0])*.4 <= gap <= max(fh, sh)*.8
                        and abs(first[1]-second[1]) <= max(fh, sh)*.25
                        and min(fh, sh)/max(fh, sh) >= .6):
                    combined = (first[0], min(first[1], second[1]), second[2], max(first[3], second[3]))
                    if combined[2]-combined[0] <= w*.55 and combined not in candidates:
                        candidates.append(combined)
        engine = self._engine()
        found = []
        for x, y, right, bottom in sorted(candidates, key=lambda b: (-b[1], -(b[2]-b[0])))[:20]:
            value, score, _, _ = _read_exp_line(
                engine, image.crop((x, y, right, bottom)), time.monotonic(), level)
            if value is None or not consistent_value(value, tracker.EXP_TABLE[level], level):
                continue
            roi = None
            ch = bottom - y
            cw = right - x
            base_pad = max(3, round(ch*.25))
            if ui_kind == 'new':
                left_wide = min(round(ch*1.1), max(base_pad, round(cw*.16)))
                left_mid = min(round(ch*.65), max(base_pad, round(cw*.10)))
                right_cap = min(base_pad, max(3, round(cw*.06)))
                pad_options = dict.fromkeys([
                    (left_wide, right_cap), (left_mid, right_cap),
                    (base_pad, base_pad), (3, 3), (0, 0),
                ])
            else:
                right_wide = min(round(ch*.8), max(base_pad, round(cw*.12)))
                pad_options = dict.fromkeys([
                    (base_pad, right_wide), (base_pad, base_pad), (3, 3), (0, 0),
                ])
            for lpad, rpad in pad_options:
                candidate = normalized((max(0, x-lpad), y, min(w, right+rpad), bottom), image.size)
                px, py, pw, ph = pixel_rect(candidate, w, h)
                if (px, py, px+pw, py+ph) == (x, y, right, bottom):
                    roi = candidate
                    break
                checked = _read_exp_line(engine, image.crop((px, py, px+pw, py+ph)),
                                         time.monotonic(), level)[0]
                if checked == value:
                    roi = candidate
                    break
            if roi is None or any(overlap(roi, old.exp_roi) >= .65 for old in found):
                continue
            found.append(Hud(level, value, roi, level_roi, image.info.get('window_id'), image.size, ui_kind))
        return found


def _read_exp_line(engine, crop, stamp, level):
    """Read an EXP crop preferring full medium OCR (falling back cleanly for test mocks)."""
    import tracker
    reader = tracker.LineReader(engine)
    try:
        return reader.read(crop, stamp, force=True, level=level, allow_fast=False)
    except TypeError:
        return reader.read(crop, stamp, force=True, level=level)


def exp_image(full, hud):
    from window_capture import pixel_rect
    x, y, w, h = pixel_rect(hud.exp_roi, *full.size)
    image = full.crop((x, y, x+w, y+h))
    image.info.update(full.info, window_region=hud.exp_roi, detected_level=hud.level,
                      level_region=hud.level_roi, auto_detected=True, full_game_image=full,
                      ui_kind=hud.ui_kind, game_image_size=hud.size)
    return image


def _hud_band_signature(image):
    """Fingerprint the bottom 15% band inspected by HudLocator (both level and EXP)."""
    w, h = image.size
    top = max(0, math.floor(h * .85) - 4)
    strip = image.crop((0, top, w, h))
    if strip.mode != 'RGB':
        strip = strip.convert('RGB')
    return image.size, hashlib.blake2b(strip.tobytes(), digest_size=16).digest()


class AutomaticCapture:
    """Own all discovery state on the worker thread, scoped to its generation."""
    FULL_RECHECK_SECONDS = 30.0

    def __init__(self, client, locator, clock=time.monotonic):
        self.client, self.locator, self.clock = client, locator, clock
        self.gate = Confirmation()
        self.generation = None
        self.reset()

    def reset(self):
        self.hud = None
        self.next_check = 0
        self.gate.clear()
        self.verified_at = None
        self.content_points = None
        self.tracking_roi = None
        self.level_pixels = None
        self.last_full = None
        self._failed_band = None

    def _prepare_tracking(self, full, hud):
        from window_capture import pixel_rect
        lx, ly, lw, lh = pixel_rect(hud.level_roi, *full.size)
        ex, ey, ew, eh = pixel_rect(hud.exp_roi, *full.size)
        # Include the LV label as well as the digits. Use one capture so the
        # level and EXP always come from the same game frame.
        # The outermost window column can flicker independently of the HUD.
        guard_left = min(lx, max(1, lx-round(lh*3.2)))
        level_box = (guard_left, ly, lx+lw, ly+lh)
        track_box = (min(guard_left, ex), min(ly, ey), max(lx+lw, ex+ew), max(ly+lh, ey+eh))
        self.tracking_roi = normalized(track_box, full.size)
        x, y, w, h = pixel_rect(self.tracking_roi, *full.size)
        self.tracking_size = w, h
        self.level_box = (guard_left-x, ly-y, lx+lw-x, ly+lh-y)
        self.exp_box = (ex-x, ey-y, ex+ew-x, ey+eh-y)
        self.level_pixels = full.crop(level_box).convert('RGB').tobytes()

    def _rediscover(self, now, expected_level, baseline_set, include_full, full=None):
        try:
            if full is None:
                full = self.client.snapshot()
        except Exception:
            self.reset()
            raise
        prev_hud = self.hud
        self.hud = None
        self.last_full = full
        band_sig = None
        if prev_hud is None and isinstance(self.locator, HudLocator):
            band_sig = _hud_band_signature(full)
            if self._failed_band is not None and self._failed_band[0] == band_sig:
                raise HudNotFound(self._failed_band[1])
        try:
            if prev_hud is not None and isinstance(self.locator, HudLocator):
                hud = self.locator.locate(full, hint=prev_hud)
            else:
                hud = self.locator.locate(full)
        except HudNotFound as exc:
            # Withhold this frame. An already confirmed, recent HUD can recover
            # on the next matching frame without starting a new confirmation.
            if self.gate.count < 3 or self.verified_at is None or now-self.verified_at > 8:
                self.reset()
            if prev_hud is None and band_sig is not None:
                self._failed_band = (band_sig, str(exc))
            raise
        except Exception:
            self.reset()
            raise
        self._failed_band = None
        if not self.gate.accept(hud, now):
            raise HudNotFound(f'레벨 {hud.level} · 경험치 위치 재확인 {self.gate.count}/3')
        if baseline_set and hud.level != expected_level:
            raise HudLevelChanged(expected_level, hud.level)
        # Preserve a wider previously confirmed EXP crop on periodic rechecks when it still
        # reads the exact same value cleanly, preventing bar-edge shrink glitches.
        if (prev_hud is not None
                and (prev_hud.window_id, prev_hud.size, prev_hud.level, prev_hud.ui_kind)
                == (hud.window_id, hud.size, hud.level, hud.ui_kind)
                and prev_hud.exp_roi['width'] > hud.exp_roi['width']
                and overlap(prev_hud.exp_roi, hud.exp_roi) >= .65
                and getattr(self.locator, 'engine', None) is not None):
            from dataclasses import replace
            from window_capture import pixel_rect
            try:
                px, py, pw, ph = pixel_rect(prev_hud.exp_roi, *full.size)
                checked = _read_exp_line(self.locator.engine, full.crop((px, py, px+pw, py+ph)),
                                         now, hud.level)[0]
                if checked == hud.value:
                    hud = replace(hud, exp_roi=prev_hud.exp_roi)
            except (ValueError, RuntimeError):
                pass
        self._prepare_tracking(full, hud)
        self.last_full = None
        self.hud, self.next_check = hud, now+self.FULL_RECHECK_SECONDS
        self.verified_at = now
        self.content_points = full.info.get('content_points')
        image = exp_image(full, hud)
        image.info.update(auto_confirmed=True, ui_verified_at=now, hud_capture='discovery')
        if not include_full:
            image.info.pop('full_game_image', None)
        return image

    def read(self, generation, expected_level, baseline_set, include_full, *, allow_periodic_recheck=True):
        if generation != self.generation:
            self.reset()
            self.generation = generation
        now = self.clock()
        periodic_due = allow_periodic_recheck and now >= self.next_check
        if (self.hud is None or periodic_due or now-self.verified_at > 8
                or (baseline_set and self.hud.level != expected_level)):
            return self._rediscover(now, expected_level, baseline_set, include_full)
        try:
            band = self.client.snapshot(roi=self.tracking_roi, include_full=include_full)
        except ValueError:
            self.reset()
            raise HudNotFound('게임 창 크기 변경 · 표시 위치 다시 찾는 중')
        except Exception:
            self.reset()
            raise
        if band.info.get('window_id') != self.hud.window_id:
            self.reset()
            raise HudNotFound('게임 창 변경 · 표시 위치 다시 찾는 중')
        if band.info.get('content_points') != self.content_points or band.size != self.tracking_size:
            self.reset()
            raise HudNotFound('게임 창 크기 변경 · 표시 위치 다시 찾는 중')
        if band.crop(self.level_box).convert('RGB').tobytes() != self.level_pixels:
            # Pixel differences alone do not establish a new level. Re-read the
            # LV label, level and EXP before accepting another observation.
            image = self._rediscover(now, expected_level, baseline_set, include_full,
                                     band.info.get('full_game_image'))
            image.info['hud_capture'] = 'recheck'
            return image
        self.verified_at = now
        self.gate.at = now
        image = band.crop(self.exp_box)
        image.info.update(detected_level=self.hud.level, level_region=self.hud.level_roi,
                          window_region=self.hud.exp_roi, hud_capture='tracking',
                          auto_detected=True, auto_confirmed=True, ui_kind=self.hud.ui_kind,
                          game_image_size=self.hud.size, ui_verified_at=self.verified_at)
        return image
