#!/bin/bash
# Default-deny outbound firewall. Runs as root when the box is created.
#
# Allowed: DNS, SSH, the Docker networks the box is on, GitHub, and the hosts in
# DEFAULT_DOMAINS plus EXTRA_ALLOWED_DOMAINS (space-separated names, IPv4
# addresses or CIDR ranges, passed by the launcher). `sudo` drops that variable,
# so nothing inside the box can widen the list by re-running this script.
#
# A host that does not resolve is skipped with a warning: it stays blocked. Any
# other failure leaves the box with NO outbound access, never with open access.
set -euo pipefail
IFS=$'\n\t'
# Root must not pick up programs from node's npm directory.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

DEFAULT_DOMAINS=(
    # Claude Code (platform.claude.com is sign-in and token refresh)
    api.anthropic.com
    platform.claude.com
    claude.ai
    downloads.claude.ai
    sentry.io
    statsig.com
    # Codex
    api.openai.com
    chatgpt.com
    auth.openai.com
    # Packages, editor, browser
    registry.npmjs.org
    marketplace.visualstudio.com
    vscode.blob.core.windows.net
    update.code.visualstudio.com
    cdn.playwright.dev
    playwright.azureedge.net
    playwright.download.prss.microsoft.com
    # Library documentation MCP
    mcp.context7.com
)

lock_down_on_failure() {
    local rc=$?
    if [ "$rc" -ne 0 ]; then
        iptables -P OUTPUT DROP || true
        iptables -F OUTPUT || true
        echo "ERROR: firewall setup failed; all outbound traffic is blocked" >&2
    fi
}
trap lock_down_on_failure EXIT

IPV4='^[0-9]{1,3}(\.[0-9]{1,3}){3}(/[0-9]{1,2})?$'

# Prints the IPv4 addresses of a name. Falls back from DNS to the resolver
# stack, because a name in /etc/hosts has no A record for `dig` to find.
resolve() {
    local host="$1" ips
    if [[ "$host" =~ $IPV4 ]]; then
        echo "$host"
        return 0
    fi
    ips=$(dig +noall +answer A "$host" 2>/dev/null | awk '$4 == "A" {print $5}' || true)
    if [ -z "$ips" ]; then
        ips=$(getent ahostsv4 "$host" 2>/dev/null | awk '{print $1}' | sort -u || true)
    fi
    echo "$ips"
}

allow_host() {
    local host="$1" ip found=""
    while read -r ip; do
        [[ "$ip" =~ $IPV4 ]] || continue
        ipset add -exist allowed-domains "$ip" && found=1
    done < <(resolve "$host")
    if [ -n "$found" ]; then
        echo "Allowed $host"
    else
        echo "WARN: could not resolve $host; it stays blocked"
    fi
}

# Docker's embedded DNS lives in the nat table: save its rules before flushing.
DOCKER_DNS_RULES=$(iptables-save -t nat | grep "127\.0\.0\.11" || true)

iptables -F
iptables -X
iptables -t nat -F
iptables -t nat -X
iptables -t mangle -F
iptables -t mangle -X
ipset destroy allowed-domains 2>/dev/null || true

if [ -n "$DOCKER_DNS_RULES" ]; then
    iptables -t nat -N DOCKER_OUTPUT 2>/dev/null || true
    iptables -t nat -N DOCKER_POSTROUTING 2>/dev/null || true
    echo "$DOCKER_DNS_RULES" | xargs -L 1 iptables -t nat
fi

# The allowlist is IPv4, so IPv6 is closed completely; clients fall back to IPv4.
close_ipv6() {
    ip6tables -F &&
    ip6tables -A INPUT -i lo -j ACCEPT &&
    ip6tables -A OUTPUT -o lo -j ACCEPT &&
    ip6tables -A OUTPUT -j REJECT &&
    ip6tables -P INPUT DROP &&
    ip6tables -P FORWARD DROP &&
    ip6tables -P OUTPUT DROP
}
if ! close_ipv6 2>/dev/null; then
    # Fine on a kernel without IPv6; not fine when the box has a routable address.
    if [ -n "$(ip -6 addr show scope global 2>/dev/null || true)" ]; then
        echo "ERROR: the box has IPv6 and ip6tables does not work" >&2
        exit 1
    fi
fi

iptables -A OUTPUT -p udp --dport 53 -j ACCEPT
iptables -A INPUT -p udp --sport 53 -j ACCEPT
iptables -A OUTPUT -p tcp --dport 22 -j ACCEPT
iptables -A INPUT -p tcp --sport 22 -m state --state ESTABLISHED -j ACCEPT
iptables -A INPUT -i lo -j ACCEPT
iptables -A OUTPUT -o lo -j ACCEPT

ipset create allowed-domains hash:net

echo "Fetching GitHub IP ranges..."
gh_ranges=$(curl -s --connect-timeout 10 https://api.github.com/meta || true)
# The -z test matters: `jq -e` succeeds on empty input in older versions.
if [ -z "$gh_ranges" ] || ! echo "$gh_ranges" | jq -e '.web and .api and .git' >/dev/null 2>&1; then
    echo "ERROR: could not read GitHub's IP ranges from https://api.github.com/meta" >&2
    exit 1
fi
while read -r cidr; do
    [[ "$cidr" =~ $IPV4 ]] || continue
    ipset add -exist allowed-domains "$cidr"
done < <(echo "$gh_ranges" | jq -r '(.web + .api + .git)[]' | grep -v ':' | aggregate -q)

for domain in "${DEFAULT_DOMAINS[@]}"; do
    allow_host "$domain"
done
IFS=' ' read -ra extra_hosts <<< "${EXTRA_ALLOWED_DOMAINS:-}"
for domain in "${extra_hosts[@]}"; do
    allow_host "$domain"
done

# The Docker host and every network the box is attached to: this is how it
# reaches your project's own containers.
HOST_IP=$(ip route | awk '/^default/ {print $3; exit}')
if [ -z "$HOST_IP" ]; then
    echo "ERROR: could not detect the Docker host's IP" >&2
    exit 1
fi
for subnet in "${HOST_IP%.*}.0/24" $(ip -o -4 addr show | awk '$4 !~ /^127\./ {print $4}'); do
    echo "Allowed Docker subnet $subnet"
    iptables -A INPUT -s "$subnet" -j ACCEPT
    iptables -A OUTPUT -d "$subnet" -j ACCEPT
done

iptables -P INPUT DROP
iptables -P FORWARD DROP
iptables -P OUTPUT DROP
iptables -A INPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -m set --match-set allowed-domains dst -j ACCEPT
# Reject rather than drop, so a blocked request fails at once.
iptables -A OUTPUT -j REJECT --reject-with icmp-admin-prohibited

if curl --connect-timeout 5 https://example.com >/dev/null 2>&1; then
    echo "ERROR: https://example.com is reachable, so the firewall is not working" >&2
    exit 1
fi
if ! curl --connect-timeout 5 https://api.github.com/zen >/dev/null 2>&1; then
    echo "ERROR: https://api.github.com is not reachable through the firewall" >&2
    exit 1
fi
echo "Firewall active: example.com blocked, api.github.com reachable"
