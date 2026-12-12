"""Back up hunting records and move them between computers.

A backup holds what the comparison view needs: each record's CSV and summary
JSON, plus the shared name files. Diagnostics (audit logs, captures) stay local.
Importing only adds: an existing record or name on this computer is never replaced.
"""
import json
import os
import re
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import tracker

RECORD = re.compile(r'\d{8}-\d{6}-\d+\.(csv|json)\Z')
SHARED = ('memos.json', 'character-names.json', 'segment-tags.json', 'map-names.json', 'stall-reasons.json', 'blocked-ack.json')
SHARED_JSON_LOCK = threading.RLock()
RECORDS_IO_LOCK = threading.RLock()
BACKUP_FOLDER = 'records-backups'
MAX_ENTRY = 64*1024*1024


def _resolve_exclusions(exclude_sessions):
    if callable(exclude_sessions):
        exclude_sessions = exclude_sessions()
    return set(exclude_sessions or ())


def _atomic_write_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f'.import-{path.stem}-', suffix=path.suffix)
    temporary = Path(tmp_name)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write_json(path, data, *, indent=2):
    """Write JSON atomically using a unique temporary file in the same directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    temporary = Path(tmp_name)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=indent)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def records_folder(base=None):
    return Path(base or tracker.BASE)/'records'


def backup_names(folder, *, exclude_sessions=None):
    folder = Path(folder)
    if not folder.is_dir():
        return []
    excluded = _resolve_exclusions(exclude_sessions)
    names = []
    for path in folder.iterdir():
        if not path.is_file():
            continue
        if RECORD.fullmatch(path.name):
            if path.stem in excluded:
                continue
            names.append(path.name)
        elif path.name in SHARED:
            names.append(path.name)
    return sorted(names)


def export_zip(destination, base=None, *, exclude_sessions=None):
    """Write a backup zip atomically; returns the number of records in it."""
    folder = records_folder(base)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=destination.parent, prefix='.backup-', suffix='.zip')
    temporary = Path(temporary)
    written_csv = 0
    try:
        with open(handle, 'wb') as stream, zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('planet-helper-backup.json', json.dumps(
                {'format': 1, 'app_version': tracker.APP_VERSION, 'created': time.time()}))
            with RECORDS_IO_LOCK, SHARED_JSON_LOCK:
                names = backup_names(folder, exclude_sessions=exclude_sessions)
                for name in names:
                    try:
                        archive.write(folder/name, f'records/{name}')
                        if name.endswith('.csv'):
                            written_csv += 1
                    except FileNotFoundError:
                        continue
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return written_csv


def _merge_maps(local, incoming, depth):
    """Add keys missing locally. depth=2 merges one level deeper (session -> {minute: tag})."""
    if not isinstance(incoming, dict):
        return local, 0
    added = 0
    for key, value in incoming.items():
        if key not in local:
            local[key] = value; added += 1
        elif depth > 1 and isinstance(local[key], dict) and isinstance(value, dict):
            local[key], more = _merge_maps(local[key], value, depth-1)
            added += more
    return local, added


def _write_json(path, data):
    atomic_write_json(path, data)


def _merge_existing_meso_marks(local_json_path, incoming_json_bytes):
    """Adopt post-hunt meso.marked classifications when local has none and incoming matches."""
    if not local_json_path.is_file():
        return False
    try:
        local = json.loads(local_json_path.read_text(encoding='utf-8'))
        incoming = json.loads(incoming_json_bytes.decode('utf-8'))
    except (OSError, ValueError, UnicodeError):
        return False
    if not (isinstance(local, dict) and isinstance(incoming, dict)):
        return False
    l_meso, i_meso = local.get('meso'), incoming.get('meso')
    if not (isinstance(l_meso, dict) and isinstance(i_meso, dict)):
        return False
    l_changes = l_meso.get('large_changes')
    i_changes = i_meso.get('large_changes')
    i_marked = i_meso.get('marked')
    if (isinstance(l_changes, list) and l_changes == i_changes
            and not l_meso.get('marked') and isinstance(i_marked, list) and i_marked):
        updated = dict(l_meso)
        updated['marked'] = [i for i in i_marked if isinstance(i, int) and 0 <= i < len(l_changes)]
        if updated['marked']:
            local['meso'] = updated
            atomic_write_json(local_json_path, local)
            return True
    return False


def _is_complete_ended_local(local_json_path, local_csv):
    """Return True when local JSON is ended and the CSV file is untruncated."""
    if not local_json_path.is_file():
        return False
    try:
        local = json.loads(local_json_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return False
    if not isinstance(local, dict) or local.get('ended') is not True:
        return False
    if local_csv and not local_csv.endswith((b'\n', b'\r')):
        return False
    expected_samples = local.get('samples')
    if isinstance(expected_samples, int):
        data_rows = max(0, len(local_csv.splitlines()) - 1)
        if data_rows < expected_samples:
            return False
    return True


def _merge_local_session_metadata(local_json_path, incoming_json_bytes):
    """Preserve user-assigned names and meso marks when upgrading a partial session JSON."""
    if not local_json_path.is_file():
        return incoming_json_bytes
    try:
        local = json.loads(local_json_path.read_text(encoding='utf-8'))
        incoming = json.loads(incoming_json_bytes.decode('utf-8'))
    except (OSError, ValueError, UnicodeError):
        return incoming_json_bytes
    if not (isinstance(local, dict) and isinstance(incoming, dict)):
        return incoming_json_bytes
    changed = False
    for key in ('character_name', 'character_assigned'):
        val = local.get(key)
        if isinstance(val, str) and val.strip() and incoming.get(key) != val:
            incoming[key] = val
            changed = True
    l_meso, i_meso = local.get('meso'), incoming.get('meso')
    if isinstance(l_meso, dict) and isinstance(i_meso, dict):
        l_changes = l_meso.get('large_changes')
        i_changes = i_meso.get('large_changes')
        l_marked = l_meso.get('marked')
        if isinstance(l_changes, list) and isinstance(i_changes, list) and isinstance(l_marked, list):
            i_marked = [i for i in (i_meso.get('marked') or ()) if isinstance(i, int) and 0 <= i < len(i_changes)]
            merged_marks = set(i_marked)
            for idx in l_marked:
                if isinstance(idx, int) and 0 <= idx < len(l_changes) and idx < len(i_changes) and i_changes[idx] == l_changes[idx]:
                    merged_marks.add(idx)
            if merged_marks and sorted(merged_marks) != i_marked:
                updated = dict(i_meso)
                updated['marked'] = sorted(merged_marks)
                incoming['meso'] = updated
                changed = True
    if not changed:
        return incoming_json_bytes
    return json.dumps(incoming, ensure_ascii=False, indent=2).encode('utf-8')


def import_zip(source, base=None, *, exclude_sessions=None):
    """Merge a backup into this computer. Returns (records added, records skipped, names added)."""
    folder = records_folder(base)
    folder.mkdir(parents=True, exist_ok=True)
    added = skipped = names = 0
    with zipfile.ZipFile(source) as archive:
        if 'planet-helper-backup.json' not in archive.namelist():
            raise ValueError('플래닛 도우미 백업 파일이 아니에요.')
        entries = {}
        for info in archive.infolist():
            name = info.filename.removeprefix('records/')
            # Only plain file names we know: no folders, no paths outside records/.
            if info.is_dir() or '/' in name or not (RECORD.fullmatch(name) or name in SHARED):
                continue
            if info.file_size > MAX_ENTRY:
                raise ValueError(f'{name} 파일이 너무 커요.')
            entries[name] = info
        sessions = {name.rsplit('.', 1)[0] for name in entries if RECORD.fullmatch(name)}
        for session in sorted(sessions):
            if f'{session}.csv' not in entries:
                skipped += 1; continue
            with RECORDS_IO_LOCK:
                if session in _resolve_exclusions(exclude_sessions):
                    skipped += 1; continue
                csv_path = folder/f'{session}.csv'
                json_path = folder/f'{session}.json'
                if csv_path.exists():
                    incoming_csv = archive.read(entries[f'{session}.csv'])
                    local_csv = csv_path.read_bytes()
                    # Upgrade only when the incoming CSV is a strict continuation of an incomplete local record.
                    if (len(incoming_csv) > len(local_csv) and incoming_csv.startswith(local_csv)
                            and not _is_complete_ended_local(json_path, local_csv)):
                        json_info = entries.get(session+'.json')
                        if json_info is not None:
                            with SHARED_JSON_LOCK:
                                merged_json = _merge_local_session_metadata(json_path, archive.read(json_info))
                                _atomic_write_bytes(json_path, merged_json)
                        _atomic_write_bytes(csv_path, incoming_csv)
                        added += 1
                        continue
                    if f'{session}.json' in entries:
                        with SHARED_JSON_LOCK:
                            _merge_existing_meso_marks(json_path, archive.read(entries[f'{session}.json']))
                    skipped += 1; continue
                for suffix in ('.json', '.csv'):  # CSV last: a record counts once its CSV exists
                    info = entries.get(session+suffix)
                    if info is None: continue
                    if suffix == '.json':
                        with SHARED_JSON_LOCK:
                            _atomic_write_bytes(json_path, archive.read(info))
                    else:
                        _atomic_write_bytes(csv_path, archive.read(info))
                added += 1
        for shared in SHARED:
            if shared not in entries: continue
            try:
                incoming = json.loads(archive.read(entries[shared]).decode('utf-8'))
            except (ValueError, UnicodeError):
                continue
            path = folder/shared
            with SHARED_JSON_LOCK:
                try:
                    local = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    local = {}
                if not isinstance(local, dict): local = {}
                depth = 2 if shared in ('segment-tags.json', 'map-names.json', 'stall-reasons.json') else 1
                merged, count = _merge_maps(local, incoming, depth)
                if count:
                    _write_json(path, merged); names += count
    return added, skipped, names


def manual_backup(base=None, *, exclude_sessions=None):
    """Write a new local ZIP and return (path, record count), or None if empty."""
    base = Path(base or tracker.BASE)
    if not any(name.endswith('.csv') for name in backup_names(
            records_folder(base), exclude_sessions=exclude_sessions)):
        return None
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    target = base / BACKUP_FOLDER / f'manual-{stamp}-{uuid4().hex}.zip'
    count = export_zip(target, base, exclude_sessions=exclude_sessions)
    if not count:
        target.unlink()
        return None
    return target, count


def auto_backup(base=None, keep=14, today=None, *, exclude_sessions=None):
    """Once per day, keep a dated backup next to the records. Returns the new file or None."""
    folder = Path(base or tracker.BASE)/BACKUP_FOLDER
    if not backup_names(records_folder(base), exclude_sessions=exclude_sessions):
        return None
    stamp = (today or datetime.now()).strftime('%Y%m%d')
    target = folder/f'records-{stamp}.zip'
    if target.exists():
        return None
    export_zip(target, base, exclude_sessions=exclude_sessions)
    backups = sorted(folder.glob('records-[0-9]*.zip'))
    for old in backups[:max(0, len(backups)-keep)]:
        old.unlink(missing_ok=True)
    return target
