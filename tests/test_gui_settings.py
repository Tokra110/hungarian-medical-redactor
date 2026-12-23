import json
from pathlib import Path

import pytest


@pytest.fixture
def cfg_path(tmp_path, monkeypatch):
    from gui import settings

    path = tmp_path / "config" / "settings.json"
    monkeypatch.setattr(settings, "CONFIG_PATH", path)
    return path


def _write(path, **values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values), encoding="utf-8")


def test_update_is_read_modify_write(cfg_path):
    from gui import settings

    settings.remember_dir("/a")
    settings.set_output(settings.OUTPUT_FOLDER)

    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert data == {"last_dir": "/a", "output_mode": "folder"}


@pytest.mark.parametrize("content", [b"{not json", b"[]", b"\xff\xfe"])
def test_load_tolerates_corrupt_file(cfg_path, content):
    from gui import settings

    cfg_path.parent.mkdir()
    cfg_path.write_bytes(content)

    assert settings._load() == {}
    assert settings.get_language() is None


def test_language_round_trip(cfg_path):
    from gui import settings

    assert settings.get_language() is None
    settings.set_language("en")
    assert settings.get_language() == "en"


@pytest.mark.parametrize(
    "stored, expected",
    [
        ({}, ("beside", "")),
        ({"output_mode": "folder", "output_dir": "/a"}, ("folder", "/a")),
        ({"output_mode": "beside", "output_dir": "/a"}, ("beside", "/a")),
        ({"save_beside": False, "output_dir": "/a"}, ("folder", "/a")),
        ({"save_beside": False}, ("beside", "")),
        ({"save_beside": True, "output_dir": "/a"}, ("beside", "/a")),
        ({"save_beside": False, "output_mode": "beside", "output_dir": "/a"}, ("beside", "/a")),
    ],
)
def test_output_reads_new_and_old_keys(cfg_path, stored, expected):
    from gui import settings

    _write(cfg_path, **stored)
    assert settings.get_output() == expected


def test_choosing_a_folder_is_one_write(cfg_path, tmp_path, monkeypatch):
    from gui import settings

    writes = []
    original = settings._update
    monkeypatch.setattr(
        settings, "_update", lambda **changes: (writes.append(changes), original(**changes))
    )
    folder = str(tmp_path / "Teszt Elek leletei")
    Path(folder).mkdir()
    settings.set_output(settings.OUTPUT_FOLDER, folder)

    assert len(writes) == 1
    assert settings.get_output() == (settings.OUTPUT_FOLDER, folder)
    assert settings.get_last_dir() == folder

    settings.set_output(settings.OUTPUT_BESIDE)
    assert settings.get_output() == (settings.OUTPUT_BESIDE, folder)


def test_last_dir_falls_back_to_home(cfg_path, tmp_path):
    from gui import settings

    settings.remember_dir(str(tmp_path / "does-not-exist"))
    assert settings.get_last_dir() == str(Path.home())


@pytest.mark.parametrize("wrong", [5, ["a"], [], None, {"a": 1}, True])
def test_a_value_of_a_wrong_type_counts_as_missing(cfg_path, wrong):
    from gui import settings

    _write(cfg_path, last_dir=wrong, output_dir=wrong, output_mode=wrong, language=wrong)
    assert settings.get_last_dir() == str(Path.home())
    assert settings.get_output() == (settings.OUTPUT_BESIDE, "")
    assert settings.get_language() is None


def test_a_setting_that_cannot_be_saved_stops_nothing(cfg_path, caplog):
    from gui import settings

    cfg_path.parent.write_text("a file, not a folder", encoding="utf-8")
    settings.remember_dir("/a")
    settings.set_output(settings.OUTPUT_FOLDER, "/a")

    assert "The settings could not be saved" in caplog.text
    assert settings.get_output() == (settings.OUTPUT_BESIDE, "")
