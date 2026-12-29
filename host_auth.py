"""Shares the host's Claude Code, Codex and GitHub logins with the box.

Linux: Claude's config directory is mounted where only the box's root can read
it and a bridge copies the login both ways; Codex's auth.json is mounted as a
file. macOS: logins are read from the Keychain (or their files) and copied over
stdin on entry, and refreshed tokens are copied back when the shell closes.
GitHub: the host's token goes over stdin on every entry.

No token is ever put in a command line, a log line or an image layer.
"""
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess

BOX = "/opt/corral"
CLAUDE_CREDS = "/home/node/.claude/.credentials.json"
CODEX_CREDS = "/home/node/.codex/auth.json"
# Not under ~/.config, so a mounted gh volume can never hide it.
GIT_STORE = "/home/node/.git-host-credentials"
HOST_CLAUDE_DIR = "/var/lib/corral-host/claude"
# uid of the box's `node` user, the only one that can read a 0600 file it owns.
NODE_UID = 1000


def warn(text):
    print(f"  WARN: {text}")


def _exec(container, *command, user=None, stdin=False, detach=False):
    flags = (["-i"] if stdin else []) + (["-d"] if detach else []) + (["-u", user] if user else [])
    return ["docker", "exec", *flags, container, *command]


def _mounts(container):
    """{destination: source} of a container's mounts."""
    r = subprocess.run(["docker", "inspect", "-f", "{{json .Mounts}}", container],
                       capture_output=True, text=True)
    if r.returncode:
        return {}
    return {m["Destination"]: m.get("Source", "") for m in json.loads(r.stdout or "[]") or []}


# --- What the host has ---------------------------------------------------------

def _shareable(path):
    """`path` when the box's node user can read AND refresh it, else None.

    Host permissions are never widened. Docker Desktop on macOS does not keep
    Linux ownership on mounts, so macOS copies logins instead (sync_macos)."""
    if platform.system() == "Darwin":
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not os.path.isfile(path) or st.st_uid != NODE_UID or st.st_mode & 0o600 != 0o600:
        return None
    return path


def _claude_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def _claude_creds():
    return _shareable(os.path.realpath(os.path.join(_claude_dir(), ".credentials.json")))


def _codex_creds_path():
    return os.path.realpath(os.path.join(
        os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "auth.json"))


def _codex_creds():
    return _shareable(_codex_creds_path())


def _setup_token():
    """A token from `claude setup-token`; it takes priority over a /login."""
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip())


def docker_args():
    """`docker run` arguments that share the logins."""
    args = []
    claude, codex = _claude_creds(), _codex_creds()
    if claude:
        args += ["-v", f"{os.path.dirname(claude)}:{HOST_CLAUDE_DIR}"]
    if _setup_token():
        args += ["-e", "CLAUDE_CODE_OAUTH_TOKEN"]  # by name: the value stays out of argv
    if codex:
        args += ["-v", f"{codex}:{CODEX_CREDS}"]
    if platform.system() != "Darwin":
        for name, found in (("Claude", claude or _setup_token()), ("Codex", codex)):
            print(f"  Sharing the host's {name} login." if found else
                  f"  No host {name} login that uid {NODE_UID} can read and write; the box keeps its own.")
    return args


# --- A running box that cannot follow the host ----------------------------------

def _stale(container):
    """Logins a running box cannot follow until it is recreated: Claude when the
    host signed in after the box was made, Codex when auth.json was replaced (a
    file mount pins the inode). Unknown counts as fine, because the remedy
    destroys a container."""
    stale, mounts = [], _mounts(container)
    if _claude_creds() and mounts and HOST_CLAUDE_DIR not in mounts:
        stale.append("Claude")
    codex = _codex_creds()
    if codex and mounts:
        if mounts.get(CODEX_CREDS) != codex:
            stale.append("Codex")
        else:
            try:
                r = subprocess.run(_exec(container, "stat", "-c", "%i", CODEX_CREDS),
                                   capture_output=True, text=True, timeout=30)
                if r.returncode == 0 and int(r.stdout.strip()) != os.stat(codex).st_ino:
                    stale.append("Codex")
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
    return stale


