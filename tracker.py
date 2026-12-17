"""Planet EXP tracker: local screen capture, OCR and conservative session accounting."""
import bisect
import csv
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import queue
import re
import threading
import time
import math
import statistics
import sys
import traceback
from datetime import datetime
from collections import OrderedDict, deque, Counter
from operator import itemgetter
from pathlib import Path

import map_segments
import meso
import potions
from rates import TIME_EPS

RESOURCES = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
BASE = Path(os.environ.get('PLANET_EXP_DATA_DIR') or (
    Path.home()/'Library'/'Application Support'/'Maple Planet Helper Auto Trial'
    if sys.platform == 'darwin' else Path(__file__).resolve().parent))
APP_VERSION = '1.4.70'
MAX_BOUNDARY_GAP = 10.0
BURNING_MAX_LEVEL = 120  # Planet Up & Up grants one bonus level, capped at 120.
CHART_MINUTES = 12
HUNT_WINDOW_KEEP = 60 * CHART_MINUTES
_stamp = itemgetter(0)
LEDGER_HEADER = ['관측 시각', '현재 경험치', '퍼센트', '사냥 초', '총 획득 경험치', '상태']
ERROR_LOG_MAX_BYTES = 64_000
ERROR_LOG_KEEP_BYTES = 48_000
ERROR_LOG_MAX_FRAMES = 8
_error_log_lock = threading.Lock()
try:
    EXP_METADATA = json.loads((RESOURCES/'exp_table.json').read_text(encoding='utf-8'))
    EXP_TABLE = {int(level): int(value) for level, value in EXP_METADATA['required'].items()}
except (OSError, ValueError, KeyError, TypeError):
    EXP_METADATA = {'screenshot_verified': {'169': 405810702}}
    EXP_TABLE = {169: 405810702}  # Exact in-game denominator supplied by the user.

def log_error(context, error):
    header = f'{time.strftime("%Y-%m-%d %H:%M:%S")} {context}: {type(error).__name__}: {error}\n'
    lines = [header]
    if isinstance(error, BaseException) and error.__traceback__ is not None:
        frames = traceback.format_tb(error.__traceback__)[-ERROR_LOG_MAX_FRAMES:]
        for frame in frames:
            for subline in frame.splitlines():
                if subline:
                    lines.append(f'  {subline}\n')
    entry = ''.join(lines)
    try:
        with _error_log_lock:
            BASE.mkdir(parents=True, exist_ok=True)
            path = BASE/'last-error.log'
            with path.open('a', encoding='utf-8') as stream:
                stream.write(entry)
            if path.stat().st_size > ERROR_LOG_MAX_BYTES:
                tail = path.read_bytes()[-ERROR_LOG_KEEP_BYTES:]
                cut = tail.find(b'\n')
                if cut != -1:
                    tail = tail[cut + 1:]
                temporary = path.with_name('last-error.log.tmp')
                try:
                    temporary.write_bytes(tail)
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
    except OSError:
        pass


DIAGNOSTIC_SUFFIXES = ('-audit.jsonl', '-audit.jsonl.gz', '-last-accepted.png', '-last-rejected.png')
AUDIT_COMPRESS_MIN_BYTES = 200_000


def prune_diagnostics(base=None, keep=20, log_limit=1_000_000, log_keep=200_000,
                      audit_bytes_limit=100_000_000):
    """Keep diagnostics for the newest `keep` measurements, compress older large audits, and cap launch.log.

    Hunting records (CSV/JSON) are never touched. Returns the number of files removed.
    """
    import gzip
    base = Path(base or BASE)
    folder = base/'records'
    removed = 0
    if folder.is_dir():
        sessions = {}
        for path in folder.iterdir():
            for suffix in DIAGNOSTIC_SUFFIXES:
                if path.is_file() and path.name.endswith(suffix):
                    sessions.setdefault(path.name[:-len(suffix)], []).append(path)
        ordered = sorted(sessions)
        drop_ids = ordered[:-keep or None] if keep else ordered
        for session_id in drop_ids:
            for path in sessions[session_id]:
                path.unlink(missing_ok=True); removed += 1
        kept_ids = ordered[-keep:] if keep else []
        # Gzip-compress older finished large audit logs (~10x disk savings) while leaving the newest active session plain.
        for sid in kept_ids[:-1]:
            plain = folder / f'{sid}-audit.jsonl'
            gz = folder / f'{sid}-audit.jsonl.gz'
            try:
                if plain.is_file() and not gz.exists() and plain.stat().st_size >= AUDIT_COMPRESS_MIN_BYTES:
                    tmp = folder / f'.{sid}-audit.jsonl.gz.tmp'
                    try:
                        with plain.open('rb') as src, gzip.open(tmp, 'wb', compresslevel=6) as dst:
                            shutil.copyfileobj(src, dst)
                        tmp.replace(gz)
                        plain.unlink(missing_ok=True)
                        sessions[sid] = [gz if p == plain else p for p in sessions[sid]]
                    finally:
                        tmp.unlink(missing_ok=True)
            except OSError:
                pass
        if audit_bytes_limit and len(kept_ids) > 1:
            total_bytes = 0
            sizes = {}
            for sid in kept_ids:
                size = 0
                for p in sessions[sid]:
                    try:
                        size += p.stat().st_size
                    except OSError:
                        pass
                sizes[sid] = size
                total_bytes += size
            # Drop oldest kept sessions if combined diagnostic size still exceeds the byte cap.
            for sid in kept_ids[:-1]:
                if total_bytes <= audit_bytes_limit:
                    break
                for p in sessions[sid]:
                    p.unlink(missing_ok=True); removed += 1
                total_bytes -= sizes[sid]
    log = base/'launch.log'
    try:
        if log.stat().st_size > log_limit:
            # Rewrite in place: the launcher appends through an O_APPEND descriptor.
            with log.open('r+b') as stream:
                stream.seek(-log_keep, 2); tail = stream.read()
                tail = tail[tail.find(b'\n')+1:]
                stream.seek(0); stream.write(tail); stream.truncate()
    except OSError:
        pass
    return removed


def current_boot_id():
    if sys.platform == 'darwin':
        return subprocess.check_output(['/usr/sbin/sysctl','-n','kern.bootsessionuuid'],text=True,timeout=2).strip()
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def load_settings(path):
    """Keep valid fields when settings are damaged; never pass invalid ROIs to the worker."""
    try:
        payload = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}, None
    except (OSError, UnicodeError, ValueError) as exc:
        log_error('설정 읽기', exc)
        return {}, '설정 복구 · 영역 다시 지정'
    if not isinstance(payload, dict):
        log_error('설정 읽기', ValueError('Settings must be an object'))
        return {}, '설정 복구 · 영역 다시 지정'
    clean, invalid = {}, []
    region = payload.get('region')
    if region is not None:
        keys = ('left', 'top', 'width', 'height')
        if (isinstance(region, dict) and all(type(region.get(key)) is int for key in keys)
                and region['width'] >= 40 and region['height'] >= 8):
            clean['region'] = {key: region[key] for key in keys}
        else:
            invalid.append('region')
    from window_capture import saved_roi
    for field in ('window_region', 'meso_region'):
        if payload.get(field) is not None:
            roi = saved_roi(payload[field])
            if roi is None:
                invalid.append(field)
            else:
                clean[field] = roi
    position = payload.get('position')
    if position is not None:
        if isinstance(position, list) and len(position) == 2 and all(type(v) is int for v in position):
            clean['position'] = position
        else:
            invalid.append('position')
    level = payload.get('level', 169)
    if type(level) is int and level in EXP_TABLE:
        clean['level'] = level
    else:
        invalid.append('level')
    for key in ('compact', 'wide', 'always_on_top', 'auto_hud', 'recent_recording', 'burning', 'jev_enabled',
                'jev_full_screen', 'auto_measure', 'buff_warn'):
        if key in payload:
            if type(payload[key]) is bool:
                clean[key] = payload[key]
            else:
                invalid.append(key)
    if payload.get('current_character') is not None:
        name = payload['current_character']
        if isinstance(name, str) and ' '.join(name.split()) and len(name) <= 24:
            clean['current_character'] = ' '.join(name.split())
        else:
            invalid.append('current_character')
    if payload.get('cloud_remote') is not None:
        from cloud_sync import valid_remote
        if valid_remote(payload['cloud_remote']):
            clean['cloud_remote'] = payload['cloud_remote']
        else:
            invalid.append('cloud_remote')
    nickname_patterns = payload.get('nickname_patterns')
    if isinstance(nickname_patterns, dict):
        clean['nickname_patterns'] = {
            key: name for key, name in nickname_patterns.items()
            if re.fullmatch(r'[a-f0-9]{32}', key) and isinstance(name, str)
            and bool(re.fullmatch(r'[가-힣A-Za-z0-9]{2,16}', name))
        }
    if 'meso_trade_threshold' in payload:
        value = payload['meso_trade_threshold']
        if type(value) is int and meso.MIN_THRESHOLD <= value <= meso.MAX_THRESHOLD:
            clean['meso_trade_threshold'] = value
        else:
            invalid.append('meso_trade_threshold')
    if 'potion_slots' in payload:
        raw_slots = payload['potion_slots']
        if isinstance(raw_slots, list):
            clean['potion_slots'] = potions.clean_slots(raw_slots)
        else:
            invalid.append('potion_slots')
    if payload.get('exp_goal_default') is not None:
        value = payload['exp_goal_default']
        if type(value) is int and 0 < value <= 10**13:
            clean['exp_goal_default'] = value
        else:
            invalid.append('exp_goal_default')
    if 'break_minutes' in payload:
        value = payload['break_minutes']
        if type(value) is int and value in (0, 30, 50, 60, 90):
            clean['break_minutes'] = value
        else:
            invalid.append('break_minutes')
    if 'window_opacity' in payload:
        value = payload['window_opacity']
        if type(value) in (int, float) and .2 <= value <= 1.0:
            clean['window_opacity'] = float(value)
        else:
            invalid.append('window_opacity')
    if 'theme' in payload:
        value = payload['theme']
        if isinstance(value, str) and value in ('dark', 'light', 'system'):
            clean['theme'] = value
        else:
            invalid.append('theme')
    if invalid:
        log_error('설정 읽기', ValueError('Invalid fields: ' + ', '.join(invalid)))
    return clean, '설정 오류 · 일부 항목 초기화' if invalid else None


def _agrees(value, total):
    return bool(total) and value[0]<total and abs(value[0]/total*100-value[1])<=.02000001


def parse(text, total=None):
    value=_parse_line(text,total)
    if value is not None or not total:return value
    # Punctuation noise seen in real OCR output: a doubled opening bracket
    # ("[(50.04%]"), a space before the decimal point ("[41 .59%]"), or "%"
    # misread as "k"/"K" before a closing bracket ("43458794[15.55k]").
    # Digits are never added or removed, and the level total must agree.
    cleaned=re.sub(r'([\[({])\s*[\[({]+',r'\1',text)
    cleaned=re.sub(r'([\[({]\s*\d{1,2})\s+([.,]\d{2})',r'\1\2',cleaned)
    cleaned=re.sub(r'(\d{1,2}[.,]\d{2})\s*[kK]\s*([\])}]+)',r'\1%\2',cleaned)
    if cleaned==text:return None
    value=_parse_line(cleaned,total)
    return value if value is not None and _agrees(value,total) else None


def _parse_line(text, total=None):
    # Spaces are allowed between fields, never inside EXP or percentage digits.
    match=re.fullmatch(r'\s*(?:(EXP[.:]?)\s*)?((?:\d{1,3}(?:,\d{3})+)|\d{1,12})(\s*)'
                      r'([\[({]?)\s*(\d{1,2}[.,]\d{2})\s*([%％xX×]?)\s*([\])}]{0,3})\s*',text,re.IGNORECASE)
    if not match:return None
    label,number,separator,opening,pct,percent,closing=match.groups()
    if not closing and not (label and percent in ('%','％')):return None
    if percent in ('x','X','×') and not closing:return None
    digits=number.replace(',','')
    if len(digits)>12:return None
    exp=int(digits);pct=float(pct.replace(',','.'))
    if not 0<=pct<100:return None
    if not opening:
        # OCR sometimes drops only the opening bracket ("EXP 3698597 11.19%]").
        # A dropped "[" can also come back as a digit ("[8.98%" -> "18.98%"),
        # so accept this shape only when the level's EXP total corroborates it.
        if not (label and separator and percent in ('%','％') and closing):return None
        if not _agrees((exp,pct),total):return None
    return (exp,pct)


