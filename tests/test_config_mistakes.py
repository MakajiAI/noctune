"""A slip in the config must be reported before the night starts, never ignored."""
import pytest

from yonabe_tune import cli
from yonabe_tune.config import ConfigError, load_config
from yonabe_tune.engines import make_engine

from conftest import ROOT
from test_runner import write_cfg

COMMAND = '\n[head]\nkind = "command"\nargv = ["agy"]\n'


@pytest.fixture
def load(tmp_path):
    def go(old="", new="", add="", top=""):
        write_cfg(tmp_path)
        p = tmp_path / "cfg.toml"
        s = p.read_text(encoding="utf-8")
        assert old in s
        p.write_text(top + s.replace(old, new, 1) + add, encoding="utf-8")
        return load_config(p)
    return go


def test_the_plain_config_loads(load):
    assert load().head.kind == "random"
    assert load(add=COMMAND).head.kind == "command"


def test_head_without_a_kind_is_not_silently_random(load):
    with pytest.raises(ConfigError, match="kind"):
        load(add='\n[head]\nargv = ["agy", "-p", "{prompt}"]\n')
    with pytest.raises(ConfigError, match="argv"):
        load(add='\n[head]\nkind = "random"\nargv = ["agy"]\n')


@pytest.mark.parametrize("change, wrong, meant", [
    ({"add": COMMAND + "tool_off = true\n"}, "tool_off", "tools_off"),
    ({"add": COMMAND + "timeout = 1\n"}, "timeout", "timeout_min"),
    ({"old": "max_hours = 1", "new": "max_hours = 1\nmax_trial = 9"}, "max_trial", "max_trials"),
    ({"old": "watch_apps = []", "new": "watch_app = []"}, "watch_app", "watch_apps"),
    ({"old": "step = 50", "new": "setp = 50"}, "setp", "step"),
    ({"old": "[engine]", "new": "[engine]\noption = 1"}, "option", "options"),
    ({"old": "[quality]", "new": "[quality]\nquestion = 1"}, "question", "questions"),
    ({"add": "\n[machnie]\nx = 1\n"}, "machnie", "machine"),
    ({"top": "sed = 3\n"}, "sed", "seed"),
    ({"add": '\n[[competitors]]\nname = "a"\noverride = {}\n'}, "override", "overrides")])
def test_an_unknown_name_is_an_error_that_suggests_the_right_one(load, change, wrong, meant):
    with pytest.raises(ConfigError) as e:
        load(**change)
    assert f"'{wrong}'" in str(e.value) and f"'{meant}'" in str(e.value)


@pytest.mark.parametrize("change", [
    {"top": 'head = "x"\n'}, {"old": "[floors]", "new": "", "top": "floors = [1]\n"},
    {"old": "[engine]", "new": '[engine]\noptions = "x"'}, {"top": 'competitors = "x"\n'},
    {"add": '\n[[competitors]]\nname = "a"\nsettings = 1\n'}, {"add": '\n[[competitors]]\nname = "a"\noverrides = 1\n'},
    {"old": 'kind = "int"', "new": 'kind = ["int"]'},
    {"old": "max_hours = 1", "new": "max_hours = nan"}, {"old": "max_hours = 1", "new": "max_hours = inf"}])
def test_a_wrong_type_is_a_config_error(load, change):
    with pytest.raises(ConfigError):
        load(**change)


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_the_port_must_exist(tmp_path, port):
    write_cfg(tmp_path)
    p = tmp_path / "cfg.toml"
    lines = [f"port = {port}" if x.startswith("port = ") else x for x in p.read_text(encoding="utf-8").splitlines()]
    p.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(ConfigError, match="port"):
        load_config(p)


@pytest.mark.parametrize("args", [
    ["codex", "exec", "--yolo"], ["gemini", "--approval-mode", "yolo"], ["gemini", "--approval-mode=yolo"],
    ["claude", "--allow-dangerously-skip-permissions"], ["codex", "exec", "-s", "danger-full-access"],
    ["claude", "-p", "--permission-mode", "bypassPermissions"]])
def test_every_way_to_take_the_brakes_off_is_refused(load, args):
    import json
    with pytest.raises(ConfigError, match="change the PC"):
        load(add=f'\n[head]\nkind = "command"\nargv = {json.dumps(args)}\n')


def test_a_prompt_behind_cmd_is_refused_too(load):
    with pytest.raises(ConfigError, match="cmd.exe"):
        load(add='\n[head]\nkind = "command"\nargv = ["cmd", "/c", "claude.cmd", "{prompt}"]\n')


def test_unknown_strata_options_are_an_error():
    import dataclasses
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    bad = dataclasses.replace(cfg, engine=dataclasses.replace(cfg.engine, options={**cfg.engine.options, "data_dri": "x"}))
    with pytest.raises(ConfigError, match="data_dir"):
        make_engine(bad)


@pytest.mark.parametrize("path", sorted((ROOT / "configs").rglob("*.toml")), ids=lambda p: p.name)
def test_our_own_configs_still_load(path):
    make_engine(load_config(path))


def test_the_command_line_says_it_in_one_line(tmp_path, capsys):
    write_cfg(tmp_path)
    p = tmp_path / "cfg.toml"
    p.write_text(p.read_text(encoding="utf-8") + "\n[machnie]\n", encoding="utf-8")
    assert cli.main(["run", "--config", str(p), "--out", str(tmp_path / "run")]) == 1
    assert "machnie" in capsys.readouterr().err and not (tmp_path / "run").exists()
