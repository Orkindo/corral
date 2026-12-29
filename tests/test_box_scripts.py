"""The scripts baked into the image, run for real where root is not needed."""
import json
import os
import subprocess
import sys

import pytest

from conftest import BOX, add_program

TOKEN = "gho_test_only_secret"
ACCOUNT = {"emailAddress": "host@example.com", "organizationUuid": "org-host"}


def node(script, *args, env=None, **kw):
    return subprocess.run(["node", str(BOX / script), *map(str, args)], capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})), **kw)


# --- Firewall: iptables and friends are faked, the script's decisions are real ---

@pytest.fixture
def firewall(bins, tmp_path):
    log = tmp_path / "fw.log"
    for name in ("iptables", "ip6tables", "ipset"):
        add_program(bins, name, f'echo "{name} $*" >> {log}\n')
    add_program(bins, "iptables-save", "exit 0\n")
    add_program(bins, "aggregate", "cat\n")
    add_program(bins, "getent", "exit 2\n")
    add_program(bins, "dig", 'case "$*" in *unknown*) ;; *) echo "h 60 IN A 192.0.2.7" ;; esac\n')
    add_program(bins, "ip", 'case "$*" in route) echo "default via 172.17.0.1 dev eth0" ;;'
                            ' *-6*) ;; *) echo "2: eth0 inet 172.17.0.2/16 brd x"; echo "1: lo inet 127.0.0.1/8" ;; esac\n')
    script = tmp_path / "init-firewall.sh"
    text = (BOX / "init-firewall.sh").read_text()
    assert "\nPATH=" in text
    script.write_text(text.replace("\nPATH=", f"\nPATH={bins}:", 1))

    def run(meta='{"web":["192.0.2.0/24","2001:db8::/32"],"api":[],"git":[]}', open_net=False, extra=""):
        add_program(bins, "curl", f"""case "$*" in *meta*) echo '{meta}' ;;
          *example.com*) exit {0 if open_net else 7} ;; esac\n""")
        r = subprocess.run(["bash", str(script)], capture_output=True, text=True,
                           env=dict(os.environ, EXTRA_ALLOWED_DOMAINS=extra))
        return r, log.read_text().splitlines()
    return run


def test_firewall_denies_by_default(firewall):
    r, log = firewall(extra="pypi.org unknown.test 10.1.0.0/16")
    assert r.returncode == 0, r.stderr
    assert "iptables -P OUTPUT DROP" in log and "ip6tables -P OUTPUT DROP" in log
    assert log[-1].startswith("iptables -A OUTPUT -j REJECT")
    assert "ipset add -exist allowed-domains 10.1.0.0/16" in log
    assert "iptables -A OUTPUT -d 172.17.0.0/24 -j ACCEPT" in log
    assert "iptables -A OUTPUT -d 172.17.0.2/16 -j ACCEPT" in log
    assert not any("127.0.0.1" in line or "2001:db8" in line for line in log)
    assert "Allowed pypi.org" in r.stdout
    assert "could not resolve unknown.test; it stays blocked" in r.stdout


@pytest.mark.parametrize("broken", [{"meta": ""}, {"open_net": True}])
def test_a_failed_firewall_blocks_everything(firewall, broken):
    r, log = firewall(**broken)
    assert r.returncode == 1
    assert log[-2:] == ["iptables -P OUTPUT DROP", "iptables -F OUTPUT"]


# --- Agent defaults ---

def test_claude_defaults_keep_everything_else(tmp_path):
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"model": "chosen", "permissions": {"allow": ["Bash(ls)"], "deny": ["WebFetch"]}}))
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
    assert node("claude-settings.cjs", env=env).returncode == 0
    first = file.read_text()
    assert node("claude-settings.cjs", env=env).returncode == 0
    assert file.read_text() == first
    data = json.loads(first)
    assert data["model"] == "chosen"
    assert data["permissions"]["allow"] == ["Bash(ls)"]
    assert data["permissions"]["defaultMode"] == "auto"
    assert data["permissions"]["deny"][:2] == ["WebFetch", "Artifact"]
    file.write_text("{broken")
    assert node("claude-settings.cjs", env=env).returncode != 0
    assert file.read_text() == "{broken"


def codex_settings(home):
    return subprocess.run([sys.executable, str(BOX / "codex-settings.py")], capture_output=True,
                          env=dict(os.environ, CODEX_HOME=str(home)))


def test_codex_defaults_keep_model_mcp_and_profiles(tmp_path):
    tomllib = pytest.importorskip("tomllib")
    file = tmp_path / "config.toml"
    file.write_text('model = "chosen"\napproval_policy = "never"\nsandbox_mode = "danger-full-access"\n'
                    '[mcp_servers.docs]\nurl = "https://example.test/mcp"\n'
                    '[profiles.manual]\napproval_policy = "never"\n')
    assert codex_settings(tmp_path).returncode == 0
    first = file.read_text()
    assert codex_settings(tmp_path).returncode == 0
    assert file.read_text() == first
    data = tomllib.loads(first)
    assert (data["approval_policy"], data["approvals_reviewer"], data["sandbox_mode"]) == (
        "on-request", "auto_review", "workspace-write")
    assert data["model"] == "chosen" and data["mcp_servers"]["docs"]["url"]
    assert data["profiles"]["manual"] == {"approval_policy": "never"}
    file.write_text('broken = "')
    assert codex_settings(tmp_path).returncode != 0
    assert file.read_text() == 'broken = "'


# --- Claude login bridge ---