def _digit_reading(text, total):
    # Punctuation-blind read for voting only: "%" may come back as "X"/"×", brackets may
    # vanish, and "[" may turn into "|" or a leading "1" ("154.47×"). Digits are never
    # added or removed, and the level total must agree with the result.
    match=re.fullmatch(r'\s*(?:EXP[.:]?\s*)?((?:\d{1,3}(?:,\d{3})+)|\d{1,12})(?:\s+[\[({|]?|[\[({|])'
                       r'(\d{1,3}[.,]\d{2})\s*[%％xX×kK]?\s*[\])}]{0,3}\s*',text,re.IGNORECASE)
    if not match or not total:return None
    digits = match[1].replace(',', '')
    if len(digits) > 12:
        return None
    exp = int(digits)
    pct=match[2].replace(',','.')
    if len(pct)==6:candidates=[pct[1:]] if pct[0]=='1' else []
    else:candidates=[pct,pct[1:]] if pct[0]=='1' and len(pct)==5 else [pct]
    agreeing=[(exp,float(candidate)) for candidate in candidates if _agrees((exp,float(candidate)),total)]
    return agreeing[0] if len(agreeing)==1 else None


class KWinRegionCapture:
    """KDE's public region API, with no desktop identity spoofing or permission changes."""
    MAX_BUFFER_BYTES = 128_000_000  # Up to 8K / HiDPI 4K RGBA captures.
    _PIPE_SIZE = 1024 * 1024
    _F_SETPIPE_SZ = 1031

    def __init__(self):
        import asyncio
        from dbus_fast.aio import MessageBus
        from dbus_fast import BusType
        self.loop = asyncio.new_event_loop()
        async def connect():
            return await MessageBus(bus_type=BusType.SESSION, negotiate_unix_fd=True).connect()
        try:
            self.bus = self.loop.run_until_complete(asyncio.wait_for(connect(), 2))
        except Exception:
            self.loop.close()
            raise

    def grab(self, region):
        return self.loop.run_until_complete(self._grab(region))

    async def _grab(self, region):
        import asyncio
        import io
        import math
        from dbus_fast import Message, MessageType
        from PIL import Image
        reader, writer = os.pipe()
        os.set_blocking(reader, False)
        writer_open = True
        try:
            try:
                import fcntl
                fcntl.fcntl(writer, self._F_SETPIPE_SZ, self._PIPE_SIZE)
            except (ImportError, OSError):
                pass
            reply = await asyncio.wait_for(self.bus.call(Message(destination='org.kde.KWin',
                path='/org/kde/KWin/ScreenShot2', interface='org.kde.KWin.ScreenShot2', member='CaptureArea',
                signature='iiuua{sv}h', body=[region['left'],region['top'],region['width'],region['height'],{},0],
                unix_fds=[writer])), 2)
            os.close(writer)
            writer_open = False
            if reply.message_type == MessageType.ERROR:
                raise RuntimeError(f'KDE capture unavailable: {reply.error_name}')
            meta = {key:value.value for key,value in reply.body[0].items()}
            scale = float(meta.get('scale', 1))
            if meta.get('type') != 'raw' or not math.isfinite(scale) or not 0.5 <= scale <= 4.0:
                raise RuntimeError('Unsupported KDE capture scale or type')
            width,height,stride = int(meta['width']),int(meta['height']),int(meta['stride'])
            if width<=0 or height<=0 or stride < width * 4 or stride*height > self.MAX_BUFFER_BYTES:
                raise RuntimeError('Invalid KDE capture dimensions')
            expected = stride*height
            data = bytearray(expected)
            view = memoryview(data)
            pos = 0
            loop = self.loop
            done = loop.create_future()
            stream = io.FileIO(reader, mode='rb', closefd=False)

            def on_readable():
                nonlocal pos
                try:
                    while pos < expected:
                        read_len = stream.readinto(view[pos:])
                        if read_len is None:
                            return
                        if read_len == 0:
                            if not done.done():
                                done.set_exception(EOFError('KDE image transfer ended early'))
                            return
                        pos += read_len
                    if not done.done():
                        done.set_result(None)
                except Exception as exc:
                    if not done.done():
                        done.set_exception(exc)

            loop.add_reader(reader, on_readable)
            try:
                on_readable()
                if not done.done():
                    try:
                        await asyncio.wait_for(done, 2)
                    except asyncio.TimeoutError as exc:
                        raise TimeoutError('KDE image transfer timed out') from exc
            finally:
                loop.remove_reader(reader)
                stream.close()
            # Desktop compositor captures are opaque; decode 32-bit pixels to RGB in one pass.
            modes = {16:'RGBX',17:'RGBX',18:'RGBX'}
            if os.sys.byteorder=='little': modes.update({4:'BGRX',5:'BGRX',6:'BGRX'})
            mode = modes.get(int(meta['format']))
            if mode is None: raise RuntimeError('Unsupported KDE image format')
            return Image.frombytes('RGB', (width, height), view, 'raw', mode, stride, 1)
        finally:
            os.close(reader)
            if writer_open:
                os.close(writer)

    def close(self):
        import asyncio
        if self.loop.is_closed(): return
        try:
            self.bus.disconnect()
            self.loop.run_until_complete(asyncio.sleep(0))
        except Exception:
            pass
        finally:
            self.loop.close()


_KWIN_PERMANENT_ERRORS = (
    'AccessDenied',
    'UnknownInterface',
    'UnknownObject',
    'ServiceUnknown',
    'Unsupported KDE',
)


def close_capture_backend():
    """Close any thread-local KDE capture backend so stopping worker/chat threads leaks no D-Bus FDs."""
    backend = getattr(_capture_state, 'backend', None)
    if backend is not None:
        delattr(_capture_state, 'backend')
        try:
            backend.close()
        except Exception:
            pass


_capture_state = threading.local()
_shared_ocr_engine = None
_shared_ocr_lock = threading.RLock()


def register_shared_engine(engine):
    global _shared_ocr_engine
    with _shared_ocr_lock:
        _shared_ocr_engine = engine


def shared_ocr_engine():
    with _shared_ocr_lock:
        return _shared_ocr_engine


class TwoTierOcr:
    """Wrap RapidOCR medium with an optional fast mobile recognizer for EXP lines."""
    def __init__(self, medium, fast=None):
        self.medium = medium
        self.fast = fast
        self.medium_lock = threading.RLock()
        self.fast_lock = threading.RLock()

    def __call__(self, rgb):
        with self.medium_lock:
            return self.medium(rgb)


_RAPIDOCR_SESS_PATCHED = False
_MEMORY_RELIEF_LOCK = threading.Lock()
_MEMORY_RELIEF_FN = None
_MEMORY_RELIEF_CHECKED = False


def configure_rapidocr_sessions():
    """Ensure RapidOCR disables ORT mem_pattern whenever CPU mem arena is disabled."""
    global _RAPIDOCR_SESS_PATCHED
    if _RAPIDOCR_SESS_PATCHED:
        return True
    try:
        from rapidocr.inference_engine.onnxruntime import OrtInferSession
    except Exception:
        return False
    orig = getattr(OrtInferSession, '_init_sess_opts', None)
    if orig is None:
        return False
    if getattr(orig, '_planet_mem_pattern_patched', False):
        _RAPIDOCR_SESS_PATCHED = True
        return True

    @staticmethod
    def _init_sess_opts(cfg):
        sess_opt = orig(cfg)
        if not getattr(sess_opt, 'enable_cpu_mem_arena', True):
            sess_opt.enable_mem_pattern = False
        try:
            sess_opt.add_session_config_entry('session.intra_op.allow_spinning', '0')
        except Exception:
            pass
        return sess_opt

    _init_sess_opts.__func__._planet_mem_pattern_patched = True
    OrtInferSession._init_sess_opts = _init_sess_opts
    _RAPIDOCR_SESS_PATCHED = True
    return True


def _resolve_memory_relief():
    global _MEMORY_RELIEF_FN, _MEMORY_RELIEF_CHECKED
    if _MEMORY_RELIEF_CHECKED:
        return _MEMORY_RELIEF_FN
    with _MEMORY_RELIEF_LOCK:
        if _MEMORY_RELIEF_CHECKED:
            return _MEMORY_RELIEF_FN
        try:
            import ctypes
            if sys.platform == 'darwin':
                libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
                libc.malloc_default_zone.restype = ctypes.c_void_p
                libc.malloc_zone_pressure_relief.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                libc.malloc_zone_pressure_relief.restype = ctypes.c_size_t

                def _darwin_relief():
                    zone = libc.malloc_default_zone()
                    if zone:
                        libc.malloc_zone_pressure_relief(zone, 0)
                        return True
                    return False

                _MEMORY_RELIEF_FN = _darwin_relief
            elif sys.platform.startswith('linux'):
                libc = ctypes.CDLL('libc.so.6')
                libc.malloc_trim.argtypes = [ctypes.c_size_t]
                libc.malloc_trim.restype = ctypes.c_int

                def _linux_relief():
                    return bool(libc.malloc_trim(0))

                _MEMORY_RELIEF_FN = _linux_relief
        except Exception:
            _MEMORY_RELIEF_FN = None
        _MEMORY_RELIEF_CHECKED = True
        return _MEMORY_RELIEF_FN


def release_process_memory(*, collect=True):
    """Return aged freed malloc blocks (e.g. macOS Malloc Large empty cache) back to the OS."""
    if collect:
        import gc
        gc.collect()
    fn = _resolve_memory_relief()
    if fn is None:
        return False
    try:
        return bool(fn())
    except Exception:
        return False


def create_ocr_engine(*, prefer_native=True):
    if prefer_native and (sys.platform.startswith('linux') or sys.platform == 'darwin'):
        try:
            from native_ocr import open_recognizer
            return open_recognizer(RESOURCES)
        except ModuleNotFoundError as exc:
            if exc.name not in ('native_ocr', '_planet_ocr'):
                log_error('Rust OCR 초기화 · 기존 엔진 사용', exc)
        except (ImportError, OSError, RuntimeError) as exc:
            log_error('Rust OCR 초기화 · 기존 엔진 사용', exc)

    import logging
    from rapidocr import RapidOCR, LangRec, ModelType, OCRVersion
    configure_rapidocr_sessions()
    params = {'Rec.model_type': ModelType.MEDIUM,
              'EngineConfig.onnxruntime.enable_cpu_mem_arena': False,
              'EngineConfig.onnxruntime.intra_op_num_threads': 2,
              'EngineConfig.onnxruntime.inter_op_num_threads': 1,
              'Global.use_det': False, 'Global.use_cls': False, 'Global.log_level': 'error'}
    model = RESOURCES/'models'/'PP-OCRv6_rec_medium.onnx'
    if model.exists():
        params['Rec.model_path'] = str(model)
    medium = RapidOCR(params=params)
    logging.getLogger('RapidOCR').setLevel(logging.ERROR)
    fast_model = RESOURCES/'models'/'en_PP-OCRv4_rec_mobile.onnx'
    if fast_model.is_file():
        try:
            fast = RapidOCR(params={
                'Rec.lang_type': LangRec.EN, 'Rec.ocr_version': OCRVersion.PPOCRV4,
                'Rec.model_type': ModelType.MOBILE, 'Rec.model_path': str(fast_model),
                'EngineConfig.onnxruntime.enable_cpu_mem_arena': False,
                'EngineConfig.onnxruntime.intra_op_num_threads': 2,
                'EngineConfig.onnxruntime.inter_op_num_threads': 1,
                'Global.use_det': False, 'Global.use_cls': False, 'Global.log_level': 'error'})
            logging.getLogger('RapidOCR').setLevel(logging.ERROR)
            return TwoTierOcr(medium, fast)
        except Exception as exc:
            log_error('경량 OCR 초기화 · 기본 모델 사용', exc)
    return TwoTierOcr(medium, None)

