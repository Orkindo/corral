"""Signs git in with the GitHub credential on stdin. Runs as `node`:
    python3 git-auth.py <store file>

Prefers a gh login, so `gh pr create` works too. When gh refuses the token (a
classic PAT without `read:org`), git's own `store` helper keeps it instead.
Prints the way it chose, or one token-free error line."""
import json
import os
import subprocess
import sys


def fail(exc_type, exc, tb):
    # The class and, for an OSError, its reason and path: never a value from stdin.
    detail = ": %s %s" % (exc.strerror, exc.filename or "") if isinstance(exc, OSError) else ""
    print(("error: " + exc_type.__name__ + detail).rstrip())
    sys.exit(1)


sys.excepthook = fail
cred = json.load(sys.stdin)
token, user = cred["password"], cred["username"]
store = sys.argv[1]
key = "credential.https://github.com.helper"
quiet = dict(capture_output=True, text=True, timeout=60)


def git(*args):
    return subprocess.run(["git", "config", "--global", *args], **quiet)


def gh(*args, **kw):
    try:
        return subprocess.run(["gh", *args], **quiet, **kw)
    except (OSError, subprocess.SubprocessError):
        return None


current = gh("auth", "token", "--hostname", "github.com")
if current and current.returncode == 0 and current.stdout.strip() == token:
    mode = "gh"
else:
    login = gh("auth", "login", "--hostname", "github.com", "--git-protocol", "https",
               "--with-token", input=token)
    mode = "gh" if login and login.returncode == 0 else "store"
if mode == "gh":
    setup = gh("auth", "setup-git", "--hostname", "github.com")
    if not setup or setup.returncode:
        mode = "store"
if mode == "gh":
    if os.path.exists(store):
        os.remove(store)
else:
    fd = os.open(store + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("https://%s:%s@github.com\n" % (user, token))
    os.replace(store + ".tmp", store)
    git("--unset-all", key)
    # The empty entry resets any helper inherited from a broader scope.
    git("--add", key, "")
    git("--add", key, "store --file=" + store)
print(mode)
