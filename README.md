# corral

Run **Claude Code** and **Codex** in a fenced-in Docker box, on any project.

The agents get your code, a shell, git and a headless browser. They can work without
asking about every step, because the box limits what they can reach: only the project
folder is mounted, and a firewall blocks every host that is not on a short list.

The name is the idea: a corral is a fence with freedom of movement inside it.

## Quick start

You need Docker and Python 3.8+ on Linux or macOS (on Windows, use WSL2).

```bash
# once per machine
make install            # run this inside the corral folder

# in any project
cd ~/code/my-project
corral
```

The first run builds the image, which takes several minutes. After that you land in a
shell at `/workspace`, which is your project. Start an agent with `claude` or `codex`.

The project needs no files from corral. If you would rather ship it inside a
repository, copy this folder in and run `./corral/corral`.

## Commands

| Command | What it does |
|---|---|
| `corral` | Build if needed, start the box, open a shell. Run it again for a second shell |
| `corral up` | The same, without the shell |
| `corral exec npm test` | Run one command in the running box |
| `corral down` | Remove the box. Logins, history and settings are kept |
| `corral down --volumes` | Remove those too |
| `corral status` | List every box on this machine |
| `corral build --no-cache` | Rebuild the image from scratch |

| Option | What it does |
|---|---|
| `--allow HOST` | Let a new box reach one more host (repeatable) |
| `--no-firewall` | Start a new box with open internet access |
| `--no-update` | Skip the `claude update` that runs on entry |
| `--workspace DIR` | Mount this folder instead of the current git repository |

Every project folder gets its own box and its own volumes.

### With make

From the corral folder. `DIR` is the project to mount; without it, corral mounts the
git repository its own folder is in, which is what you want when you copied it into
a project.

| Command | What it does |
|---|---|
| `make go DIR=~/code/my-project` | Open the box **without** the firewall |
| `make start DIR=~/code/my-project` | Open the box with the firewall. `ALLOW="host1 host2"` adds hosts |
| `make up`, `make down`, `make status` | The same as the `corral` commands |
| `make build`, `make rebuild` | Build the image; `rebuild` ignores the cache |

To start your project and then the box with one command, add this to the project's
own Makefile (`dev` being whatever starts it):

```make
go:
	@$(MAKE) dev
	@corral --no-firewall
```

## Project settings (optional)

Put a `corral.json` in the project's root. Every key is optional:

```json
{
  "allow": ["pypi.org", "files.pythonhosted.org"],
  "networks": ["myapp_default"],
  "hosts": { "myapp.local": "traefik" }
}
```

- **`allow`**: extra hosts, IPv4 addresses or ranges the firewall lets through.
- **`networks`**: Docker networks to join, so the agents can reach your project's
  containers by name (`http://api:8080`, `postgres:5432`). Find yours with
  `docker network ls`, and start the project before the box.
- **`hosts`**: local hostnames, each mapped to the container (or IP) that serves it,
  usually your reverse proxy. If you use `mkcert`, its root certificate is trusted
  in the box automatically.

`allow` and `networks` are read when a box is created: run `corral down` and `corral`
after changing them. The file is in the workspace, so **an agent can edit it**. Review
it like any other change; corral prints the extra hosts whenever it starts a box.

## Logins

You normally don't sign in again. On every entry corral shares the host's logins:

| | Linux | macOS |
|---|---|---|
| Claude Code | Kept in step both ways, live | Copied from the Keychain on entry, refreshed tokens copied back on exit |
| Codex | Same file on both sides | Same as Claude Code |
| GitHub | Copied on entry, from `gh` or git's credential helper | Same as Linux |

- Tokens never appear in a command line, a log or the image.
- With no login on the host, sign in once inside the box. It is kept in a volume.
- `CORRAL_GIT_AUTH=0 corral` stops corral from sharing the GitHub login. One copied
  earlier stays in the box until `corral down --volumes`.
- `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`), `CLAUDE_CONFIG_DIR` and
  `CODEX_HOME` are honoured.
- On Linux, sharing the Claude and Codex logins needs your user to have uid 1000, the
  usual first user. Otherwise the box keeps its own, and may not be able to write to
  your files.

## What is in the box

- Claude Code, updated on entry, in **auto** permission mode, with the Artifact tools denied
- Codex 0.142.4, in "Approve for me" mode, limited to the workspace
- Chromium with Playwright, registered as browser tools for both agents
- git, gh, delta, Node 20, Python 3, zsh, jq, fzf, vim, nano
- An SSH key of its own: `corral exec cat /home/node/.ssh/id_ed25519.pub`
- Your microphone, for Claude Code's `/voice`, on a Linux desktop with PulseAudio or PipeWire

These settings are applied again to each new box. To change them, edit
`image/box/claude-settings.cjs` or `image/box/codex-settings.py`; versions are the `ARG`
lines in `image/Dockerfile`. The next `corral` sees the change and rebuilds the image.

## What the fence does and does not do

**Blocked:** every outbound connection except those below. If the firewall cannot be
applied, corral removes the box rather than leave it open.

**Allowed:** Anthropic, OpenAI, GitHub, npm, the VS Code marketplace, Playwright
downloads, Sentry, Statsig and Context7. The list is at the top of
`image/box/init-firewall.sh`.

Know the limits before you trust it with something sensitive:

- **The workspace is writable**, including `.git`. Commit or push before a long run.
- **Your logins are inside.** An agent can push with your GitHub account.
- **GitHub, npm, DNS and SSH (port 22, to any host) are open**, so data can still leave.
  This stops accidents and most injected instructions, not a determined attacker.
- **Your machine and joined Docker networks are reachable**, databases included.
- The list holds IP addresses looked up when the box starts. If an allowed host stops
  answering after some days, recreate the box.

## VS Code

Run `corral build` once, then copy `devcontainer/devcontainer.json` to
`.devcontainer/devcontainer.json` in your project and choose *Reopen in Container*.
It uses the same image and the default firewall list, but not `corral.json` or the
shared agent logins: sign in once inside.

## Troubleshooting

| Problem | Fix |
|---|---|
| A download fails at once with "No route to host" or "unreachable" | The firewall blocked it. Add the host to `allow`, then `corral down` and `corral` |
| A project container does not resolve | Add its network to `networks`, start the project, recreate the box |
| "this box is running WITHOUT a firewall" | It was started with `--no-firewall` or restarted by hand. `corral down`, then `corral` |
| The box is signed out of Claude | Run `/login` on the host, or in the box. Log: `/var/log/corral-claude-login-bridge.log` in the box |

## Development

```
Makefile            shortcuts for the launcher
corral              launcher (runs on the host, standard library only)
host_auth.py        login sharing, host side
image/Dockerfile    the image
image/box/          scripts that run inside the box
devcontainer/       VS Code template
tests/              python3 -m pytest tests   (needs pytest, node and git; not Docker)
```