def capture_image(capture, region):
    from PIL import Image
    if os.environ.get('XDG_SESSION_TYPE') == 'wayland':
        if not getattr(_capture_state,'disabled',False):
            try:
                if not hasattr(_capture_state,'backend'): _capture_state.backend = KWinRegionCapture()
                frame = _capture_state.backend.grab(region)
                frame.info['capture_backend'] = 'kwin-region'
                return frame
            except Exception as exc:
                reason = str(exc)
                _capture_state.reason = reason
                close_capture_backend()
                if any(token in reason for token in _KWIN_PERMANENT_ERRORS):
                    _capture_state.disabled = True
        if not shutil.which('spectacle'):
            raise RuntimeError('Wayland 캡처에는 Spectacle이 필요함')
        with tempfile.TemporaryDirectory(prefix='planet-exp-') as folder:
            target = str(Path(folder) / 'screen.png')
            subprocess.run(['spectacle', '-i', '-b', '-n', '-f', '-o', target],
                           check=True, timeout=4, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            with Image.open(target) as image:
                # Spectacle full desktop coordinates are relative to its origin.
                desktop = capture.monitors[0]
                x = region['left'] - desktop['left']
                y = region['top'] - desktop['top']
                frame = image.crop((x,y,x+region['width'],y+region['height'])).convert('RGB')
                frame.info['capture_backend'] = 'spectacle-fallback'
                return frame
    if sys.platform == 'darwin':
        import mss.darwin
        # Coordinates stay in desktop points; retain native Retina pixels for OCR.
        mss.darwin.IMAGE_OPTIONS &= ~mss.darwin.kCGWindowImageNominalResolution
    shot = capture.grab(region)
    frame = Image.frombytes('RGB', shot.size, shot.rgb)
    frame.info['capture_backend'] = 'mss-region'
    return frame

class LoadController:
    """Back off for system load and time spent by the capture/verification loop."""
    def __init__(self):
        self.base = 1.0

    def period(self, system_load, work_seconds, cpu_seconds=0):
        self.base = min(5.0, max(1.0, self.base))
        if system_load >= 85:
            self.base = min(5.0, self.base + 1.0)
        elif system_load >= 65:
            self.base = min(5.0, self.base + .5)
        elif system_load < 50:
            self.base = max(1.0, self.base - .25)
        # Wall time protects the capture loop. CPU time also accounts for
        # native OCR running on several threads in parallel.
        return min(5.0, max(self.base, work_seconds / .50, cpu_seconds / .75))


class LineReader:
    """Reuse a verified result only for byte-identical pixels, at most 5 seconds."""
    FAST_MIN_SCORE = .90
    CROSS_MIN_SCORE = .88
    # A failed fast-tier vote still runs the full medium path, costing about twice
    # medium alone. After repeated misses on this HUD, read medium-only for a while.
    FAST_MISS_LIMIT = 2
    FAST_SKIP_READS = 60
    RESULT_CACHE_MAX = 8
    NATIVE_MEMO_MAX = 4

    def __init__(self, engine):
        self.engine = engine
        self.native = getattr(engine, 'read_exp', None)
        self.fast = getattr(engine, 'fast', None)
        self.key = self.result = None
        self.cached_at = 0
        self.last_readings = []
        self.cached_readings = []
        self._result_cache = OrderedDict()
        self.arbiter = None
        self.fast_misses = 0
        self.fast_skip = 0
        self.last_medium_only = False
        # Worker-only: re-use the native result for pixel-identical crops inside one
        # verification burst (OCR is deterministic). 0 keeps every read independent.
        self.native_memo_seconds = 0.0
        self.native_memo = {}

    def _store_cache(self, key, result, observed_at, readings):
        copied = list(readings)
        self.key, self.result, self.cached_at = key, result, observed_at
        self.cached_readings = copied
        self._result_cache[key] = (observed_at, result, copied)
        self._result_cache.move_to_end(key)
        if len(self._result_cache) > self.RESULT_CACHE_MAX:
            self._result_cache.popitem(last=False)

    def _fast_outcome(self, won):
        if won:
            self.fast_misses = 0
            return
        self.fast_misses += 1
        if self.fast_misses >= self.FAST_MISS_LIMIT:
            self.fast_misses = 0
            self.fast_skip = self.FAST_SKIP_READS

    def judged(self, image, key, readings):
        """Two confident readings that both fit the level total: let JEV pick one for these pixels.

        JEV only chooses between the OCR results, and its answer is still one
        frame that temporal verification has to corroborate.
        """
        candidates = list(dict.fromkeys(value for value, score, raw in readings
                                        if value is not None and score >= .85))
        if self.arbiter is None or len(candidates) != 2:
            return None
        import hashlib
        pixels = hashlib.blake2b(repr(key[:2]).encode() + key[2], digest_size=16).digest()
        question = ('exp', pixels, key[3], tuple(candidates))
        found, picked = self.arbiter.answer(question)
        if not found:
            import jev
            self.arbiter.submit(question, lambda: jev.pick_reading(
                image, [f'{exp:,} [{pct:.2f}%]' for exp, pct in candidates], 'EXP number and percentage'),
                label='경험치 판독', priority=2)
            return None
        if picked is None:
            return None
        value = candidates[picked]
        matching = next(entry for entry in readings if entry[0] == value and entry[1] >= .85)
        return value, matching[1], matching[2]

    def read(self, image, observed_at, force=False, *, level=None, allow_fast=True):
        import numpy as np
        from PIL import Image, ImageOps
        raw_bytes = image.tobytes()
        digest = hashlib.blake2b(raw_bytes, digest_size=16).digest()
        key = (image.mode, image.size, digest, level)
        if not force and allow_fast:
            hit = self._result_cache.get(key)
            if hit is not None and 0 <= observed_at - hit[0] < 5:
                self._result_cache.move_to_end(key)
                self.key, self.result, self.cached_at = key, hit[1], hit[0]
                self.cached_readings = list(hit[2])
                self.last_readings = list(hit[2])
                self.last_medium_only = False
                return (*hit[1], True)
            if key == self.key and self.result is not None and 0 <= observed_at - self.cached_at < 5:
                self.last_readings = list(self.cached_readings)
                self.last_medium_only = False
                return (*self.result, True)
        use_fast = allow_fast and self.fast_skip == 0
        if allow_fast and self.fast_skip:
            self.fast_skip -= 1
        self.last_medium_only = not use_fast
        if self.native is not None:
            native_unsupported = False
            owner = getattr(self.native, '__self__', None)
            memo_bucket = self.native_memo.get(use_fast) if self.native_memo_seconds else None
            memo = memo_bucket.get(key) if isinstance(memo_bucket, OrderedDict) else None
            if memo is not None and 0 <= observed_at - memo[0] <= self.native_memo_seconds:
                memo_bucket.move_to_end(key)
                value, score, raw, readings, scored = memo[1:]
                self.last_readings = list(readings)
                if owner is not None:
                    owner.last_scored_readings = None if scored is None else list(scored)
            else:
                rgb_image = image if image.mode == 'RGB' else image.convert('RGB')
                rgb_raw = raw_bytes if image.mode == 'RGB' else None
                try:
                    if rgb_raw is not None:
                        try:
                            value, score, raw, self.last_readings = self.native(
                                rgb_image, EXP_TABLE.get(level), allow_fast=use_fast, raw_bytes=rgb_raw)
                        except TypeError:
                            value, score, raw, self.last_readings = self.native(
                                rgb_image, EXP_TABLE.get(level), allow_fast=use_fast)
                    else:
                        value, score, raw, self.last_readings = self.native(
                            rgb_image, EXP_TABLE.get(level), allow_fast=use_fast)
                except TypeError:
                    if use_fast:
                        value, score, raw, self.last_readings = self.native(
                            rgb_image, EXP_TABLE.get(level))
                    else:
                        native_unsupported = True
                if self.native_memo_seconds and not native_unsupported:
                    scored = getattr(owner, 'last_scored_readings', None)
                    if not isinstance(memo_bucket, OrderedDict):
                        memo_bucket = OrderedDict()
                        self.native_memo[use_fast] = memo_bucket
                    memo_bucket[key] = (observed_at, value, score, raw, list(self.last_readings),
                                        list(scored) if isinstance(scored, list) else None)
                    memo_bucket.move_to_end(key)
                    if len(memo_bucket) > self.NATIVE_MEMO_MAX:
                        memo_bucket.popitem(last=False)
            if not native_unsupported:
                result = (value, score, raw)
                scored = getattr(owner, 'last_scored_readings', None)
                if use_fast and level in EXP_TABLE and isinstance(scored, list):
                    # Rust records medium readings only when the fast-tier vote failed.
                    self._fast_outcome(not scored)
                if value is None:
                    total = EXP_TABLE.get(level)
                    if (isinstance(scored, list) and scored
                            and [text for text, _ in scored] == self.last_readings[:len(scored)]):
                        parsed_readings = [(parse(text, total), var_score, text) for text, var_score in scored]
                    else:
                        parsed_readings = [(parse(text, total), score, text) for text in self.last_readings]
                    result = self.judged(image, key, parsed_readings) or result
                    value = result[0]
                if value is not None:
                    self._store_cache(key, result, observed_at, self.last_readings)
                return (*result, False)
        total = EXP_TABLE.get(level)
        # Neutral RGB keeps white glyphs while suppressing the original green bar.
        # The EXP-labelled HUD has green brackets: grayscale preserves those.
        rgb_image = image if image.mode == 'RGB' else image.convert('RGB')
        neutral = None
        grayscale = None

        def get_neutral():
            nonlocal neutral
            if neutral is None:
                neutral = ImageOps.autocontrast(Image.fromarray(np.asarray(rgb_image).min(axis=2)))
            return neutral

        def get_grayscale():
            nonlocal grayscale
            if grayscale is None:
                grayscale = ImageOps.autocontrast(ImageOps.grayscale(rgb_image))
            return grayscale

        def run_variant(ocr, prepared, scale=4, border=20):
            # Cap upscaling on high-DPI / Retina macOS crops (already 2x taller) so we do not
            # inflate 50px crops to 200px before PaddleOCR immediately shrinks them back to 48px.
            target_h = 80 if scale >= 4 else 64
            eff_scale = max(1, min(scale, round(target_h / max(1, image.height))))
            if eff_scale > 1:
                prepared = prepared.resize((image.width * eff_scale, image.height * eff_scale))
            prepared = ImageOps.expand(prepared, border, fill=0)
            arr = np.asarray(prepared if prepared.mode == 'RGB' else prepared.convert('RGB'))
            lock = getattr(self.engine, 'fast_lock', None) if ocr is self.fast else getattr(self.engine, 'medium_lock', None)
            if lock is not None:
                with lock:
                    output = ocr(arr)
            else:
                output = ocr(arr)
            texts = output.txts if output.txts is not None else ()
            scores = output.scores if output.scores is not None else ()
            raw = ''.join(texts)
            return (parse(raw, total), min(scores) if len(scores) else 0, raw)

        fast_readings = []
        if use_fast and self.fast is not None and total:
            first = run_variant(self.fast, rgb_image, scale=2, border=10)
            fast_readings.append(first)
            labelled = bool(re.match(r'^EXP[.:]?(?=\d)', re.sub(r'\s+', '', first[2]), re.IGNORECASE))
            second_img, third_img = (get_grayscale, get_neutral) if labelled else (get_neutral, get_grayscale)
            fast_readings.append(run_variant(self.fast, second_img(), scale=2, border=10))
            fast_votes = Counter(v for v, s, _ in fast_readings
                                 if v is not None and s >= self.FAST_MIN_SCORE and _agrees(v, total))
            winner = fast_votes.most_common(1)
            if not (winner and winner[0][1] >= 2):
                fast_readings.append(run_variant(self.fast, third_img(), scale=2, border=10))
                fast_votes = Counter(v for v, s, _ in fast_readings
                                     if v is not None and s >= self.FAST_MIN_SCORE and _agrees(v, total))
                winner = fast_votes.most_common(1)
            if winner and winner[0][1] >= 2:
                value = winner[0][0]
                matching = [entry for entry in fast_readings if entry[0] == value and entry[1] >= self.FAST_MIN_SCORE]
                self.last_readings = [entry[2] for entry in fast_readings]
                result = (value, min(entry[1] for entry in matching), matching[0][2])
                self._store_cache(key, result, observed_at, self.last_readings)
                self._fast_outcome(True)
                return (*result, False)
            self._fast_outcome(False)

        readings = []
        def recognize(prepared):
            readings.append(run_variant(self.engine, prepared))
        recognize(rgb_image)
        if fast_readings and not any(any(ch.isdigit() for ch in entry[2]) for entry in (readings[0], *fast_readings)):
            self.last_readings = [readings[0][2]]
            return (None, readings[0][1], readings[0][2], False)
        if fast_readings and total and readings[0][0] is not None and readings[0][1] >= self.CROSS_MIN_SCORE and _agrees(readings[0][0], total):
            med_val, med_score, med_raw = readings[0]
            cross = [entry for entry in fast_readings
                     if entry[1] >= self.CROSS_MIN_SCORE and entry[0] == med_val]
            if cross:
                self.last_readings = [med_raw, *(entry[2] for entry in fast_readings)]
                result = (med_val, min(med_score, max(entry[1] for entry in cross)), med_raw)
                self._store_cache(key, result, observed_at, self.last_readings)
                return (*result, False)
        labelled_hud = bool(re.match(r'^EXP[.:]?(?=\d)', re.sub(r'\s+', '', readings[0][2]), re.IGNORECASE))
        recognize(get_grayscale() if labelled_hud else get_neutral())
        initially_agreed = readings[0][0] is not None and readings[0][0]==readings[1][0] and min(readings[0][1],readings[1][1])>=.85
        if not initially_agreed:
            recognize(get_neutral() if labelled_hud else get_grayscale())
        self.last_readings = [entry[2] for entry in readings]
        votes = Counter(value for value,score,raw in readings if value is not None and score>=.85)
        winner = votes.most_common(1)
        if winner and winner[0][1]>=2:
            value = winner[0][0]
            matching = [entry for entry in readings if entry[0]==value and entry[1]>=.85]
            result = (value,min(entry[1] for entry in matching),matching[0][2])
            self._store_cache(key, result, observed_at, self.last_readings)
        else:
            # Fallback: two confident reads with the same digits, checked against the level total.
            total = EXP_TABLE.get(level)
            confident = [(_digit_reading(raw,total),score,raw) for value,score,raw in readings if score>=.85]
            digit_votes = Counter(value for value,score,raw in confident if value is not None)
            if len(digit_votes)==1 and digit_votes.most_common(1)[0][1]>=2:
                value = digit_votes.most_common(1)[0][0]
                matching = [entry for entry in confident if entry[0]==value]
                result = (value,min(entry[1] for entry in matching),matching[0][2])
                self._store_cache(key, result, observed_at, self.last_readings)
            else:
                result = self.judged(image, key, readings)
                if result is None:
                    result = (None,readings[0][1],readings[0][2])
                else:
                    self._store_cache(key, result, observed_at, self.last_readings)
        return (*result,False)


class Session:
    def __init__(self, level=None):
        self.level = level
        self.reset()

    def reset(self):
        self.created_wall = time.time()
        self.created_monotonic = time.monotonic()
        self.first = self.last = None
        self.baseline_candidate = None
        self.last_observed = None
        self.restored = False
        self.character_name = None
        self.character_conflict = False
        self.exp_buff_intervals = {}
        self.exp_buffs_dirty = False
        self.meso = meso.SessionMeso()
        self.meso_start_at = None
        self.meso_start_frame = None
        self.meso_dirty = False
        self.potions = potions.SessionPotions()
        self.potions_dirty = False
        self.session_id = time.strftime('%Y%m%d-%H%M%S') + f'-{time.time_ns()%1000000000:09d}'
        self.started = None
        self.rate_anchor = None
        self.rate_anchor_kind = None
        self.ended = None
        self.samples = deque()
        self.rows = []
        self.persisted_rows = 0
        self.ledger_dirty = False
        self.total = EXP_TABLE.get(self.level)
        self.pending = None
        self.confirmations = 0
        self.blocked = False
        self.stop_reason = ''
        self.mismatch_count = 0
        self.decrease_candidate = None
        self.decrease_count = 0
        self.small_decrease_count = 0
        self.small_decrease_at = None
        self.pending_jump = None
        self.positive_rates = deque(maxlen=8)
        self.minute_snapshots = []
        self.valid_minute = {'one': None, 'six': None}
        self.level_ups = []
        self.first_gain = 0  # EXP of the packet that started the hunt timer
        self.hunt_points = []  # (hunting seconds, counted EXP gain) at each gain
        self.last_gain_at = None
        self.gap_closed = 0.0
        self.gap_gain = 0
        self.last_gap = None
        self.resume_boundary_pending = False
        self.map_segments = map_segments.MapSegments()

    def accept(self, value, now, corroborated=False, baseline_verified=False):
        now = round(now, 3)  # Match the precision of the saved observation ledger.
        if self.blocked or self.ended is not None:
            return self.stop_reason
        if not math.isfinite(now) or (self.last_observed is not None and now <= self.last_observed):
            return '이전 관측 무시'
        previous_observed = self.last_observed
        self.last_observed = now
        exp, pct = value
        # Validate BOTH fields before treating a lower OCR result as a real loss.
        from temporal_ocr import consistent_value
        if not consistent_value(value, self.total, self.level):
            self.baseline_candidate = None
            self.decrease_count = 0
            self.small_decrease_count = 0
            self.small_decrease_at = None
            if self.last:
                self.mismatch_count = self.mismatch_count+1 if previous_observed is not None and now-previous_observed <= 10 else 1
                if self.mismatch_count >= 3:
                    return f'연속 불일치 {self.mismatch_count}회 · 마지막 정상값 유지 · 재인식 중'
            return '레벨/숫자/퍼센트 불일치 · 반영 보류'
        self.mismatch_count = 0
        if self.first is None and not baseline_verified:
            if self.baseline_candidate is None or self.baseline_candidate[0] != value or now-self.baseline_candidate[1] > 10:
                self.baseline_candidate = (value, now)
                return '시작값 재확인 중 · 잠시 경험치 획득 대기'
            if now-self.baseline_candidate[1] < .5:
                return '다음 실제 캡처에서 시작값 재확인'
            self.baseline_candidate = None
        if self.last and exp >= self.last[0] and pct < self.last[1]:
            self.small_decrease_count = 0
            self.small_decrease_at = None
            return '퍼센트 오인식 의심 · 반영 보류'
        if self.last and exp < self.last[0]:
            self.pending_jump = None
            loss = self.last[0] - exp
            if pct > self.last[1]-.019999 or loss <= max(100, (self.total or 0)*.0002):
                # OCR correction and a genuine small loss are indistinguishable.
                # Stop on repeated corroborated conflicts; never rewrite the ledger.
                if corroborated:
                    self.small_decrease_count = (self.small_decrease_count+1
                        if self.small_decrease_at is not None and 0 < now-self.small_decrease_at <= 10 else 1)
                    self.small_decrease_at = now
                    if self.small_decrease_count >= 3:
                        self.blocked = True
                        self.stop_reason = '작은 감소 충돌 3회 · 오인식/실제 감소 확인 후 새 측정'
                        return self.stop_reason
                else:
                    self.small_decrease_count = 0
                    self.small_decrease_at = None
                return '작은 감소값 재확인 · 기존 값 유지'
            self.small_decrease_count = 0
            self.small_decrease_at = None
            if self.decrease_count and previous_observed is not None and now-previous_observed <= 10:
                self.decrease_count += 1
            else:
                self.decrease_candidate, self.decrease_count = value, 1
            if self.decrease_count >= 3:
                self.blocked = True
                self.stop_reason = '유효한 감소 3회 · 사망/레벨 확인 후 새 측정'
                return self.stop_reason
            return '감소값 재확인 · 기존 값 유지'
        self.decrease_candidate, self.decrease_count = None, 0
        self.small_decrease_count = 0
        self.small_decrease_at = None
        confirmed_start = now
        if self.last and exp > self.last[0]:
            gap = max(.001, now-self.samples[-1][0])
            rate = statistics.median(self.positive_rates) if self.positive_rates else 0
            threshold = max(1000000, (self.total or 0)*.005, rate*gap*6)
            if exp-self.last[0] > threshold:
                if self.pending_jump and now-self.pending_jump[1] <= 10 and exp >= self.pending_jump[0][0]:
                    confirmed_start = self.pending_jump[1]
                else:
                    self.pending_jump = (value, now)
                    return '큰 증가값 다음 화면 재검증 중'
        self.pending_jump = None
        if self.last and exp > self.last[0]:
            self.positive_rates.append((exp-self.last[0])/max(.001,now-self.samples[-1][0]))
        self.pending = value
        self.confirmations += 1
        if self.first is None:
            self.first = value
            if self.total is None:
                self.total = exp/(pct/100) if pct > 0 else None
        elif self.started is None and exp > self.first[0]:
            self.started = confirmed_start
            self.first_gain = exp-self.first[0]
            self.establish_rate_anchor(now, exp, boundary=self.resume_boundary_pending)
        if self.total is None and pct > 0: self.total = exp/(pct/100)
        boundary = self.resume_boundary_pending
        self._account_observation(now, exp, boundary)
        self.resume_boundary_pending = False
        self.last = value
        self.samples.append((now, exp))
        self._advance_minute_snapshots()
        while len(self.samples) > 1 and self.samples[1][0] < now-360:
            self.samples.popleft()
        wall = time.time()+now-time.monotonic()
        stamp = time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(wall))+f'.{int(wall%1*1000):03d}'
        phase = 'waiting' if self.started is None else 'hunting_resume' if boundary else 'hunting'
        self.rows.append((stamp, exp, pct, round(self.elapsed(now),3), exp-self.first[0], phase))
        return '기준 확보 · 첫 경험치 증가 대기' if self.started is None else '측정 중 · 숫자/퍼센트 검증'

    def _account_observation(self, stamp, exp, boundary=False):
        """Record each EXP gain along the continuous hunting timer."""
        if self.started is None:
            return
        if self.last_gain_at is None:
            self.last_gain_at = stamp
            self.hunt_points.append((0.0, exp-self.first[0]))
        elif self.samples:
            previous_stamp, previous_exp = self.samples[-1]
            span = stamp-previous_stamp
            if boundary or (span > MAX_BOUNDARY_GAP and round(span, 3) > MAX_BOUNDARY_GAP):
                self.last_gap = (previous_stamp, stamp)
            if exp > previous_exp:
                self.last_gain_at = stamp
                self._add_hunt_point(stamp, exp)

    def _add_hunt_point(self, stamp, exp):
        hunted = max(0.0, stamp-self.started)
        points = self.hunt_points
        points.append((hunted, exp-self.first[0]))
        cutoff = hunted - HUNT_WINDOW_KEEP
        drop = 0
        limit = len(points) - 2
        while drop < limit and points[drop + 1][0] < cutoff:
            drop += 1
        if drop:
            del points[:drop]

    def hunt_gained_at(self, moment):
        """Cumulative gain at an elapsed time, using the first gain as the origin."""
        i = bisect.bisect_right(self.hunt_points, moment+TIME_EPS, key=_stamp)
        return self.hunt_points[max(0, i-1)][1]

    def hunt_gain(self, seconds, now):
        """EXP gained over the last `seconds` of elapsed hunting time.

        Returns (gain, covered seconds) or None before the first gain."""
        if self.started is None or not self.hunt_points:
            return None
        hunted = self.elapsed(now)
        start = max(0.0, hunted-seconds)
        return max(0, self.hunt_gained_at(hunted)-self.hunt_gained_at(start)), hunted-start

    def gap_seconds(self, now):
        return 0.0

    def idle(self, now):
        return 0.0

    def resting(self, now):
        return False

    def active_elapsed(self, now):
        return float(self.elapsed(now))

    def level_up(self, new_level, *, burning=False):
        """Continue across a level-up by moving history into the new level's EXP scale.

        On level-up the in-game EXP drops by the old level's requirement, so every
        stored EXP point shifts down by that amount; differences (gained, rates,
        minute totals) stay unchanged and new raw readings continue seamlessly.
        """
        old = self.level
        if self.first is None or self.blocked or self.ended is not None or old is None or new_level is None or new_level <= old:
            return False
        max_jump = 3 if (burning and old < BURNING_MAX_LEVEL) else (2 if old < 100 else 1)
        if new_level - old > max_jump:
            return False
        steps = list(range(old, new_level))
        if burning and old < BURNING_MAX_LEVEL:
            cap = min(new_level, BURNING_MAX_LEVEL)
            steps = list(range(old, cap, 2)) + list(range(cap, new_level))
        if any(EXP_TABLE.get(level) is None for level in steps) or EXP_TABLE.get(new_level) is None:
            return False
        shift = sum(EXP_TABLE[level] for level in steps)
        self.first = (self.first[0]-shift, self.first[1])
        # Percent is not comparable across levels; 0.0 never trips the percent checks.
        self.last = (self.last[0]-shift, 0.0)
        self.samples = deque((stamp, exp-shift) for stamp, exp in self.samples)
        if self.rate_anchor is not None:
            self.rate_anchor = (self.rate_anchor[0], self.rate_anchor[1]-shift)
        self.pending = self.pending_jump = self.baseline_candidate = self.decrease_candidate = None
        self.decrease_count = self.small_decrease_count = self.mismatch_count = 0
        self.small_decrease_at = None
        self.level, self.total = new_level, EXP_TABLE[new_level]
        self.level_ups.append((old, new_level, shift))
        return True

    def _boundary_exp(self, stamp):
        if stamp <= self.started: return float(self.first[0]), 0.0
        value, gap = self._interpolate(stamp)
        return value, round(gap, 3) if gap is not None else None

    def _interpolate(self, stamp):
        points = self.samples
        if len(points) < 2:
            return None, None
        i = bisect.bisect_left(points, stamp-TIME_EPS, key=_stamp)
        if i == len(points):
            return None, None
        right, value = points[i]
        if abs(stamp-right) <= TIME_EPS:
            return float(value), 0.0
        if i == 0:
            return None, None
        left, previous = points[i-1]
        ratio = (stamp-left)/(right-left)
        return previous+(value-previous)*ratio, right-left

    def establish_rate_anchor(self, stamp, exp, boundary=False):
        if self.rate_anchor is not None:
            return
        if not boundary and self.samples and 0 < round(stamp-self.samples[-1][0], 3) <= MAX_BOUNDARY_GAP:
            self.rate_anchor = self.samples[-1]
            self.rate_anchor_kind = 'previous_observation'
        else:
            # Without a recent baseline, exclude the first packet from the rate
            # instead of assigning it zero acquisition time. Total EXP is intact.
            self.rate_anchor = (stamp, exp)
            self.rate_anchor_kind = 'first_increase'

    def rate_estimate(self, now, window=180):
        from rates import estimate
        return estimate(self.samples, self.rate_anchor, now, self.ended, window,
                        continuous_since=self.last_gap[1] if self.last_gap else self.started)

    def _advance_minute_snapshots(self):
        if self.started is None: return
        elapsed = self.samples[-1][0]-self.started
        if elapsed < (len(self.minute_snapshots)+1)*60 - .0005:
            return
        completed = round(elapsed*1000)//60000
        while len(self.minute_snapshots) < completed:
            index = len(self.minute_snapshots)+1
            exp, gap = self._boundary_exp(self.started+index*60)
            cumulative = max(0.0,exp-self.first[0]) if exp is not None and gap <= MAX_BOUNDARY_GAP else None
            previous = self.minute_snapshots[-1] if self.minute_snapshots else {'cumulative':0,'gap':0}
            # The hunt timer starts at the first gain. The six-minute window
            # uses that observation as its starting EXP until it slides forward.
            oldest = self.minute_snapshots[index-7] if index > 6 else {'cumulative':self.first_gain,'gap':0}
            snapshot = {'index':index,'cumulative':cumulative,
                'one':max(0.0,cumulative-previous['cumulative']) if cumulative is not None and previous['cumulative'] is not None else None,
                'six':max(0.0,cumulative-oldest['cumulative']) if cumulative is not None and oldest['cumulative'] is not None else None,
                'gap':gap, 'estimated':max(gap or 0,previous['gap'] or 0,oldest['gap'] or 0)>5}
            if self.last_gap:
                left, right = self.last_gap
                end = self.started+index*60
                for key, span in (('one', 1), ('six', 6)):
                    start = self.started+max(0, index-span)*60
                    if left < end-TIME_EPS and start < right-TIME_EPS:
                        snapshot[key] = None
            self.minute_snapshots.append(snapshot)
            for key in self.valid_minute:
                if snapshot[key] is not None:
                    self.valid_minute[key] = snapshot

    def minute_result(self):
        return self.minute_snapshots[-1] if self.minute_snapshots else None

    def elapsed(self, now):
        if self.started is None: return 0
        seconds = (self.ended if self.ended is not None else now) - self.started
        whole = round(seconds)
        return max(0, float(whole) if abs(seconds-whole) <= TIME_EPS else seconds)

    def trim_after(self, cutoff):
        """Drop trailing flat observations after `cutoff` (used on AFK auto-end)."""
        if self.started is None or self.last is None or cutoff is None or cutoff < self.started:
            return
        max_elapsed = round(cutoff - self.started, 3)
        final_gained = self.gained
        while (len(self.rows) > 1
               and self.rows[-1][5] in ('hunting', 'hunting_resume')
               and self.rows[-1][3] > max_elapsed
               and self.rows[-1][4] == final_gained):
            self.rows.pop()
            self.ledger_dirty = True
        # Rebuild the two windows and last interruption in a single pass.
        # Keep one predecessor for the left boundary of each window.
        samples, gains = deque(), deque()
        gap = None
        for _, _, _, elapsed, gained, phase in self.rows:
            if phase not in ('hunting', 'hunting_resume') or elapsed > max_elapsed:
                continue
            stamp = self.started + elapsed
            if samples and (phase == 'hunting_resume' or round(stamp-samples[-1][0], 3) > MAX_BOUNDARY_GAP):
                gap = (samples[-1][0], stamp)
            samples.append((stamp, self.first[0]+gained))
            while len(samples) > 1 and samples[1][0] < cutoff-360:
                samples.popleft()
            if not gains or gained > gains[-1][1]:
                gains.append((max(0.0, elapsed) if gains else 0.0, gained))
                while len(gains) > 2 and gains[1][0] < max_elapsed-HUNT_WINDOW_KEEP:
                    gains.popleft()
        if samples:
            if (self.rate_anchor is not None and self.rate_anchor[0] < samples[0][0]
                    and cutoff-360 <= samples[0][0] <= cutoff):
                samples.appendleft(self.rate_anchor)
            self.samples = samples
            self.hunt_points = list(gains)
        else:
            while len(self.samples) > 1 and self.samples[-1][0] > cutoff and self.samples[-1][1] == self.last[0]:
                self.samples.pop()
            if self.samples and self.samples[-1][0] > cutoff and self.samples[-1][1] == self.last[0]:
                self.samples[-1] = (cutoff, self.samples[-1][1])
            while len(self.hunt_points) > 1 and self.hunt_points[-1][0] > max_elapsed and self.hunt_points[-1][1] == final_gained:
                self.hunt_points.pop()
        if self.last_gap and self.last_gap[1] > cutoff:
            self.last_gap = gap
        while self.minute_snapshots and self.minute_snapshots[-1]['index'] * 60 > max_elapsed:
            self.minute_snapshots.pop()
        self.valid_minute = {'one': None, 'six': None}
        for snapshot in self.minute_snapshots:
            for key in self.valid_minute:
                if snapshot[key] is not None:
                    self.valid_minute[key] = snapshot
        if self.last_observed is not None:
            self.last_observed = min(self.last_observed, cutoff)
        if self.exp_buff_intervals:
            clamped_end = round(max_elapsed, 2)
            trimmed_buffs = {}
            buffs_changed = False
            for kind, spans in self.exp_buff_intervals.items():
                if not isinstance(spans, list):
                    continue
                kept = []
                for span in spans:
                    if not (isinstance(span, list) and len(span) == 2):
                        kept.append(span)
                        continue
                    start_sec, end_sec = span
                    if start_sec >= max_elapsed or clamped_end <= start_sec:
                        buffs_changed = True
                        continue
                    if end_sec > max_elapsed:
                        kept.append([start_sec, clamped_end])
                        buffs_changed = True
                    else:
                        kept.append(span)
                if kept:
                    trimmed_buffs[kind] = kept
            if buffs_changed:
                self.exp_buff_intervals = trimmed_buffs
                self.exp_buffs_dirty = True

    def finish(self, now, reason):
        if self.ended is None:
            self.ended = now
            self.stop_reason = reason

    def recent_gained(self, seconds, now):
        """Interpolate only the left boundary; hold latest value, never extrapolate.

        Return None when freshness or boundary coverage is insufficient.
        """
        if self.ended is not None: now = self.ended
        if not self.samples: return 0.0
        end, current = self.samples[-1]
        if now-end > 6.0:
            return None
        cutoff = now-seconds
        if cutoff <= self.samples[0][0]:
            baseline = self.samples[0][1]
        elif cutoff >= end:
            return 0.0
        else:
            baseline, gap = self._interpolate(cutoff)
            if gap > MAX_BOUNDARY_GAP:
                return None
        return max(0.0, current-baseline)

    @property
    def gained(self):
        return self.last[0] - self.first[0] if self.first is not None else 0

    def stats(self, now):
        if self.first is None:
            return 0, 0, 0, None
        rate = self.rate_estimate(now)
        hourly = (rate['cumulative'] or 0)*60
        recent = (rate['recent'] or 0)*60
        eta = (self.total-self.last[0]) / hourly * 3600 if hourly > 0 and self.total else None
        return self.gained, hourly, recent, eta

