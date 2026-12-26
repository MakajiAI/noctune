"""The shipped files for the agy head: its tools must stay off."""
import json
import re
import subprocess

import pytest

from yonabe_tune.config import load_config
from yonabe_tune.space import all_points, build_space

from conftest import ROOT

AGENT = ROOT / "heads" / "agy" / ".agents" / "agents" / "settings-head.md"
LOCAL = ROOT / "configs" / "local"


def test_agent_has_no_tools_and_every_permission_is_denied():
    front = AGENT.read_text(encoding="utf-8").split("---")[1]
    assert re.search(r"^tools: \[\]$", front, re.M) and re.search(r"^name: settings-head$", front, re.M)
    assert re.search(r"^mainAgent: true$", front, re.M) and re.search(r"^subagent: false$", front, re.M)
    rules = json.loads((ROOT / "heads" / "agy" / "deny.json").read_text(encoding="utf-8"))
    assert rules == {"permissions": {"deny": ["command(*)", "write_file(*)", "read_file(*)", "read_url(*)",
                                              "search_web(*)", "mcp(*)"]}}


def test_hook_refuses_every_tool():
    """The deny rules do not cover list_resources and read_resource, so a hook refuses every tool by name.

    agy lets a call through when a hook fails, so the command itself is run here.
    """
    folder = ROOT / "heads" / "agy" / ".agents"
    hook = json.loads((folder / "hooks.json").read_text(encoding="utf-8"))["no-tools"]
    group, = hook["PreToolUse"]
    assert group["matcher"] == "*" and "enabled" not in hook
    done = subprocess.run(group["hooks"][0]["command"], shell=True, cwd=folder, capture_output=True, text=True)
    assert done.returncode == 0 and json.loads(done.stdout)["decision"] == "deny"


def test_example_calls_the_tool_less_agent():
    cfg = load_config(ROOT / "configs" / "example-strata-agy.toml")
    argv = cfg.head.argv
    assert cfg.head.tools_off and cfg.head.files == ROOT / "heads" / "agy" and cfg.head.reply == "response"
    assert argv[argv.index("--agent") + 1] == "settings-head" and argv[argv.index("--settings") + 1] == "deny.json"
    assert all_points(build_space(cfg.space, cfg.floors)) == 192
    assert "set.spec" not in cfg.space, "Strata ignores it while MTP is on: a setting that does nothing"
    assert all(p.get("help") for p in cfg.space.values()), "the head knows a setting only by its help"


@pytest.mark.skipif(not (LOCAL / "strata-agy.toml").exists(), reason="the owner's own configs")
def test_the_two_compared_configs_differ_only_in_the_head():
    from dataclasses import replace
    a, b = (load_config(LOCAL / f"strata-{n}.toml") for n in ("random", "agy"))
    assert a.head.kind == "random" and b.head.kind == "command"
    assert replace(a, head=b.head, path=b.path) == b
