# Maintainer: Berk Küçük <dev.berkkucukk@gmail.com>
#
# maze-installer — Maze Linux's Calamares-based installer, extracted from the
# ISO's airootfs overlay into a pacman package. Ships the launcher, the whole
# Calamares config + Maze branding (QML sidebar/navigation), the mazedeploy job
# module, and deploy-to-target.sh (all Maze install logic, step by step). Live-medium package: it is what turns "Install Maze Linux" into a
# finished install.
#
# Payload lives verbatim under ./maze-installer/ (a mirror of the target
# filesystem); package() copies it into $pkgdir. Paths are kept at their
# current locations so the package is a drop-in for the airootfs files.

pkgname=maze-installer
pkgver=2.3.0
pkgrel=20
pkgdesc="Maze Linux Calamares installer — launcher, config, branding and deploy-to-target logic"
arch=('any')
url="https://mazelinux.com.tr"
license=('GPL3')
depends=(
  'calamares'
  'polkit'
  'xorg-xhost'
  # Lets the partition page name the systems already on the disk ("This
  # computer has Windows 11 on it") for "Install alongside" / "Replace".
  # Without it Calamares logs "os-prober cannot start" and leaves those labels
  # blank. Removed from the installed system with maze-installer (40-live-residue).
  'os-prober'
)
optdepends=(
  'maze-branding: Plymouth/SDDM theming applied to the installed system'
)
# Settings are tightly coupled to the package version (new pages/modules
# require a matching config) — this is NOT a user-editable backup.
backup=()
source=()

package() {
  # Copy the payload tree (./maze-installer/{etc,usr}/...) into the package root.
  cp -a "${startdir}/maze-installer/etc" "${pkgdir}/etc"
  cp -a "${startdir}/maze-installer/usr" "${pkgdir}/usr"
  # Never ship bytecode or linter caches left in the source tree.
  find "${pkgdir}" -type d \( -name '__pycache__' -o -name '.ruff_cache' \
    -o -name '.mypy_cache' -o -name '.pytest_cache' \) -prune -exec rm -rf {} +
  chmod 755 "${pkgdir}/usr/local/bin/maze-calamares"
  chmod 755 "${pkgdir}/usr/share/maze/install/deploy-to-target.sh"
  chmod 755 "${pkgdir}/usr/share/maze/install/preflight.py"
  chmod 755 "${pkgdir}/usr/share/maze/install/sb-enroll-notice"
  chmod 755 "${pkgdir}/usr/share/maze/install/sb-enroll-guide.py"
  chmod 755 "${pkgdir}/usr/local/share/maze/calamares-mount-api.sh"
  chmod 755 "${pkgdir}/usr/local/share/maze/calamares-strip-keyfile.sh"
  chmod 755 "${pkgdir}/usr/local/share/maze/calamares-mask-log.py"
}
