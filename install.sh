#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
umask 0022

ATLAS_USER="atlas"
ATLAS_GROUP="atlas"
ATLAS_ADMIN_GROUP="atlas-admin"
ATLAS_HOME="/home/atlas"
ATLAS_ROOT="/opt/aricoma-atlas"
RUNTIME_DIR="${ATLAS_ROOT}/.runtime"
VENV_DIR="${ATLAS_ROOT}/.venv"
REQUESTED_COMPONENTS=""

log()  { printf '[INFO] %s\n' "$*"; }
ok()   { printf '[OK] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
die()  { printf '[ERROR] %s\n' "$*" >&2; exit 1; }

header() {
    printf '\n==============================================================================\n'
    printf '%s\n' "$1"
    printf '==============================================================================\n'
}

on_error() {
    local exit_code=$?
    printf '\n[ERROR] Host bootstrap failed at line %s (exit code %s).\n' "${BASH_LINENO[0]}" "$exit_code" >&2
    exit "$exit_code"
}
trap on_error ERR

require_root() {
    [[ ${EUID} -eq 0 ]] || die "Run this script with sudo: sudo ./install.sh"
}

usage() {
    cat <<'EOF'
Usage: sudo ./install.sh [--components oxidized,zabbix|oxidized|zabbix|none]

On a new interactive installation, omitted --components opens a short chooser.
Existing installations preserve their selection; the option may only add components.
EOF
}

parse_args() {
    while (($#)); do
        case "$1" in
            --components)
                [[ $# -ge 2 ]] || die "--components requires a value"
                REQUESTED_COMPONENTS=$2
                shift 2
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                die "Unknown install option: $1"
                ;;
        esac
    done
}

choose_initial_components() {
    [[ -n "$REQUESTED_COMPONENTS" ]] && return
    [[ -f "${RUNTIME_DIR}/components.yaml" ]] && return

    if [[ -d "${ATLAS_ROOT}/.git" ]]; then
        REQUESTED_COMPONENTS="oxidized,zabbix"
        warn "Existing installation has no component manifest; preserving the legacy full stack."
        return
    fi

    if [[ -t 0 && -r /dev/tty ]]; then
        local selected=() answer
        printf '\nAtlas core is always installed: NetBox, OpenBao, Ansible, Profylaxia.\n'
        read -r -p 'Install Oxidized configuration backups? [Y/n] ' answer </dev/tty
        [[ ! "$answer" =~ ^[Nn]([Oo])?$ ]] && selected+=(oxidized)
        read -r -p 'Install Zabbix monitoring? [Y/n] ' answer </dev/tty
        [[ ! "$answer" =~ ^[Nn]([Oo])?$ ]] && selected+=(zabbix)
        if ((${#selected[@]})); then
            local IFS=,
            REQUESTED_COMPONENTS="${selected[*]}"
        else
            REQUESTED_COMPONENTS="none"
        fi
    else
        REQUESTED_COMPONENTS="oxidized,zabbix"
        warn "Non-interactive fresh install: preserving the legacy full-stack default. Use --components to select explicitly."
    fi
}

configure_components() {
    [[ -n "$REQUESTED_COMPONENTS" ]] || return 0
    "${VENV_DIR}/bin/python3" "${ATLAS_ROOT}/scripts/configure_components.py" \
        --components "$REQUESTED_COMPONENTS" \
        --target-root "$ATLAS_ROOT" \
        --owner "$ATLAS_USER" \
        --group "$ATLAS_GROUP"
}

component_enabled() {
    (cd "$ATLAS_ROOT" && "${VENV_DIR}/bin/python3" - "$1") <<'PY'
import sys
from atlas.components import load_components
raise SystemExit(0 if load_components().enabled(sys.argv[1]) else 1)
PY
}

source_root() {
    local script_dir
    script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
    [[ -d "${script_dir}/.git" ]] || \
        die "install.sh must be located in the root of an Aricoma Atlas Git checkout"
    printf '%s\n' "$script_dir"
}

source_git() {
    local source_dir=$1
    shift
    git -c "safe.directory=${source_dir}" -C "$source_dir" "$@"
}

target_git() {
    git -c "safe.directory=${ATLAS_ROOT}" -C "$ATLAS_ROOT" "$@"
}

validate_source_repo() {
    local source_dir=$1

    [[ -f "${source_dir}/scripts/deploy_atlas.py" ]] || \
        die "Missing scripts/deploy_atlas.py in ${source_dir}"
    [[ -f "${source_dir}/scripts/deploy_netbox.py" ]] || \
        die "Missing scripts/deploy_netbox.py in ${source_dir}"
    [[ -f "${source_dir}/scripts/deploy_backend.py" ]] || \
        die "Missing scripts/deploy_backend.py in ${source_dir}"
    [[ -f "${source_dir}/scripts/deploy_zabbix.py" ]] || \
        die "Missing scripts/deploy_zabbix.py in ${source_dir}"
    [[ -f "${source_dir}/deployment/backend.yaml" ]] || \
        die "Missing deployment/backend.yaml in ${source_dir}"
    [[ -f "${source_dir}/deployment/zabbix.yaml" ]] || \
        die "Missing deployment/zabbix.yaml in ${source_dir}"
    [[ -f "${source_dir}/deployment/backend/Dockerfile" ]] || \
        die "Missing deployment/backend/Dockerfile in ${source_dir}"
    [[ -f "${source_dir}/scripts/import_site_config.py" ]] || \
        die "Missing scripts/import_site_config.py in ${source_dir}"
    [[ -f "${source_dir}/scripts/configure_site.py" ]] || \
        die "Missing scripts/configure_site.py in ${source_dir}"
    [[ -f "${source_dir}/scripts/configure_components.py" ]] || \
        die "Missing scripts/configure_components.py in ${source_dir}"
    [[ -f "${source_dir}/scripts/import_netbox_inventory.py" ]] || \
        die "Missing scripts/import_netbox_inventory.py in ${source_dir}"
    [[ -f "${source_dir}/deployment/site.example.yaml" ]] || \
        die "Missing deployment/site.example.yaml in ${source_dir}"
    [[ -f "${source_dir}/deployment/tmpfiles.d/aricoma-atlas.conf" ]] || \
        die "Missing deployment/tmpfiles.d/aricoma-atlas.conf in ${source_dir}"
    [[ -x "${source_dir}/bin/atlasctl" ]] || \
        die "Missing executable bin/atlasctl in ${source_dir}"
    [[ -f "${source_dir}/requirements.txt" ]] || \
        die "Missing requirements.txt in ${source_dir}"

    local dirty
    dirty="$(source_git "$source_dir" status --porcelain)"
    [[ -z "$dirty" ]] || die "Source repository has uncommitted changes. Commit or discard them before installing."
}

validate_os() {
    header "HOST PREFLIGHT"

    [[ -r /etc/os-release ]] || die "/etc/os-release is missing"
    # shellcheck disable=SC1091
    . /etc/os-release

    [[ "${ID:-}" == "ubuntu" ]] || \
        die "Unsupported OS: ${PRETTY_NAME:-unknown}. Atlas host bootstrap currently supports Ubuntu only."

    case "${VERSION_ID:-}" in
        24.04|26.04)
            ;;
        *)
            die "Unsupported Ubuntu release: ${VERSION_ID:-unknown}. Supported releases: 24.04, 26.04."
            ;;
    esac

    local arch
    arch="$(dpkg --print-architecture)"
    [[ "$arch" == "amd64" ]] || \
        die "Atlas is currently validated for amd64 hosts; detected architecture: ${arch}"

    ok "Operating system: ${PRETTY_NAME} (${arch})"

    local available_kb
    available_kb="$(df -Pk /opt | awk 'NR==2 {print $4}')"
    log "Free space available on /opt filesystem: $((available_kb / 1024)) MiB"

    if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
        warn "UFW is active. Docker-published ports have special firewall semantics; review Docker DOCKER-USER filtering for this host."
    fi
}

install_host_packages() {
    header "HOST PACKAGES"

    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        openssl \
        python3 \
        python3-pip \
        python3-venv

    ok "Required host packages installed"
}

remove_docker_conflicts() {
    local candidates=(
        docker.io
        docker-compose
        docker-compose-v2
        docker-doc
        docker-buildx
        podman-docker
        containerd
        runc
    )
    local installed=()
    local package

    for package in "${candidates[@]}"; do
        if dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null | grep -qx installed; then
            installed+=("$package")
        fi
    done

    if ((${#installed[@]})); then
        log "Removing Docker-conflicting distribution packages: ${installed[*]}"
        apt-get remove -y "${installed[@]}"
    fi
}

configure_docker_repository() {
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc

    local codename arch
    # shellcheck disable=SC1091
    . /etc/os-release
    codename="${UBUNTU_CODENAME:-${VERSION_CODENAME}}"
    arch="$(dpkg --print-architecture)"

    cat > /etc/apt/sources.list.d/docker.sources <<EOF_DOCKER
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${codename}
Components: stable
Architectures: ${arch}
Signed-By: /etc/apt/keyrings/docker.asc
EOF_DOCKER

    apt-get update
}

install_docker() {
    header "DOCKER ENGINE"

    remove_docker_conflicts
    configure_docker_repository

    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y \
        docker-ce \
        docker-ce-cli \
        containerd.io \
        docker-buildx-plugin \
        docker-compose-plugin

    systemctl enable --now docker.service
    systemctl enable --now containerd.service

    docker info >/dev/null
    docker compose version >/dev/null

    ok "$(docker --version)"
    ok "$(docker compose version)"
    ok "Docker daemon reachable"
}

ensure_atlas_user() {
    header "ATLAS SERVICE ACCOUNT"

    if ! getent group "$ATLAS_ADMIN_GROUP" >/dev/null 2>&1; then
        groupadd --system "$ATLAS_ADMIN_GROUP"
        ok "Created operator group ${ATLAS_ADMIN_GROUP}"
    fi

    if id "$ATLAS_USER" >/dev/null 2>&1; then
        local actual_home
        actual_home="$(getent passwd "$ATLAS_USER" | cut -d: -f6)"
        [[ "$actual_home" == "$ATLAS_HOME" ]] || \
            die "Existing user ${ATLAS_USER} has unexpected home ${actual_home}; expected ${ATLAS_HOME}"
        ok "Service account ${ATLAS_USER} already exists"
    else
        useradd \
            --create-home \
            --home-dir "$ATLAS_HOME" \
            --shell /usr/sbin/nologin \
            "$ATLAS_USER"
        passwd -l "$ATLAS_USER" >/dev/null 2>&1 || true
        ok "Created service account ${ATLAS_USER}"
    fi

    usermod -aG docker "$ATLAS_USER"

    local invoking_user="${SUDO_USER:-}"
    if [[ -n "$invoking_user" && "$invoking_user" != "root" ]] && id "$invoking_user" >/dev/null 2>&1; then
        usermod -aG "$ATLAS_ADMIN_GROUP" "$invoking_user"
        ok "Added ${invoking_user} to ${ATLAS_ADMIN_GROUP}"
        warn "${invoking_user} must start a new login session before ${ATLAS_ADMIN_GROUP} membership is visible without sudo."
    fi

    # A new runuser process resolves supplementary groups immediately; no SSH
    # logout/login is required for this dedicated service account.
    runuser -u "$ATLAS_USER" -- docker info >/dev/null
    ok "${ATLAS_USER} can access Docker"

    warn "Membership in the docker group is root-equivalent by design. The dedicated ${ATLAS_USER} account must not be used as a general interactive account."
}

install_repository() {
    local source_dir=$1
    local source_commit
    source_commit="$(source_git "$source_dir" rev-parse HEAD)"

    header "ATLAS APPLICATION"
    log "Source commit: ${source_commit}"

    install -d -m 0755 /opt

    if [[ -e "$ATLAS_ROOT" && ! -d "${ATLAS_ROOT}/.git" ]]; then
        die "${ATLAS_ROOT} exists but is not an Atlas Git checkout"
    fi

    if [[ ! -d "${ATLAS_ROOT}/.git" ]]; then
        git -c "safe.directory=${source_dir}" clone --no-hardlinks "$source_dir" "$ATLAS_ROOT"
    else
        local target_dirty
        target_dirty="$(target_git status --porcelain --untracked-files=no)"
        [[ -z "$target_dirty" ]] || \
            die "${ATLAS_ROOT} contains modified tracked files; refusing to overwrite them"

        target_git fetch --force "$source_dir" "$source_commit"
        target_git checkout --detach --force FETCH_HEAD
    fi

    target_git checkout --detach --force "$source_commit"

    # Application source is readable by Atlas operators, while machine-specific
    # runtime identities and private keys remain isolated to the service account.
    chown "${ATLAS_USER}:${ATLAS_ADMIN_GROUP}" "$ATLAS_ROOT"
    find "$ATLAS_ROOT" -mindepth 1 -maxdepth 1 ! -name .runtime \
        -exec chown -R "${ATLAS_USER}:${ATLAS_ADMIN_GROUP}" {} +
    chmod 0750 "$ATLAS_ROOT"

    install -d -m 0700 -o "$ATLAS_USER" -g "$ATLAS_GROUP" "$RUNTIME_DIR"
    install -d -m 0750 -o "$ATLAS_USER" -g "$ATLAS_GROUP" \
        "$RUNTIME_DIR/inventory/device-types"

    local installed_commit
    installed_commit="$(target_git rev-parse HEAD)"
    [[ "$installed_commit" == "$source_commit" ]] || \
        die "Installed Atlas commit ${installed_commit} does not match source commit ${source_commit}"

    ok "Atlas repository installed at ${ATLAS_ROOT}"
    ok "Installed commit: ${installed_commit}"
}

install_python_environment() {
    header "PYTHON ENVIRONMENT"

    python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' || \
        die "Atlas dependencies require Python 3.12 or newer"

    if [[ ! -x "${VENV_DIR}/bin/python3" ]]; then
        runuser -u "$ATLAS_USER" -- \
            python3 -m venv "$VENV_DIR"
        ok "Created Python virtual environment"
    else
        ok "Python virtual environment already exists"
    fi

    runuser -u "$ATLAS_USER" -- env HOME="$ATLAS_HOME" \
        "${VENV_DIR}/bin/python3" -m pip install --upgrade pip

    runuser -u "$ATLAS_USER" -- env HOME="$ATLAS_HOME" \
        "${VENV_DIR}/bin/python3" -m pip install -r "${ATLAS_ROOT}/requirements.txt"

    runuser -u "$ATLAS_USER" -- env HOME="$ATLAS_HOME" \
        "${VENV_DIR}/bin/python3" -c 'import fastapi, pydantic_settings, requests, uvicorn, yaml; print("Python dependencies import successfully")'

    ok "Atlas Python dependencies installed"
}

install_site_configuration() {
    local source_dir=$1
    local source_config="${source_dir}/.runtime/proxy.yaml"

    header "ATLAS SITE CONFIGURATION"

    if [[ ! -f "$source_config" ]]; then
        if [[ -f "${RUNTIME_DIR}/proxy.yaml" ]]; then
            ok "Existing installed site configuration preserved"
        else
            warn "No ${source_config} found. After installation run sudo atlasctl configure before deployment."
        fi
        return
    fi

    "${VENV_DIR}/bin/python3" \
        "${ATLAS_ROOT}/scripts/import_site_config.py" \
        --source "$source_config" \
        --target-root "$ATLAS_ROOT" \
        --owner "$ATLAS_USER" \
        --group "$ATLAS_GROUP"

    ok "Site proxy/TLS configuration imported into protected runtime"
}

install_admin_cli() {
    header "ATLAS ADMIN CLI"

    [[ -x "${ATLAS_ROOT}/bin/atlasctl" ]] || \
        die "Missing ${ATLAS_ROOT}/bin/atlasctl"

    install -m 0755 -o root -g root \
        "${ATLAS_ROOT}/bin/atlasctl" \
        /usr/local/sbin/atlasctl

    ok "Installed /usr/local/sbin/atlasctl"
}

install_runtime_tmpfiles() {
    if ! component_enabled oxidized; then
        ok "Oxidized not selected; ephemeral inventory runtime is not required"
        return
    fi
    header "ATLAS EPHEMERAL RUNTIME"

    install -m 0644 -o root -g root \
        "${ATLAS_ROOT}/deployment/tmpfiles.d/aricoma-atlas.conf" \
        /etc/tmpfiles.d/aricoma-atlas.conf

    systemd-tmpfiles --create /etc/tmpfiles.d/aricoma-atlas.conf

    ok "Prepared /run/atlas/oxidized ephemeral inventory runtime"
}

verify_installation() {
    header "INSTALLATION VERIFY"

    [[ -x "${VENV_DIR}/bin/python3" ]] || die "Atlas Python virtual environment is missing"
    [[ -f "${ATLAS_ROOT}/scripts/deploy_atlas.py" ]] || die "Atlas deploy script is missing"
    [[ -x "${ATLAS_ROOT}/scripts/deploy_backend.py" ]] || die "Atlas backend deploy script is missing or not executable"
    [[ -f "${ATLAS_ROOT}/deployment/backend.yaml" ]] || die "Atlas backend deployment configuration is missing"
    [[ -f "${ATLAS_ROOT}/deployment/backend/Dockerfile" ]] || die "Atlas backend Dockerfile is missing"
    [[ -x /usr/local/sbin/atlasctl ]] || die "atlasctl is not installed"
    [[ "$(stat -c '%a' "$ATLAS_ROOT")" == "750" ]] || die "${ATLAS_ROOT} must have mode 0750"
    [[ "$(stat -c '%G' "$ATLAS_ROOT")" == "$ATLAS_ADMIN_GROUP" ]] || die "${ATLAS_ROOT} must be grouped to ${ATLAS_ADMIN_GROUP}"
    [[ "$(stat -c '%a' "$RUNTIME_DIR")" == "700" ]] || die "${RUNTIME_DIR} must have mode 0700"
    [[ "$(stat -c '%U:%G' "$RUNTIME_DIR")" == "${ATLAS_USER}:${ATLAS_GROUP}" ]] || die "${RUNTIME_DIR} must be owned by ${ATLAS_USER}:${ATLAS_GROUP}"
    if component_enabled oxidized; then
        [[ -f /etc/tmpfiles.d/aricoma-atlas.conf ]] || die "Atlas tmpfiles configuration is missing"
        [[ "$(stat -c '%a' /run/atlas)" == "710" ]] || die "/run/atlas must have mode 0710"
        [[ "$(stat -c '%U:%G' /run/atlas)" == "root:${ATLAS_GROUP}" ]] || die "/run/atlas must be owned by root:${ATLAS_GROUP}"
        [[ "$(stat -c '%a' /run/atlas/oxidized)" == "750" ]] || die "/run/atlas/oxidized must have mode 0750"
        [[ "$(stat -c '%U:%G' /run/atlas/oxidized)" == "${ATLAS_USER}:${ATLAS_GROUP}" ]] || die "/run/atlas/oxidized must be owned by ${ATLAS_USER}:${ATLAS_GROUP}"
        [[ "$(stat -c '%a' /run/atlas/oxidized/router.json)" == "640" ]] || die "/run/atlas/oxidized/router.json must have mode 0640"
        [[ "$(stat -c '%U:%G' /run/atlas/oxidized/router.json)" == "${ATLAS_USER}:${ATLAS_GROUP}" ]] || die "/run/atlas/oxidized/router.json must be owned by ${ATLAS_USER}:${ATLAS_GROUP}"
        "${VENV_DIR}/bin/python3" -c \
        'import json,sys; data=json.load(open(sys.argv[1], encoding="utf-8")); assert isinstance(data, list)' \
        /run/atlas/oxidized/router.json || \
        die "Ephemeral router.json must contain a JSON array"
    fi

    runuser -u "$ATLAS_USER" -- docker info >/dev/null
    runuser -u "$ATLAS_USER" -- docker compose version >/dev/null
    runuser -u "$ATLAS_USER" -- env HOME="$ATLAS_HOME" \
        PYTHONPYCACHEPREFIX="${RUNTIME_DIR}/pycache" \
        "${VENV_DIR}/bin/python3" -m compileall -q \
        "${ATLAS_ROOT}/atlas" \
        "${ATLAS_ROOT}/scripts"

    ok "Host is ready for Atlas deployment"
}

main() {
    parse_args "$@"
    require_root

    local source_dir
    source_dir="$(source_root)"
    choose_initial_components
    validate_source_repo "$source_dir"
    validate_os
    install_host_packages
    install_docker
    ensure_atlas_user
    install_repository "$source_dir"
    install_python_environment
    configure_components
    install_site_configuration "$source_dir"
    install_admin_cli
    install_runtime_tmpfiles
    (cd "$ATLAS_ROOT" && bash deployment/checkpoint/install.sh --host-only)
    verify_installation

    header "ATLAS HOST READY"
    printf 'Installation root: %s\n' "$ATLAS_ROOT"
    printf 'Service account:   %s\n' "$ATLAS_USER"
    printf 'Operator group:    %s\n' "$ATLAS_ADMIN_GROUP"
    printf 'Admin CLI:         %s\n' '/usr/local/sbin/atlasctl'
    printf '\nNext step:\n'
    if [[ -f "${RUNTIME_DIR}/proxy.yaml" ]]; then
        printf '  sudo atlasctl deploy\n'
    else
        printf '  sudo atlasctl configure\n'
        printf '  sudo atlasctl deploy\n'
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
