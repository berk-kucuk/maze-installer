# @title      NVIDIA proprietary driver
# @title.tr   NVIDIA sürücüsü
# @timeout    7200
# @weight     6
# @exports    MAZE_TARGET_SYNCED

# 3a-ter) NVIDIA proprietary driver — only when ticked on the Options page ----
#
# The timeout covers the FULL system update as well: when the driver is ticked it
# happens here, not in 92, so it must be no shorter than that step's.
#
# Maze installs the open-source stack (mesa + nouveau) by default; this is the
# opt-in path, done the way `maze-gpu-driver --nvidia` does it on an installed
# system (maze-tools), so the two cannot disagree:
#
#   * Arch builds the kernel module itself, per kernel: `nvidia-open` for
#     `linux`, `nvidia-open-lts` for `linux-lts`. When every kernel on the target
#     is one of those two, those packages (+ nvidia-utils, lib32-nvidia-utils)
#     are installed — nothing is compiled here and no headers are needed.
#     A machine with any other kernel is left on nouveau: that needs the DKMS
#     path, which signs with a MOK key that does not exist yet at this point of
#     the install. `maze-gpu-driver` does it after the first boot.
#   * Since driver 590 Arch ships only the OPEN kernel modules, which need a
#     Turing (RTX 20xx / GTX 16xx) or newer GPU. On Pascal and older the module
#     does not bind and nvidia-utils still blacklists nouveau — a black screen.
#     Those cards are refused and stay on nouveau. NVIDIA numbered PCI device ids
#     by generation: Turing starts at 0x1e00, everything older is below it.
#   * The module must really exist for at least one kernel afterwards (a freshly
#     released kernel can be ahead of Arch's nvidia build). If it exists for none
#     the packages are removed again: nvidia-utils would blacklist nouveau with
#     nothing to replace it.
#
# The configuration itself (modprobe.d, nvidia-drm.modeset=1 on the cmdline, the
# suspend/resume units) is written by 60-gpu-keyboard as soon as it finds the
# packages installed; 65-initramfs keeps the NVIDIA modules and `kms` out of the
# initramfs. CUDA is not installed here (~3 GB): `sudo pacman -S cuda ollama-cuda`.
#
# Every failure is a warning and leaves the machine on nouveau.
install_nvidia_driver() {
    local _pci="${MAZE_PCI_DEVICES:-/sys/bus/pci/devices}"
    local _pd _dev _sup=0 _leg=0
    for _pd in "${_pci}"/*; do
        [[ "$(cat "${_pd}/vendor" 2>/dev/null)" == "0x10de" ]] || continue
        [[ "$(cat "${_pd}/class" 2>/dev/null)" == 0x03* ]] || continue   # display controllers only
        _dev="$(cat "${_pd}/device" 2>/dev/null)"
        [[ -n "${_dev}" ]] || continue
        if (( _dev >= 0x1e00 )); then _sup=$((_sup + 1)); else _leg=$((_leg + 1)); fi
    done
    if (( _sup == 0 )); then
        if (( _leg > 0 )); then
            warn "NVIDIA driver ticked, but this GPU is older than Turing: the open kernel modules cannot drive it. Staying on nouveau."
        else
            warn "NVIDIA driver ticked, but no NVIDIA GPU was found on this machine. Nothing installed."
        fi
        return 0
    fi
    (( _leg > 0 )) && warn "an older NVIDIA GPU is also present and will not be driven by the proprietary driver"

    # The target's pacman keyring does not exist yet at this point: unpackfs copied
    # the live medium's /etc/pacman.d/gnupg, which there is an empty mount point
    # under a tmpfs, and 90-pacman only initialises it later. Without this every
    # `pacman -Sy` here failed with "Public keyring not found" / "keyring is not
    # writable" and the driver was skipped (seen on a real install). Same two
    # calls as 90-pacman; both are idempotent, and 98-keyring-final rebuilds the
    # keyring from scratch at the end anyway.
    log "Initialising the pacman keyring on the target (needed before the NVIDIA download)"
    in_chroot pacman-key --init >/dev/null 2>&1 || warn "pacman-key --init failed"
    in_chroot pacman-key --populate >/dev/null 2>&1 || warn "pacman-key --populate failed"

    # One consistent system first: the module must match the kernel that will be
    # on the target, and `pacman -Sy` + `-S` alone is a partial upgrade.
    if ! sync_upgrade_target; then
        warn "NVIDIA driver skipped: the system could not be brought up to date. Staying on nouveau (later: sudo maze-gpu-driver)."
        return 0
    fi

    local _d _pb _kver _pkgs=() _kernels=() _bases=() _prebuilt=1
    for _d in "${TARGET}"/usr/lib/modules/*/; do
        [[ -f "${_d}pkgbase" && -f "${_d}vmlinuz" ]] || continue
        _pb="$(cat "${_d}pkgbase" 2>/dev/null)"
        [[ -n "${_pb}" ]] || continue
        _kver="${_d%/}"; _kver="${_kver##*/}"
        _kernels+=("${_kver}")
        _bases+=("${_pb}")
        case "${_pb}" in linux|linux-lts) ;; *) _prebuilt=0 ;; esac
    done
    if (( ${#_kernels[@]} == 0 )); then
        warn "NVIDIA driver skipped: no installed kernel found on the target."
        return 0
    fi
    if (( ! _prebuilt )); then
        warn "NVIDIA driver skipped: a kernel other than linux / linux-lts is installed, which needs DKMS. Run: sudo maze-gpu-driver --nvidia after the first boot."
        return 0
    fi
    while IFS= read -r _pb; do
        case "${_pb}" in
            linux)     _pkgs+=(nvidia-open) ;;
            linux-lts) _pkgs+=(nvidia-open-lts) ;;
        esac
    done < <(printf '%s\n' "${_bases[@]}" | sort -u)

    log "Installing the NVIDIA driver: ${_pkgs[*]} nvidia-utils (prebuilt by Arch for each kernel)"
    if ! in_chroot pacman -S --noconfirm --needed "${_pkgs[@]}" nvidia-utils; then
        warn "NVIDIA driver: package install failed. Staying on nouveau (later: sudo maze-gpu-driver --nvidia)."
        return 0
    fi
    # 32-bit userspace (Steam, Wine) — best effort, the driver works without it.
    in_chroot pacman -S --noconfirm --needed lib32-nvidia-utils \
        || warn "lib32-nvidia-utils could not be installed (multilib missing?) — 32-bit games will lack the driver"

    # Is the module really there? pacman reports success whatever the kernel is.
    local _built=0
    for _kver in "${_kernels[@]}"; do
        if in_chroot modinfo -k "${_kver}" nvidia >/dev/null 2>&1; then
            _built=$((_built + 1))
        else
            warn "the NVIDIA module is not available yet for ${_kver} (Arch has not rebuilt it)"
        fi
    done
    if (( _built == 0 )); then
        warn "the NVIDIA module exists for no installed kernel; nvidia-utils would blacklist nouveau with nothing to replace it. Removing the driver again."
        local _rm=() _p
        for _p in nvidia-open nvidia-open-lts nvidia-utils lib32-nvidia-utils; do
            in_chroot pacman -Qq "${_p}" >/dev/null 2>&1 && _rm+=("${_p}")
        done
        if (( ${#_rm[@]} )); then
            in_chroot pacman -Rns --noconfirm "${_rm[@]}" \
                || warn "could not remove ${_rm[*]} — run: sudo maze-gpu-driver --open"
        fi
        return 0
    fi
    log "NVIDIA proprietary driver installed for ${_built} kernel(s)"
}

if maze_option nvidia-driver off; then
    install_nvidia_driver
fi
