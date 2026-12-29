# The box: Claude Code + Codex + a headless Chromium, behind an outbound firewall.
# Nothing here is specific to a project; the workspace is mounted at run time.
#
# Node 20 is the version this image was proven on. Move it with
# `--build-arg NODE_IMAGE=node:24-bookworm` (or edit the default) when you can.
ARG NODE_IMAGE=node:20-bookworm
FROM ${NODE_IMAGE}

# sox + libsox-fmt-pulse enable Claude Code voice dictation (/voice): with no
# /dev/snd in the container, SoX records through the host's PulseAudio/PipeWire
# socket (mounted by the launcher when the host has one), and plain `sox` only
# ships the ALSA backend. pulseaudio-utils gives `pactl` to debug that path.
# bubblewrap is what Codex uses for its own workspace sandbox.
RUN apt-get update && apt-get install -y --no-install-recommends \
  aggregate \
  bubblewrap \
  curl \
  dnsutils \
  fzf \
  gh \
  git \
  gnupg2 \
  iproute2 \
  ipset \
  iptables \
  jq \
  less \
  libpulse0 \
  libsox-fmt-pulse \
  man-db \
  nano \
  openssh-client \
  procps \
  pulseaudio-utils \
  python3 \
  sox \
  sudo \
  tzdata \
  unzip \
  vim \
  wget \
  zsh \
  && apt-get clean && rm -rf /var/lib/apt/lists/*

# Every directory a volume is mounted on (or under) exists here and belongs to
# `node`: a new named volume copies that ownership, and Docker would otherwise
# create the parents as root. A root-owned ~/.config breaks Chromium, which then
# has nowhere to put its crash database and dies at launch.
#
# mkcert-root.crt starts as a copy of the system bundle, so NODE_EXTRA_CA_CERTS
# never points at a missing file before init-hosts.sh installs the real one.
RUN mkdir -p /workspace /commandhistory /usr/local/share/npm-global \
    /usr/local/share/ca-certificates \
    /home/node/.claude /home/node/.codex /home/node/.ssh /home/node/.config/gh \
  && cp /etc/ssl/certs/ca-certificates.crt /usr/local/share/ca-certificates/mkcert-root.crt \
  && touch /commandhistory/.bash_history \
  && chmod 700 /home/node/.ssh \
  && chown -R node:node /workspace /commandhistory /usr/local/share/npm-global /home/node

ENV DEVCONTAINER=true \
    SHELL=/bin/zsh \
    EDITOR=nano \
    VISUAL=nano \
    CLAUDE_CONFIG_DIR=/home/node/.claude \
    NODE_OPTIONS=--max-old-space-size=4096 \
    NODE_EXTRA_CA_CERTS=/usr/local/share/ca-certificates/mkcert-root.crt \
    POWERLEVEL9K_DISABLE_GITSTATUS=true \
    NPM_CONFIG_PREFIX=/usr/local/share/npm-global \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
ENV PATH=$PATH:/usr/local/share/npm-global/bin:/home/node/.local/bin

WORKDIR /workspace

ARG GIT_DELTA_VERSION=0.18.2
RUN ARCH=$(dpkg --print-architecture) \
  && wget -q "https://github.com/dandavison/delta/releases/download/${GIT_DELTA_VERSION}/git-delta_${GIT_DELTA_VERSION}_${ARCH}.deb" -O /tmp/delta.deb \
  && dpkg -i /tmp/delta.deb \
  && rm /tmp/delta.deb

USER node

ARG ZSH_IN_DOCKER_VERSION=1.2.0
RUN sh -c "$(wget -O- https://github.com/deluan/zsh-in-docker/releases/download/v${ZSH_IN_DOCKER_VERSION}/zsh-in-docker.sh)" -- \
  -p git \
  -p fzf \
  -a "source /usr/share/doc/fzf/examples/key-bindings.zsh" \
  -a "source /usr/share/doc/fzf/examples/completion.zsh" \
  -a "export PROMPT_COMMAND='history -a' && export HISTFILE=/commandhistory/.bash_history" \
  -x

# --- Agents ------------------------------------------------------------------
# Claude Code: latest at build time, then `claude update` on every entry.
RUN bash -euo pipefail -c 'curl -fsSL https://claude.ai/install.sh | bash' \
  && claude --version

# Codex: pinned. Bump the version here and the next `corral` rebuilds the image.
ARG CODEX_VERSION=0.142.4
RUN npm install -g "@openai/codex@${CODEX_VERSION}" \
  && codex --version

# --- Browser -----------------------------------------------------------------
# Installed at build time, because downloads are mostly blocked at run time.
# @playwright/mcp bundles its own playwright-core, whose Chromium revision rarely
# matches; corral-playwright-mcp points it at the one installed here.
#
# The /node_modules link makes the global packages importable from anywhere:
# Node's ESM loader ignores global installs and NODE_PATH, but it does look in
# every parent directory, and / is the last one.
ARG PLAYWRIGHT_VERSION=1.65.1
ARG PLAYWRIGHT_MCP_VERSION=0.0.86
USER root
RUN npm install -g \
    "playwright@${PLAYWRIGHT_VERSION}" \
    "@playwright/test@${PLAYWRIGHT_VERSION}" \
    "@playwright/mcp@${PLAYWRIGHT_MCP_VERSION}" \
  && playwright install --with-deps chromium \
  && ln -s /usr/local/share/npm-global/lib/node_modules /node_modules \
  && chown -R node:node /ms-playwright /usr/local/share/npm-global /home/node \
  && rm -rf /var/lib/apt/lists/*

# --- Box scripts -------------------------------------------------------------
# Root-owned on purpose: the launcher runs some of them as root, so `node` (and
# the agents) must not be able to change them. /var/lib/corral-host is where the
# launcher mounts the host's Claude directory: 0700 root, so `node` cannot get in.
COPY box/ /opt/corral/
RUN install -d -m 700 /var/lib/corral-host \
  && chmod -R a+rX,go-w /opt/corral \
  && chmod 755 /opt/corral/*.sh /opt/corral/corral-playwright-mcp \
  && ln -s /opt/corral/corral-playwright-mcp /usr/local/bin/corral-playwright-mcp \
  && echo "node ALL=(root) NOPASSWD: /opt/corral/init-firewall.sh" > /etc/sudoers.d/corral-firewall \
  && chmod 0440 /etc/sudoers.d/corral-firewall

USER node
CMD ["sleep", "infinity"]
