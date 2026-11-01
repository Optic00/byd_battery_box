import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from byd_under_test import cell_logging
from byd_under_test.bms_parser import PARSER_VERSION, parse_bms_status
from byd_under_test.cell_logging import append_cell_log, build_cell_log_record


def test_jsonl_append_contains_complete_and_partial_snapshots(tmp_path, rounds):
    for second in (rounds[1], None):
        status = parse_bms_status(rounds[0], 5, 32, 12, second)
        record = build_cell_log_record(1, "start", "end", status, 75.5, -12.3)
        append_cell_log(tmp_path, record)
    path, = tmp_path.glob("cells-*.jsonl")
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(records) == 2
    assert [record["complete"] for record in records] == [True, False]
    assert [record["cells_plausible"] for record in records] == [False, None]
    assert [record["round2_error"] for record in records] == [None, "Round 2 unavailable"]
    assert all(record["timestamp_start"] == "start" and record["timestamp_end"] == "end" for record in records)
    assert all(record["bms_id"] == 1 for record in records)
    assert records[0]["plausibility_reason"] == (
        "reported min differs from computed min by more than 10 mV; "
        "reported max differs from computed max by more than 10 mV"
    )
    assert records[1]["plausibility_reason"] is None
    assert records[0]["parser_version"] == PARSER_VERSION
    assert records[0]["cells_mv"][-1]["v"][-1] == 3160
    assert records[1]["cells_mv"][-1]["v"] == []
    assert records[0]["computed"] == {"min_mv": 3001, "max_mv": 3160, "min_id": 1, "max_id": 160}
    assert records[0]["reported"] == {"min_mv": 2900, "max_mv": 3400, "min_id": 4, "max_id": 5}
    assert records[0]["temps"][0]["t"] == list(range(-30, -18))
    assert len(records[0]["balancing"][-1]["b"]) == 32
    assert records[0]["soc"] == 75.5
    assert records[0]["current"] == -12.3


def test_plausible_measurement_is_marked_in_jsonl_record(rounds):
    first, second = rounds
    first[0][1:3] = [3160, 3001]
    status = parse_bms_status(first, 5, 32, 12, second)
    record = build_cell_log_record(1, "start", "end", status, 75.5, -12.3)
    assert record["cells_plausible"] is True
    assert record["plausibility_reason"] is None


def test_jsonl_appends_without_overwriting_existing_records(tmp_path):
    directory = tmp_path / "new" / "logs"
    append_cell_log(directory, {"bms_id": 1})
    append_cell_log(directory, {"bms_id": 2})
    path, = directory.glob("cells-*.jsonl")
    assert [json.loads(line) for line in path.read_text().splitlines()] == [{"bms_id": 1}, {"bms_id": 2}]


@pytest.mark.parametrize("failure", ["mkdir", "open", "write"])
def test_logging_failure_only_warns_once_per_distinct_error(monkeypatch, tmp_path, caplog, failure):
    failing = Mock(side_effect=[OSError("disk failure A"), OSError("disk failure A"), OSError("disk failure B"), OSError("disk failure A")])
    if failure == "mkdir":
        monkeypatch.setattr(Path, "mkdir", failing)
    elif failure == "open":
        monkeypatch.setattr("builtins.open", failing)
    else:
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        stream.write = failing
        monkeypatch.setattr("builtins.open", Mock(return_value=stream))
    for _ in range(4):
        append_cell_log(tmp_path, {"complete": True})
    assert [record.message for record in caplog.records] == [
        "Failed to append BMS cell diagnostics: disk failure A",
        "Failed to append BMS cell diagnostics: disk failure B",
    ]
    assert all(record.levelname == "WARNING" for record in caplog.records)


def test_bad_log_value_only_warns(tmp_path, caplog):
    append_cell_log(tmp_path, {"not_json": object()})
    assert "Failed to append BMS cell diagnostics" in caplog.text
    assert list(tmp_path.iterdir()) == []


def test_monthly_files_follow_local_time_and_append(monkeypatch, tmp_path):
    clock = Mock()
    monkeypatch.setattr(cell_logging, "datetime", clock)
    # UTC still reports December; local time has already crossed into January.
    dates = [
        datetime(2026, 12, 31, 23, 59, tzinfo=timezone(timedelta(hours=1))),
        datetime(2027, 1, 1, 0, 1, tzinfo=timezone(timedelta(hours=1))),
        datetime(2027, 1, 20, 12, tzinfo=timezone(timedelta(hours=1))),
    ]
    assert dates[1].astimezone(UTC).year == 2026
    for number, date in enumerate(dates):
        clock.now.return_value.astimezone.return_value = date
        append_cell_log(tmp_path, {"read": number})
    assert sorted(path.name for path in tmp_path.iterdir()) == ["cells-2026-12.jsonl", "cells-2027-01.jsonl"]
    assert [json.loads(line) for line in (tmp_path / "cells-2026-12.jsonl").read_text().splitlines()] == [{"read": 0}]
    assert [json.loads(line) for line in (tmp_path / "cells-2027-01.jsonl").read_text().splitlines()] == [{"read": 1}, {"read": 2}]
