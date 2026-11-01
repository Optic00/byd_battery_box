"""Optional local JSONL diagnostics. Call append_cell_log in an executor."""

import json
import logging
from datetime import datetime
from functools import cache
from pathlib import Path
from tempfile import TemporaryFile

from .bms_parser import PARSER_VERSION, BmsStatus

_LOGGER = logging.getLogger(__name__)


@cache
def warn_cell_log_once(message: str) -> None:
    """Warn once per distinct diagnostics error for this integration process."""
    _LOGGER.warning("%s", message)


def validate_cell_log_dir(value: str) -> None:
    """Validate/create a writable directory. Run in an executor."""
    if not value:
        return
    directory = Path(value)
    if not directory.is_absolute():
        raise ValueError("Cell log directory must be an absolute path")
    directory.mkdir(parents=True, exist_ok=True)
    # Probe actual permissions as the HA user rather than relying on os.access.
    with TemporaryFile(dir=directory, prefix=".byd-cell-log-") as probe:
        probe.write(b"test")
        probe.flush()


def build_cell_log_record(bms_id: int, started: str, ended: str, status: BmsStatus, soc: float, current: float) -> dict:
    """Snapshot one successful read, including explicitly partial updates."""
    return {
        "timestamp_start": started,
        "timestamp_end": ended,
        "parser_version": PARSER_VERSION,
        "bms_id": bms_id,
        "complete": status.complete,
        "cells_plausible": status.plausible,
        "plausibility_reason": status.plausibility_reason,
        "round2_error": status.round2_error,
        "cells_mv": status.cell_voltages,
        "temps": status.cell_temps,
        "balancing": status.cell_balancing,
        "reported": {
            "min_mv": status.reported_min_mv, "max_mv": status.reported_max_mv,
            "min_id": status.reported_min_id, "max_id": status.reported_max_id,
        },
        "computed": {
            "min_mv": status.computed_min_mv, "max_mv": status.computed_max_mv,
            "min_id": status.computed_min_id, "max_id": status.computed_max_id,
        },
        "soc": soc,
        "current": current,
    }


def append_cell_log(directory: str, record: dict) -> None:
    """Append one JSON line; diagnostics failures must not affect polling."""
    try:
        line = json.dumps(record, ensure_ascii=True, allow_nan=False) + "\n"
        path = Path(directory) / f"cells-{datetime.now().astimezone():%Y-%m}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(line)
    except Exception as err:
        warn_cell_log_once(f"Failed to append BMS cell diagnostics: {err}")
