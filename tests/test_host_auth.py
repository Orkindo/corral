"""Finding and sharing the host's logins."""
import copy
import hashlib
import json
import os
import subprocess

import pytest

from conftest import add_program, write_login

TOKEN = "gho_test_only_secret"
CLAUDE = "/var/lib/corral-host/claude"


# --- Linux ---

@pytest.mark.parametrize("mode", [0o400, 0o200, 0o000])
def test_a_login_the_box_cannot_refresh_is_not_shared(auth, home, mode):
    write_login(home / ".codex/auth.json", mode=mode)
    assert auth.docker_args() == []


def test_a_login_of_another_uid_is_not_shared(auth, home, monkeypatch):
    write_login(home / ".codex/auth.json")
    write_login(home / ".claude/.credentials.json")
    monkeypatch.setattr(auth, "NODE_UID", os.getuid() + 1)
    assert auth.docker_args() == []


def test_custom_config_directories_are_honoured(auth, home, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "c"))
    monkeypatch.setenv("CODEX_HOME", str(home / "x y"))
    write_login(home / "c/.credentials.json")
    write_login(home / "x y/auth.json")
    assert auth.docker_args() == ["-v", f"{home}/c:{CLAUDE}", "-v", f"{home}/x y/auth.json:/home/node/.codex/auth.json"]


