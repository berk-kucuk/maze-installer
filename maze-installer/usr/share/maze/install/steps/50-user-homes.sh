# @title      User home folders
# @title.tr   Kullanıcı ev dizinleri
# @timeout    600
# @weight     1

# 3) Apply the desktop config to the user(s) created by the installer -------
log "Applying Maze defaults to user home directories"
for home in "${TARGET}"/home/*; do
    [[ -d "${home}" ]] || continue
    user=$(basename "${home}")
    [[ "${user}" == "lost+found" ]] && continue     # ext4's own, on a separate /home
    # Only real accounts, and never through a symlink. With manual
    # partitioning a pre-existing /home can be reused, so entries here are not
    # necessarily ones Calamares created: a directory name was spliced into the
    # sed script below (a name containing "#e;#" would have made GNU sed run a
    # command as root), and a symlinked home would have redirected the root
    # cp/chown/chmod calls into the target system.
    if [[ -L "${home}" ]]; then
        warn "skipping ${home}: it is a symlink"
        continue
    fi
    if [[ ! "${user}" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
        warn "skipping ${home}: not a valid user name"
        continue
    fi
    # The Maze Ghost account (maze-ghost) is not a desktop user: its home is a
    # root-owned mount point that becomes a tmpfs at login, and it must not
    # join the `maze` group (that drives Maze Guard's firewall without root).
    [[ "${user}" == "ghost" ]] && continue
    _pw_home=$(in_chroot getent passwd "${user}" 2>/dev/null | cut -d: -f6)
    if [[ "${_pw_home}" != "/home/${user}" ]]; then
        warn "skipping ${home}: no account owns it"
        continue
    fi
    owner_uid=$(stat -c '%u' "${home}")
    owner_gid=$(stat -c '%g' "${home}")
    # Maze Guard gates its privileged-helper control socket (/run/maze/maze.sock)
    # on the `maze` group — members drive the firewall / MAC randomiser without a
    # root prompt. TWO things must be true, and BOTH were broken before:
    #   1) The group must EXIST. removeuser (userdel -r maze) deletes the live
    #      `maze` user AND its same-named primary group, so by the time we run the
    #      group is GONE — recreate it (maze-guard's sysusers.d normally ships it).
    #      This is exactly what reinstalling maze-guard did to fix it by hand.
    #   2) The new user must be a MEMBER — add them.
    # Skipping (1) is why the earlier "add user to maze" alone silently no-op'd
    # (gpasswd on a non-existent group) and maze-guard kept asking for root.
    in_chroot getent group maze >/dev/null 2>&1 || in_chroot groupadd -r maze >/dev/null 2>&1 || true
    in_chroot gpasswd -a "${user}" maze >/dev/null 2>&1 || true
    # Same optional groups the live user gets in setup-live-user.sh: wireshark
    # (packet capture without root — wireshark-qt ships on every install),
    # kvm/libvirt (only exist once virtualisation is installed, then the user
    # should not have to log out and back in to use it). Skipped when absent.
    for _og in wireshark kvm libvirt; do
        in_chroot getent group "${_og}" >/dev/null 2>&1 \
            && in_chroot gpasswd -a "${user}" "${_og}" >/dev/null 2>&1 || true
    done
    # cp -a never writes through a symlink already in the home (it refuses a
    # linked directory and a dangling link, and -n skips any other).
    cp -an "${TARGET}/etc/skel/." "${home}/" 2>/dev/null || warn "skel copy to ${home} failed"
    # FORCE the Maze .zshrc over whatever the home already has. grml-zsh-config
    # ships its OWN /etc/skel/.zshrc, so Calamares seeds the home with grml's
    # version at account-creation; the no-clobber copy above then can't replace it
    # and the user loses the Maze oh-my-zsh prompt + fastfetch banner. Overwrite
    # it explicitly. Same for .oh-my-zsh (must be the Maze one).
    # On a kept /home that file is the user's own work: it stays next to it, under
    # another name.
    if [[ -f "${TARGET}/etc/skel/.zshrc" ]]; then
        if [[ -f "${home}/.zshrc" && ! -L "${home}/.zshrc" && ! -e "${home}/.zshrc.before-maze" \
              && ! -L "${home}/.zshrc.before-maze" ]] \
           && ! cmp -s "${home}/.zshrc" "${TARGET}/etc/skel/.zshrc" \
           && ! head -n 20 "${home}/.zshrc" | grep -c 'grml-team' >/dev/null; then
            mv -f "${home}/.zshrc" "${home}/.zshrc.before-maze" \
                && log "${user}: kept the previous ~/.zshrc as ~/.zshrc.before-maze"
        fi
        # rm first: cp -f writes THROUGH an existing symlink, so a ~/.zshrc
        # pointing elsewhere would have had root overwrite its target.
        rm -f "${home}/.zshrc" 2>/dev/null || true
        cp -f "${TARGET}/etc/skel/.zshrc" "${home}/.zshrc" 2>/dev/null || true
    fi
    [[ -d "${TARGET}/etc/skel/.oh-my-zsh" ]] && cp -an "${TARGET}/etc/skel/.oh-my-zsh" "${home}/" 2>/dev/null || true
    # The edits below write into ~/.config and ~/.local as root. If anything
    # they touch is a symlink (a kept home's dotfiles, or a planted link), skip
    # them for this user rather than write through it; the account works, it
    # only keeps its own display, panel and browser settings.
    _links=""
    for _p in .config .local .local/share .local/share/kscreen \
              .config/kwinoutputconfig.json .config/kwinrc .config/kwinrc.maze.tmp \
              .config/plasma-org.kde.plasma.desktop-appletsrc \
              .config/mimeapps.list .config/kdeglobals; do
        [[ -L "${home}/${_p}" ]] && _links+=" ~/${_p}"
    done
    # Scrub display/output state from THIS user's home. useradd already seeded the
    # home from skel with cp -an (no-clobber) at account-creation time, so the
    # stale config can survive the skel copy above — strip it directly so the
    # primary monitor is auto-detected for this machine, not inherited.
    [[ -z "${_links}" ]] && strip_display_state "${home}"
    # Default avatar: register the Maze avatar logo with AccountsService so the
    # SDDM login screen and System Settings > Users show it as the account
    # picture (~/.face.icon, copied from skel above, is the fallback).
    if [[ -f "${MAZE_AVATAR_SRC}" ]]; then
        acc_icons="${TARGET}/var/lib/AccountsService/icons"
        acc_users="${TARGET}/var/lib/AccountsService/users"
        mkdir -p "${acc_icons}" "${acc_users}"
        cp -f "${MAZE_AVATAR_SRC}" "${acc_icons}/${user}" 2>/dev/null || warn "avatar copy for ${user} failed"
        cat > "${acc_users}/${user}" <<EOF
[User]
Icon=/var/lib/AccountsService/icons/${user}
SystemAccount=false
EOF
    fi
    # The live panel config hard-codes the live user's home (/home/maze) for the
    # video wallpaper; repoint it at this user's home so the wallpaper resolves.
    user_appletsrc="${home}/.config/plasma-org.kde.plasma.desktop-appletsrc"
    if [[ -z "${_links}" && -f "${user_appletsrc}" && "${user}" != "maze" ]]; then
        sed -i "s#/home/maze/#/home/${user}/#g" "${user_appletsrc}" 2>/dev/null || true
    fi
    # Drop the installer (maze-install / maze-calamares) launcher from THIS user's
    # dock too. useradd seeded the home from skel BEFORE skel was stripped, and the
    # cp -an above is no-clobber, so the installer pin survives here and must be
    # removed explicitly — otherwise the installed system keeps an installer icon.
    if [[ -z "${_links}" ]]; then
        strip_installer_launcher "${user_appletsrc}"
        # Make sure this user's default browser is Firefox (the home was seeded
        # from skel before skel was patched, and the cp -an above is no-clobber).
        set_default_browser "${home}/.config/mimeapps.list"
        set_kde_browser     "${home}/.config/kdeglobals"
    else
        warn "${user}: left display, panel and browser settings as they are (symlinks:${_links})"
    fi
    # -h: change symlinks themselves, never what they point at (chown -R
    # otherwise dereferences links it meets, e.g. one aimed at ../../etc/shadow).
    chown -R -h "${owner_uid}:${owner_gid}" "${home}" 2>/dev/null || true
    # Private home: 700 (not world-readable). A desktop home holds keys, tokens
    # and history; a 755 home leaks all of it to every local account. (lynis
    # HOME-9304.)
    chmod 700 "${home}" 2>/dev/null || true
    # ~/.ssh explicitly: sshd/ssh silently refuse to read/write known_hosts,
    # authorized_keys or private keys the moment the directory or its files are
    # group/other-writable, or owned by anyone but the user (ssh does not warn
    # about known_hosts the way it does about private keys — it just silently
    # skips writing, which looks like "known_hosts never gets created"). The
    # broad chown -R/chmod 700 above already covers ownership, but assert the
    # exact modes explicitly here too — this is what actually broke on a real
    # machine after root-context maintenance (a chroot repair session) left
    # root-owned entries under ~/.ssh. Guarded: most fresh installs have no
    # ~/.ssh yet (not seeded by skel), so this is normally a no-op.
    if [[ -d "${home}/.ssh" && ! -L "${home}/.ssh" ]]; then
        chmod 700 "${home}/.ssh" 2>/dev/null || true
        find "${home}/.ssh" -mindepth 1 -type d -exec chmod 700 {} \; 2>/dev/null || true
        find "${home}/.ssh" -mindepth 1 -type f -exec chmod 600 {} \; 2>/dev/null || true
    fi
    # Match the live medium: zsh as the login shell. usermod edits /etc/passwd
    # directly (no PAM), so it can never prompt/hang the way chsh can.
    in_chroot usermod -s /usr/bin/zsh "${user}" >/dev/null 2>&1 || true
done


# Login screen: preselect the account made in the installer. With no
# remembered user SDDM preselects the first account in its list, which is
# sorted by name — so the passwordless Maze Ghost account ("ghost") came up
# first for any user named after it, as if it were the system's own user.
# The installer's account is the newest regular one (the live 'maze' user is
# already gone), so it is the highest uid that is not ghost.
_primary_user=$(awk -F: '$3>=1000 && $3<60000 && $1!="ghost" && $3>u {u=$3; n=$1} END {print n}' \
    "${TARGET}/etc/passwd" 2>/dev/null)
if [[ -n "${_primary_user}" ]]; then
    _sddm_state="${TARGET}/var/lib/sddm/state.conf"
    # Keep a remembered session, if the image has one; only the user changes.
    _sddm_session=$(sed -n '/^\[Last\]/,/^\[/{s/^Session=//p}' "${_sddm_state}" 2>/dev/null | head -1)
    mkdir -p "$(dirname "${_sddm_state}")"
    # The block's status is its last command's: the Session line must be an
    # `if`, not `[[ ]] &&`, or a missing session reads as a failed write.
    if {
        printf '[Last]\n'
        printf 'User=%s\n' "${_primary_user}"
        if [[ -n "${_sddm_session}" ]]; then printf 'Session=%s\n' "${_sddm_session}"; fi
    } > "${_sddm_state}"; then
        log "Login screen preselects ${_primary_user}"
    else
        warn "could not write ${_sddm_state#"${TARGET}"}; the login screen may preselect another account"
    fi
    in_chroot chown sddm:sddm /var/lib/sddm/state.conf >/dev/null 2>&1 || true
fi
