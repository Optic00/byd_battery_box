"""Validation and flow wiring without the disabled HA pytest plugin."""

import asyncio
import importlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from byd_under_test import cell_logging
from byd_under_test.cell_logging import validate_cell_log_dir


@pytest.mark.parametrize("value", ["", "relative/path", "~/logs", "   "])
def test_empty_or_relative_path_does_not_touch_filesystem(monkeypatch, value):
    mkdir = Mock(side_effect=AssertionError("Filesystem should not be touched"))
    monkeypatch.setattr(Path, "mkdir", mkdir)
    if value:
        with pytest.raises(ValueError, match="absolute"):
            validate_cell_log_dir(value)
    else:
        validate_cell_log_dir(value)
    mkdir.assert_not_called()


@pytest.mark.parametrize("existing", [False, True])
def test_absolute_directory_is_created_and_probed_without_leftovers(tmp_path, existing):
    directory = tmp_path / "new" / "logs"
    if existing:
        directory.mkdir(parents=True)
    validate_cell_log_dir(str(directory))
    assert directory.is_dir()
    assert list(directory.iterdir()) == []


def test_file_is_not_a_directory(tmp_path):
    path = tmp_path / "file"
    path.write_text("keep")
    with pytest.raises(OSError):
        validate_cell_log_dir(str(path))
    assert path.read_text() == "keep"


def test_unwritable_directory_is_rejected(monkeypatch, tmp_path):
    # Deterministic even when tests run as root or under a filesystem sandbox.
    probe = Mock(side_effect=PermissionError("not writable"))
    monkeypatch.setattr(cell_logging, "TemporaryFile", probe)
    with pytest.raises(PermissionError):
        validate_cell_log_dir(str(tmp_path))
    assert probe.call_count == 1


def make_flow(options):
    pytest.importorskip("homeassistant")
    pytest.importorskip("pymodbus")
    from byd_under_test.config_flow import ConfigFlow

    entry = SimpleNamespace(options=options)
    flow = ConfigFlow.async_get_options_flow(entry)
    flow.handler = "test-entry"
    flow.hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_known_entry=Mock(return_value=entry)))
    return flow


@pytest.mark.parametrize("options", [{}, {"cell_log_dir": "/existing"}])
def test_options_form_has_only_the_optional_directory(options):
    flow = make_flow(options)
    result = asyncio.run(flow.async_step_init())
    assert result["step_id"] == "init"
    assert result["errors"] == {}
    assert result["data_schema"]({}) == {"cell_log_dir": options.get("cell_log_dir", "")}
    assert len(result["data_schema"].schema) == 1


@pytest.mark.parametrize("submitted", [None, "", "new"])
def test_options_submit_runs_filesystem_check_in_executor(tmp_path, submitted):
    flow = make_flow({"cell_log_dir": "/old", "preserved_option": True})
    event_loop_thread = threading.get_ident()
    value = str(tmp_path / "new") if submitted == "new" else submitted

    def validate(directory):
        assert threading.get_ident() != event_loop_thread
        validate_cell_log_dir(directory)

    async def executor(func, *args):
        assert func is validate_cell_log_dir
        return await asyncio.to_thread(validate, *args)

    flow.hass.async_add_executor_job = AsyncMock(side_effect=executor)
    result = asyncio.run(flow.async_step_init({} if value is None else {"cell_log_dir": value}))
    assert result["type"] == "create_entry"
    assert result["data"] == {"cell_log_dir": value or "", "preserved_option": True}
    flow.hass.async_add_executor_job.assert_awaited_once_with(validate_cell_log_dir, value or "")


@pytest.mark.parametrize("error", [ValueError("relative path"), PermissionError("not writable"), OSError("disk unavailable")])
def test_options_invalid_directory_keeps_form_and_has_translation(error):
    flow = make_flow({})
    flow.hass.async_add_executor_job = AsyncMock(side_effect=error)
    result = asyncio.run(flow.async_step_init({"cell_log_dir": "bad"}))
    assert result["type"] == "form"
    assert result["errors"] == {"cell_log_dir": "invalid_cell_log_dir"}
    assert result["data_schema"]({}) == {"cell_log_dir": "bad"}
    translation_path = Path(cell_logging.__file__).parent / "translations" / "en.json"
    translations = json.loads(translation_path.read_text())
    assert translations["options"]["error"]["invalid_cell_log_dir"]


@pytest.mark.parametrize("options", [{}, {"cell_log_dir": "/cell-logs"}])
def test_setup_passes_option_and_registers_reload_listener(monkeypatch, options):
    pytest.importorskip("homeassistant")
    pytest.importorskip("pymodbus")
    integration = importlib.import_module("byd_under_test.__init__")
    hub = SimpleNamespace(init_data=AsyncMock())
    constructor = Mock(return_value=hub)
    monkeypatch.setattr(integration.hub, "Hub", constructor)
    hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_forward_entry_setups=AsyncMock(), async_reload=AsyncMock(),
    ))
    unsubscribe = Mock()
    entry = SimpleNamespace(
        data={"name": "Test", "host": "unused", "port": 8080, "scan_interval": 30, "bms_scan_interval": 600, "log_scan_interval": 600},
        options=options, entry_id="test-entry", add_update_listener=Mock(return_value=unsubscribe), async_on_unload=Mock(),
    )

    async def setup_and_change_options():
        assert await integration.async_setup_entry(hass, entry)
        listener, = entry.add_update_listener.call_args.args
        await listener(hass, entry)

    asyncio.run(setup_and_change_options())
    assert constructor.call_args.kwargs["cell_log_dir"] == options.get("cell_log_dir", "")
    entry.async_on_unload.assert_called_once_with(unsubscribe)
    hass.config_entries.async_reload.assert_awaited_once_with("test-entry")