_LEDGER_HEADER_LINE = ','.join(LEDGER_HEADER)


def _read_ledger(path):
    """Parse once into Session.rows, preserving column order independence."""
    _float = float
    _int = int
    _inf = math.inf
    _intern = sys.intern
    phases = {
        'hunting': _intern('hunting'),
        'waiting': _intern('waiting'),
        'hunting_resume': _intern('hunting_resume'),
    }
    rows = []
    append = rows.append
    with path.open(encoding='utf-8-sig', newline='') as stream:
        first_raw = stream.readline()
        if not first_raw:
            return []
        first_line = first_raw.rstrip('\r\n')
        if first_line == _LEDGER_HEADER_LINE:
            try:
                for line in stream:
                    s = line.rstrip('\r\n')
                    if not s:
                        continue
                    if '"' in s:
                        fields = next(csv.reader((s,)))
                        wall, raw, pct_s, elapsed_s, gained, phase = fields
                    else:
                        wall, raw, pct_s, elapsed_s, gained, phase = s.split(',')
                    elapsed = _float(elapsed_s)
                    pct = _float(pct_s)
                    if not (0.0 <= elapsed < _inf and -_inf < pct < _inf):
                        raise ValueError('Invalid recorded time or percentage')
                    append((wall, _int(raw), pct, elapsed, _int(gained), phases.get(phase) or _intern(phase)))
            except (IndexError, ValueError, csv.Error) as exc:
                if isinstance(exc, ValueError) and str(exc) == 'Invalid recorded time or percentage':
                    raise
                if isinstance(exc, ValueError) and 'unpack' not in str(exc):
                    raise
                raise ValueError('Incomplete observation ledger') from exc
            return rows
        stream.seek(0)
        try:
            reader = csv.reader(stream)
            header = next(reader, None)
            if not header:
                return []
            columns = itemgetter(*(header.index(name) for name in LEDGER_HEADER))
            for fields in reader:
                if not fields:
                    continue
                wall, raw, pct_s, elapsed_s, gained, phase = columns(fields)
                elapsed = _float(elapsed_s)
                pct = _float(pct_s)
                if not (0.0 <= elapsed < _inf and -_inf < pct < _inf):
                    raise ValueError('Invalid recorded time or percentage')
                append((wall, _int(raw), pct, elapsed, _int(gained), phases.get(phase) or _intern(phase)))
        except (IndexError, csv.Error) as exc:
            raise ValueError('Incomplete observation ledger') from exc
    return rows


