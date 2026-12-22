"""The committed demo recording: reproducible, and it shows what it says it shows."""

import json
from pathlib import Path

import pytest

from tools import record_demo

PATH = Path(__file__).resolve().parents[1] / "web" / "demo" / "recording.json"


@pytest.fixture(scope="module")
def fresh():
    return record_demo.record()


def alarm_ids(recording):
    return {alarm["id"] for frame in recording["frames"] for alarm in frame["a"]}


def test_the_committed_file_is_what_the_program_records_today(fresh):
    assert json.loads(PATH.read_text(encoding="utf-8")) == fresh


def test_every_incident_in_the_menu_really_raises_its_alarm(fresh):
    assert [c["label"] for c in fresh["chapters"]] == [c[0] for c in record_demo.CHAPTERS]
    frames = fresh["frames"]
    for (label, alarm_id), chapter in zip(record_demo.CHAPTERS, fresh["chapters"]):
        if alarm_id is None:
            continue
        window = [f for f in frames if chapter["t"] <= f["t"] <= chapter["t"] + 3600]
        assert any(a["id"] == alarm_id for f in window for a in f["a"]), label


def test_frames_are_complete_and_evenly_spaced(fresh):
    keys, frames = fresh["keys"], fresh["frames"]
    assert "sp" in frames[0]
    assert all(len(f["v"]) == len(keys["v"]) and len(f["d"]) == len(keys["d"]) for f in frames)
    assert {b["t"] - a["t"] for a, b in zip(frames, frames[1:])} == {record_demo.FRAME_S}
    assert fresh["meta"]["live"] is False


def test_the_run_ends_recovered_with_some_alarms_left_to_acknowledge(fresh):
    bits = dict(zip(fresh["keys"]["d"], fresh["frames"][-1]["d"]))
    assert all(value == "0" for name, value in bits.items() if name.startswith("SIM_"))
    assert bits["BACKWASH_FAULT"] == "0"
    states = {a["state"] for f in fresh["frames"] for a in f["a"]}
    assert states == {"unacked", "acked", "returned"}


def test_the_file_is_small_enough_to_load_on_a_phone(fresh):
    assert PATH.stat().st_size < 2_000_000
    assert len(alarm_ids(fresh)) >= 6
