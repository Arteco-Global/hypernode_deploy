# Sourced only by explicit installation/update procedures.
storage_guard_bootstrap() {
    local base="${ABSOLUTE_PATH_BASE}/${DEPLOY_BRANCH}/installer_docker_for_RHEL/storage_guard"
    local target=/etc/.hypernode/storage-guard
    local temporary
    [[ $EUID -eq 0 ]] || { echo 'Storage protection requires running the update as root.' >&2; return 1; }
    mkdir -p "$target"
    temporary=$(mktemp)
    if curl --connect-timeout 5 --max-time 20 -fsSL "$base/guard.py" -o "$temporary"; then
        python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$temporary" || { rm -f "$temporary"; return 1; }
        chmod 700 "$temporary"
        mv "$temporary" "$target/guard.py"
    else
        rm -f "$temporary"
        [[ -s "$target/guard.py" ]] || { echo 'No cached storage guard available.' >&2; return 1; }
        echo 'Storage guard download unavailable; retaining installed version.' >&2
    fi
}
storage_fetch() { python3 /etc/.hypernode/storage-guard/guard.py fetch "$1" "$2"; }
storage_prepare() { python3 /etc/.hypernode/storage-guard/guard.py prepare "$@"; }

storage_verify_agent() {
    local image="artecoglobalcompany/agent-k:${AGENT_K_TAG:-latest}"
    local protocol
    protocol=$(docker image inspect -f '{{index .Config.Labels "com.arteco.storage-guard-client"}}' "$image") || return 1
    [[ "$protocol" == 1 ]] || { echo "agent-k image lacks storage guard protocol 1; publish the updated agent-k image before deploying this release." >&2; return 1; }
}

storage_cached_download() {
    local url="$1" destination="$2" cache temporary
    cache="/etc/.hypernode/storage-guard/downloads/$(printf '%s' "$url" | sha256sum | cut -d' ' -f1)"
    mkdir -p "$(dirname "$cache")"
    temporary=$(mktemp)
    if curl --connect-timeout 5 --max-time 20 -fsSL "$url" -o "$temporary"; then
        [[ -s "$temporary" ]] || { rm -f "$temporary"; return 1; }
        chmod 600 "$temporary"
        cp "$temporary" "$destination"
        mv "$temporary" "$cache"
    else
        rm -f "$temporary"
        [[ -s "$cache" ]] || return 1
        cp "$cache" "$destination"
        echo "Download unavailable; using cached $url" >&2
    fi
}

storage_pull_images() {
    local compose="$1" image
    local images
    images=$(docker compose --profile protected-storage -f "$compose" config --images) || return 1
    while IFS= read -r image; do
        if ! docker pull "$image"; then
            docker image inspect "$image" >/dev/null || return 1
            echo "Image download unavailable; retaining installed $image" >&2
        fi
    done <<< "$images"
}
