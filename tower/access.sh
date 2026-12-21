#!/bin/bash

# Invoked by the forced command on the deployment key.
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH LC_ALL=C
umask 077

CONFIG_FILE=/boot/config/codex-unraid-smart/repository
DIRECT_FILE=/boot/config/codex-unraid-smart/direct-read-disk
DASHBOARD_FILE=/boot/config/codex-unraid-smart/dashboard-listen
LOCK_FILE=/run/codex-unraid-smart.lock
SERVICE=unraid-smart-managed
PREVIOUS=unraid-smart-managed-previous
VOLUME=unraid-smart-managed-state
LABEL=io.codex.unraid-smart.managed

tower_docker() {
    /usr/bin/env -i PATH="$PATH" HOME=/root LC_ALL=C \
        /usr/bin/docker --host unix:///var/run/docker.sock "$@"
}

tower_lock() {
    exec 9>"$LOCK_FILE" && /usr/bin/flock -n 9
}

tower_pause() {
    sleep 2
}

tower_identity() {
    /usr/sbin/smartctl -d sat -i "$1" | awk '/^Serial Number[[:space:]]*:/ {sub(/^[^:]*:[[:space:]]*/, ""); print}'
}

direct_options() {
    local -a allowed=()
    local target
    mapfile -t allowed < "$DIRECT_FILE" || return 1
    [[ ${#allowed[@]} == 2 && ${allowed[0]} =~ ^/dev/disk/by-id/ata-[a-zA-Z0-9._:+-]+$ &&
       ! ${allowed[0]} =~ -part[0-9]+$ && ${allowed[1]} =~ ^[a-zA-Z0-9._:+-]{1,128}$ ]] || return 1
    target=$(/usr/bin/readlink -f -- "${allowed[0]}") || return 1
    [[ $target =~ ^/dev/sd[a-z]+$ && -b $target ]] || return 1
    [[ $(tower_identity "$target") == "${allowed[1]}" ]] || return 1
    printf '%s\n' "${allowed[0]}" "${allowed[1]}"
}

dashboard_address() {
    local address octet
    address=$(< "$DASHBOARD_FILE") || return 1
    [[ $address =~ ^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.) &&
       $address =~ ^(0|[1-9][0-9]{0,2})(\.(0|[1-9][0-9]{0,2})){3}$ ]] || return 1
    local -a octets
    IFS=. read -r -a octets <<< "$address"
    for octet in "${octets[@]}"; do
        ((octet <= 255)) || return 1
    done
    printf '%s\n' "$address"
}

reject() {
    printf '%s\n' "$*" >&2
    return 64
}

repository() {
    local value
    [[ -f $CONFIG_FILE ]] || return 1
    value=$(< "$CONFIG_FILE")
    [[ $value =~ ^ghcr\.io/[a-z0-9][a-z0-9-]*/[a-z0-9]+([._-][a-z0-9]+)*$ ]] || return 1
    printf '%s\n' "$value"
}

# Report absent separately from a collision. All mutations use inspected IDs.
container_id() {
    local result
    if ! result=$(tower_docker container inspect --format \
        '{{.Id}} {{index .Config.Labels "io.codex.unraid-smart.managed"}}' "$1" 2>/dev/null); then
        return 1
    fi
    if [[ $result =~ ^([a-f0-9]{64})\ v1$ ]]; then
        printf '%s\n' "${BASH_REMATCH[1]}"
        return 0
    fi
    printf 'Refusing to touch an unrelated container named %s.\n' "$1" >&2
    return 2
}

ensure_volume() {
    local shape
    if ! shape=$(tower_docker volume inspect --format \
        '{{.Driver}} {{json .Options}} {{index .Labels "io.codex.unraid-smart.managed"}}' "$VOLUME" 2>/dev/null); then
        tower_docker volume create --driver=local --label "$LABEL=v1" "$VOLUME" >/dev/null || return 1
        shape=$(tower_docker volume inspect --format \
            '{{.Driver}} {{json .Options}} {{index .Labels "io.codex.unraid-smart.managed"}}' "$VOLUME") || return 1
    fi
    [[ $shape == 'local null v1' || $shape == 'local {} v1' ]]
}

wait_healthy() {
    local id=$1 attempt status
    for ((attempt=0; attempt<30; attempt++)); do
        status=$(tower_docker inspect --format \
            '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$id") || return 1
        case "$status" in
            healthy) return 0 ;;
            starting) tower_pause ;;
            *) return 1 ;;
        esac
    done
    return 1
}

