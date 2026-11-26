# @title      Default kernel
# @title.tr   Varsayılan çekirdek
# @timeout    60
# @weight     1

# 5c) Which kernel boots by default.
#
# Both `linux` and `linux-lts` are always installed; this only decides which
# one grubx64.efi carries. The choice is written exactly the way the Kernel
# Switcher (maze-kernel-helper set-default) writes it, /etc/maze/kernel-default
# holding the pkgbase, and maze-sb-sign honours that file on every signing —
# here in 75-secureboot / 96-verify-boot, and on every later kernel update. The
# other kernel becomes the recovery entry. Runs before the first signing (75).
#
# linux-lts becomes the default when
#   * "LTS kernel by default" is ticked on the Options page, or
#   * the machine's only GPU is NVIDIA (no integrated or other GPU to drive the
#     screen) and the proprietary driver is not on the target — i.e. the screen
#     will be driven by nouveau. nouveau in mainline 7.3.x shows nothing after
#     the boot splash on such desktops (RTX 5060: 7.3.5 and 7.3.6 black, 6.18 LTS
#     fine, same ISO, same firmware), so mainline would leave the install without
#     a picture. Laptops (panel on the iGPU) and AMD/Intel desktops are not
#     affected. Drop this rule once mainline nouveau works there again.
# Otherwise there is no pin and the newest kernel (mainline) boots, as before.
#
# NVIDIA_PARAMS is set by 60-gpu-keyboard exactly when the proprietary driver
# is installed (58-nvidia-driver, the Options page). MAZE_PCI_DEVICES overrides
# the PCI tree (tests).
_nvidia_only_on_nouveau() {
    local _pci="${MAZE_PCI_DEVICES:-/sys/bus/pci/devices}" _pd _nv=0 _other=0
    for _pd in "${_pci}"/*; do
        [[ "$(cat "${_pd}/class" 2>/dev/null)" == 0x03* ]] || continue   # display controllers only
        if [[ "$(cat "${_pd}/vendor" 2>/dev/null)" == "0x10de" ]]; then
            _nv=1
        else
            _other=1
        fi
    done
    (( _nv && ! _other )) && [[ -z "${NVIDIA_PARAMS:-}" ]]
}

_why=""
if maze_option kernel-lts off; then
    _why="Options page"
elif _nvidia_only_on_nouveau; then
    _why="NVIDIA is the only GPU and runs nouveau, which shows no picture on mainline 7.3.x"
fi

if [[ -n "${_why}" ]]; then
    if [[ -n "$(compgen -G "${TARGET}/usr/lib/modules/*-lts/vmlinuz")" ]]; then
        mkdir -p "${TARGET}/etc/maze"
        printf 'linux-lts\n' > "${TARGET}/etc/maze/kernel-default"
        chmod 644 "${TARGET}/etc/maze/kernel-default"
        log "Default kernel: linux-lts (${_why}); linux stays installed as the recovery kernel"
    else
        warn "linux-lts should be the default kernel (${_why}), but it is not installed; the newest kernel boots"
    fi
else
    log "Default kernel: the newest installed kernel (linux)"
fi