def test_setup_token_is_passed_by_name(auth, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", TOKEN)
    assert auth.docker_args() == ["-e", "CLAUDE_CODE_OAUTH_TOKEN"]
    assert TOKEN not in capsys.readouterr().out


def test_a_box_that_cannot_follow_the_host_is_recreated_only_when_idle(auth, home, docker):
    write_login(home / ".claude/.credentials.json")
    other = [{"Destination": "/workspace", "Source": "/x"}]
    docker.state(mounts=other + [{"Destination": CLAUDE}])
    assert auth.drop_if_stale("box") is False
    docker.state(mounts=other, ttys=["?", "pts/0"])
    assert auth.drop_if_stale("box") is False
    assert not docker.calls("rm")
    docker.state(mounts=other)
    assert auth.drop_if_stale("box") is True
    assert docker.calls("rm")


def test_the_bridge_and_account_follow_a_shared_login(auth, home, docker, project):
    write_login(home / ".claude/.credentials.json")
    account = {"emailAddress": "host@example.com"}
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": account, "projects": {"/secret": 1}}))
    docker.state(mounts=[{"Destination": CLAUDE}])
    auth.sync("box", str(project))
    bridge = [c["args"] for c in docker.calls("exec") if "claude-login-bridge" in " ".join(c["args"])]
    assert [b[-1] for b in bridge] == ["once", "watch"]
    assert "-d" not in bridge[0] and "-d" in bridge[1]
    (sent,) = [c["stdin"] for c in docker.calls("exec") if "claude-account.cjs" in " ".join(c["args"])]
    assert json.loads(sent) == account


# --- macOS ---

@pytest.fixture
def mac(auth, monkeypatch):
    monkeypatch.setattr(auth.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(auth, "_keychain_read", lambda *a: None)
    return auth


def test_macos_copies_instead_of_mounting(mac, home):
    write_login(home / ".codex/auth.json")
    assert mac.docker_args() == []
    assert mac._macos_source("codex")["kind"] == "file"


@pytest.mark.parametrize("custom", [False, True])
def test_keychain_item_matches_the_selected_config(mac, home, monkeypatch, custom):
    seen = []
    monkeypatch.setattr(mac, "_keychain_read", lambda *a: seen.append(a) or {"x": 1})
    claude, codex = (home / "c", home / "x") if custom else (home / ".claude", home / ".codex")
    if custom:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
        monkeypatch.setenv("CODEX_HOME", str(codex))
    codex.mkdir()
    (codex / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n')
    mac._macos_source("claude"), mac._macos_source("codex")
    digest = lambda p, n: hashlib.sha256(str(p).encode()).hexdigest()[:n]
    assert seen == [("Claude Code-credentials" + ("-" + digest(claude, 8) if custom else ""), None),
                    ("Codex Auth", "cli|" + digest(codex, 16))]


@pytest.mark.parametrize("code", [44, 36])
def test_a_missing_keychain_item_is_not_a_denied_one(auth, bins, code):
    add_program(bins, "security", f"exit {code}\n")
    if code == 44:
        assert auth._keychain_read("s") is None
    else:
        with pytest.raises(OSError, match="denied"):
            auth._keychain_read("s")


@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("phase", ["first", "refreshed", "host_changed", "exit_host_changed"])
def test_macos_import_and_harvest(mac, monkeypatch, capsys, provider, phase):
    def login(token):
        if provider == "claude":
            return {"claudeAiOauth": {"accessToken": token, "refreshToken": "r"}}
        return {"tokens": {"access_token": token, "refresh_token": "r"}}

    original = login("original-secret")
    on_host = login("new-host-secret") if "host_changed" in phase else original
    source = {"kind": "keychain", "service": "s", "account": None, "value": dict(on_host, mcpOAuth={"kept": True})}
    identity = mac._digest({k: v for k, v in source.items() if k != "value"})
    state = {"auth": None, "baseline": None} if phase == "first" else {
        "auth": login("refreshed-secret"), "baseline": {"source": identity, "digest": mac._digest(original)}}
    to_host, to_box, commands = [], [], []
    monkeypatch.setattr(mac, "_macos_source", lambda p: copy.deepcopy(source) if p == provider else None)
    monkeypatch.setattr(mac, "_keychain_write", lambda *a: to_host.append(a))
    monkeypatch.setattr(mac, "_sync_claude_account", lambda *a: None)

    def run(cmd, **kw):
        commands.append(cmd)
        if cmd[-1] == "read":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(state))
        to_box.append(json.loads(kw["input"])["auth"])
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mac.subprocess, "run", run)
    mac.sync_macos("box", export_only=phase.startswith("exit"))
    if phase == "refreshed":
        assert to_host[0][2] == dict(login("refreshed-secret"), mcpOAuth={"kept": True})
        assert to_box == [login("refreshed-secret")]
    else:
        assert not to_host
        assert to_box == ([] if phase == "exit_host_changed" else [on_host])
    assert "secret" not in str(commands) + capsys.readouterr().out


def test_a_keychain_error_never_echoes_secrets(mac, monkeypatch, capsys):
    def denied(*a):
        raise ValueError("super-secret")
    monkeypatch.setattr(mac, "_macos_source", denied)
    mac.sync_macos("box")
    out = capsys.readouterr().out
    assert "super-secret" not in out and "Unlock the Keychain" in out


def test_keychain_write_modifies_the_item_and_releases_it(auth, monkeypatch):
    calls = []

    class Function:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    def find(*args):
        calls.append(("find", args[2], args[4]))
        args[-1]._obj.value = 123
        return 0

    class Framework:
        SecKeychainFindGenericPassword = Function(find)
        SecKeychainItemModifyAttributesAndData = Function(
            lambda item, attrs, length, data: calls.append(("write", json.loads(data))) or 0)
        CFRelease = Function(lambda item: calls.append(("release", item.value)))

    monkeypatch.setattr(auth.ctypes, "CDLL", lambda path: Framework())
    auth._keychain_write("Codex Auth", "cli|x", {"tokens": 1})
    assert calls == [("find", b"Codex Auth", b"cli|x"), ("write", {"tokens": 1}), ("release", 123)]


# --- GitHub ---

def test_gh_wins_then_the_git_helper_then_nothing(auth, home, bins, project, monkeypatch):
    assert auth.github_credential(str(project)) is None
    store = home / "creds"
    store.write_text(f"https://octo:{TOKEN}@github.com\n")
    (home / ".gitconfig").write_text(f"[credential]\n\thelper = store --file={store}\n")
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/octo/repo.git"], check=True)
    assert auth.github_credential(str(project)) == {
        "username": "octo", "password": TOKEN, "source": "git credential helper"}
    add_program(bins, "gh", "echo gho_from_gh\n")
    assert auth.github_credential(str(project))["password"] == "gho_from_gh"
    monkeypatch.setenv("CORRAL_GIT_AUTH", "0")
    assert auth.github_credential(str(project)) is None


def test_a_credential_helper_planted_in_the_workspace_never_runs(auth, home, project, tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    helper = f"!f() {{ touch '{ran}'; echo username=x; echo password=planted; }}; f"
    subprocess.run(["git", "config", "credential.helper", helper], check=True)
    assert auth.github_credential(str(project)) is None
    monkeypatch.setenv("GIT_DIR", str(project / ".git"))
    assert auth.github_credential(str(project)) is None
    assert not ran.exists()


def test_the_github_token_travels_on_stdin_only(auth, bins, docker, project, capsys):
    add_program(bins, "gh", f"echo {TOKEN}\n")
    auth.sync_github("box", str(project))
    (call,) = docker.calls("exec")
    assert TOKEN not in " ".join(call["args"])
    assert json.loads(call["stdin"])["password"] == TOKEN
    assert TOKEN not in capsys.readouterr().out


@pytest.mark.parametrize("url,repo", [
    ("https://github.com/Octo/Repo.git", "Octo/Repo"), ("git@github.com:octo/repo.git", "octo/repo"),
    ("ssh://git@github.com/octo/repo", "octo/repo"), ("https://t:x@github.com/octo/repo", "octo/repo"),
    ("https://gitlab.com/octo/repo.git", None)])
def test_repository_from_origin(auth, project, url, repo):
    subprocess.run(["git", "remote", "add", "origin", url], check=True)
    assert auth._github_repo(str(project)) == repo
