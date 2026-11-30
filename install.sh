#!/usr/bin/env bash
set -Eeuo pipefail
export LC_ALL=C.UTF-8

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
config=${XDG_CONFIG_HOME:-"$HOME/.config"}
state=${XDG_STATE_HOME:-"$HOME/.local/state"}
data=${XDG_DATA_HOME:-"$HOME/.local/share"}
phase=""
yes=0
dry=0
external=0
phases=()
all=(packages rofi fonts desktop overview terminal input services)

help_text() {
    cat <<'EOF'
Usage: ./install.sh [--yes] [--dry-run] [--allow-niri-repo] [module ...]
Modules: packages (dependencies), rofi (Wayland launcher on APT), fonts, desktop (configuration),
         overview (native mouse gestures on Arch), terminal (Zsh),
         input (Fcitx5/Rime), services (systemd user units).
Run all modules by default, or list the modules you want to run in order.
EOF
}
while (($#)); do
    case "$1" in
        --help|-h) help_text; exit 0 ;;
        --yes|-y) yes=1 ;;
        --dry-run) dry=1 ;;
        --allow-niri-repo) external=1 ;;
        packages|rofi|fonts|desktop|overview|terminal|input|services) phases+=("$1") ;;
        *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
    esac
    shift
done
(("${#phases[@]}")) || phases=("${all[@]}")
if ((EUID == 0 && !dry)); then
    printf '%s\n' 'Run as your regular user. The installer calls sudo for system packages.' >&2
    exit 2
fi
# The host owns this standard release file.
. /etc/os-release
distro=$ID
case "$distro" in
    arch|debian|ubuntu|fedora) ;;
    *) printf 'Supported distributions: Arch Linux, Debian, Ubuntu, Fedora. Found: %s\n' "$ID" >&2; exit 2 ;;
esac

retry() {
    local attempt status
    for attempt in 1 2 3; do
        if "$@"; then return 0; else status=$?; fi
        if ((attempt < 3)); then
            printf 'Command exited with code %d. Retrying in %d seconds (attempt %d/3).\n' "$status" "$((attempt * 2))" "$attempt" >&2
            sleep "$((attempt * 2))"
        fi
    done
    return "$status"
}

fail() { printf '%s\n' "$*" >&2; return 1; }

niri_supported() {
    local version major minor
    command -v niri >/dev/null || return 1
    version=$(niri --version)
    [[ $version =~ ([0-9]+)\.([0-9]+) ]] || return 1
    major=$((10#${BASH_REMATCH[1]}))
    minor=$((10#${BASH_REMATCH[2]}))
    ((major > 26 || (major == 26 && minor >= 4)))
}

apt_install() {
    local plan
    plan=$(sudo apt-get --simulate --no-install-recommends --no-remove install "$@")
    if grep -Eq '^Inst (gdm3|gdm|gnome|gnome-core|gnome-shell|task-gnome-desktop)([:[:space:]]|$)' <<< "$plan"; then
        printf '%s\n' "$plan" >&2
        fail 'APT would install GNOME or GDM. Installation stopped before changing packages.'
        return
    fi
    retry sudo apt-get -o Acquire::Retries=3 --no-install-recommends --no-remove install "$@"
}

install_dux_niri_repo() {
    if ((!external)); then
        printf 'No compatible Niri found. Add the Dux Labs package repository? [y/N] '
        if [[ ! -t 0 ]] || ! read -r answer || [[ $answer != [Yy] ]]; then
            fail 'Install Niri 26.04+ first, or rerun ./install.sh --allow-niri-repo packages.'
            return
        fi
    fi
    if [[ $distro == ubuntu ]]; then
        apt_install -y software-properties-common
        retry sudo add-apt-repository -y --no-update ppa:duxlabs/dux-repo
    else
        local suite url tmp
        case "${VERSION_CODENAME:-}" in
            trixie) suite=Debian_13 ;;
            forky|testing) suite=Debian_Testing ;;
            sid|unstable) suite=Debian_Unstable ;;
            *) fail 'No matching Dux repository for this Debian version. Install Niri 26.04+ first.'; return ;;
        esac
        url="https://download.opensuse.org/repositories/home:/duxlabs-dev:/dux-repo/$suite/"
        apt_install -y curl ca-certificates gnupg
        tmp=$(mktemp -d)
        (
            trap 'rm -f "$tmp/Release.key" "$tmp/dux.gpg" "$tmp/dux.list"; rmdir "$tmp"' EXIT
            download "${url}Release.key" "$tmp/Release.key"
            gpg --batch --yes --dearmor -o "$tmp/dux.gpg" "$tmp/Release.key"
            printf 'deb [signed-by=/etc/apt/keyrings/dusk-dux.gpg] %s /\n' "$url" > "$tmp/dux.list"
            sudo install -d -m755 /etc/apt/keyrings
            sudo install -m644 "$tmp/dux.gpg" /etc/apt/keyrings/dusk-dux.gpg
            sudo install -m644 "$tmp/dux.list" /etc/apt/sources.list.d/dusk-dux.list
        )
    fi
    retry sudo apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
}
download() {
    curl --fail --silent --show-error --location --retry 3 --retry-all-errors \
         --connect-timeout 12 --max-time 180 --output "$2" "$1"
}