deploy() {
    local digest=$1 repo image current='' previous='' fresh='' result
    local approved address=''
    local -a mode=(--user=10001:10001)
    local -a network=(--network=none)
    repo=$(repository) || { reject 'No valid image repository configured on Tower.'; return; }
    if [[ -e $DASHBOARD_FILE ]]; then
        address=$(dashboard_address) || { reject 'The WebUI requires a private IPv4 address.'; return; }
        network=(--network=bridge "--publish=$address:8780:8080" "--env=SMART_WEB_HOST=$address:8780"
                 "--label=net.unraid.docker.webui=http://$address:8780/")
    fi
    image="$repo@$digest"
    tower_lock || { reject 'Another deployment is in progress.'; return; }

    current=$(container_id "$SERVICE") || { result=$?; [[ $result == 1 ]] || return "$result"; }
    previous=$(container_id "$PREVIOUS") || { result=$?; [[ $result == 1 ]] || return "$result"; }
    if [[ -z $current && -n $previous ]]; then
        reject 'A previous deployment was interrupted. Run rollback first.'
        return
    fi

    tower_docker pull "$image" || return 1
    [[ $(tower_docker image inspect --format '{{len .Config.Volumes}}' "$image") == 0 ]] || {
        reject 'The image must not declare additional volumes.'
        return
    }
    if [[ -n $address && $(tower_docker image inspect --format '{{index .Config.Labels "io.codex.unraid-smart.web-ui"}}' "$image") != v1 ]]; then
        reject 'This image does not declare support for the WebUI.'
        return
    fi
    ensure_volume || { reject 'The application volume is unavailable or has unexpected settings.'; return; }
    if [[ -e $DIRECT_FILE ]]; then
        approved=$(direct_options) || { reject 'The direct disk is unavailable or does not match its approved serial.'; return; }
        [[ $(tower_docker image inspect --format '{{index .Config.Labels "io.codex.unraid-smart.direct-reader"}}' "$image") == v1 ]] || {
            reject 'This image does not declare support for direct SMART reading.'
            return
        }
        mode=(--user=0:0 --cap-add=SYS_RAWIO --cap-add=SETUID --cap-add=SETGID
              "--device=${approved%%$'\n'*}:/dev/smart-disk:r" "--env=SMART_DIRECT_SERIAL=${approved#*$'\n'}")
    elif [[ -S /run/codex-unraid-smart/smart.sock ]]; then
        mode+=(--mount type=bind,source=/run/codex-unraid-smart,target=/run/tower-smart,readonly)
    fi

    if [[ -n $current ]]; then
        # Stop any previous instance before sharing application state.
        if [[ -n $previous ]]; then tower_docker rm "$previous" || return 1; fi
        tower_docker stop "$current" || return 1
        if ! tower_docker rename "$current" "$PREVIOUS"; then
            tower_docker start "$current" || return 1
            return 1
        fi
    fi

    if fresh=$(tower_docker create --name="$SERVICE" --label "$LABEL=v1" \
        "${network[@]}" --cap-drop=ALL --read-only \
        --security-opt=no-new-privileges --pids-limit=128 --memory=256m --cpus=1 \
        --log-opt max-size=5m --log-opt max-file=2 \
        --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m \
        --mount "type=volume,source=$VOLUME,target=/data" "${mode[@]}" "$image") &&
        [[ $fresh =~ ^[a-f0-9]{64}$ ]] &&
        tower_docker start "$fresh" >/dev/null && wait_healthy "$fresh"; then
        printf '%s\n' 'Deployment healthy.'
        return 0
    fi

    printf '%s\n' 'Candidate failed its health check.' >&2
    if [[ $fresh =~ ^[a-f0-9]{64}$ ]]; then
        tower_docker logs --tail 60 "$fresh" >&2
        tower_docker rm -f "$fresh" || return 1
    fi
    if [[ -n $current ]]; then
        tower_docker rename "$current" "$SERVICE" && tower_docker start "$current" || return 1
    fi
    return 1
}

rollback() {
    local current='' previous result
    tower_lock || return 1
    previous=$(container_id "$PREVIOUS") || return 1
    current=$(container_id "$SERVICE") || { result=$?; [[ $result == 1 ]] || return "$result"; }
    if [[ -n $current ]]; then tower_docker rm -f "$current" || return 1; fi
    tower_docker rename "$previous" "$SERVICE" && tower_docker start "$previous" && wait_healthy "$previous"
}

dashboard() {
    local route=$1 serial=${2-} id
    id=$(container_id "$SERVICE") || return "$?"
    tower_docker exec -i --user 10001:10001 "$id" python - "$route" "$serial" <<'PY'
import sys
from pathlib import Path
from urllib.parse import urlencode

from smart_dashboard.bridge import UnixHTTPConnection

route, serial = sys.argv[1:]
if serial:
    route += "?" + urlencode({"serial": serial})
client = UnixHTTPConnection(Path("/data/dashboard.sock"))
try:
    client.request("GET", route)
    response = client.getresponse()
    if response.status != 200:
        sys.exit(f"Dashboard returned HTTP {response.status}.")
    sys.stdout.buffer.write(response.read())
finally:
    client.close()
PY
}

main() {
    local operation=${SSH_ORIGINAL_COMMAND-} id
    case "$operation" in
        check) tower_docker version --format '{{.Server.Version}}' ;;
        bridge-check)
            /usr/bin/curl -fsS --max-time 5 --unix-socket /run/codex-unraid-smart/smart.sock \
                http://localhost/v1/health ;;
        dashboard-page) dashboard / ;;
        dashboard-history) dashboard /api/history ;;
        status|logs|sample-status)
            id=$(container_id "$SERVICE") || return "$?"
            if [[ $operation == status ]]; then
                tower_docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id"
            elif [[ $operation == logs ]]; then
                tower_docker logs --tail 100 "$id"
            else
                tower_docker exec --user 10001:10001 "$id" python -m smart_dashboard sample-status
            fi ;;
        rollback) rollback ;;
        *)
            if [[ $operation =~ ^deploy\ (sha256:[a-f0-9]{64})$ ]]; then
                deploy "${BASH_REMATCH[1]}"
            elif [[ $operation =~ ^dashboard-history\ ([a-zA-Z0-9._:+-]{1,128})$ ]]; then
                dashboard /api/history "${BASH_REMATCH[1]}"
            else
                reject 'Command not permitted.'
            fi ;;
    esac
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main
fi