def load_saved_session(path, level, now):
    """Restore accepted observations as a frozen record; never re-run OCR or filters."""
    path = Path(path)
    rows = _read_ledger(path)
    if not rows: return None
    last_elapsed = rows[-1][3]
    final_elapsed = last_elapsed
    state = {}
    try:
        candidate = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
        if isinstance(candidate, dict) and candidate.get('version', 0) >= 4:
            baseline_ok = candidate.get('baseline') == list(rows[0][1:3])
            exact = (baseline_ok and candidate.get('samples') == len(rows)
                     and candidate.get('last') == list(rows[-1][1:3]))
            if exact:
                saved_elapsed = float(candidate['elapsed_seconds'])
                if math.isfinite(saved_elapsed) and saved_elapsed + 1e-3 >= last_elapsed:
                    final_elapsed, state = max(saved_elapsed, last_elapsed), candidate
            elif baseline_ok:
                # Ungraceful shutdown left JSON summary slightly behind or ahead of CSV.
                # Keep durable session metadata while deriving timing/rate_anchor from CSV rows.
                state = {
                    k: candidate[k] for k in (
                        'exp_buff_intervals_seconds', 'meso', 'potions',
                        'character_name', 'character_conflict', 'blocked',
                        'stop_reason', 'level_ups', 'map_segments',
                    ) if k in candidate
                }
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    session = Session(level=level)
    session.rows = rows
    last_wall = datetime.fromisoformat(rows[-1][0]).timestamp()
    session.session_id = path.stem
    buffs = state.get('exp_buff_intervals_seconds')
    if isinstance(buffs, dict):
        session.exp_buff_intervals = buffs
    session.meso = meso.SessionMeso(state.get('meso'))
    session.potions = potions.SessionPotions(state.get('potions'))
    session.map_segments = map_segments.MapSegments.from_summary(state.get('map_segments'))
    nickname = state.get('character_name')
    session.character_conflict = state.get('character_conflict') is True
    if isinstance(nickname, str) and not session.character_conflict:
        session.character_name = nickname
    last_observed_at = now-(final_elapsed-last_elapsed)
    hunting_phases = ('hunting', 'hunting_resume')
    first_hunt = next((row for row in rows if row[5] in hunting_phases), None)
    if first_hunt:
        session.started = now-final_elapsed
        session.first_gain = first_hunt[4]
        start_wall = datetime.fromisoformat(first_hunt[0]).timestamp()-first_hunt[3]
    # Parse saved level-ups first so if shutdown/crash happened right after level_up()
    # before a post-level-up CSV row was written, we still shift history onto the final level's scale.
    saved_level_ups = []
    if isinstance(state.get('level_ups'), list):
        saved_level_ups = [tuple(step) for step in state['level_ups']
                           if isinstance(step, list) and len(step) == 3
                           and all(type(value) is int for value in step)]
    first_raw = rows[0][1]
    csv_offset = rows[-1][1]-first_raw-rows[-1][4]
    expected_shift = sum(step[2] for step in saved_level_ups)
    unrecorded_level_up = bool(saved_level_ups) and -expected_shift < csv_offset
    offset = -expected_shift if unrecorded_level_up else csv_offset
    base_exp = first_raw + offset
    started = session.started
    samples = session.samples
    samples_append = samples.append
    samples_popleft = samples.popleft
    hunt_dq = deque()
    hunt_append = hunt_dq.append
    hunt_popleft = hunt_dq.popleft
    minute_snapshots = session.minute_snapshots
    advance_minutes = session._advance_minute_snapshots
    next_minute_mark = 60.0 - .0005
    first_exp = None
    last_gain_at = None
    saved_anchor = state.get('rate_anchor')
    saved_anchor_valid = (
        isinstance(saved_anchor, list) and len(saved_anchor) == 2
        and all(type(value) is int for value in saved_anchor)
    )
    hunting_set = {'hunting', 'hunting_resume'}
    samples_keep_from = last_elapsed - 370.0
    hunt_keep_from = last_elapsed - HUNT_WINDOW_KEEP - 10.0
    prev_sample = None
    last_row_exp = first_raw + offset
    last_row_pct = rows[0][2]
    for wall, _, pct, elapsed, gained, phase in rows:
        exp = base_exp + gained
        hunting = phase in hunting_set
        boundary = phase == 'hunting_resume'
        if started is not None:
            stamp = started + elapsed if hunting else min(started - .001, started + (datetime.fromisoformat(wall).timestamp() - start_wall))
        else:
            stamp = last_observed_at + (datetime.fromisoformat(wall).timestamp() - last_wall)
        if first_exp is None:
            first_exp = exp
            session.first = (exp, pct)
        if hunting and session.rate_anchor is None:
            if (saved_anchor_valid
                    and round(elapsed*1000)-10000 <= saved_anchor[0] <= round(elapsed*1000)
                    and saved_anchor[1] in (0, session.first_gain)):
                anchor_time = started + saved_anchor[0]/1000
                session.rate_anchor = (anchor_time, first_exp + saved_anchor[1])
                session.rate_anchor_kind = 'previous_observation' if anchor_time < stamp else 'first_increase'
                samples.clear()
                if anchor_time < stamp:
                    samples_append(session.rate_anchor)
                    prev_sample = session.rate_anchor
                else:
                    prev_sample = None
            else:
                if prev_sample is not None and not samples:
                    samples_append(prev_sample)
                session.establish_rate_anchor(stamp, exp, boundary)
        if hunting and started is not None:
            if last_gain_at is None:
                last_gain_at = stamp
                hunt_append((0.0, exp - first_exp))
            elif prev_sample is not None:
                previous_stamp, previous_exp = prev_sample
                span = stamp - previous_stamp
                if boundary or (span > MAX_BOUNDARY_GAP and round(span, 3) > MAX_BOUNDARY_GAP):
                    session.last_gap = (previous_stamp, stamp)
                if exp > previous_exp:
                    last_gain_at = stamp
                    hunted = 0.0 if stamp <= started else stamp - started
                    if elapsed >= hunt_keep_from or len(hunt_dq) < 2:
                        hunt_append((hunted, exp - first_exp))
                        cutoff = hunted - HUNT_WINDOW_KEEP
                        while len(hunt_dq) > 2 and hunt_dq[1][0] < cutoff:
                            hunt_popleft()
                    else:
                        hunt_dq[-1] = (hunted, exp - first_exp)
        last_row_exp, last_row_pct = exp, pct
        keep_sample = (started is None) or (not hunting) or (elapsed >= samples_keep_from)
        hit_minute = hunting and started is not None and stamp - started >= next_minute_mark
        if keep_sample:
            if not samples and prev_sample is not None:
                samples_append(prev_sample)
            samples_append((stamp, exp))
            if hit_minute:
                advance_minutes()
                next_minute_mark = (len(minute_snapshots) + 1) * 60 - .0005
            sample_cutoff = stamp - 360
            while len(samples) > 1 and samples[1][0] < sample_cutoff:
                samples_popleft()
        elif hit_minute:
            samples.clear()
            if prev_sample is not None:
                samples_append(prev_sample)
            samples_append((stamp, exp))
            advance_minutes()
            next_minute_mark = (len(minute_snapshots) + 1) * 60 - .0005
            samples.clear()
        prev_sample = (stamp, exp)
    if not samples and prev_sample is not None:
        samples_append(prev_sample)
    session.last = (last_row_exp, last_row_pct)
    session.last_gain_at = last_gain_at
    session.hunt_points = list(hunt_dq)
    if unrecorded_level_up and session.last is not None:
        session.last = (session.last[0], 0.0)
    if session.total is None and session.last[1]>0:
        session.total = session.last[0]/(session.last[1]/100)
    session.ended = now
    session.last_observed = session.samples[-1][0]
    session.blocked = bool(state.get('blocked', False))
    session.stop_reason = state.get('stop_reason', '')
    if saved_level_ups:
        session.level_ups = saved_level_ups
    session.restored = True
    session.persisted_rows = len(session.rows)
    return session

