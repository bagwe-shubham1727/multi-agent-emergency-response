"""In-memory event sink and JSONL persistence of run logs.

A run's records are collected by ``MemoryEventSink`` (which assigns ``seq``),
written with ``write_jsonl`` and read back with ``read_log``. Serialisation is
deterministic: the same records always give byte-identical files.
"""

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path

from emergency_sim.domain.log_records import LOG_RECORD_ADAPTER, LogRecord


class MemoryEventSink:
    """Collects log records in memory; implements ``domain.ports.EventSink``.

    Each emitted record gets ``seq`` equal to its position in the log.
    """

    def __init__(self) -> None:
        """Creates an empty sink."""
        self._records: list[LogRecord] = []

    @property
    def records(self) -> tuple[LogRecord, ...]:
        """All records emitted so far, in order."""
        return tuple(self._records)

    def emit(self, record: LogRecord) -> None:
        """Appends a copy of ``record`` with ``seq`` set to its position.

        Args:
            record: The record to store; its own ``seq`` is ignored.
        """
        self._records.append(record.model_copy(update={"seq": len(self._records)}))


def write_jsonl(records: Iterable[LogRecord], path: Path) -> None:
    """Writes records as JSON Lines, one ``model_dump_json()`` per line.

    Args:
        records: Records in log order.
        path: Destination file; parent directories are created.
    """
    write_text_atomic(path, "".join(f"{record.model_dump_json()}\n" for record in records))


def write_text_atomic(path: Path, text: str) -> None:
    """Writes a text file so readers never see it half written.

    The text goes to a uniquely named sibling temporary file (per call, so
    threads and processes never share one) that then replaces ``path`` in one
    step, so a crash or a parallel run leaves the old file or the new one.

    Args:
        path: Destination file; parent directories are created.
        text: Full file content.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            handle.write(text)
        os.chmod(handle.name, 0o644)  # tempfile creates 0600; results must stay readable like before
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)  # only left after a failure


def read_log(path: Path) -> list[LogRecord]:
    """Reads a JSONL run log written by ``write_jsonl``.

    Args:
        path: The ``events.jsonl`` file.

    Returns:
        The records in file order. Blank lines are skipped.

    Raises:
        pydantic.ValidationError: If a line is not a valid ``LogRecord``.
    """
    with path.open(encoding="utf-8") as handle:
        return [LOG_RECORD_ADAPTER.validate_json(line) for line in handle if line.strip()]
