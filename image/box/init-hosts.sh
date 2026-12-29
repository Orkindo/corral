#!/bin/bash
# Runs as root on every entry. Maps the project's local hostnames
# (EXTRA_HOSTS="myapp.local=traefik api.local=172.20.0.5") to the container or
# address that serves them, and installs the host's mkcert root CA so curl and
# Node trust the certificates those hostnames use. Never fatal.
set -uo pipefail
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

IFS=' ' read -ra entries <<< "${EXTRA_HOSTS:-}"
for entry in "${entries[@]}"; do
    name="${entry%%=*}"
    target="${entry#*=}"
    ip=$(getent ahostsv4 "$target" | awk '{print $1; exit}')
    if [ -z "$ip" ]; then
        echo "WARN: $target does not resolve in the box; $name is not mapped (is its container running?)"
        continue
    fi
    # /etc/hosts is a bind mount: rewrite it in place, a rename would fail.
    others=$(awk -v name="$name" '$2 != name' /etc/hosts)
    printf '%s\n%s\t%s\n' "$others" "$ip" "$name" > /etc/hosts
    echo "Mapped $name -> $target ($ip)"
done

SRC=/host-mkcert/rootCA.pem
DST=/usr/local/share/ca-certificates/mkcert-root.crt
if [ -r "$SRC" ] && ! cmp -s "$SRC" "$DST"; then
    cp "$SRC" "$DST" && update-ca-certificates >/dev/null 2>&1 \
        && echo "Installed the host's mkcert root CA"
fi
exit 0
