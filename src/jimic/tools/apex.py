"""The APEX reader: read-only by design (decision H1-10).

`ApexReader` has one method, `read_today`, and no way to write: that is the guarantee, and a test
checks it. `LocalApexReader` reads the files of APEX's API (`api/v1`) from a local folder (task 2.2
adds the Drive one) and returns the small snapshot of the day, never the files.

Each file is a part (`PARTS`) and is read on its own: a broken one leaves out only what depends on
it. A file is read again only when its hash in the manifest, its modification time or its size
change (Drive does not sync the files in order). APEX and Drive rewrite whole files, so a file can
be caught half copied: if it had a good read, a failure uses that last good read, and only counts
as broken (log and notice) when it lasts more than an hour since the first failure seen. Without a
good read before, it is broken at once. `plan.json` half written by APEX (`error`, or a null
`dia_hoy` while today is in one of its weeks) is one more failure, `in_progress`.

The codes are `<kind>:<part>` (`file_missing:plan`, `invalid_json:objetivos`...), never part of
the content. APEX is unavailable when none of `plan`, `ejecutado` and `objetivos` can be used; the
code is that of the first of them, and it goes to the log once, when APEX stops being available.
"""

import json
import logging
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from jimic.clock import Clock
from jimic.tools.apex_schema import (
    CORE,
    PARTS,
    ApexData,
    ApexSnapshot,
    Manifest,
    Part,
    PlanFile,
    build_snapshot,
    file_name,
    parse_part,
)

logger = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
"""Per file; a bigger one is not APEX's, and is not read."""
TOLERANCE = timedelta(hours=1)
"""How long a file that had a good read may fail before it counts as broken."""


class ApexReader(Protocol):
    """What the rest of jimic knows about APEX: it can be read, and nothing else."""

    def read_today(self) -> ApexSnapshot:
        """The snapshot of today. It does not raise: failures come back as `unavailable`."""
        ...


class _Unreadable(Exception):
    """The file cannot be read now; `code` says why. Not cached: it may be a lock that passes."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


type _Key = tuple[str | None, int, int]
"""The hash in the manifest, the modification time and the size of the file read."""


@dataclass
class _File:
    """What the reader remembers of one file."""

    cached: tuple[_Key, Part | str] | None = None
    """The content of the last read: its model, or the code of what is wrong with it."""
    good: Part | None = None
    """The last good read, used while the file fails within the tolerance."""
    failing_since: datetime | None = None
    broken: bool = False
    """Whether it counts as broken now (it was logged)."""


class LocalApexReader:
    """Reads the files of the API from a local folder. Opens them for reading only."""

    def __init__(self, folder: Path, clock: Clock, timezone: ZoneInfo) -> None:
        self._folder = folder
        self._clock = clock
        self._timezone = timezone
        self._files = {part: _File() for part in PARTS}
        self._failing = False

    def read_today(self) -> ApexSnapshot:
        snapshot = self._snapshot()
        reason = snapshot.unavailable_reason
        if reason is not None and not self._failing:
            logger.warning("APEX unavailable (%s)", reason)
        self._failing = reason is not None
        return snapshot

    def _snapshot(self) -> ApexSnapshot:
        try:
            return self._build()
        except Exception as error:  # a bug here must not take the service down
            return ApexSnapshot.unavailable(f"unexpected:{type(error).__name__}")

    def _build(self) -> ApexSnapshot:
        now = self._clock.now()
        today = now.astimezone(self._timezone).date()
        used: dict[str, Part | None] = {}
        codes: dict[str, str] = {}
        manifest: Manifest | None = None
        for part in PARTS:
            sha = manifest.sha256(part) if manifest is not None else None
            result = self._result(part, sha)
            if isinstance(result, PlanFile) and result.in_progress(today):
                result = "in_progress"
            value, code = self._settle(part, result, now)
            used[part] = value
            if code is not None:
                codes[part] = code
            if isinstance(value, Manifest):
                manifest = value
        if all(used[part] is None for part in CORE):
            return ApexSnapshot.unavailable(next(codes[part] for part in CORE))
        broken = tuple(part for part in PARTS if part in codes)
        for part in PARTS:
            state = self._files[part]
            if part in codes and not state.broken:
                logger.warning("APEX part unavailable (%s)", codes[part])
            state.broken = part in codes
        data = ApexData.model_validate(used)
        return build_snapshot(data, now, self._timezone, broken)

    def _settle(
        self, part: str, result: Part | str, now: datetime
    ) -> tuple[Part | None, str | None]:
        """What to use of `part` and, if it counts as broken, its code (the tolerance)."""
        state = self._files[part]
        if not isinstance(result, str):
            state.good, state.failing_since = result, None
            return result, None
        if state.failing_since is None:
            state.failing_since = now
        if state.good is None or now - state.failing_since > TOLERANCE:
            return state.good, f"{result}:{part}"
        return state.good, None

    def _result(self, part: str, sha: str | None) -> Part | str:
        """The content of the file of `part` (cached by `_Key`), or the code of its failure."""
        state = self._files[part]
        path = self._folder / file_name(part)
        try:
            key = self._key(self._stat(path), sha)
            if state.cached is not None and state.cached[0] == key:
                return state.cached[1]
            try:
                with path.open("rb") as file:
                    key = self._key(os.fstat(file.fileno()), sha)  # of what is read, not before
                    raw = file.read(MAX_BYTES + 1)
            except OSError:
                raise _Unreadable("file_unreadable") from None
            if len(raw) > MAX_BYTES:
                raise _Unreadable("file_too_large")
        except _Unreadable as error:
            return error.code
        result = self._parse(part, raw)
        state.cached = (key, result)
        return result

    @staticmethod
    def _stat(path: Path) -> os.stat_result:
        try:
            return path.stat()
        except FileNotFoundError:
            raise _Unreadable("file_missing") from None
        except OSError:
            raise _Unreadable("file_unreadable") from None

    @staticmethod
    def _key(info: os.stat_result, sha: str | None) -> _Key:
        if not stat.S_ISREG(info.st_mode):
            raise _Unreadable("file_unreadable")  # a folder, or a pipe that would block
        if info.st_size > MAX_BYTES:
            raise _Unreadable("file_too_large")
        return sha, info.st_mtime_ns, info.st_size

    @staticmethod
    def _parse(part: str, raw: bytes) -> Part | str:
        try:
            document = json.loads(raw)
        except ValueError, RecursionError:  # bad JSON, bad UTF-8 or nested too deep
            return "invalid_json"
        return parse_part(part, document)
