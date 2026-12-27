# @library    sourced at the start of every step (idempotent)

# Secure Boot (shim + per-machine MOK), maze-secureboot >= 3.0:
#   firmware ("Maze Linux" -> \EFI\maze\shimx64.efi, Microsoft-signed shim)
#            -> \EFI\maze\grubx64.efi = systemd-boot signed with this machine's MOK
#            -> \EFI\Linux\*.efi = one Unified Kernel Image per installed kernel
#               (kernel + initramfs + cmdline), MOK-signed, with boot counting.
# \EFI\BOOT carries the same shim + menu as the removable fallback.
# A per-machine key is generated (private half never leaves the target), shim is
# taken from the live system (shim-signed is AUR, preinstalled on the live ISO),
# the UKI is signed by maze-sb-sign, and a pacman hook + .path unit keep it
# signed across updates. Best-effort: NEVER aborts the install — on failure the
# system still boots with Secure Boot DISABLED in firmware. Replacing the
# removable BOOTX64.EFI with shim is harmless when SB is off (shim just
# chainloads), so this does not affect a Secure-Boot-OFF boot.
MAZE_SB_ESP=""

# What was on the ESP before this install wrote to it: mazepreflight copies the
# boot files of whoever used it here, right after mounting it (preflight.py
# save_esp). Calamares' bootloader module then runs `bootctl install`, which
# replaces \EFI\BOOT\BOOTX64.EFI and \EFI\systemd without asking, and rewrites
# loader.conf. `foreign` exists there only when another system on this ESP still
# boots from it (its entries or images, with a root that still exists).
ESP_BEFORE="${MAZE_INSTALL_RUNDIR:-/run/maze-install}/esp-before"
esp_foreign() { [[ -s "${ESP_BEFORE}/foreign" ]]; }

# Put a saved boot file back (temp + rename: FAT has no journal).
esp_restore() { # esp-dir relative-path
    local src="${ESP_BEFORE}/$2" dst="$1/$2"
    [[ -s "${src}" ]] || return 1
    cmp -s "${src}" "${dst}" && return 0
    mkdir -p "$(dirname "${dst}")" \
        && cp -f "${src}" "${dst}.maze-new" && cmp -s "${src}" "${dst}.maze-new" \
        && mv -f "${dst}.maze-new" "${dst}" && return 0
    rm -f "${dst}.maze-new"
    warn "Boot: could not put back $2 of the other system on this ESP"
    return 1
}

# loader.conf on an ESP shared with another system: that system's own settings,
# with the menu visible — both systems start through a menu that reads this one
# file, and with a hidden menu the other one could no longer be picked. The
# marker line makes maze-sb-sign keep the file as it is.
shared_loader_conf() { # esp-dir
    local f="$1/loader/loader.conf" t
    mkdir -p "$1/loader"
    t="$(sed -n 's/^[[:space:]]*timeout[[:space:]]\{1,\}//p' "${ESP_BEFORE}/loader/loader.conf" 2>/dev/null | tail -n 1 | tr -d '[:space:]')"
    {
        printf '# Maze Linux boot menu — shared with another system; its settings are kept.\n'
        if [[ "${t}" =~ ^[1-9][0-9]*$ || "${t}" == menu-force ]]; then
            cat "${ESP_BEFORE}/loader/loader.conf"
        else
            grep -v '^[[:space:]]*timeout' "${ESP_BEFORE}/loader/loader.conf" 2>/dev/null
            printf 'timeout 5\n'
        fi
    } > "${f}.maze-new" && mv -f "${f}.maze-new" "${f}" \
        && log "Boot: this ESP is shared with another system; the boot menu shows for a few seconds" \
        || warn "Boot: could not write ${f#"${TARGET}"}"
}

