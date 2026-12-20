#!/bin/bash

set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

boot=/boot/config/codex-unraid-smart
binary=/usr/local/sbin/codex-smart-bridge
runtime=/run/codex-unraid-smart
log=/var/log/codex-smart-bridge.log

exec 9>/run/codex-smart-bridge.lock
flock -n 9 || exit 0
install -d -o root -g root -m 0755 "$runtime"
install -o root -g root -m 0700 "$boot/smart-bridge-linux-amd64" "$binary"
if [[ -S $runtime/smart.sock ]]; then
    rm -- "$runtime/smart.sock"
fi

exec "$binary" >>"$log" 2>&1
