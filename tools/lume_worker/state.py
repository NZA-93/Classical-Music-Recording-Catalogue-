"""Deadline clock, resumable state file, append-only JSONL outbox, and summary.json."""

from __future__ import annotations

import json
import pathlib
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import Any, Callable, Optional

from .schema import validate_record


def parse_deadline(
    until: Optional[str],
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    """Parse --until deadline (`HH:MM`, `HH:MM:SS`, or ISO-8601 timestamp).

    For time-of-day strings (e.g. `07:00`), selects the next occurrence in the
    same timezone as `now`: today if still ahead, otherwise tomorrow.
    """
    if not until:
        return None
    raw = until.strip()
    if not raw:
        return None
    ref = now if now is not None else datetime.now().astimezone()

    if "T" in raw or "-" in raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None and ref.tzinfo is not None:
            dt = dt.replace(tzinfo=ref.tzinfo)
        return dt

    parts = raw.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"invalid --until format {until!r}; expected HH:MM or ISO-8601")
    hour = int(parts[0])
    minute = int(parts[1])
    second = int(parts[2]) if len(parts) == 3 else 0
    target_t = dt_time(hour=hour, minute=minute, second=second)
    candidate = ref.replace(
        hour=target_t.hour,
        minute=target_t.minute,
        second=target_t.second,
        microsecond=0,
    )
    if candidate <= ref:
        candidate = candidate + timedelta(days=1)
    return candidate


def item_key(job: str, item_id: str) -> str:
    return f"{job}:{item_id}"


class WorkerState:
    """Persistent resumable state stored at `<outbox>/state.json`."""

    def __init__(self, path: pathlib.Path):
        self.path = pathlib.Path(path)
        self.data: dict[str, Any] = {
            "schema": "lume-state/1",
            "completed": {},
            "updated_at": None,
        }
        if self.path.exists():
            with open(self.path, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                self.data.update(loaded)
                self.data.setdefault("completed", {})

    def is_done(self, job: str, item_id: str) -> bool:
        return item_key(job, item_id) in self.data.get("completed", {})

    def mark_done(
        self,
        job: str,
        item_id: str,
        *,
        outbox_file: str,
        at: str,
    ) -> None:
        self.data.setdefault("completed", {})[item_key(job, item_id)] = {
            "at": at,
            "file": outbox_file,
        }
        self.data["updated_at"] = at
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        tmp.replace(self.path)


class OutboxWriter:
    """Append-only JSONL writer + atomic summary.json under `<outbox>/YYYY-MM-DD/`."""

    def __init__(
        self,
        outbox_root: pathlib.Path,
        *,
        now_fn: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ):
        self.root = pathlib.Path(outbox_root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self._now = now_fn
        self.state = WorkerState(self.root / "state.json")

    def day_dir(self, dt: Optional[datetime] = None) -> pathlib.Path:
        cur = dt if dt is not None else self._now()
        d = self.root / cur.strftime("%Y-%m-%d")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def append_record(
        self,
        job: str,
        record: dict[str, Any],
        *,
        dt: Optional[datetime] = None,
    ) -> pathlib.Path:
        """Validate and append one JSONL record. Raises ValueError if invalid."""
        errs = validate_record(record, prefix=f"{job}:{record.get('target', '?')}")
        if errs:
            raise ValueError("; ".join(errs))
        path = self.day_dir(dt) / f"{job}.jsonl"
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
        return path

    def write_summary(
        self,
        summary: dict[str, Any],
        *,
        dt: Optional[datetime] = None,
    ) -> pathlib.Path:
        path = self.day_dir(dt) / "summary.json"
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        tmp.replace(path)
        return path
