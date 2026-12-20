# Responsibility: Read a JSONL capture projection back into an event log, and filter a log's events by type, for tests.
# Boundaries: a reader over the diagnostic projection, never the durable authority.
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from meshpipeline.capture.events import EventLog, TrainingEvent


def _event_from_record(job_id: str, obj: dict) -> TrainingEvent | None:
    # content rides on span_event records; span_start/span_end are timeline markers. A record with no usable
    # timestamp is dropped, never given a made-up one.
    if obj.get("record_type") != "span_event":
        return None
    ts = obj.get("ts")
    try:
        stamp = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    except ValueError:
        stamp = None
    if not isinstance(stamp, datetime):
        return None
    return TrainingEvent(timestamp=stamp, job_id=obj.get("trace_id", "") or job_id, event_type=obj["name"],
                         attempt=(obj.get("attributes") or {}).get("attempt"), payload=obj.get("payload", {}))


def log_from_records(job_id: str, records: list[dict]) -> EventLog:
    log = EventLog(job_id)
    log._events = [ev for ev in (_event_from_record(job_id, r) for r in records) if ev is not None]
    return log


def log_from_path(job_id: str, path: Path) -> EventLog:
    records = []
    if Path(path).exists():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue                      # a malformed line contributes no event
    return log_from_records(job_id, records)


def log_from_dir(job_id: str, base_dir) -> EventLog:
    return log_from_path(job_id, Path(base_dir) / job_id / "events.jsonl")


def of_type(log: EventLog, event_type: str) -> list[TrainingEvent]:
    return [e for e in log.load() if e.event_type == event_type]