class MeasurementCore:
    """Measurement, OCR worker and record persistence shared by the Qt apps.

    The UI lives in qt_controller.SharedController, which subclasses this.
    """
    def restore_latest_record(self):
        folder = BASE/'records'
        if not folder.exists(): return
        candidates = sorted(
            (p for p in folder.glob('*.csv') if p.name != 'meso.csv'),
            key=lambda path: path.stat().st_mtime, reverse=True,
        )
        for path in candidates:
            try:
                state_path = path.with_suffix('.json')
                state = json.loads(state_path.read_text()) if state_path.exists() else {}
                if not isinstance(state, dict):
                    continue
                level = state.get('level',self.session.level)
                if level != self.session.level: continue
                restored = load_saved_session(path,level,time.monotonic())
                if restored is None: continue
                disp_exp, pct = (restored.rows[-1][1], restored.rows[-1][2]) if (restored.rows and restored.last[0] < 0) else restored.last
                display_text = f'{disp_exp:,} [{pct:.2f}%] · 기록'
                self.session = restored
                self.value.set(display_text)
                self.status.set('이전 기록 복구 · 시작 시 새 측정')
                return
            except (OSError,ValueError,KeyError,TypeError):
                continue

    def resume_handoff(self, path):
        """Resume only an explicitly supplied, recent update checkpoint in this boot."""
        try:
            data = json.loads(Path(path).read_text(encoding='utf-8'))
            stamp = float(data['snapshot_monotonic'])
            if (not 0 <= time.monotonic()-stamp <= 120 or data['running_before_update'] is not True
                    or data['boot_id'] != current_boot_id()
                    or data['session_id'] != self.session.session_id
                    or data['baseline'] != list(self.session.first or ()) or self.session.blocked):
                raise ValueError('Handoff does not match the current saved session')
            restored = load_saved_session(BASE/'records'/(self.session.session_id+'.csv'), self.session.level, stamp)
            if restored is None or (restored.started is None and data.get('phase') != 'waiting'):
                raise ValueError('No hunting session to resume')
            restored.ended = None
            restored.restored = False
            restored.stop_reason = ''
            restored.resume_boundary_pending = True
            self.session = restored
            self.running = True
            self.status.set('업데이트 완료 · 기존 측정 이어서 진행')
            return True
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log_error('업데이트 기록 이어받기', exc)
            self.status.set('업데이트 기록 확인 필요 · 정지 상태 유지')
            return False

    def change_level(self):
        try:
            level = self.level_var.get()
        except (ValueError, TypeError):
            self.level_var.set(self.session.level or 169)
            return
        if level == self.session.level: return
        if level not in EXP_TABLE:
            self.level_var.set(self.session.level or 169)
            self.status.set('경험치표가 없는 레벨')
            return
        if not self.finish_measurement('레벨 변경'):
            self.level_var.set(self.session.level or 169)
            return
        self.session = Session(level=level)
        self.value.set('경험치 대기 중')
        self.status.set('레벨 변경 · 시작으로 기준 재인식')
        self.save_config()

    def reset(self):
        was_running = self.running
        if not self.finish_measurement('새 측정'):
            self.status.set('저장 실패 · 기존 기록 유지 중')
            return False
        self.generation += 1
        self.session = Session(level=self.session.level)
        self.running = was_running
        self.value.set('경험치 대기 중')
        self.status.set('기준 인식 대기 · 첫 증가부터 타이머 시작')
        return True

    def finish_measurement(self, reason, *, ended_at=None, trim_trailing=False):
        self.running = False
        self.generation += 1
        if self.session.restored or self.session.first is None:
            return True
        if self.session.ended is not None and not (
            self.session.ledger_dirty or self.session.meso_dirty
            or self.session.exp_buffs_dirty or self.session.potions_dirty
        ):
            return True
        prev_ended, prev_reason = self.session.ended, self.session.stop_reason
        snapshot = None
        if trim_trailing and ended_at is not None:
            session = self.session
            snapshot = (
                list(session.rows), deque(session.samples), list(session.hunt_points),
                list(session.minute_snapshots), dict(session.valid_minute),
                session.last_observed, session.ledger_dirty, session.last_gap,
                {k: [list(sp) for sp in v] for k, v in session.exp_buff_intervals.items()},
                session.exp_buffs_dirty,
            )
            session.trim_after(ended_at)
        finish_at = ended_at if ended_at is not None else time.monotonic()
        self.session.finish(finish_at, reason)
        try:
            self.save_observation()
            self.save_warning = ''
            return True
        except OSError as exc:
            self.session.ended, self.session.stop_reason = prev_ended, prev_reason
            if snapshot is not None:
                session = self.session
                (session.rows, session.samples, session.hunt_points, session.minute_snapshots,
                 session.valid_minute, session.last_observed, session.ledger_dirty, session.last_gap,
                 session.exp_buff_intervals, session.exp_buffs_dirty) = snapshot
            log_error('최종 기록 저장', exc)
            self.save_warning = '최종 저장 실패 · CSV로 별도 보관'
            self.status.set('저장 실패 · 기록 유지 중 · 저장 위치 확인')
            return False

    def worker(self):
        while not self.stop.is_set():
            try:
                App._worker_run(self)
            except Exception as exc:
                self.worker_ready = False
                log_error('인식 스레드 초기화', exc)
                self.events.put((self.generation, None, '', 0, str(exc), time.monotonic(),
                                 {'initialization_error': True}))
                if self.stop.wait(2):
                    return
            else:
                return

    def _worker_run(self):
        try:
            import numpy as np
            import psutil
            process = psutil.Process()
            try:
                process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == 'nt' else 10)
            except (psutil.AccessDenied, OSError):
                pass
            load_control = LoadController()
            reader = None
            previous_capture = None
            recent_previous = None
            recent_failures = 0
            collect_recent = getattr(self, 'collect_recent', lambda: False)
            psutil.cpu_percent()  # Prime sampling; the first result is not meaningful.
            capture = None
            from PIL import Image, ImageOps

            def wait_recent(wait_until):
                while not self.stop.is_set() and not self.running and collect_recent():
                    remaining = wait_until - time.monotonic()
                    if remaining <= 0:
                        self.stop.wait(0)
                        break
                    if self.stop.wait(min(0.5, remaining)):
                        break

            def ensure_engine():
                nonlocal reader
                if self.engine is None:
                    self.engine = create_ocr_engine()
                register_shared_engine(self.engine)
                if reader is None:
                    reader = LineReader(self.engine)
                    reader.arbiter = getattr(self, 'jev_arbiter', None)
                    reader.native_memo_seconds = 2.0
                return self.engine

            self._ensure_ocr_engine = ensure_engine

            try:
                self.worker_ready = True
                while not self.stop.is_set():
                    recent = not self.running
                    if recent and not collect_recent():
                        self.stop.wait(.5); continue
                    if not recent:
                        recent_failures = 0
                    generation, region = self.generation, dict(self.region or {})
                    session = self.session
                    cycle_started = time.monotonic()
                    try:
                        cpu_started = sum(process.cpu_times()[:2])
                        system_load = psutil.cpu_percent()
                        if self.engine is not None:
                            ensure_engine()
                        from temporal_ocr import verify, save_rejected, save_conflict, usable_image
                        verification_wait = 0.0

                        def wait_for_confirmation(seconds):
                            nonlocal verification_wait
                            started = time.monotonic()
                            interrupted = self.stop.wait(seconds)
                            verification_wait += time.monotonic()-started
                            return interrupted

                        def take_frame(force=False, *, confirming=False):
                            nonlocal capture
                            capture_started = time.monotonic()
                            capture_wall = time.time()
                            custom_capture = getattr(self, 'capture_frame', None)
                            if recent:
                                if confirming:
                                    try:
                                        image = custom_capture(region, recent=True, confirming=True)
                                    except TypeError:
                                        image = custom_capture(region, recent=True)
                                else:
                                    image = custom_capture(region, recent=True)
                            else:
                                if callable(custom_capture):
                                    if confirming:
                                        try:
                                            image = custom_capture(region, confirming=True)
                                        except TypeError:
                                            image = custom_capture(region)
                                    else:
                                        image = custom_capture(region)
                                else:
                                    if capture is None:
                                        import mss
                                        capture = mss.MSS().__enter__()
                                    image = capture_image(capture, region)
                            capture_finished = time.monotonic()
                            observed = (capture_started+capture_finished)/2
                            capture_context = (image.info.get('window_id'), image.info.get('content_points'),
                                               image.info.get('window_region'), image.info.get('detected_level'),
                                               image.info.get('ui_kind'), image.info.get('capture_backend'), image.size)
                            pixels = np.asarray(image)
                            orange_hits = 0
                            try:
                                import cv2
                                orange_mask = cv2.inRange(pixels, (131, 61, 0), (255, 255, 79))
                                if cv2.countNonZero(orange_mask) * 50 > orange_mask.size:
                                    orange_cand = orange_mask > 0
                                    rc = pixels[:, :, 0][orange_cand].astype(np.uint16)
                                    gc = pixels[:, :, 1][orange_cand].astype(np.uint16)
                                    orange = int(np.count_nonzero(rc * 10 > gc * 11)) / orange_mask.size
                                else:
                                    orange = 0.0
                            except ImportError:
                                r = pixels[:, :, 0]
                                g = pixels[:, :, 1]
                                orange_cand = (r > 130) & (g > 60) & (pixels[:, :, 2] < 80)
                                if int(np.count_nonzero(orange_cand)) * 50 > orange_cand.size:
                                    rc = r[orange_cand].astype(np.uint16)
                                    gc = g[orange_cand].astype(np.uint16)
                                    orange = int(np.count_nonzero(rc * 10 > gc * 11)) / orange_cand.size
                                else:
                                    orange = 0.0
                            blank = not usable_image(image)
                            if blank or orange>.02:
                                value,score,raw,reused = None,0,'화면/설명창 가림 · 판독 보류',False
                                variants=[]
                                medium_checked = False
                            else:
                                ensure_engine()
                                level = image.info.get('detected_level', session.level)
                                allow_fast = recent or (session.first is not None
                                                        and session.decrease_count == 0
                                                        and session.small_decrease_count == 0)
                                decrease_rechecked = False
                                if allow_fast:
                                    value,score,raw,reused=reader.read(image,observed,force=force,level=level)
                                else:
                                    try:
                                        value,score,raw,reused=reader.read(image,observed,force=force,level=level,
                                                                           allow_fast=False)
                                    except TypeError:
                                        value,score,raw,reused=reader.read(image,observed,force=force,level=level)
                                prior = None
                                if recent:
                                    if (recent_previous and recent_previous[:2] == (generation, capture_context)
                                            and 0 < observed - recent_previous[2] <= MAX_BOUNDARY_GAP):
                                        prior = recent_previous[3]
                                else:
                                    prior = session.last
                                if (allow_fast and prior is not None and value is not None
                                        and value[0] < prior[0]
                                        and not getattr(reader, 'last_medium_only', False)
                                        and (getattr(reader, 'native', None) is not None
                                             or getattr(reader, 'fast', None) is not None)):
                                    # Fast mobile OCR can misread a bar-edge digit (e.g. 8 -> 3) as a tiny
                                    # decrease; always verify apparent decreases with PP-OCRv6_rec_medium.
                                    try:
                                        value,score,raw,reused=reader.read(image,observed,force=True,level=level,
                                                                           allow_fast=False)
                                        decrease_rechecked = True
                                    except TypeError:
                                        pass
                                variants=list(reader.last_readings)
                                medium_checked = ((not allow_fast) or decrease_rechecked
                                                  or bool(getattr(reader, 'last_medium_only', False)))
                            return dict(image=image,value=value,score=score,raw=raw,reused=reused,
                                        capture_context=capture_context,
                                        rejection_reason='blank' if blank else 'covered' if orange>.02 else None,
                                        observed_at=observed,covered=bool(orange>.02),variants=variants,
                                        medium_checked=medium_checked,
                                        capture_started=capture_started,capture_finished=capture_finished,
                                        capture_wall=capture_wall)
                        force = not recent and (session.first is None or session.pending_jump is not None
                                                or session.decrease_count > 0
                                                or session.small_decrease_count > 0 or session.mismatch_count > 0)
                        initial=take_frame(force)
                        observed_level=initial['image'].info.get('detected_level',session.level)
                        observed_total=EXP_TABLE.get(observed_level,session.total)
                        previous = session.last
                        if recent:
                            previous = None
                            if (recent_previous and recent_previous[:2] == (generation, initial['capture_context'])
                                    and 0 < initial['observed_at']-recent_previous[2] <= MAX_BOUNDARY_GAP):
                                previous = recent_previous[3]
                        selected,evidence,frames=verify(initial,lambda f: take_frame(f, confirming=True),observed_total,previous,
                            lambda: generation != self.generation or recent == self.running or self.stop.is_set()
                            or (recent and not collect_recent()), wait_for_confirmation,
                            level=observed_level)
                        has_fast_tier = reader is not None and (
                            getattr(reader, 'native', None) is not None
                            or getattr(reader, 'fast', None) is not None
                        )

                        def _recheck_with_medium(src_frames, prechecked=None):
                            from temporal_ocr import decide, pixel_hash
                            pre = prechecked or {}
                            re_frames = []
                            for f in src_frames:
                                if id(f) in pre:
                                    mv, ms, mr, mvar = pre[id(f)]
                                    re_frames.append(dict(f, value=mv, score=ms, raw=mr,
                                                          medium_checked=True, variants=mvar))
                                elif f.get('rejection_reason') is None and 'image' in f and not f.get('medium_checked'):
                                    lvl = f['image'].info.get('detected_level', session.level)
                                    try:
                                        fv, fs, fr, _ = reader.read(f['image'], f['observed_at'], force=True,
                                                                    level=lvl, allow_fast=False)
                                    except TypeError:
                                        fv, fs, fr = f['value'], f['score'], f['raw']
                                    re_frames.append(dict(f, value=fv, score=fs, raw=fr,
                                                          medium_checked=True, variants=list(reader.last_readings)))
                                else:
                                    re_frames.append(f)
                            idx, new_reason = decide(re_frames, observed_total, observed_level)
                            new_evidence = {
                                'checked': True, 'reason': new_reason, 'selected': idx,
                                'frames': [{'capture_time': f['observed_at'], 'value': f['value'],
                                            'score': float(f['score']), 'raw': f['raw'][:180],
                                            'pixel_hash': pixel_hash(f['image']) if 'image' in f else None,
                                            'rejection_reason': f.get('rejection_reason')} for f in re_frames],
                            }
                            return re_frames, (re_frames[idx] if idx is not None else None), new_evidence

                        if (not recent and selected is None
                                and evidence['reason'] in ('inconsistent', 'insufficient')
                                and frames and has_fast_tier
                                and any(f.get('rejection_reason') is None and 'image' in f for f in frames)):
                            re_frames, re_selected, re_evidence = _recheck_with_medium(frames)
                            if re_selected is not None:
                                frames, selected, evidence = re_frames, re_selected, re_evidence
                        elif (selected is not None and has_fast_tier
                              and not selected.get('medium_checked')
                              and selected.get('rejection_reason') is None and 'image' in selected
                              and (not recent or selected['image'].info.get('auto_confirmed'))
                              and (previous is None or selected['value'][0] != previous[0])):
                            # Even a stable fast-tier increase can misread an edge digit (e.g. 8->3);
                            # confirm new EXP totals once with medium-tier before committing to the ledger.
                            sel_lvl = selected['image'].info.get('detected_level', session.level)
                            try:
                                mv, ms, mr, _ = reader.read(
                                    selected['image'], selected['observed_at'], force=True,
                                    level=sel_lvl, allow_fast=False)
                            except TypeError:
                                mv = selected['value']
                            if mv is None or mv != selected['value']:
                                pre = {id(selected): (mv, ms, mr, list(reader.last_readings))}
                                frames, selected, evidence = _recheck_with_medium(frames, pre)
                        if evidence['reason']=='cancelled':continue
                        if recent:
                            frame = selected or frames[-1]
                            info = frame['image'].info
                            value = frame['value'] if selected and info.get('auto_confirmed') else None
                            stamp = frame['observed_at']
                            if value is not None:
                                recent_previous = (generation, frame['capture_context'], stamp, value)
                            elif evidence['reason'] == 'source_changed':
                                recent_previous = None
                            source = (generation, info.get('window_id'), observed_level,
                                      info.get('content_points'), info.get('ui_kind'))
                            self.events.put((generation, value, '', frame['score'], None, stamp,
                                             {'recent': True, 'source': source,
                                              'source_changed': evidence['reason'] == 'source_changed'}))
                            recent_failures = 0
                            work = max(0, time.monotonic()-cycle_started-verification_wait)
                            cpu = max(0, sum(process.cpu_times()[:2])-cpu_started)
                            period = max(2.0, load_control.period(system_load, work, cpu))
                            wait_recent(cycle_started + period)
                            continue
                        frame=selected or frames[-1]
                        image=frame['image'];observed_at=frame['observed_at']
                        self.preview_frame=(image.copy(),time.monotonic())
                        if previous_capture is not None and previous_capture[0] == generation:
                            self.scan_seconds = observed_at - previous_capture[1]
                        else:
                            self.scan_seconds = 0
                        previous_capture = (generation, observed_at)
                        details=dict(cached=frame['reused'],covered=frame['covered'],image=image.copy(),
                            ocr_engine='rust' if (reader is not None and reader.native is not None) else 'python',
                            full_game_image=image.info.get('full_game_image'),
                            capture_started_wall=frame['capture_wall'],
                            capture_finished_wall=frame['capture_wall']+frame['capture_finished']-frame['capture_started'],
                            capture_started_monotonic=frame['capture_started'],capture_finished_monotonic=frame['capture_finished'],
                            backend=image.info.get('capture_backend','unknown'),window_region=image.info.get('window_region'),
                            detected_level=image.info.get('detected_level'),auto_detected=image.info.get('auto_detected',False),
                            auto_confirmed=image.info.get('auto_confirmed',False),
                            ui_kind=image.info.get('ui_kind'),game_image_size=image.info.get('game_image_size'),
                            ui_verified_at=image.info.get('ui_verified_at'),
                            window_id=image.info.get('window_id'),window_title=image.info.get('window_title'),
                            content_points=image.info.get('content_points'),
                            window_bounds=image.info.get('window_bounds'),variants=frame['variants'],temporal=evidence,
                            verification_frames=frames or [initial])
                        if selected is None and evidence['reason'] != 'source_changed':
                            submit_diag = getattr(self, '_submit_diagnostic', None)
                            if callable(submit_diag):
                                submit_diag(
                                    '확인 이미지 저장',
                                    save_rejected, BASE/'records'/'verification-frames', frames, evidence)
                            else:
                                try: save_rejected(BASE/'records'/'verification-frames', frames, evidence)
                                except OSError as exc:
                                    details['verification_save_error'] = str(exc); log_error('확인 이미지 저장', exc)
                        elif selected is not None and session.last and selected['value'][0] < session.last[0]:
                            try:
                                save_conflict(BASE/'records'/'verification-frames',
                                    getattr(self, 'last_accepted_evidence', None), frames, evidence, session.last,
                                    session.session_id, generation)
                            except OSError as exc:
                                details['verification_save_error'] = str(exc); log_error('감소 충돌 이미지 저장', exc)
                        work_seconds = max(0, time.monotonic()-cycle_started-verification_wait)
                        cpu_seconds = max(0, sum(process.cpu_times()[:2])-cpu_started)
                        self.target_seconds = load_control.period(system_load, work_seconds, cpu_seconds)
                        details['work_seconds'] = work_seconds
                        details['cpu_seconds'] = cpu_seconds
                        details['hud_capture'] = image.info.get('hud_capture')
                        self.events.put((generation,frame['value'] if selected else None,frame['raw'],frame['score'],None,observed_at,details))
                    except Exception as exc:
                        if recent:
                            recent_failures += 1
                            recent_previous = None
                            self.events.put((generation, None, '', 0, str(exc), time.monotonic(),
                                             {'recent': True, 'source_changed': True}))
                            backoff = min(6.0, 2.0 + max(0, recent_failures - 1) * 1.0)
                            wait_recent(cycle_started + backoff)
                            continue
                        if isinstance(exc, subprocess.TimeoutExpired):
                            reason = '화면 캡처 시간 초과'
                        elif isinstance(exc, subprocess.CalledProcessError):
                            reason = f'화면 캡처 실패 (코드 {exc.returncode})'
                        else:
                            reason = str(exc)
                        from auto_hud import HudLevelChanged, HudNotFound
                        if not isinstance(exc, (HudNotFound, HudLevelChanged)):
                            log_error('캡처/인식', exc)
                        self.events.put((generation, None, '', 0, reason, time.monotonic(),
                                         {'level_changed':isinstance(exc,HudLevelChanged),
                                          'level_from':getattr(exc,'old',None),'level_to':getattr(exc,'level',None)}))
                    period = self.scan_period() if hasattr(self, 'scan_period') else self.target_seconds
                    self.stop.wait(max(0, period - (time.monotonic() - cycle_started)))
            finally:
                if capture is not None:
                    try:
                        capture.__exit__(None, None, None)
                    except Exception:
                        pass
        finally:
            backend = getattr(_capture_state,'backend',None)
            if backend is not None:
                try: backend.close()
                except Exception: pass
                del _capture_state.backend
            _capture_state.disabled = False

    SUMMARY_FLUSH_SECONDS = 5.0
    PREVIEW_PNG_FLUSH_SECONDS = 5.0
    AUDIT_UNCHANGED_SECONDS = 5.0

    def _submit_diagnostic(self, context, fn, *args):
        """Run rejected/conflict frame disk I/O off the capture loop (bounded queue, drop if busy)."""
        lock = getattr(self, '_diag_lock', None)
        if lock is None:
            lock = threading.Lock()
            self._diag_lock = lock
        if not lock.acquire(blocking=False):
            return
        def work():
            try:
                fn(*args)
            except OSError as exc:
                log_error(context, exc)
            finally:
                lock.release()
        try:
            threading.Thread(target=work, name='diag-save', daemon=True).start()
        except RuntimeError as exc:
            lock.release()
            log_error(context, exc)

    def save_observation(self, *, force_summary=False):
        import records_backup
        folder = BASE/'records'
        folder.mkdir(exist_ok=True)
        path = folder/(self.session.session_id+'.csv')
        temporary = path.with_suffix('.csv.tmp')
        with records_backup.RECORDS_IO_LOCK:
            first_write = self.session.persisted_rows == 0
            try:
                if self.session.ledger_dirty:
                    with temporary.open('w', newline='', encoding='utf-8-sig') as stream:
                        writer = csv.writer(stream)
                        writer.writerow(LEDGER_HEADER)
                        writer.writerows(self.session.rows)
                    temporary.replace(path)
                elif self.session.rows:
                    with path.open('a', newline='', encoding='utf-8-sig') as stream:
                        writer = csv.writer(stream)
                        if stream.tell() == 0:
                            # The file may have disappeared since the previous flush.
                            writer.writerow(LEDGER_HEADER)
                            writer.writerows(self.session.rows)
                            first_write = True
                        else:
                            writer.writerows(self.session.rows[self.session.persisted_rows:])
                self.session.persisted_rows = len(self.session.rows)
                self.session.ledger_dirty = False
            except OSError:
                self.session.ledger_dirty = True
                raise
            now = time.monotonic()
            last_flush = getattr(self, '_last_summary_flush', None)
            last_sid = getattr(self, '_last_summary_session', None)
            last_started = getattr(self, '_last_summary_started', None)
            must_flush = (
                force_summary or first_write or self.session.ended is not None
                or self.session.blocked or self.session.meso_dirty or self.session.exp_buffs_dirty
                or self.session.potions_dirty
                or last_sid != self.session.session_id
                or last_started != self.session.started
                or last_flush is None or now - last_flush >= self.SUMMARY_FLUSH_SECONDS
            )
            if must_flush:
                self.save_summary()

    def save_summary(self):
        folder = BASE/'records'
        folder.mkdir(exist_ok=True)
        rows = self.session.rows
        now = time.monotonic()
        # Raw endpoints match the CSV even after a level-up shifted the session scale.
        summary = {'version':5, 'app_version':APP_VERSION, 'timing':'first_increase',
                   'baseline': [rows[0][1], rows[0][2]] if rows else self.session.first,
                   'last': [rows[-1][1], rows[-1][2]] if rows else self.session.last,
                   'gained': self.session.gained,
                   'level_ups': [list(step) for step in self.session.level_ups],
                   'elapsed_seconds': self.session.elapsed(now),
                   'active_seconds': self.session.active_elapsed(now),
                   'idle_seconds': self.session.idle(now),
                   'gap_seconds': self.session.gap_seconds(now),
                   'gap_gain': self.session.gap_gain,
                   'samples': len(self.session.rows), 'blocked': self.session.blocked,
                   'ended': self.session.ended is not None, 'stop_reason':self.session.stop_reason,
                   'level': self.session.level, 'required_exp': self.session.total,
                   'required_exp_screenshot_verified': str(self.session.level) in EXP_METADATA.get('screenshot_verified', {}),
                   'minute_snapshot':self.session.minute_result()}
        if self.session.exp_buff_intervals:
            summary['exp_buff_intervals_seconds'] = self.session.exp_buff_intervals
        for name in ('meso', 'potions'):
            if data := getattr(self.session, name).as_dict():
                summary[name] = data
        segments = self.session.map_segments.as_summary(
            self.session.elapsed(now), self.session.gained, self.session.meso.observed_delta())
        if segments:
            summary['map_segments'] = segments
        if self.session.character_name:
            summary['character_name'] = self.session.character_name
        if self.session.character_conflict:
            summary['character_conflict'] = True
        # The character the user said they are playing; OCR and record edits take precedence.
        assigned = getattr(self, 'current_character', None)
        if assigned:
            summary['character_assigned'] = assigned
        if self.session.rate_anchor is not None:
            anchor_time, anchor_exp = self.session.rate_anchor
            summary['rate_anchor'] = [round((anchor_time-self.session.started)*1000),
                                      anchor_exp-self.session.first[0]]
        import records_backup
        with records_backup.RECORDS_IO_LOCK, records_backup.SHARED_JSON_LOCK:
            records_backup.atomic_write_json(folder/(self.session.session_id+'.json'), summary)
        self._last_summary_flush = now
        self._last_summary_session = self.session.session_id
        self._last_summary_started = self.session.started
        self.session.exp_buffs_dirty = False
        self.session.meso_dirty = False
        self.session.potions_dirty = False

    def remember_accepted_capture(self, previous_value, details):
        if previous_value != self.session.last:
            from temporal_ocr import remember_change
            self.last_accepted_evidence = remember_change(details.get('verification_frames', []),
                details.get('temporal', {}), self.session.session_id, self.generation, self.session.last)

    def save_audit(self, observed_at, value, raw, score, accepted, details):
        folder = BASE/'records'
        folder.mkdir(exist_ok=True)
        now_mono = time.monotonic()
        status_text = self.status.get()
        status_key = status_text.partition(' · 갱신 ')[0]
        temporal = details.get('temporal')
        temporal_reason = temporal.get('reason') if isinstance(temporal, dict) else None
        audit_sig = (self.session.session_id, accepted, value, raw[:180], self.session.last,
                     status_key, details.get('covered', False), details.get('verification_save_error'),
                     temporal_reason)
        prev_sig = getattr(self, '_last_audit_sig', None)
        prev_at = getattr(self, '_last_audit_at', None)
        if not (prev_sig == audit_sig and prev_at is not None
                and now_mono - prev_at < self.AUDIT_UNCHANGED_SECONDS):
            record = {'app_version':APP_VERSION,'time':time.time(),'capture_time_estimate':time.time()+observed_at-time.monotonic(),
                      'raw':raw[:180],'value':value,'ocr_score':float(score),'accepted':accepted,
                      'ocr_engine':details.get('ocr_engine'),
                      'cached':details.get('cached',False),'covered':details.get('covered',False),'backend':details.get('backend','unknown'),
                      'reason':status_text,'capture_interval':self.scan_seconds,'target':self.target_seconds,
                      'work_seconds':details.get('work_seconds'),'cpu_seconds':details.get('cpu_seconds'),
                      'hud_capture':details.get('hud_capture'),
                      'variants':details.get('variants',[]),'ui_kind':details.get('ui_kind'),
                      'game_image_size':details.get('game_image_size'),'temporal':details.get('temporal'),'verification_save_error':details.get('verification_save_error')}
            record.update(baseline=self.session.first, last=self.session.last,
                          baseline_candidate=self.session.baseline_candidate,
                          hunt_started_monotonic=self.session.started,
                          capture_started_wall=details.get('capture_started_wall'),
                          capture_finished_wall=details.get('capture_finished_wall'))
            with (folder/(self.session.session_id+'-audit.jsonl')).open('a',encoding='utf-8') as stream:
                stream.write(json.dumps(record,ensure_ascii=False)+'\n')
            self._last_audit_sig = audit_sig
            self._last_audit_at = now_mono
        frame = details.get('image')
        if frame is not None:
            import hashlib
            group = 'accepted' if accepted else 'rejected'
            if not hasattr(self, 'saved_frame_keys'): self.saved_frame_keys = {}
            if not hasattr(self, 'saved_frame_at'): self.saved_frame_at = {}
            prev_at = self.saved_frame_at.get(group)
            prev_key = self.saved_frame_keys.get(group)
            same_session = prev_key is not None and prev_key[0] == self.session.session_id
            if (not same_session or prev_at is None
                    or now_mono - prev_at >= self.PREVIEW_PNG_FLUSH_SECONDS):
                digest = hashlib.blake2b(frame.tobytes(), digest_size=16).digest()
                key = (self.session.session_id, frame.size, digest)
                if prev_key != key:
                    name = self.session.session_id+('-last-accepted.png' if accepted else '-last-rejected.png')
                    frame.save(folder/name)
                    self.saved_frame_keys[group] = key
                    self.saved_frame_at[group] = now_mono


# Backwards-compatible name used by tests and diagnostics.
App = MeasurementCore