def oauth(token, expires):
    return {"accessToken": token, "refreshToken": "r-" + token, "expiresAt": expires}


@pytest.fixture
def bridge(tmp_path):
    host, box = tmp_path / "h.json", tmp_path / "b.json"

    def run(host_json=None, box_json=None):
        for path, data in ((host, host_json), (box, box_json)):
            if data is not None:
                path.write_text(json.dumps(data))
        assert node("claude-login-bridge.cjs", host, box, os.getuid(), "once").returncode == 0
        return tuple(json.loads(p.read_text()) if p.exists() else None for p in (host, box))
    run.box = box
    return run


def test_bridge_signs_the_box_in_and_keeps_its_mcp_logins(bridge):
    host, box = bridge({"claudeAiOauth": oauth("host", 200), "mcpOAuth": {"host": 1}},
                       {"claudeAiOauth": {"accessToken": "old", "expiresAt": 0}, "mcpOAuth": {"box": 1}})
    assert box == {"claudeAiOauth": oauth("host", 200), "mcpOAuth": {"box": 1}}
    assert host["mcpOAuth"] == {"host": 1}
    assert bridge.box.stat().st_mode & 0o777 == 0o600


def test_bridge_returns_a_token_the_box_refreshed(bridge):
    host, _ = bridge({"claudeAiOauth": oauth("old", 100), "mcpOAuth": {"host": 1}},
                     {"claudeAiOauth": oauth("new", 200)})
    assert host == {"claudeAiOauth": oauth("new", 200), "mcpOAuth": {"host": 1}}


def test_bridge_never_undoes_a_host_logout(bridge):
    _, box = bridge({"claudeAiOauth": oauth("host", 100)})
    assert box == {"claudeAiOauth": oauth("host", 100)}
    host, box = bridge({"mcpOAuth": {}})
    assert host == {"mcpOAuth": {}}
    assert box == {"claudeAiOauth": oauth("host", 100)}


def test_bridge_never_follows_a_symlink_planted_in_the_box(bridge, tmp_path):
    victim = tmp_path / "victim.json"
    victim.write_text('{"private": 1}')
    (tmp_path / "b.json.corral-bridge").symlink_to(victim)
    bridge.box.symlink_to(victim)
    _, box = bridge({"claudeAiOauth": oauth("host", 100)})
    assert victim.read_text() == '{"private": 1}'
    assert not bridge.box.is_symlink()
    assert box == {"claudeAiOauth": oauth("host", 100)}


def test_account_sync_replaces_only_the_account(tmp_path):
    file = tmp_path / ".claude.json"
    file.write_text(json.dumps({"oauthAccount": {"emailAddress": "old@example.com"}, "projects": {"/workspace": 1}}))
    r = node("claude-account.cjs", env={"CLAUDE_CONFIG_DIR": str(tmp_path)}, input=json.dumps(ACCOUNT))
    assert "old@example.com -> host@example.com" in r.stdout
    assert json.loads(file.read_text()) == {"oauthAccount": ACCOUNT, "projects": {"/workspace": 1}}


@pytest.mark.parametrize("provider,filename", [("claude", ".credentials.json"), ("codex", "auth.json")])
def test_macos_import_is_private_and_keeps_mcp_logins(tmp_path, provider, filename):
    auth = tmp_path / f".{provider}" / filename
    auth.parent.mkdir()
    auth.write_text(json.dumps({"mcpOAuth": {"token": "mcp-secret"}}))
    login = {"claudeAiOauth": {"accessToken": "a"}} if provider == "claude" else {"tokens": {"access_token": "a"}}
    payload = {"auth": login, "baseline": {"source": "host", "digest": "d"}}
    env = {"CORRAL_HOME": str(tmp_path)}
    r = node("import-login.cjs", provider, "write", env=env, input=json.dumps(payload))
    assert (r.returncode, r.stdout) == (0, ""), r.stderr
    assert auth.stat().st_mode & 0o777 == 0o600
    if provider == "claude":
        assert json.loads(auth.read_text())["mcpOAuth"] == {"token": "mcp-secret"}
    r = node("import-login.cjs", provider, "read", env=env)
    assert json.loads(r.stdout) == payload


# --- GitHub ---

def git_auth(store):
    return subprocess.run([sys.executable, str(BOX / "git-auth.py"), str(store)],
                          input=json.dumps({"username": "u", "password": TOKEN}), capture_output=True, text=True)


def test_git_uses_gh_when_it_accepts_the_token(bins, tmp_path):
    add_program(bins, "gh", '[ "$1 $2" = "auth token" ] && exit 1\n[ "$2" = login ] && cat > /dev/null\nexit 0\n')
    store = tmp_path / "store"
    store.write_text("left over")
    assert git_auth(store).stdout.strip() == "gh"
    assert not store.exists()


def test_git_falls_back_to_a_private_store(bins, tmp_path):
    add_program(bins, "gh", "cat > /dev/null; exit 1\n")
    store = tmp_path / "store"
    for _ in range(2):  # idempotent
        assert git_auth(store).stdout.strip() == "store"
    assert store.stat().st_mode & 0o777 == 0o600
    fill = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                          capture_output=True, text=True, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    assert f"password={TOKEN}" in fill.stdout


def test_git_failure_is_reported_without_the_token(bins, tmp_path):
    add_program(bins, "gh", "cat > /dev/null; exit 1\n")
    r = git_auth(tmp_path / "missing" / "store")
    assert r.returncode == 1
    assert r.stdout.startswith("error: FileNotFoundError")
    assert TOKEN not in r.stdout + r.stderr
