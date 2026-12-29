"""Docker, gh and the Keychain are faked; git, node and the box scripts are real.
Every token is a fixture, and HOME is always a temporary directory."""
import importlib.util
import json
import os
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOX = ROOT / "image" / "box"
sys.path.insert(0, str(ROOT))

FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
stdin = "" if sys.stdin.isatty() or "-i" not in a else sys.stdin.read()
with open(os.environ["DOCKER_LOG"], "a") as f:
    f.write(json.dumps({"args": a, "stdin": stdin}) + "\n")
s = json.loads(os.environ.get("DOCKER_STATE", "{}"))
text = " ".join(a)
if a[0] == "inspect" and "State.Running" in text: print("true" if s.get("running") else "false")
elif a[0] == "inspect" and ".Mounts" in text: print(json.dumps(s.get("mounts", [])))
elif a[0] == "inspect": print(s.get("box_image", "sha"))
elif a[:2] == ["image", "inspect"]:
    if s.get("no_image"): sys.exit(1)
    print("sha")
elif a[:2] == ["network", "inspect"]:
    if a[-1] not in s.get("networks", []): sys.exit(1)
    print("id")
elif "iptables" in a: print("-P OUTPUT DROP" if s.get("firewall", True) else "-P OUTPUT ACCEPT")
elif "tty=" in a: print("\n".join(s.get("ttys", ["?"])))
elif text.endswith("init-firewall.sh"): sys.exit(s.get("firewall_rc", 0))
elif "git-auth.py" in text: print("gh")
'''


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "home"
    path.mkdir()
    bins = tmp_path / "bin"
    bins.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(path / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # A host `gh` or `mkcert` must not leak into a test.
    add_program(bins, "gh", "exit 1\n")
    add_program(bins, "mkcert", "exit 1\n")
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "CLAUDE_CODE_OAUTH_TOKEN",
                 "CLAUDE_SECURESTORAGE_CONFIG_DIR", "CORRAL_GIT_AUTH"):
        monkeypatch.delenv(name, raising=False)
    return path


def add_program(bins, name, script, shebang="#!/bin/sh\n"):
    path = Path(bins) / name
    path.write_text(shebang + script)
    path.chmod(0o755)
    return path


@pytest.fixture
def bins(home, tmp_path):
    return tmp_path / "bin"


@pytest.fixture
def auth(home, monkeypatch):
    import host_auth
    monkeypatch.setattr(host_auth, "NODE_UID", os.getuid())
    monkeypatch.setattr(host_auth.platform, "system", lambda: "Linux")
    return host_auth


@pytest.fixture
def docker(bins, tmp_path, monkeypatch):
    """The fake docker: `state(...)` sets what it answers, `calls()` what it was asked."""
    add_program(bins, "docker", FAKE_DOCKER, shebang="")
    log = tmp_path / "docker.jsonl"
    log.touch()
    monkeypatch.setenv("DOCKER_LOG", str(log))

    class Docker:
        def state(self, **kw):
            monkeypatch.setenv("DOCKER_STATE", json.dumps(kw))

        def calls(self, *prefix):
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            return [c for c in calls if tuple(c["args"][:len(prefix)]) == prefix]

        def ran(self, text):
            return any(text in " ".join(c["args"]) for c in self.calls())

    return Docker()


@pytest.fixture
def corral(auth):
    loader = SourceFileLoader("corral_under_test", str(ROOT / "corral"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def project(tmp_path, monkeypatch):
    path = tmp_path / "My Project"
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def write_login(path, token="test-only-secret", mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"tokens": {"access_token": token}}))
    path.chmod(mode)
    return path