def _has_open_terminals(container):
    """True when a shell or an agent is open in the box. Unknown = True."""
    try:
        r = subprocess.run(_exec(container, "ps", "-eo", "tty="),
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return True
    return r.returncode != 0 or any(t.strip() not in ("", "?") for t in r.stdout.splitlines())


def drop_if_stale(container):
    """Remove a running box that cannot follow the host's logins, so the caller
    recreates it (its volumes are kept). True when it was removed; one that is in
    use is left alone."""
    names = " and ".join(_stale(container))
    if not names:
        return False
    if _has_open_terminals(container):
        warn(f"this box cannot follow the host's {names} login. Close the terminals open in it, "
             "then run `corral down` and `corral`.")
        return False
    print(f"  Recreating the box so it follows the host's {names} login...")
    return subprocess.run(["docker", "rm", "-f", container], capture_output=True).returncode == 0


# --- Claude ---------------------------------------------------------------------

def _start_claude_bridge(container):
    """One pass now, so an agent started right after sees the current login, then
    keep watching. A second watcher exits by itself."""
    creds = _claude_creds()
    script = ["node", f"{BOX}/claude-login-bridge.cjs",
              f"{HOST_CLAUDE_DIR}/{os.path.basename(creds)}", CLAUDE_CREDS, str(NODE_UID)]
    try:
        ok = (subprocess.run(_exec(container, *script, "once", user="root"),
                             capture_output=True, timeout=30).returncode == 0
              and subprocess.run(_exec(container, *script, "watch", user="root", detach=True),
                                 capture_output=True, timeout=30).returncode == 0)
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        warn("could not start the Claude login bridge")


def _sync_claude_account(container):
    """Copy only `oauthAccount` (email, organization) from the host's .claude.json."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
    try:
        with open(os.path.join(base, ".claude.json"), encoding="utf-8") as f:
            account = json.load(f).get("oauthAccount")
    except (OSError, ValueError, AttributeError):
        return
    if not account:
        return
    try:
        ok = subprocess.run(_exec(container, "node", f"{BOX}/claude-account.cjs", stdin=True),
                            input=json.dumps(account), text=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        warn("could not sync the Claude account")


# --- macOS ----------------------------------------------------------------------

def _keychain_read(service, account=None):
    cmd = ["security", "find-generic-password", "-s", service, "-w"]
    if account:
        cmd += ["-a", account]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode == 44:  # errSecItemNotFound, not a locked or denied Keychain
        return None
    if r.returncode:
        raise OSError("Keychain lookup denied")
    return json.loads(r.stdout)


def _keychain_write(service, account, value):
    # Security.framework, because `security ... -w TOKEN` would show the token in
    # the process list. Modifies the exact existing item, never creates one.
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, uint = ctypes.c_void_p, ctypes.c_uint32
    security.SecKeychainFindGenericPassword.argtypes = [
        ptr, uint, ptr, uint, ptr, ptr, ptr, ctypes.POINTER(ptr)]
    security.SecKeychainFindGenericPassword.restype = ctypes.c_int32
    security.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, uint, ptr]
    security.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32
    core.CFRelease.argtypes = [ptr]
    core.CFRelease.restype = None
    name = service.encode()
    user = account.encode() if account else None
    item = ptr()
    if security.SecKeychainFindGenericPassword(
            None, len(name), name, len(user or b""), user, None, None, ctypes.byref(item)):
        raise OSError("Keychain item unavailable")
    try:
        payload = json.dumps(value).encode()
        if security.SecKeychainItemModifyAttributesAndData(item, None, len(payload), payload):
            raise OSError("Keychain update denied")
    finally:
        core.CFRelease(item)


def _macos_source(provider):
    """Where the selected account's login is, and its value. Never lists the Keychain."""
    if provider == "claude":
        if _setup_token():
            return None
        directory = os.path.abspath(os.path.expanduser(
            os.environ.get("CLAUDE_SECURESTORAGE_CONFIG_DIR") or _claude_dir()))
        service, account, store = "Claude Code-credentials", None, "auto"
        if directory != os.path.expanduser("~/.claude"):
            service += "-" + hashlib.sha256(directory.encode()).hexdigest()[:8]
        path = os.path.join(directory, ".credentials.json")
    else:
        path = _codex_creds_path()
        directory = os.path.dirname(path)
        service, store = "Codex Auth", "file"
        account = "cli|" + hashlib.sha256(directory.encode()).hexdigest()[:16]
        config = os.path.join(directory, "config.toml")
        if os.path.isfile(config):
            with open(config, encoding="utf-8") as f:
                root = re.split(r"(?m)^\s*\[", f.read(), maxsplit=1)[0]
            m = re.search(r"""(?m)^\s*cli_auth_credentials_store\s*=\s*["'](\w+)["']""", root)
            store = m.group(1) if m else store
        if store == "ephemeral":
            return None
    if store in ("auto", "keyring"):
        value = _keychain_read(service, account)
        if value is not None:
            return {"kind": "keychain", "service": service, "account": account, "value": value}
        if store == "keyring":
            return None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return {"kind": "file", "path": path, "value": json.load(f)}
    return None


def _login_fields(provider, value):
    """Only the agent's login out of a credentials value, {} when there is none."""
    if not isinstance(value, dict):
        return {}
    if provider == "claude":
        oauth = value.get("claudeAiOauth")
        return {"claudeAiOauth": oauth} if isinstance(oauth, dict) and oauth.get("accessToken") else {}
    if not value.get("OPENAI_API_KEY") and not (value.get("tokens") or {}).get("access_token"):
        return {}
    return {k: value[k] for k in ("auth_mode", "OPENAI_API_KEY", "tokens", "last_refresh") if k in value}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def sync_macos(container, export_only=False):
    """Import the host's logins on entry; return refreshed tokens on exit.

    A fingerprint kept in the box lets the next entry harvest a token refreshed in
    the background too. Changes on the host win: a changed host login is never
    overwritten with an older one from the box."""
    if platform.system() != "Darwin":
        return
    for provider in ("claude", "codex"):
        if provider == "claude" and _setup_token():
            continue
        try:
            source = _macos_source(provider)
            login = _login_fields(provider, source["value"]) if source else {}
            if not login:
                if not export_only:
                    print(f"  No host {provider} login to share; the box keeps its own.")
                continue
            identity = _digest({k: v for k, v in source.items() if k != "value"})
            command = _exec(container, "node", f"{BOX}/import-login.cjs", provider, user="node", stdin=True)
            r = subprocess.run(command + ["read"], capture_output=True, text=True, timeout=30)
            if r.returncode:
                raise OSError("cannot read the box's login")
            state = json.loads(r.stdout)
            baseline = {"source": identity, "digest": _digest(login)}
            box_login = _login_fields(provider, state.get("auth"))
            if state.get("baseline") == baseline and box_login and box_login != login:
                # The box refreshed it. Look again right before writing back.
                if _macos_source(provider) != source:
                    continue
                value = {k: v for k, v in source["value"].items() if k not in login}
                value.update(box_login)
                if source["kind"] == "keychain":
                    _keychain_write(source["service"], source["account"], value)
                else:
                    with open(source["path"], "w", encoding="utf-8") as f:
                        json.dump(value, f)
                login = box_login
                baseline["digest"] = _digest(login)
            elif export_only:
                continue
            r = subprocess.run(command + ["write"], input=json.dumps({"auth": login, "baseline": baseline}),
                               capture_output=True, text=True, timeout=30)
            if r.returncode:
                raise OSError("cannot write the box's login")
            if not export_only:
                print(f"  Imported the host's {provider} login from its {source['kind']}.")
                if provider == "claude":
                    _sync_claude_account(container)
        except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
            # The exception or the output may hold a token: never print either.
            warn(f"could not sync the host's {provider} login. Unlock the Keychain, or sign in inside the box.")


# --- GitHub ---------------------------------------------------------------------

_GITHUB_REMOTE = re.compile(
    r"^(?:https?://(?:[^@/]*@)?github\.com/|(?:ssh://)?git@github\.com[:/])([^/\s]+/[^/\s]+?)(?:\.git)?/?$", re.I)


def _github_repo(workspace):
    """`owner/repo` of the workspace's origin when it is on github.com."""
    try:
        r = subprocess.run(["git", "-C", workspace, "config", "--get", "remote.origin.url"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    m = _GITHUB_REMOTE.match(r.stdout.strip()) if r.returncode == 0 else None
    return m.group(1) if m else None


def _credential_fill(path, env):
    """Asks the host's own credential helpers. Runs outside the workspace: agents can
    write its .git/config, and a `credential.helper` there is a command that git
    would run on the host."""
    env = {k: v for k, v in env.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")}
    query = "protocol=https\nhost=github.com\n" + (f"path={path}\n" if path else "") + "\n"
    try:
        r = subprocess.run(["git", "-c", "credential.useHttpPath=true", "credential", "fill"],
                           input=query, capture_output=True, text=True, timeout=20, env=env, cwd="/")
    except (OSError, subprocess.SubprocessError):
        return None
    fields = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    if r.returncode or not fields.get("password"):
        return None
    return {"username": fields.get("username") or "x-access-token",
            "password": fields["password"], "source": "git credential helper"}


def github_credential(workspace):
    """The host's GitHub credential, or None. Never prompts.

    gh first, then the host's git credential helper, asked for this repository
    before github.com as a whole: a helper may answer only one of the two. A helper
    set only in the repository's own config is ignored (see _credential_fill)."""
    if os.environ.get("CORRAL_GIT_AUTH", "").strip() == "0":
        return None
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", SSH_ASKPASS="",
               GCM_INTERACTIVE="never", GH_PROMPT_DISABLED="1")
    if shutil.which("gh"):
        try:
            r = subprocess.run(["gh", "auth", "token", "--hostname", "github.com"],
                               capture_output=True, text=True, timeout=20, env=env)
            token = r.stdout.strip()
            if r.returncode == 0 and token and "\n" not in token:
                return {"username": "x-access-token", "password": token, "source": "gh"}
        except (OSError, subprocess.SubprocessError):
            pass
    repo = _github_repo(workspace)
    for path in ([repo] if repo else []) + [None]:
        cred = _credential_fill(path, env)
        if cred:
            return cred
    return None


def sync_github(container, workspace):
    cred = github_credential(workspace)
    if not cred:
        print("  No host GitHub login to share; run `gh auth login` in the box if you need one.")
        return
    try:
        r = subprocess.run(_exec(container, "python3", f"{BOX}/git-auth.py", GIT_STORE, user="node", stdin=True),
                           input=json.dumps(cred), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is None or r.returncode:
        # Only the script's own error line is shown, and only if it is token-free.
        lines = (r.stdout if r else "").strip().splitlines()
        reason = lines[-1][7:] if lines and lines[-1].startswith("error: ") else ""
        if cred["password"] in reason:
            reason = ""
        warn("could not share the host's GitHub login" + (f" ({reason})" if reason else ""))
        return
    print(f"  Sharing the host's GitHub login ({cred['source']}).")


# --- Entry points ---------------------------------------------------------------

def sync(container, workspace):
    """Bring the box's logins up to date. Best-effort: never blocks entry."""
    if _claude_creds() and HOST_CLAUDE_DIR in _mounts(container):
        _start_claude_bridge(container)
        _sync_claude_account(container)
    sync_macos(container)
    sync_github(container, workspace)
