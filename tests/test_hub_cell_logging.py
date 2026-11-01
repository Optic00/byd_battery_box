"""Optional hub wiring checks; transports and diagnostics writes are mocked."""

import asyncio
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pymodbus")
from byd_under_test import hub as hub_module


@pytest.mark.parametrize("mode", ["disabled", "enabled", "later_tower_failure", "executor_failure"])
def test_hub_only_logs_in_executor_and_logging_never_breaks_polling(monkeypatch, caplog, mode):
    hub = hub_module.Hub.__new__(hub_module.Hub)
    hub._busy = False
    hub._last_update = hub._last_full_update = datetime(2000, 1, 1)
    hub._last_log_update = datetime.now()
    hub._min_update_interval = timedelta(seconds=1)
    hub._scan_interval_bms = hub._scan_interval_log = timedelta(seconds=600)
    hub._update_log_history_depth = [0, 0]
    record = {"bms_id": 1}
    hub._bydclient = SimpleNamespace(
        initialized=True,
        bms_read_records=[record],
        update_all_bms_status_data=AsyncMock(return_value=mode != "later_tower_failure"),
        update_bmu_status_data=AsyncMock(return_value=True),
    )
    hub._compute_delta_c_v = lambda: None
    hub.update_entities = lambda: None
    calls = []
    event_loop_thread = threading.get_ident()

    def append(path, snapshot):
        assert threading.get_ident() != event_loop_thread
        calls.append((path, snapshot))

    async def executor(func, *args):
        if mode == "executor_failure":
            raise RuntimeError("synthetic executor failure")
        return await asyncio.to_thread(func, *args)

    hub._hass = SimpleNamespace(async_add_executor_job=AsyncMock(side_effect=executor))
    hub._cell_log_dir = "" if mode == "disabled" else "/cell-logs"
    monkeypatch.setattr(hub_module, "append_cell_log", append)
    monkeypatch.setattr(hub_module.asyncio, "sleep", AsyncMock())

    assert asyncio.run(hub.async_update_data())
    hub._bydclient.update_bmu_status_data.assert_awaited_once()
    if mode == "disabled":
        hub._hass.async_add_executor_job.assert_not_called()
    else:
        hub._hass.async_add_executor_job.assert_awaited_once_with(append, "/cell-logs", record)
    if mode in ("enabled", "later_tower_failure"):
        assert calls == [("/cell-logs", record)]
    else:
        assert calls == []
    if mode == "executor_failure":
        assert "Failed to schedule BMS cell diagnostics" in caplog.text


@pytest.mark.parametrize("directory", ["", "/cell-logs"])
def test_hub_enables_record_building_only_with_a_directory(monkeypatch, directory):
    client = Mock()
    monkeypatch.setattr(hub_module, "BydBoxClient", client)
    hub = hub_module.Hub(None, "Test", "unused", 8080, 1, 30, cell_log_dir=directory)
    assert hub._cell_log_dir == directory
    assert client.call_args.kwargs["log_cells"] is bool(directory)
