"""`noctune init`: somebody who only ran `pip install noctune` gets the example configs, the questions and the AI head files."""
import tomllib
from pathlib import Path

import pytest

from noctune import starter
from noctune.cli import main
from noctune.config import load_config

ROOT = Path(__file__).resolve().parents[1]


def files_in(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def test_init_writes_a_folder_whose_demo_config_loads(tmp_path, capsys):
    home = tmp_path / "my tuner"
    assert main(["init", str(home)]) == 0
    cfg = load_config(home / "configs" / "example-fake.toml")
    assert cfg.quality.questions.is_file() and home in cfg.quality.questions.parents
    assert str(home) in capsys.readouterr().out


@pytest.mark.parametrize("name", ["example-strata.toml", "example-strata-agy.toml"])
def test_a_strata_example_copied_next_to_itself_needs_no_path_changes(tmp_path, name):
    home = tmp_path / "t"
    main(["init", str(home)])
    data = tomllib.loads((home / "configs" / name).read_text(encoding="utf-8"))
    assert (home / "configs" / data["quality"]["questions"]).is_file()
    if "files" in data.get("head", {}):
        agy = home / "configs" / data["head"]["files"]
        assert (agy / "deny.json").is_file() and (agy / ".agents" / "hooks.json").is_file()


def test_init_hands_over_only_the_example_files(tmp_path):
    main(["init", str(tmp_path / "t")])
    want = {f"{d}/{f}" for d in starter.FOLDERS for f in files_in(ROOT / d) if not f.startswith("local/")}
    assert files_in(tmp_path / "t") == want


def test_init_never_hands_over_local_configs(tmp_path, monkeypatch):
    source = tmp_path / "source"
    for f in ("configs/example-fake.toml", "configs/local/mine.toml", "questions/q.json", "heads/agy/deny.json"):
        (source / f).parent.mkdir(parents=True, exist_ok=True)
        (source / f).write_text("x", encoding="utf-8")
    monkeypatch.setattr(starter, "source", lambda: source)
    main(["init", str(tmp_path / "t")])
    assert not (tmp_path / "t" / "configs" / "local").exists()


def test_init_leaves_a_folder_with_files_alone(tmp_path, capsys):
    (tmp_path / "keep.txt").write_text("mine", encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 1
    assert files_in(tmp_path) == {"keep.txt"} and (tmp_path / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert str(tmp_path) in capsys.readouterr().err


def test_init_refuses_a_path_that_is_a_file(tmp_path):
    (tmp_path / "f").write_text("mine", encoding="utf-8")
    assert main(["init", str(tmp_path / "f")]) == 1
    assert (tmp_path / "f").read_text(encoding="utf-8") == "mine"


def test_init_uses_an_empty_folder(tmp_path):
    assert main(["init", str(tmp_path)]) == 0
    assert (tmp_path / "configs" / "example-fake.toml").is_file()


def test_the_wheel_carries_every_example_file_and_no_local_config():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    carried = project["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert all(there == f"noctune/{starter.INSIDE}/{here}" for here, there in carried.items())
    assert "configs" not in carried  # the whole folder would carry configs/local too
    for d in starter.FOLDERS:
        for f in files_in(ROOT / d):
            if not f.startswith("local/") and f != "my.toml":
                assert any(f"{d}/{f}" == c or f"{d}/{f}".startswith(c + "/") for c in carried), f