packages() {
    local -a assume=() required optional candidates=() missing=()
    ((yes)) && assume=(-y)
    case "$distro" in
        arch)
            required=(niri xwayland-satellite waybar rofi swaync awww swaybg swaylock hyprlock kitty
                python python-gobject python-cairo gtk3 gtk-layer-shell git curl fontconfig
                xdg-desktop-portal-gnome xdg-desktop-portal-gtk xdg-utils playerctl wireplumber
                libpulse zsh tmux fastfetch neovim brightnessctl wdisplays networkmanager
                nm-connection-editor bluez-utils blueman pavucontrol upower udisks2 wl-clipboard
                cliphist noto-fonts-cjk adwaita-fonts ttf-nerd-fonts-symbols-mono
                fcitx5 fcitx5-gtk fcitx5-qt fcitx5-configtool fcitx5-rime rime-luna-pinyin)
            ((yes)) && assume=(--noconfirm)
            # Sync and upgrade in the same transaction on Arch.
            retry sudo pacman -Syu --needed "${assume[@]}" "${required[@]}"
            ;;
        fedora)
            if [[ -e /run/ostree-booted ]]; then
                fail 'Fedora Atomic detected. Layer the dependencies first, then run the other modules.'
                return
            fi
            required=(niri waybar rofi SwayNotificationCenter swaybg swaylock kitty python3
                python3-gobject python3-cairo gtk3 gtk-layer-shell git curl fontconfig xdg-utils
                zsh tmux fastfetch neovim playerctl wireplumber pulseaudio-utils wl-clipboard
                xdg-desktop-portal-gnome xdg-desktop-portal-gtk upower udisks2
                google-noto-sans-cjk-fonts)
            optional=(xwayland-satellite brightnessctl wdisplays NetworkManager nm-connection-editor
                bluez blueman pavucontrol hyprlock cliphist power-profiles-daemon
                fcitx5 fcitx5-gtk fcitx5-rime)
            local package
            for package in "${optional[@]}"; do
                if rpm -q "$package" >/dev/null 2>&1 ||
                   [[ -n $(dnf -q repoquery --available "$package" 2>/dev/null) ]]; then
                    candidates+=("$package")
                else missing+=("$package")
                fi
            done
            retry sudo dnf install "${assume[@]}" "${required[@]}" "${candidates[@]}"
            ;;
        debian|ubuntu)
            retry sudo apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
            if [[ $distro == ubuntu ]] && ! apt_candidate sway-notification-center; then
                apt_install "${assume[@]}" software-properties-common
                retry sudo add-apt-repository -y --no-update universe
                retry sudo apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
            fi
            if ! niri_supported && ! apt_niri_supported; then install_dux_niri_repo; fi
            required=(waybar sway-notification-center libnotify-bin util-linux swaybg swaylock kitty python3 python3-gi
                python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-gtklayershell-0.1 git curl ca-certificates
                fontconfig fonts-noto-cjk xdg-utils playerctl wireplumber pulseaudio-utils
                zsh tmux fastfetch neovim upower udisks2 wl-clipboard pipewire-pulse
                xdg-desktop-portal-gtk)
            if ! niri_supported; then required+=(niri); fi
            optional=(xwayland-satellite brightnessctl wdisplays network-manager network-manager-gnome
                bluez blueman pavucontrol cliphist hyprlock power-profiles-daemon
                fcitx5 fcitx5-config-qt fcitx5-frontend-gtk3 fcitx5-rime rime-data-luna-pinyin)
            local package
            for package in "${optional[@]}"; do
                if apt_candidate "$package"; then candidates+=("$package"); else missing+=("$package"); fi
            done
            apt_install "${assume[@]}" "${required[@]}" "${candidates[@]}"
            ;;
    esac
    if (("${#missing[@]}")); then printf 'Optional packages unavailable: %s\n' "${missing[*]}"; fi
    niri_supported || fail 'Niri 26.04 or newer is required. Install a compatible version and rerun packages.'
}

apt_version() {
    apt-cache policy "$1" | awk '/Candidate:/ && $2 != "(none)" {print $2; exit}'
}
apt_candidate() { [[ -n $(apt_version "$1") ]]; }
apt_niri_supported() {
    local version
    version=$(apt_version niri)
    [[ -n $version ]] && dpkg --compare-versions "${version#*:}" ge 26.04
}

rofi() {
    case "$distro" in debian|ubuntu) ;; *) return 0 ;; esac
    local -a assume=()
    ((yes)) && assume=(-y)
    apt_install "${assume[@]}" build-essential meson ninja-build pkg-config flex bison \
        libglib2.0-dev libcairo2-dev libpango1.0-dev libgdk-pixbuf-2.0-dev \
        libxkbcommon-dev xkb-data libwayland-dev libwayland-bin wayland-protocols
    "$repo/tools/build-rofi"
}

