"""The box's Codex defaults ("Approve for me"), merged into config.toml.

Keeps the model, MCP servers, profiles and everything else, and refuses to touch
a file that is not valid TOML."""
import os
import re
import tomllib
from pathlib import Path

SETTINGS = {
    "approval_policy": "on-request",
    "approvals_reviewer": "auto_review",
    "sandbox_mode": "workspace-write",
    # The launcher shares auth.json with the host, so the login must be a file.
    "cli_auth_credentials_store": "file",
}

path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
text = path.read_text() if path.exists() else ""
# Only the keys before the first [table] are top-level.
parts = re.split(r"(?m)^(?=\s*\[)", text, maxsplit=1)
root = parts[0]
for key in SETTINGS:
    root = re.sub(r"(?m)^\s*" + key + r"\s*=.*\n?", "", root)
updated = "".join(f'{key} = "{value}"\n' for key, value in SETTINGS.items())
updated += root + (parts[1] if len(parts) > 1 else "")
tomllib.loads(text)
tomllib.loads(updated)
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(updated)
print("Codex defaults: approve for me, workspace-write")