setup_secure_boot() {
    local live_shim=/usr/share/shim-signed/shimx64.efi
    local live_mm=/usr/share/shim-signed/mmx64.efi
    if [[ ! -f "${live_shim}" ]]; then
        warn "Secure Boot: ${live_shim} not on live system; skipping SB setup"
        return 0
    fi
    # Locate the ESP on the target (Calamares mounts Maze's ESP at /boot).
    local esp_rel="" cand
    for cand in /boot /efi /boot/efi; do
        [[ -d "${TARGET}${cand}/EFI" ]] && { esp_rel="${cand}"; break; }
    done
    if [[ -z "${esp_rel}" ]]; then
        warn "Secure Boot: no ESP (EFI dir) under target; skipping (BIOS install?)"
        return 0
    fi
    local esp_abs="${TARGET}${esp_rel}"
    log "Secure Boot: configuring shim + per-machine MOK (ESP=${esp_rel})"

    # Signing tooling is already on the target via unpackfs; top up if online.
    # systemd-ukify provides ukify, which kernel-install's own UKI plugin uses
    # (layout=uki, /etc/kernel/install.conf) to build the UKI that shim chainloads.
    # (efitools was in this list but nothing ever called sign-efi-sig-list or
    # cert-to-efi-sig-list — Maze signs with sbsign and enrolls with mokutil.)
    #
    # Best-effort ONLY, and it normally does nothing: this runs at step 5b, well
    # before the target keyring is initialised (step 8b), so pacman cannot verify
    # signatures yet and the call fails. That is fine — sbsigntools, mokutil and
    # systemd-ukify all ship on the ISO and unpackfs has already put them on the
    # target. This line exists purely to top up an image that somehow lacks them.
    # Only the ones that are genuinely absent: `-S --needed` would DOWNGRADE an
    # installed maze-secureboot that is newer than the repo's (ISO built from
    # ./localrepo) if the keyring happened to work here. Same rule as
    # install_maze_repo_apps — never touch what unpackfs delivered.
    local _sbmiss=() _sbp
    for _sbp in maze-secureboot sbsigntools mokutil systemd-ukify; do
        in_chroot pacman -Qq "${_sbp}" >/dev/null 2>&1 || _sbmiss+=("${_sbp}")
    done
    [[ ${#_sbmiss[@]} -gt 0 ]] && { in_chroot pacman -S --needed --noconfirm "${_sbmiss[@]}" >/dev/null 2>&1 || true; }

    local keydir="${TARGET}/var/lib/maze-secureboot"
    mkdir -p "${keydir}"; chmod 700 "${keydir}"
    cp -f "${live_shim}" "${keydir}/shimx64.efi" 2>/dev/null || true
    [[ -f "${live_mm}" ]] && cp -f "${live_mm}" "${keydir}/mmx64.efi" 2>/dev/null || true

    # 1) Per-machine MOK key. RSA-3072: what NIST counts as strong past 2030
    #    (2048 is not), and shim — which checks these signatures, not the
    #    firmware — verifies it with OpenSSL like any other size. Ten years
    #    stays: shim has no trusted clock at boot and ignores expiry, so a
    #    shorter life protects nothing; rotating is maze-sb-rotate-key's job.
    if [[ ! -f "${keydir}/MOK.key" ]]; then
        if ! in_chroot openssl req -newkey rsa:3072 -nodes \
                -keyout /var/lib/maze-secureboot/MOK.key -new -x509 -sha256 -days 3650 \
                -subj "/CN=Maze Linux Secure Boot machine key/" \
                -out /var/lib/maze-secureboot/MOK.crt >/dev/null 2>&1; then
            warn "Secure Boot: MOK key generation failed; skipping SB"
            return 0
        fi
        in_chroot openssl x509 -outform DER -in /var/lib/maze-secureboot/MOK.crt \
            -out /var/lib/maze-secureboot/MOK.cer >/dev/null 2>&1 || true
        in_chroot chmod 600 /var/lib/maze-secureboot/MOK.key >/dev/null 2>&1 || true
    fi

    # 2) The signing machinery itself is NOT written here any more — it ships in
    #    the `maze-secureboot` package (pulled in by maze-meta, so unpackfs has
    #    already put it on the target):
    #
    #      /usr/bin/maze-sb-sign                                 sign the boot menu + UKIs, firmware entries
    #      /usr/bin/maze-kernel-install-add                      run `kernel-install add`
    #      /usr/share/libalpm/hooks/85-maze-kernel-install.hook  rebuild on kernel upgrade
    #      /usr/share/libalpm/hooks/zz-maze-secureboot.hook      belt-and-suspenders re-sign
    #      /usr/lib/kernel/install.d/95-maze-sb-sign.install     sign inline during kernel-install
    #      /usr/lib/systemd/system/maze-sb-resign.{service,path} out-of-band self-heal
    #      /usr/lib/systemd/system/systemd-boot-update.service.d/99-maze-resign.conf
    #
    #    Writing them here, as inline heredocs into /usr/local/bin and /etc, is
    #    exactly what made them unfixable once a machine was installed: pacman
    #    owned none of those files, so no update could ever replace a broken
    #    signer — on the one subsystem whose failure mode is "does not boot".
    #    What stays below is what is genuinely per-machine: the MOK key, the shim
    #    binaries copied off the ISO, the NVRAM entry and the enrollment note.
    #
    #    Fail LOUDLY if the package is absent. Silently continuing would produce
    #    a machine that is signed once, here, and never again — which looks fine
    #    until the first kernel update and then does not boot.
    if [[ ! -x "${TARGET}/usr/bin/maze-sb-sign" ]]; then
        warn "Secure Boot: maze-secureboot is NOT on the target (/usr/bin/maze-sb-sign missing)."
        warn "Secure Boot: without it kernel updates never rebuild or re-sign the UKI — skipping SB setup."
        warn "Secure Boot: add 'maze-secureboot' to packages.x86_64 (and maze-meta) and rebuild the ISO."
        return 0
    fi

    # The package's .install scriptlet ran in the ISO build chroot, so the units
    # are already enabled in the tree unpackfs copied. Re-apply anyway: cheap,
    # idempotent, and it covers an image built before the preset landed.
    in_chroot systemctl enable maze-sb-resign.path maze-sb-resign.service >/dev/null 2>&1 \
        || warn "Secure Boot: could not enable maze-sb-resign units"

    # `bootctl update` replaces EFI/BOOT/BOOTX64.EFI with an UNSIGNED systemd-boot.
    # Maze used to `systemctl mask` the unit outright, which also meant systemd-boot
    # could never be updated again (security fixes included). The packaged
    # 99-maze-resign.conf drop-in repairs the chain as ExecStartPost instead, so
    # undo any mask an older Maze install left behind.
    in_chroot systemctl unmask systemd-boot-update.service >/dev/null 2>&1 || true

    # 3) The ESP of a new install: \EFI\maze with the boot menu. Said
    #    explicitly — a reused ESP can still hold a previous Maze install's
    #    EFI/maze-recovery, which would otherwise read as the pre-3.0 layout.
    printf 'maze\n' > "${keydir}/layout"; chmod 600 "${keydir}/layout"
    rm -f "${keydir}/layout-pending" "${keydir}/layout-rejected"

    #    The removable path \EFI\BOOT is ours to fill when it is empty, or
    #    holds what Calamares' `bootctl install` just put there (an UNSIGNED
    #    systemd-boot, which can never start with Secure Boot on), or a shim
    #    from an earlier Maze. Anything else belongs to another system on a
    #    shared ESP and is left alone; the "Maze Linux" entry starts \EFI\maze.
    #
    #    `bootctl install` does not ask what was there, so the copy taken before
    #    it decides, and goes back when it was another system's (Windows' copy
    #    of its own loader, another distribution's shim or systemd-boot).
    local _eb="${esp_abs}/EFI/BOOT" _ebx _was="${ESP_BEFORE}/EFI/BOOT"
    _ebx="${_eb}/BOOTX64.EFI"
    if [[ -s "${_was}/BOOTX64.EFI" && ! -e "${_was}/.maze" ]] \
       && ! cmp -s "${_was}/BOOTX64.EFI" "${live_shim}" \
       && ! cmp -s "${_was}/BOOTX64.EFI" "${keydir}/shimx64.efi" \
       && { esp_foreign || ! grep -qaF '#### LoaderInfo: systemd-boot' "${_was}/BOOTX64.EFI"; }; then
        esp_restore "${esp_abs}" EFI/BOOT/BOOTX64.EFI
    fi
    #    (systemd-boot on the live medium can be another build than the target's
    #    once the target was updated; bootctl ran from the live medium.)
    if [[ ! -e "${_ebx}" || -e "${_was}/.maze" ]] \
       || { [[ ! -d "${ESP_BEFORE}" || ! -s "${_was}/BOOTX64.EFI" ]] \
            && cmp -s "${_ebx}" /usr/lib/systemd/boot/efi/systemd-bootx64.efi; } \
       || { ! esp_foreign \
            && { cmp -s "${_ebx}" /usr/lib/systemd/boot/efi/systemd-bootx64.efi \
                 || cmp -s "${_ebx}" "${TARGET}/usr/lib/systemd/boot/efi/systemd-bootx64.efi"; }; } \
       || cmp -s "${_ebx}" "${live_shim}" \
       || cmp -s "${_ebx}" "${keydir}/shimx64.efi"; then
        mkdir -p "${_eb}" && : > "${_eb}/.maze"
    else
        log "Secure Boot: ${esp_rel}/EFI/BOOT belongs to another system; Maze starts from \\EFI\\maze only"
    fi

    #    Earlier "Maze Linux" entries pointing at a partition that no longer
    #    exists go first. Without this every reinstall on the same machine left
    #    another identical line in the firmware boot menu — a box installed four
    #    times showed four "Maze Linux" entries, three aimed at partitions the
    #    reinstall had just wiped. Only dead ones go: an entry whose partition
    #    is still present may belong to another Maze install the user still boots.
    local _live_guids _bn _bguid
    _live_guids="$(lsblk -rno PARTUUID 2>/dev/null | tr 'A-Z' 'a-z' | grep . || true)"
    if [[ -n "${_live_guids}" ]]; then
        while read -r _bn _bguid; do
            [[ -n "${_bn}" ]] || continue
            grep -Fxq "${_bguid}" <<<"${_live_guids}" && continue
            in_chroot efibootmgr --bootnum "${_bn}" --delete-bootnum >/dev/null 2>&1 \
                && log "Secure Boot: removed stale 'Maze Linux' entry Boot${_bn} (its partition is gone)" \
                || true
        done < <(in_chroot efibootmgr -v 2>/dev/null \
                   | grep -E '^Boot[0-9A-Fa-f]{4}\*? +Maze Linux\b' \
                   | sed -n 's/^Boot\([0-9A-Fa-f]\{4\}\).*HD([0-9]*,GPT,\([0-9a-fA-F-]*\),.*/\1 \2/p' \
                   | tr 'A-Z' 'a-z')
    fi

    if esp_foreign; then shared_loader_conf "${esp_abs}"; fi

    # 4) Sign now (explicit ESP — bootctl is unreliable in the install chroot).
    #    maze-sb-sign also writes the firmware entries: "Maze Linux" first in
    #    BootOrder, and "Maze Linux (no shim, Secure Boot off)".
    if in_chroot /usr/bin/maze-sb-sign --force-bootloader "${esp_rel}"; then
        MAZE_SB_ESP="${esp_rel}"
    else
        warn "Secure Boot: initial signing reported problems; boot with SB disabled until resolved"
        MAZE_SB_ESP="${esp_rel}"
    fi

    local espdev
    espdev="$(findmnt -no SOURCE "${esp_abs}" 2>/dev/null || true)"
    #    Normally maze-sb-sign wrote it. When that run failed, the entry is
    #    made here, so an ESP shared with another system (where \EFI\BOOT is
    #    not ours and holds no Maze copy) still leaves a way to start Maze.
    #    Exact label: "Maze Linux (no shim, ...)" must not count as it.
    if ! in_chroot efibootmgr -v 2>/dev/null | grep -Eq $'^Boot[0-9A-Fa-f]{4}\\*? +Maze Linux(\t|$)'; then
        local _pn=""
        [[ -n "${espdev}" ]] && _pn="$(lsblk -rno PARTN "${espdev}" 2>/dev/null | head -1)"
        if [[ -s "${esp_abs}/EFI/maze/shimx64.efi" && -n "${_pn}" ]] \
           && in_chroot efibootmgr --quiet --create --disk "$(lsblk -rno PKNAME "${espdev}" 2>/dev/null | head -1 | sed 's|^|/dev/|')" \
                --part "${_pn}" --label "Maze Linux" --loader '\EFI\maze\shimx64.efi' >/dev/null 2>&1; then
            log "Secure Boot: created the 'Maze Linux' firmware entry (\\EFI\\maze\\shimx64.efi)"
        else
            warn "Secure Boot: no 'Maze Linux' firmware entry (relying on the removable fallback \\EFI\\BOOT)"
        fi
    fi

    # 4b) Remove the competing UNSIGNED boot entry. Calamares' bootloader module
    # ran `bootctl install`, which created a "Linux Boot Manager" NVRAM entry
    # pointing DIRECTLY at \EFI\systemd\systemd-bootx64.efi. With Secure Boot ON
    # the firmware would boot THAT entry first and fail validation — the binary is
    # signed by nobody, and even a MOK signature would not help because MOK is only
    # honoured when shim is in the chain. Delete every such entry so the firmware
    # can only boot through shim (our "Maze Linux" entry, or the removable
    # \EFI\BOOT\BOOTX64.EFI fallback — both are shim). The signed copy in
    # \EFI\maze is a different path and is not matched.
    # Newer bootctl creates TWO entries: "Linux Boot Manager" -> systemd-bootx64.efi
    # and "Fallback Linux Boot Manager" -> systemd-boot-fallbackx64.efi. The old
    # pattern here only matched the first; a real install kept the fallback one
    # (unsigned, can never boot with Secure Boot on) as Boot0001.
    #
    # ONLY entries on THIS install's ESP (matched by its GPT partition GUID). Any
    # other systemd-boot entry belongs to another OS on another disk/ESP — an
    # existing Arch/Fedora/EndeavourOS install in a dual-boot setup — and
    # deleting it would make that system vanish from the firmware boot menu.
    # The same goes for one that shares this ESP and started from the same
    # \EFI\systemd before (esp_foreign): its loader and its entry are kept.
    local _keep_sd=0 _keep_fb=0
    if esp_foreign; then
        esp_restore "${esp_abs}" EFI/systemd/systemd-bootx64.efi && _keep_sd=1
        esp_restore "${esp_abs}" EFI/systemd/systemd-boot-fallbackx64.efi && _keep_fb=1
    fi
    local bn esp_guid=""
    [[ -n "${espdev}" ]] && esp_guid="$(lsblk -rno PARTUUID "${espdev}" 2>/dev/null | head -1 | tr 'A-Z' 'a-z')"
    if [[ -z "${esp_guid}" ]]; then
        warn "Secure Boot: could not determine the ESP partition GUID; leaving systemd-boot NVRAM entries untouched"
    else
        for bn in $(in_chroot efibootmgr -v 2>/dev/null \
                      | tr 'A-Z' 'a-z' \
                      | awk -v sd="${_keep_sd}" -v fb="${_keep_fb}" '
                            /systemd-boot-fallbackx64\.efi/ { if (!fb) print; next }
                            /systemd-bootx64\.efi/          { if (!sd) print }' \
                      | grep -F "gpt,${esp_guid}," \
                      | sed -n 's/^boot\([0-9a-f]\{4\}\).*/\1/p'); do
            in_chroot efibootmgr --bootnum "${bn}" --delete-bootnum >/dev/null 2>&1 \
                && log "Secure Boot: removed unsigned direct systemd-boot entry Boot${bn}" \
                || true
        done
    fi

    # 5) First-boot enrollment instructions (password-less, physical presence).
    install -Dm644 /dev/stdin "${TARGET}/var/lib/maze-secureboot/ENROLLMENT.txt" <<'SBNOTE'
Maze Linux — Secure Boot key enrollment
========================================

This machine boots with UEFI Secure Boot using a Microsoft-signed shim plus a
key unique to this computer. The key's certificate must be enrolled once. There
is NO password — enrollment requires physical presence (you confirm it at the
firmware-level MokManager menu on the next boot).

On the FIRST start with Secure Boot on, the boot image is not trusted yet, so a
blue screen appears. It is expected, not an error. Do this once:

  1. Remove the Maze USB stick (it carries a different MOK.cer).
  2. "Verification failed" -> press OK.
  3. "Press any key to perform MOK management" -> press a key. The screen
     waits for you; there is no countdown.
  4. With the arrow keys choose "Enroll key from disk", then Enter.
  5. Pick this disk's boot partition (labelled MAZE_SYSTEM — not MAZE_USB,
     which is the install stick — or the partition
     your other system already used), then the file:  MOK.cer
  6. "Continue" -> "Yes" -> "Reboot".

After that the system boots normally with Secure Boot enabled. Factory/Windows
keys are left untouched; kernel updates are re-signed automatically. If
anything goes wrong, Maze always starts with Secure Boot turned off in the
firmware, and from the running system this stages the same enrolment:

  sudo mokutil --import /var/lib/maze-secureboot/MOK.cer

Certificate:  /var/lib/maze-secureboot/MOK.cer  (also at the ESP root /MOK.cer)
Check status:  mokutil --sb-state

Optional — stop trusting the live-ISO key
-----------------------------------------
If you enrolled the Maze live-ISO key to boot the installer with Secure Boot
on, it is still trusted. This system does not need it (it boots with its own
key), and the same key is trusted by every machine that enrolled it. After the
first normal boot:

  sudo maze-sb-mok-cleanup           (shows what would be removed)
  sudo maze-sb-mok-cleanup --apply   (then confirm in MokManager on reboot)

To boot a Maze live USB with Secure Boot on again later, enroll its MOK.cer
from MokManager once more.

Optional — two passwords Maze does not set for you
--------------------------------------------------
Without them, anyone at the keyboard can switch Secure Boot off in the
firmware, or enroll a key of their own in the blue MokManager screen. Set them
only if you will not lose them; a forgotten firmware password can lock you out
of your own firmware settings.

  * Firmware setup ("supervisor" / "administrator") password: in the
    firmware setup menu, usually under Security.
  * MokManager password:  sudo mokutil --password
SBNOTE

    # 6) Say so when the disk is not encrypted. The private key lives on the
    #    root file system; without encryption anyone who can take the disk out
    #    copies it and signs their own boot images, and Secure Boot cannot tell
    #    theirs from ours. Secure Boot is still configured — it still stops
    #    changed images from software on the running system — but the user must
    #    not believe it protects against more than that.
    local _root_src
    _root_src="$(findmnt -no SOURCE -T "${keydir}" 2>/dev/null | sed 's/\[.*\]$//')"
    if [[ -n "${_root_src}" ]] && ! lsblk -nso TYPE "${_root_src}" 2>/dev/null | grep -qx crypt; then
        warn "Secure Boot: the disk is NOT encrypted — the signing key on it is readable by anyone with physical access to the disk"
        cat >> "${TARGET}/var/lib/maze-secureboot/ENROLLMENT.txt" <<'SBPLAIN'

IMPORTANT — this disk is not encrypted
--------------------------------------
The key that signs this computer's boot images is stored on its disk. Without
disk encryption, anyone who can take the disk out (or start the computer from
another system) can copy that key and sign a boot image of their own, which
this computer will then trust. Secure Boot still stops changed boot images
from software running on this system, but it does NOT protect against someone
with physical access to the disk.

To be protected against that too, re-install Maze with disk encryption.
"sudo maze-boot-check" shows this status at any time.
SBPLAIN
    fi

    # 7) Make the first-boot enrolment hard to get wrong. Only when this
    #    firmware has Secure Boot ON: with it off there is no blue screen, and
    #    nothing here should touch NVRAM for a screen that never appears.
    if sb_enabled_live; then
        prepare_first_boot_enrolment "${espdev}"
        log "Secure Boot configured. Enroll MOK.cer via MokManager on first boot (no password)."
    else
        log "Secure Boot configured, but it is off in this firmware: no MokManager screen on the first boot (enroll later if you turn it on: see ENROLLMENT.txt)"
    fi
}

# Is Secure Boot enforced by the firmware we are running on? Same machine as the
# target, so this is also what the first boot will see.
sb_enabled_live() {
    local v="${MAZE_EFIVARS_DIR:-/sys/firmware/efi/efivars}/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
    [[ -r "${v}" ]] || return 1
    [[ "$(od -An -tu1 -j4 -N1 "${v}" 2>/dev/null | tr -d '[:space:]')" == 1 ]]
}

# Everything that makes the first boot's MokManager screen easy, all of it
# best-effort (a failure only means the old, harder screen):
#   * no countdown: MokManager waits for a key instead of booting on after 10 s
#     (the most common way to miss the screen and end up in a loop);
#   * a recognisable volume name in its "Enroll key from disk" browser;
#   * a flag so sb-enroll-notice explains the screen before the reboot.
# Enrolment itself stays password-less ("Enroll key from disk"): staging it
# with `mokutil --import` would require a password, which MokManager reads with
# a US keyboard layout only.
prepare_first_boot_enrolment() {
    local espdev="${1:-}" mok=mokutil
    command -v mokutil >/dev/null 2>&1 || mok=""

    # MokTimeout: -1 = wait for a key. Run on the live host when it has mokutil
    # (same firmware); otherwise from the target.
    if [[ -n "${mok}" ]]; then
        mokutil --timeout -1 >/dev/null 2>&1 \
            || warn "Secure Boot: could not switch off the MokManager countdown (it keeps its 10 s timeout)"
    else
        in_chroot mokutil --timeout -1 >/dev/null 2>&1 \
            || warn "Secure Boot: could not switch off the MokManager countdown (it keeps its 10 s timeout)"
    fi

    # FAT volume label, shown in MokManager's file browser. Only on an ESP that
    # has no label of its own yet (or Calamares' generic one): an ESP shared
    # with Windows or another system keeps its name.
    local cur=""
    if [[ -n "${espdev}" ]] && command -v fatlabel >/dev/null 2>&1; then
        # MAZE_SYSTEM: never the live medium's name (MAZE_USB), so the two
        # cannot be mixed up in MokManager's list when the stick is still in.
        # MAZE_EFI is what installs before 2.3.0-10 used (and the live medium
        # then too): renamed as well.
        cur="$(blkid -s LABEL -o value "${espdev}" 2>/dev/null || true)"
        if [[ -z "${cur}" || "${cur}" == "ESP" || "${cur}" == "EFI" || "${cur}" == "MAZE_EFI" ]]; then
            sync
            if fatlabel "${espdev}" MAZE_SYSTEM >/dev/null 2>&1; then
                sync
                cur=MAZE_SYSTEM
                log "Secure Boot: boot partition labelled MAZE_SYSTEM (shown in MokManager)"
            else
                warn "Secure Boot: could not label the boot partition (MokManager shows it unnamed)"
            fi
        fi
    fi

    # Language of the installed system, for the notice (Calamares' locale
    # module has written it by now).
    # (MAZE_INSTALL_RUNDIR: the tests point it away from the real /run.)
    local lang="" rundir="${MAZE_INSTALL_RUNDIR:-/run/maze-install}"
    lang="$(sed -n 's/^LANG=//p' "${TARGET}/etc/locale.conf" 2>/dev/null | head -n 1 | tr -d '"')"
    if mkdir -p "${rundir}" 2>/dev/null \
       && printf 'lang=%s\nlabel=%s\n' "${lang}" "${cur}" > "${rundir}/sb-enroll-notice" 2>/dev/null; then
        log "Secure Boot: the first-boot key screen will be explained before the reboot"
    fi
}

