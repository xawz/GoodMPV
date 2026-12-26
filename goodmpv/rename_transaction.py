"""Explicit, preview-bound, no-clobber local Windows file renames.

Only the caller's exact selected files are eligible. The preview captures
identity, not merely names. Commit acquires exclusive file handles and holds
ancestor directory handles without write/delete sharing through rollback.
Each rename uses the already-open handle and never replaces a destination.

The durable journal records original, random staging and proposed names
before any file moves. It contains file paths (local app data only); console
diagnostics intentionally contain counts and statuses, not paths. Recovery
and undo are explicit operations and refuse changed/ambiguous files.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import ctypes
from ctypes import wintypes as w
import json
import ntpath as path
import os
import re
import threading
import uuid

from .console import log

MAX_FILES = 512
_MAX_JOURNAL = 8 * 1024 * 1024
_LOCK = threading.Lock()
_BAD_ATTRIBUTES = 0x400 | 0x1000 | 0x40000 | 0x400000  # reparse, offline/cloud
_DIRECTORY = 0x10
_READ_ATTRIBUTES = 0x80
_DELETE = 0x10000
_SHARE_ALL = 7
_OPEN_EXISTING = 3
_FLAGS = 0x02000000 | 0x00200000  # backup semantics, open reparse point itself
_GLOB_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')
_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$)(?:\.|$)", re.I)
_TX_ID = re.compile(r"^[0-9a-f]{32}$")


class RenameError(Exception):
    """Safe display message, and recovery ID if automatic rollback needs attention."""

    def __init__(self, message, recovery_id=None):
        super().__init__(message)
        self.recovery_id = recovery_id


@dataclass(frozen=True)
class _Entry:
    source: str
    target: str
    identity: tuple


@dataclass(frozen=True)
class RenamePlan:
    entries: tuple[_Entry, ...]
    directories: tuple[tuple[str, tuple], ...]

    @property
    def pairs(self):
        return tuple((e.source, e.target) for e in self.entries)


@dataclass(frozen=True)
class RenameResult:
    pairs: tuple[tuple[str, str], ...]
    transaction_id: str


def _check_platform():
    if os.name != "nt":
        raise RenameError("Safe renaming is available only on local Windows NTFS volumes.")


def _key(value):
    return value.casefold()


def _strict(value):
    # Reject aliases (including drive-relative, UNC, alternate data streams,
    # device paths and dot components), rather than silently normalize them.
    value = os.fspath(value)
    if not isinstance(value, str):
        raise RenameError("Invalid path in rename plan.")
    value = value.replace("/", "\\")
    if not re.match(r"^[A-Za-z]:\\", value) or len(value) > 32000:
        raise RenameError("Only absolute local Windows paths can be renamed.")
    rest = value[3:]
    if rest.endswith("\\"):
        rest = rest[:-1]
    for part in rest.split("\\") if rest else ():
        if (not part or part in (".", "..") or part.endswith((" ", ".")) or
                _GLOB_BAD.search(part) or _RESERVED.match(part) or
                any(0xD800 <= ord(c) <= 0xDFFF for c in part) or
                len(part.encode("utf-16-le", errors="surrogatepass")) > 510):
            raise RenameError("A path contains an unsafe Windows filename.")
    return value[:2].upper() + "\\" + rest


def _long(value):
    return "\\\\?\\" + value


class _FileInfo(ctypes.Structure):
    _fields_ = [
        ("attributes", w.DWORD),
        ("creation", w.FILETIME),
        ("access", w.FILETIME),
        ("write", w.FILETIME),
        ("volume", w.DWORD),
        ("size_hi", w.DWORD),
        ("size_lo", w.DWORD),
        ("links", w.DWORD),
        ("index_hi", w.DWORD),
        ("index_lo", w.DWORD),
    ]


class _RenameInfo(ctypes.Structure):
    _fields_ = [("replace", w.DWORD), ("root", w.HANDLE),
                ("length", w.DWORD), ("name", w.WCHAR * 1)]


if os.name == "nt":
    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
                               w.DWORD, w.DWORD, w.HANDLE]
    _k.CreateFileW.restype = w.HANDLE
    _k.CloseHandle.argtypes = [w.HANDLE]
    _k.CloseHandle.restype = w.BOOL
    _k.GetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.POINTER(_FileInfo)]
    _k.GetFileInformationByHandle.restype = w.BOOL
    _k.GetFileInformationByHandleEx.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    _k.GetFileInformationByHandleEx.restype = w.BOOL
    _k.SetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    _k.SetFileInformationByHandle.restype = w.BOOL
    _k.GetDriveTypeW.argtypes = [w.LPCWSTR]
    _k.GetDriveTypeW.restype = w.UINT
    _k.GetVolumeInformationW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD, w.LPDWORD,
                                       w.LPDWORD, w.LPDWORD, w.LPWSTR, w.DWORD]
    _k.GetVolumeInformationW.restype = w.BOOL


def _local_ntfs(value):
    root = value[:3]
    fs = ctypes.create_unicode_buffer(32)
    if (_k.GetDriveTypeW(root) not in (2, 3) or
            not _k.GetVolumeInformationW(root, None, 0, None, None, None, fs, len(fs)) or
            fs.value.upper() != "NTFS"):
        raise RenameError("Only local NTFS drives are supported for safe renaming.")


@contextmanager
def _handle(value, access=_READ_ATTRIBUTES, share=_SHARE_ALL):
    handle = _k.CreateFileW(_long(value), access, share, None, _OPEN_EXISTING, _FLAGS, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        _k.CloseHandle(handle)


def _info(handle, *, directory=False):
    info = _FileInfo()
    if not _k.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if (info.attributes & _BAD_ATTRIBUTES or
            bool(info.attributes & _DIRECTORY) != directory):
        raise RenameError("A file or folder is not a regular local item.")
    obj = (info.volume, (info.index_hi << 32) | info.index_lo,
           (info.creation.dwHighDateTime << 32) | info.creation.dwLowDateTime)
    if not obj[1]:
        raise RenameError("Could not establish a stable file identity.")
    if directory:
        return obj
    if info.links != 1:
        raise RenameError("Hard-linked files cannot be safely renamed here.")
    return obj + ((info.size_hi << 32) | info.size_lo,
                  (info.write.dwHighDateTime << 32) | info.write.dwLowDateTime,
                  info.attributes)


def _snapshot(value, *, directory=False):
    with _handle(value) as handle:
        return _info(handle, directory=directory)


def _ancestors(directory):
    out = [directory]
    while path.dirname(out[-1]) != out[-1]:
        out.append(path.dirname(out[-1]))
    return reversed(out)


def _directories(stack, directories):
    """Guard all ancestor directories, root first, without following reparse points."""
    found, spelling = {}, {}
    for directory in sorted(directories, key=_key):
        _local_ntfs(directory)
        for ancestor in _ancestors(directory):
            key = _key(ancestor)
            if key not in found:
                # Deny concurrent writable/deletable directory handles.
                handle = stack.enter_context(_handle(ancestor, _READ_ATTRIBUTES, 1))
                found[key] = _info(handle, directory=True)
                spelling[key] = ancestor
                sensitive = w.DWORD()
                if not _k.GetFileInformationByHandleEx(handle, 23, ctypes.byref(sensitive), 4):
                    # Not available on older Windows builds that also lack
                    # per-directory case sensitivity; refuse other failures.
                    if ctypes.get_last_error() not in (1, 50, 87):
                        raise ctypes.WinError(ctypes.get_last_error())
                elif sensitive.value & 1:
                    raise RenameError("Case-sensitive Windows folders are not supported for safe renaming.")
            elif spelling[key] != ancestor:
                raise RenameError("The selected folders have ambiguous path spellings.")
    return found


def _listed_names(directory):
    by_key = {}
    with os.scandir(_long(directory)) as listing:
        for entry in listing:
            by_key.setdefault(_key(entry.name), []).append(entry.name)
    return by_key


def _layout(pairs, allowed_dirs):
    allowed = {_key(_strict(d)) for d in allowed_dirs}
    if not allowed:
        raise RenameError("No folders were explicitly selected.")
    normalized = []
    source_keys, target_keys = set(), set()
    for source, target in pairs:
        source, target = _strict(source), _strict(target)
        directory = path.dirname(source)
        if (not path.basename(source) or not path.basename(target) or
                _key(directory) not in allowed or _key(directory) != _key(path.dirname(target))):
            raise RenameError("Renames must stay inside the selected source folder.")
        # Canonicalize spelling of parent path to the exact one used for the
        # source. This is a basename-only operation, not a directory move.
        target = path.join(directory, path.basename(target))
        s, t = _key(source), _key(target)
        if source == target or s in source_keys or t in target_keys:
            raise RenameError("Rename plan contains duplicate or unchanged filenames.")
        source_keys.add(s)
        target_keys.add(t)
        normalized.append((source, target))
        if len(normalized) > MAX_FILES:
            raise RenameError(f"Select at most {MAX_FILES} files at a time.")
    if not normalized:
        raise RenameError("There are no files to rename.")
    for source, target in normalized:
        if _key(target) in source_keys and _key(source) != _key(target):
            raise RenameError("A proposed name belongs to another source file.")
    return tuple(normalized)


def _preflight_names(pairs):
    by_dir = {}
    for source, target in pairs:
        directory = path.dirname(source)
        if _key(directory) not in by_dir:
            by_dir[_key(directory)] = _listed_names(directory)
        names = by_dir[_key(directory)]
        old, new = path.basename(source), path.basename(target)
        if names.get(_key(old)) != [old]:
            raise RenameError("A source filename changed or is ambiguous. Refresh the preview.")
        matches = names.get(_key(new), [])
        if matches and not (_key(old) == _key(new) and matches == [old]):
            raise RenameError("A proposed filename is already occupied.")


def prepare_rename(pairs, *, allowed_dirs):
    """Freeze the exact selected mapping and file identities for the preview."""
    _check_platform()
    try:
        normalized = _layout(pairs, allowed_dirs)
        directories = tuple(dict.fromkeys(path.dirname(s) for s, _ in normalized))
        with ExitStack() as stack:
            snapshots = _directories(stack, directories)
            _preflight_names(normalized)
            entries = tuple(_Entry(s, t, _snapshot(s)) for s, t in normalized)
            guarded = tuple((d, snapshots[_key(d)]) for d in directories)
        if len({e.identity[:2] for e in entries}) != len(entries):
            raise RenameError("The same file was selected more than once.")
        log("library", f"Rename preview prepared: {len(entries)} files.")
        return RenamePlan(entries, guarded)
    except OSError:
        raise RenameError("Could not read the selected items. Close any file in use and try again.") from None


def _active_check(pairs, active_paths):
    active = set()
    for value in active_paths:
        try:
            active.add(_key(_strict(value)))
        except (TypeError, ValueError, RenameError):
            continue
    if any(_key(s) in active or _key(t) in active for s, t in pairs):
        raise RenameError("Close the currently playing file before renaming.")


def _validate_plan(plan):
    if not isinstance(plan, RenamePlan):
        raise RenameError("Prepare and confirm a rename preview first.")
    try:
        normalized = _layout(plan.pairs, [d for d, _ in plan.directories])
        dirs = {_key(path.dirname(s)) for s, _ in normalized}
        if (normalized != plan.pairs or dirs != {_key(d) for d, _ in plan.directories} or
                len(dirs) != len(plan.directories) or
                len({e.identity[:2] for e in plan.entries}) != len(plan.entries)):
            raise RenameError("The rename preview is invalid.")
    except (TypeError, ValueError, AttributeError):
        raise RenameError("The rename preview is invalid.") from None


def _acquire(stack, plan, active_paths):
    _validate_plan(plan)
    _active_check(plan.pairs, active_paths)
    snapshots = _directories(stack, [d for d, _ in plan.directories])
    if any(snapshots[_key(d)] != expected for d, expected in plan.directories):
        raise RenameError("A selected folder changed. Refresh the preview.")
    _preflight_names(plan.pairs)
    handles = []
    for entry in plan.entries:
        # DELETE with no sharing blocks even readers which share deletes:
        # not permitted to rename something being played or written.
        handle = stack.enter_context(_handle(entry.source, _DELETE | _READ_ATTRIBUTES, 0))
        if _info(handle) != entry.identity:
            raise RenameError("A selected file changed. Refresh the preview.")
        handles.append(handle)
    # Close the preflight-to-open race: source names cannot move now that the
    # exclusive handles are held; recheck exact spelling and all destinations.
    _preflight_names(plan.pairs)
    return handles


def _move(handle, target):
    """Windows rename by identity, absolute target, no overwrite.

    Win32 resolves a relative FileRenameInfo target against the process's
    current directory (not necessarily the source parent). Every target is
    therefore absolute and its complete ancestor chain is held open.
    """
    name = _long(target).encode("utf-16-le")
    offset = _RenameInfo.name.offset
    buf = ctypes.create_string_buffer(max(ctypes.sizeof(_RenameInfo), offset + len(name) + 2))
    record = _RenameInfo.from_buffer(buf)
    record.replace = 0
    record.root = None
    record.length = len(name)
    ctypes.memmove(ctypes.addressof(buf) + offset, name, len(name))
    if not _k.SetFileInformationByHandle(handle, 3, buf, len(buf)):  # FileRenameInfo
        raise ctypes.WinError(ctypes.get_last_error())


def _journal_path(journal_dir, transaction_id):
    if not isinstance(transaction_id, str) or not _TX_ID.fullmatch(transaction_id):
        raise RenameError("Invalid rename journal ID.")
    return path.join(_strict(journal_dir), transaction_id + ".jsonl")


def _journal_folder(stack, journal_dir):
    directory = _strict(journal_dir)
    # This folder is a private child of the app data folder. Lock its ancestors
    # before creating it; then lock the journal directory itself as well.
    _directories(stack, [path.dirname(directory)])
    _local_ntfs(directory)
    try:
        os.mkdir(_long(directory))
    except FileExistsError:
        pass
    stack.enter_context(_handle(directory, _READ_ATTRIBUTES, 1))
    _snapshot(directory, directory=True)
    return directory


def _record(stream, value):
    stream.write(json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


def _stage_names(plan, transaction_id):
    # The journal declares every stage name before any media rename.
    return tuple(path.join(path.dirname(e.source),
                           f".goodmpv-rename-{transaction_id}-{i:04d}.tmp")
                 for i, e in enumerate(plan.entries))


def _journal_header(plan, stages, transaction_id, *, parent_id=None, mode="rename"):
    return {"version": 1, "transaction_id": transaction_id, "mode": mode,
            "parent_id": parent_id, "directories": plan.directories,
            "entries": [[e.source, e.target, s, e.identity]
                        for e, s in zip(plan.entries, stages)]}


def _restore(handles, entries, positions):
    """Attempt every original restoration even if an unrelated item fails."""
    failures = 0
    for i in range(len(entries) - 1, -1, -1):
        if positions[i] == entries[i].source:
            continue
        try:
            _move(handles[i], entries[i].source)
            positions[i] = entries[i].source
        except Exception:
            failures += 1
    return failures


def _execute(plan, journal_dir, active_paths, *, mode="rename", parent_id=None, metadata=None):
    _check_platform()
    with ExitStack() as stack:
        try:
            handles = _acquire(stack, plan, active_paths)
            journal_dir = _journal_folder(stack, journal_dir)
            transaction_id = uuid.uuid4().hex
            stages = _stage_names(plan, transaction_id)
            # The actual no-overwrite rename also protects against any new
            # occupancy between this check and execution.
            for stage in stages:
                if os.path.lexists(_long(stage)):
                    raise RenameError("A temporary filename is occupied. Try again.")
            journal = _journal_path(journal_dir, transaction_id)
            header = _journal_header(plan, stages, transaction_id, parent_id=parent_id, mode=mode)
            if metadata is not None:
                # Informational only: recovery still uses exclusively the
                # immutable plan identities and paths; never trust this data
                # to select or rename any additional source files.
                header["metadata"] = metadata
            if len(json.dumps(header, ensure_ascii=True)) > _MAX_JOURNAL - 1024:
                raise RenameError("This preview would exceed the safe recovery journal size.")
            stream = stack.enter_context(open(_long(journal), "x", encoding="utf-8", newline="\n"))
            _record(stream, header)
        except OSError:
            raise RenameError("A file or folder is locked, unavailable, or the recovery journal cannot be written.") from None
        positions = [e.source for e in plan.entries]
        try:
            log("library", f"Rename transaction started: {len(handles)} files.")
            for i, stage in enumerate(stages):
                _move(handles[i], stage)
                positions[i] = stage
            for i, entry in enumerate(plan.entries):
                _move(handles[i], entry.target)
                positions[i] = entry.target
            _record(stream, {"state": "committed"})
        except BaseException as exc:
            failures = _restore(handles, plan.entries, positions)
            try:
                _record(stream, {"state": "recovery_required" if failures else "rolled_back"})
            except OSError:
                pass  # the pre-move header is sufficient for identity-based recovery
            if failures:
                log("library", f"Rename rollback requires recovery: {failures} files.", "error")
                raise RenameError("Rename stopped. Some original names could not be restored safely. Recovery journal retained.",
                                  recovery_id=transaction_id) from None
            log("library", f"Rename stopped and restored all {len(handles)} original names.", "warn")
            if not isinstance(exc, Exception):
                raise
            raise RenameError("Rename stopped because a file or destination changed. Original filenames restored.") from None
        log("library", f"Rename complete: {len(handles)} files.")
        return RenameResult(plan.pairs, transaction_id)


def execute_rename(plan, *, journal_dir, active_paths=(), metadata=None):
    """Commit only the frozen, explicitly confirmed preview."""
    with _LOCK:
        return _execute(plan, journal_dir, active_paths, metadata=metadata)


def _read_journal(journal_dir, transaction_id):
    _check_platform()
    with ExitStack() as stack:
        journal = _journal_path(journal_dir, transaction_id)
        _directories(stack, [path.dirname(journal)])
        # Open by handle first to reject reparse points and hard links;
        # permit this process's read but no replacement while reading.
        handle = stack.enter_context(_handle(journal, _READ_ATTRIBUTES, 1))
        _info(handle)
        with open(_long(journal), encoding="utf-8") as stream:
            raw = stream.read(_MAX_JOURNAL + 1)
    if len(raw) > _MAX_JOURNAL:
        raise RenameError("The rename journal is too large.")
    lines = raw.splitlines()
    header = json.loads(lines[0])
    if header.get("version") != 1 or header.get("transaction_id") != transaction_id:
        raise RenameError("The rename journal is invalid.")
    plan = RenamePlan(tuple(_Entry(s, t, tuple(i)) for s, t, _, i in header["entries"]),
                      tuple((d, tuple(i)) for d, i in header["directories"]))
    _validate_plan(plan)
    stages = _stage_names(plan, transaction_id)
    if stages != tuple(s for _, _, s, _ in header["entries"]):
        raise RenameError("The rename journal contains invalid staging names.")
    state = "pending"
    for line in lines[1:]:
        try:
            event = json.loads(line)
            if event.get("state") in ("committed", "rolled_back", "recovery_required", "recovered"):
                state = event["state"]
        except (ValueError, AttributeError):
            break  # interrupted final record; identity checks still protect files
    return plan, stages, state


def _load_journal(journal_dir, transaction_id):
    try:
        return _read_journal(journal_dir, transaction_id)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise RenameError("Could not read the rename recovery journal safely.") from None


def undo_rename(journal_dir, transaction_id, *, active_paths=()):
    """Explicitly reverse a completed transaction; reject changed files or occupied originals."""
    with _LOCK:
        previous, _, state = _load_journal(journal_dir, transaction_id)
        if state != "committed":
            raise RenameError("Only a completed rename can be undone.")
        reverse = RenamePlan(tuple(_Entry(e.target, e.source, e.identity) for e in previous.entries),
                             previous.directories)
        return _execute(reverse, journal_dir, active_paths, mode="undo", parent_id=transaction_id)


def recover_rename(journal_dir, transaction_id, *, active_paths=()):
    """Explicitly restore an interrupted transaction's originals, never guessing.

    The journal's declared names and captured identities are the only allowed
    candidates. If something changed, nothing is moved. Recovery itself uses
    another journal, so interruption remains recoverable.
    """
    with _LOCK:
        plan, stages, state = _load_journal(journal_dir, transaction_id)
        try:
            with ExitStack() as stack:
                snapshots = _directories(stack, [d for d, _ in plan.directories])
                if any(snapshots[_key(d)] != expected for d, expected in plan.directories):
                    raise RenameError("A selected folder changed. Recovery cannot safely continue.")
                reverse, all_targets = [], True
                for entry, stage in zip(plan.entries, stages):
                    names = _listed_names(path.dirname(entry.source))
                    candidates = []
                    for value in (entry.source, stage, entry.target):
                        if path.basename(value) not in names.get(_key(path.basename(value)), []):
                            continue
                        if _snapshot(value) == entry.identity:
                            candidates.append(value)
                    if len(candidates) != 1:
                        raise RenameError("An original file is missing, changed, or ambiguous.")
                    current = candidates[0]
                    all_targets = all_targets and current == entry.target
                    if current != entry.source:
                        reverse.append(_Entry(current, entry.source, entry.identity))
                # A transaction with a durable commit record AND every final
                # name present is an ordinary Undo. If commit fsync failed and
                # rollback was itself interrupted, a surviving committed line
                # must not prevent safe identity-based restoration.
                if state == "committed" and all_targets:
                    raise RenameError("This rename completed. Use Undo instead.")
                if not reverse:
                    return RenameResult((), transaction_id)
                selected = {_key(path.dirname(e.source)) for e in reverse}
                recover = RenamePlan(tuple(reverse), tuple((d, i) for d, i in plan.directories
                                                          if _key(d) in selected))
            return _execute(recover, journal_dir, active_paths, mode="recovery", parent_id=transaction_id)
        except OSError:
            raise RenameError("Recovery could not read the original files safely.") from None