fonts() {
    local names tmp
    names=$(fc-list ':family')
    if grep -Fq "Symbols Nerd Font Mono" <<< "$names"; then return; fi
    tmp=$(mktemp -d)
    (
        trap 'rm -f "$tmp/NerdFontsSymbolsOnly.zip" "$tmp/SymbolsNerdFontMono-Regular.ttf"; rmdir "$tmp"' EXIT
        download 'https://github.com/ryanoasis/nerd-fonts/releases/download/v3.4.0/NerdFontsSymbolsOnly.zip' "$tmp/NerdFontsSymbolsOnly.zip"
        python3 - "$tmp" <<'PY'
from pathlib import Path
import sys
import zipfile

directory = Path(sys.argv[1])
name = "SymbolsNerdFontMono-Regular.ttf"
with zipfile.ZipFile(directory / "NerdFontsSymbolsOnly.zip") as archive:
    entry, = [item for item in archive.namelist() if Path(item).name == name]
    (directory / name).write_bytes(archive.read(entry))
PY
        install -Dm644 "$tmp/SymbolsNerdFontMono-Regular.ttf" "$data/fonts/Dusk/SymbolsNerdFontMono-Regular.ttf"
    )
    fc-cache -f "$data/fonts/Dusk"
}

desktop() {
    niri_supported || { fail 'Run the packages module successfully before applying desktop configuration.'; return; }
    niri validate -c "$repo/.config/niri/config.kdl"
    "$repo/tools/dusk-config" --repo "$repo" --target "$config" apply
    python3 -B "$config/waybar/control-center/appearance.py"
}

install_missing() {
    local source=$1 target=$2
    if [[ -e $target || -L $target ]]; then
        printf 'Keeping existing file: %s\n' "$target"
    else
        install -Dm644 "$source" "$target"
    fi
}

overview() {
    if [[ $distro != arch ]]; then
        printf '%s\n' 'Using the distribution Niri. The custom Overview build is automated on Arch Linux.'
        return 0
    fi
    local -a assume=()
    ((yes)) && assume=(--noconfirm)
    retry sudo pacman -S --needed "${assume[@]}" rust clang gcc pkgconf
    "$repo/tools/build-niri-overview"
    if systemctl --user show-environment >/dev/null 2>&1; then
        systemctl --user daemon-reload
    fi
}

terminal() {
    install_missing "$repo/.zshrc" "${ZDOTDIR:-"$HOME"}/.zshrc"
    install_missing "$repo/.zimrc" "${ZDOTDIR:-"$HOME"}/.zimrc"
    if [[ ! -r ${ZDOTDIR:-"$HOME"}/.zim/init.zsh ]]; then
        printf '%s\n' 'To enable Zim plugins, follow the terminal section in README.'
    fi
}

input() {
    install_missing "$repo/.local/share/fcitx5/rime/default.custom.yaml" \
        "$data/fcitx5/rime/default.custom.yaml"
}

services() {
    if ! systemctl --user show-environment >/dev/null 2>&1; then
        fail 'User service bus unavailable. Log in as this user and rerun ./install.sh services.'
        return
    fi
    systemctl --user daemon-reload
    systemctl --user enable --now dusk-appearance.timer dusk-weather.timer
    local load
    load=$(systemctl --user show swaync.service -p LoadState --value || :)
    if [[ $load == not-found || -z $load ]]; then
        if [[ ! -e $config/systemd/user/swaync.service && ! -L $config/systemd/user/swaync.service ]]; then
            install -Dm644 "$repo/tools/swaync-fallback.service" "$config/systemd/user/swaync.service"
            systemctl --user daemon-reload
        fi
    fi
    systemctl --user enable swaync.service
    if [[ -n ${NIRI_SOCKET:-} && -n ${WAYLAND_DISPLAY:-} ]]; then
        systemctl --user start swaync.service
    fi
}

printf 'System: %s\nModules: %s\n' "${PRETTY_NAME:-$distro}" "${phases[*]}"
if ((dry)); then
    printf 'Dry run. Configuration target: %s\n' "$config"
    for phase in "${phases[@]}"; do
        printf '  %s\n' "$phase"
    done
    exit 0
fi
if ((!yes)); then
    if [[ ! -t 0 ]]; then fail 'Use --yes for a non-interactive run.'; fi
    printf 'Continue with the installation? [Y/n] '
    read -r answer
    if [[ -n $answer && $answer != [Yy] ]]; then exit 0; fi
fi

mkdir -p -m700 "$state/dusk-install"
log=$(mktemp "$state/dusk-install/install-XXXXXXXX.log")
exec > >(tee -a "$log") 2>&1
trap 'status=$?; printf "\nModule %s failed (exit %d).\nLog: %s\nAfter fixing the error, retry: ./install.sh %s\n" "$phase" "$status" "$log" "$phase" >&2; exit "$status"' ERR
for phase in "${phases[@]}"; do
    printf '\n[%s] Starting\n' "$phase"
    "$phase"
    printf '[%s] Complete\n' "$phase"
done
printf '\nInstallation complete. Log: %s\n' "$log"
printf '%s\n' 'Log out and choose Niri at the login screen, or run niri-session from a TTY.'

