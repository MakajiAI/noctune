"""The [head] section: who proposes the next settings, and the help texts it is given."""
from pathlib import Path

import pytest

from yonabe_tune.config import ConfigError, load_config
from yonabe_tune.runner import setup_fingerprint
from yonabe_tune.space import build_space

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT / "configs" / "example-fake.toml").read_text(encoding="utf-8").replace(
    "../tests/fixtures/questions4.json", (ROOT / "tests" / "fixtures" / "questions4.json").as_posix())


@pytest.fixture
def load(tmp_path):
    def _load(extra="", text=EXAMPLE):
        p = tmp_path / "c.toml"
        p.write_text(text + "\n" + extra, encoding="utf-8")
        return load_config(p)
    return _load


def test_no_head_section_means_random(load):
    assert load().head.kind == "random"


def test_unknown_head_kind(load):
    with pytest.raises(ConfigError, match="kind"):
        load('[head]\nkind = "oracle"\n')


@pytest.mark.parametrize("argv", ["", "argv = []\n", 'argv = "agy -p"\n'])
def test_command_head_needs_argv(load, argv):
    with pytest.raises(ConfigError, match="argv"):
        load('[head]\nkind = "command"\n' + argv)


def test_command_head_values(load, tmp_path):
    (tmp_path / "agent").mkdir()
    h = load('[head]\nkind = "command"\nargv = ["agy", "-p", "{prompt}"]\nreply = "response"\n'
             'files = "agent"\ntimeout_min = 3\ntools_off = true\n').head
    assert (h.argv, h.reply, h.timeout_min, h.tools_off) == (["agy", "-p", "{prompt}"], "response", 3.0, True)
    assert h.files == (tmp_path / "agent").resolve()


def test_missing_files_folder_is_a_config_error(load):
    with pytest.raises(ConfigError, match="files"):
        load('[head]\nkind = "command"\nargv = ["agy"]\nfiles = "nowhere"\n')


def test_timeout_must_be_positive(load):
    with pytest.raises(ConfigError, match="timeout_min"):
        load('[head]\nkind = "command"\nargv = ["agy"]\ntimeout_min = 0\n')


@pytest.mark.parametrize("flag", ["--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox"])
def test_dangerous_flags_are_refused(load, flag):
    with pytest.raises(ConfigError, match="dangerously"):
        load(f'[head]\nkind = "command"\nargv = ["agy", "{flag}"]\n')


def test_prompt_in_a_cmd_argument_is_refused(load):
    """cmd.exe would read the prompt's special characters as shell syntax."""
    with pytest.raises(ConfigError, match="stdin"):
        load('[head]\nkind = "command"\nargv = ["claude.cmd", "{prompt}"]\n')
    assert load('[head]\nkind = "command"\nargv = ["claude.cmd", "-p"]\n').head.argv[0] == "claude.cmd"


def test_help_text_reaches_the_param(load):
    cfg = load(text=EXAMPLE.replace("[space.speed]", '[space.speed]\nhelp = "tokens per second"'))
    space = build_space(cfg.space, {})
    assert space["speed"].help == "tokens per second"
    assert space["broken"].help == ""


def test_help_must_be_text(load):
    with pytest.raises(ConfigError, match="help"):
        load(text=EXAMPLE.replace("[space.speed]", "[space.speed]\nhelp = 3"))


def test_only_a_command_head_is_part_of_the_setup(load):
    """Phase 1 output folders have no head in setup.json and must stay resumable."""
    assert "head" not in setup_fingerprint(load(), {})
    setup = setup_fingerprint(load('[head]\nkind = "command"\nargv = ["agy", "-p"]\n'), {})
    assert setup["head"] == {"kind": "command", "argv": ["agy", "-p"]}
