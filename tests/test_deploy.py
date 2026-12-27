"""
Tests for the installer's deploy script (usr/share/maze/install/).

The deploy steps run against a FAKE target directory. The programs they call
are replaced by small stand-ins on PATH:

  arch-chroot   runs awk/sed on the target's files for real (paths rewritten
                into the fake target), emulates `passwd -l`, answers pacman
                queries from a config, and logs every call;
  findmnt, cryptsetup, objcopy, lsinitcpio, sbverify, lsblk
                answer from the same config.

So what is checked is what the steps really do to a target tree — files
removed, files written, commands issued — not that the code looks right.

    python -m unittest discover -s tests -v
"""
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "maze-installer" / "usr" / "share" / "maze" / "install"
DRIVER = INSTALL / "deploy-to-target.sh"
STEPS = INSTALL / "steps"


def is_library(f):
    return any(l.startswith("# @library") for l in f.read_text().splitlines()[:15])


ARCH_CHROOT = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
target, argv = sys.argv[1], sys.argv[2:]
if argv[:1] == ["env"]:
    argv = argv[1:]
    while argv and "=" in argv[0] and not argv[0].startswith("/"):
        argv = argv[1:]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(" ".join(argv) + "\n")
cfg = json.loads(os.environ.get("STUB_CFG", "{}"))
installed = set(cfg.get("installed", []))
cmd = argv[0] if argv else ""
rcmap = cfg.get("rc", {})

def T(p):
    """Rewrite an absolute path argument into the fake target if it exists there."""
    if p.startswith("/") and os.path.lexists(target + p):
        return target + p
    return p

if cmd == "pacman":
    op = argv[1]
    names = argv[2:]
    if op == "-Qq":
        for n in names:
            if n in installed:
                print(n)
        sys.exit(0 if names and all(n in installed for n in names) else 1)
    if op == "-Q":
        for n in names:
            if n in installed:
                print(n, "1.0-1")
        sys.exit(0 if all(n in installed for n in names) else 1)
    if op == "-Qqu":
        sys.exit(0 if names and names[0] in cfg.get("newer", []) else 1)
    if op == "-Sy":
        sys.exit(cfg.get("sy_rc", 0))
    sys.exit(rcmap.get("pacman" + op, 0))
if cmd == "passwd" and argv[1:] == ["-l", "root"]:
    if cfg.get("passwd_fail"):
        sys.exit(1)
    sh = target + "/etc/shadow"
    s = open(sh).read()
    open(sh, "w").write(re.sub(r"^root:([^:]*):", lambda m: "root:!" + m.group(1) + ":", s, flags=re.M))
    sys.exit(0)
if cmd == "passwd" and argv[1:] == ["-S", "root"]:
    f = [l for l in open(target + "/etc/shadow") if l.startswith("root:")][0].split(":")[1]
    print("root", "L" if f.startswith("!") else "P")
    sys.exit(0)
if cmd in ("awk", "sed"):
    sys.exit(subprocess.run([cmd] + [T(a) for a in argv[1:]]).returncode)
if cmd == "sh" and argv[1] == "-c":
    script = argv[2]
    if "command -v maze-enable-rollback" in script:
        sys.exit(0 if os.path.exists(target + "/usr/bin/maze-enable-rollback") else 1)
    if "/usr/lib/modules" in script:
        base = target + "/usr/lib/modules"
        for d in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if os.path.exists(f"{base}/{d}/pkgbase") and os.path.exists(f"{base}/{d}/vmlinuz"):
                print(d)
        sys.exit(0)
    sys.exit(0)
if cmd == "getent":
    if argv[1] == "group":
        sys.exit(0 if argv[2] in cfg.get("groups", ["maze", "wheel"]) else 2)
    if argv[1] == "passwd":
        print(f"{argv[2]}:x:1000:1000::/home/{argv[2]}:/usr/bin/zsh")
        sys.exit(0)
if cmd == "reflector" and cfg.get("mirrors"):
    with open(target + argv[argv.index("--save") + 1], "w") as f:
        f.write("# comment\n" + "".join(f"Server = https://{m}/$repo/os/$arch\n" for m in cfg["mirrors"]))
sys.exit(rcmap.get(cmd, 0))
'''

HOST_STUBS = {
    # Mirror probe: "mirrors" maps a host to its time, or to null (unreachable).
    "curl": r'''#!/usr/bin/env python3
import json, os, sys
url = sys.argv[-1]
t = json.loads(os.environ.get("STUB_CFG", "{}")).get("mirrors", {}).get(url.split("/")[2])
print("000 3.0" if t is None else f"200 {t}", url)
sys.exit(28 if t is None else 0)
''',
    "findmnt": r'''#!/usr/bin/env python3
import json, os, sys
cfg = json.loads(os.environ.get("STUB_CFG", "{}"))
a = sys.argv[1:]
if "FSTYPE" in a:   print(cfg.get("fstype", "btrfs"))
elif "OPTIONS" in a: print(cfg.get("root_opts", ""))
elif "SOURCE" in a:
    tgt = a[-1]
    print(cfg.get("esp_src", "/dev/nvme0n1p1") if tgt.endswith(("/boot", "/efi")) else cfg.get("root_src", "/dev/mapper/luks-x[/@]"))
''',
    "btrfs": r'''#!/usr/bin/env python3
import json, os, sys
cfg = json.loads(os.environ.get("STUB_CFG", "{}"))
a = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write("HOST btrfs " + " ".join(a) + "\n")
if a[:2] == ["subvolume", "get-default"]:
    print(f"ID {cfg.get('btrfs_default', 5)} gen 9 top level 0 path <FS_TREE>")
''',
    "cryptsetup": r'''#!/usr/bin/env python3
import json, os, sys
cfg = json.loads(os.environ.get("STUB_CFG", "{}"))
if sys.argv[1] == "status": sys.exit(0 if cfg.get("luks", True) else 4)
sys.exit(1)   # refresh needs the passphrase — as on a real install
''',
    "objcopy": r'''#!/usr/bin/env python3
import json, os, sys
cfg = json.loads(os.environ.get("STUB_CFG", "{}"))
out = sys.argv[-1]
data = cfg.get("uname", "7.0.0-arch1-1") if "--only-section=.uname" in sys.argv else "INITRD"
open(out, "w").write(data)
''',
    "lsinitcpio": r'''#!/usr/bin/env python3
import json, os
cfg = json.loads(os.environ.get("STUB_CFG", "{}"))
print("\n".join(cfg.get("initrd_list", ["init", "usr/bin/cryptsetup"])))
''',
    "sbverify": "#!/bin/sh\nexit 0\n",
    "lsblk": "#!/bin/sh\nexit 0\n",
}


class DeployHarness(unittest.TestCase):
    """A fake target, stubbed tools, and a way to run chosen steps."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="maze-deploy-test-"))
        self.target = self.tmp / "target"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "chroot.log"
        self.log.touch()
        (self.bin / "arch-chroot").write_text(ARCH_CHROOT)
        for name, body in HOST_STUBS.items():
            (self.bin / name).write_text(body)
        for p in self.bin.iterdir():
            p.chmod(0o755)
        for d in ("etc", "var/log", "home", "usr/bin", "boot/EFI"):
            (self.target / d).mkdir(parents=True, exist_ok=True)
        self.cfg = {"installed": [], "groups": ["maze", "wheel"]}

    def tearDown(self):
        # Directories a test made read-only must be writable again to delete.
        for p in self.tmp.rglob("*"):
            if p.is_dir():
                p.chmod(0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, text, mode=None):
        p = self.target / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text).lstrip("\n"))
        if mode is not None:
            p.chmod(mode)
        return p

    def read(self, rel):
        return (self.target / rel).read_text()

    def run_steps(self, *steps, extra_steps=None, env=None, security="all"):
        """Run the driver with only these steps (the @library files always
        load). extra_steps: {name: bash} added as additional step files."""
        stepdir = self.tmp / "steps"
        if stepdir.exists():
            shutil.rmtree(stepdir)
        stepdir.mkdir()
        wanted = {*steps}
        for f in STEPS.glob("*.sh"):
            if f.stem in wanted or is_library(f):
                shutil.copy(f, stepdir / f.name)
        for name, body in (extra_steps or {}).items():
            (stepdir / f"{name}.sh").write_text(body)
        e = dict(os.environ,
                 PATH=f"{self.bin}:{os.environ['PATH']}",
                 STUB_LOG=str(self.log),
                 STUB_CFG=json.dumps(self.cfg),
                 MAZE_STEP_DIR=str(stepdir),
                 # The fake boot images are not really signed: keep the strict
                 # signature check of the build machine out of these tests.
                 MAZE_SBCHECK_LIB="/nonexistent/sbcheck.sh",
                 # The target is a plain directory; and never the real /run.
                 MAZE_ALLOW_PLAIN_TARGET="1",
                 MAZE_INSTALL_RUNDIR=str(self.tmp / "run"))
        e.update(env or {})
        r = subprocess.run(["bash", str(DRIVER), str(self.target), security, ""],
                           env=e, capture_output=True, text=True, timeout=120)
        self.out = r.stdout + r.stderr
        return r

    def chroot_calls(self):
        return self.log.read_text().splitlines()


class TestDriver(DeployHarness):
    def test_refuses_the_live_root_as_target(self):
        r = subprocess.run(["bash", str(DRIVER), "/", "all", ""],
                           capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing to operate on '/'", r.stderr)

    def test_summary_is_written_and_lists_warnings_by_step(self):
        r = self.run_steps(extra_steps={"50-probe": 'warn "probe warning"\n'})
        self.assertEqual(r.returncode, 0, self.out)
        summary = self.read("var/log/maze-install-summary.txt")
        self.assertIn("[50-probe] probe warning", summary)
        self.assertRegex(summary, r"50-probe\s+\d+s\s+1")

    def test_a_critical_problem_fails_the_install(self):
        r = self.run_steps(extra_steps={"50-probe": 'critical "probe critical"\n',
                                        "60-after": 'log "later step still ran"\n'})
        self.assertEqual(r.returncode, 1)
        self.assertIn("later step still ran", self.out)
        self.assertIn("probe critical", self.read("var/log/maze-install-summary.txt"))

    def test_no_step_ends_the_shell_early(self):
        # A step is sourced into the driver's shell: an `exit` in one skips the
        # summary AND the critical-problem exit code (the old monolith ended in
        # `exit 0`, which landed in the last step when it was split).
        import re
        for f in STEPS.glob("*.sh"):
            if f.stem == "00-setup":
                continue      # refuses a bad target before anything runs
            body = re.sub(r"<<'?(\w+)'?.*?^\1$", "", f.read_text(), flags=re.S | re.M)
            for n, line in enumerate(body.splitlines(), 1):
                code = re.sub(r"'[^']*'", "''", line.split("#", 1)[0])   # awk/sed programs
                self.assertNotRegex(code, r"(^|[;&|]\s*)\s*exit\b",
                                    f"{f.name}:{n} ends the driver's shell: {line.strip()}")

    def test_a_crashing_step_fails_the_install_but_not_the_steps_after_it(self):
        r = self.run_steps(extra_steps={"50-crash": 'echo "$UNSET_ON_PURPOSE"\n',
                                        "60-after": 'log "later step still ran"\n'})
        self.assertEqual(r.returncode, 1)
        self.assertIn("later step still ran", self.out)
        summary = self.read("var/log/maze-install-summary.txt")
        self.assertRegex(summary, r"50-crash\s+\d+s\s+-\s+failed")
        self.assertRegex(summary, r"60-after\s+\d+s\s+-\s+ok")
        self.assertIn("[50-crash] stopped with an error", summary)

    def test_a_step_over_its_timeout_is_stopped(self):
        r = self.run_steps(extra_steps={"50-hang": "# @timeout 1\nsleep 30\n",
                                        "60-after": 'log "later step still ran"\n'})
        self.assertEqual(r.returncode, 1)
        self.assertIn("later step still ran", self.out)
        self.assertRegex(self.read("var/log/maze-install-summary.txt"), r"50-hang\s+\d+s\s+-\s+timeout")

    def test_a_stopped_step_does_not_leave_pacman_locked(self):
        r = self.run_steps(extra_steps={
            "50-hang": '# @timeout 1\nmkdir -p "${TARGET}/var/lib/pacman"\n'
                       'touch "${TARGET}/var/lib/pacman/db.lck"\nsleep 30\n'})
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.target / "var/lib/pacman/db.lck").exists())
        self.assertIn("[50-hang] removed the pacman lock",
                      self.read("var/log/maze-install-summary.txt"))

    def test_an_unmounted_target_is_refused(self):
        r = self.run_steps(extra_steps={"50-probe": 'touch "${TARGET}/ran"\n'},
                           env={"MAZE_ALLOW_PLAIN_TARGET": ""})
        self.assertEqual(r.returncode, 1)
        self.assertIn("nothing is mounted", self.out)
        self.assertFalse((self.target / "ran").exists())

    def test_a_critical_problem_counts_even_when_it_cannot_be_recorded(self):
        # The new system's disk is full: critical.txt stays empty.
        r = self.run_steps(extra_steps={"50-probe": 'MAZE_CRITICAL_FILE=/dev/full\ncritical "disk full"\n'})
        self.assertEqual(r.returncode, 1, self.out)
        self.assertIn("@@maze-step 50-probe critical", self.out)

    def test_a_stopped_steps_children_are_killed_too(self):
        # A child in its own session that ignores TERM and holds the output, as
        # a hung pacman under arch-chroot (PID 1 of its namespace) does.
        mark = self.tmp / "alive"
        body = ("# @timeout 1\nsetsid bash -c 'trap \"\" TERM; for i in $(seq 40); do sleep 0.5; "
                f"touch \"{mark}\"; done' &\nsleep 30\n")
        t0 = time.monotonic()
        r = self.run_steps(extra_steps={"50-hang": body})
        self.assertEqual(r.returncode, 1)
        self.assertLess(time.monotonic() - t0, 15, "waited for the leftover process")
        mark.unlink(missing_ok=True)
        time.sleep(1.2)
        self.assertFalse(mark.exists(), "the leftover process is still running")

    def test_a_repair_run_keeps_the_problems_of_the_other_steps(self):
        steps = {"50-bad": 'critical "still broken"\nwarn "w50"\n',
                 "60-fixme": '[[ -e "${TARGET}/fixed" ]] || critical "fix me"\n'}
        self.assertEqual(self.run_steps(extra_steps=steps).returncode, 1)
        self.write("fixed", "")
        r = self.run_steps(extra_steps=steps, env={"MAZE_DEPLOY_STEPS": "60-fixme"})
        self.assertEqual(r.returncode, 1, self.out)
        crit = self.read("var/log/maze-installer/critical.txt")
        self.assertIn("still broken", crit)
        self.assertNotIn("fix me", crit)
        self.assertEqual(self.read("var/log/maze-installer/steps.tsv").count("60-fixme"), 1)

    def test_the_first_start_guide_is_held_back_until_the_install_is_good(self):
        run = self.tmp / "run"
        steps = {"50-flag": 'mkdir -p "${MAZE_INSTALL_RUNDIR}"; echo lang=tr > "${MAZE_INSTALL_RUNDIR}/sb-enroll-notice"\n',
                 "60-fixme": '[[ -e "${TARGET}/fixed" ]] || critical "fix me"\n'}
        self.run_steps(extra_steps=steps)
        self.assertFalse((run / "sb-enroll-notice").exists())
        self.write("fixed", "")
        self.assertEqual(self.run_steps(extra_steps=steps, env={"MAZE_DEPLOY_STEPS": "60-fixme"}).returncode, 0)
        self.assertTrue((run / "sb-enroll-notice").exists())

    def test_the_nvidia_step_allows_a_full_system_update(self):
        def t(n):
            f = next(STEPS.glob(n + "-*.sh")).read_text()
            return int(re.search(r"(?m)^# @timeout\s+(\d+)", f).group(1))
        self.assertGreater(t("58"), t("92"))

    def test_only_exported_values_reach_the_next_step(self):
        r = self.run_steps(extra_steps={
            "50-set": "# @exports KEPT\nKEPT=yes\nDROPPED=yes\n",
            "60-get": 'log "kept=${KEPT:-} dropped=${DROPPED:-}"\n'})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("kept=yes dropped=", self.out)
        self.assertNotIn("dropped=yes", self.out)

    def test_a_failed_exporting_step_does_not_crash_its_readers(self):
        # 60 and 65 export what 70 and 96 read; when one of them dies, its
        # readers must still run on the defaults, not stop at set -u.
        r = self.run_steps(extra_steps={
            "60-dies": "# @exports NVIDIA_PARAMS ROOT_IS_LUKS mkconf\nfalse_on_purpose_unset=$NOPE\n",
            "70-reads": 'log "luks=${ROOT_IS_LUKS} params=[${NVIDIA_PARAMS}${KBD_PARAMS}] mk=${mkconf##*/}"\n'})
        self.assertEqual(r.returncode, 1)
        # The harness stubs a LUKS root: the default is detected, not guessed.
        self.assertIn("luks=1 params=[] mk=mkinitcpio.conf", self.out)

    def test_a_repair_run_keeps_what_earlier_steps_handed_on(self):
        steps = {"50-set": "# @exports KEPT\nKEPT=yes\n",
                 "60-get": 'log "kept=${KEPT:-}"\n'}
        self.assertEqual(self.run_steps(extra_steps=steps).returncode, 0, self.out)
        r = self.run_steps(extra_steps=steps, env={"MAZE_DEPLOY_STEPS": "60-get"})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("kept=yes", self.out)
        self.assertNotIn("==== 50-set", self.out)
        logs = self.target / "var/log/maze-installer/steps"
        self.assertTrue((logs / "50-set.log").exists(), "the repair run deleted another step's log")

    def test_every_step_has_its_own_log_and_result(self):
        self.run_steps(extra_steps={"50-probe": 'warn "probe warning"\nlog "probe output"\n'})
        logs = self.target / "var/log/maze-installer"
        self.assertIn("probe output", (logs / "steps/50-probe.log").read_text())
        self.assertIn("[50-probe] probe warning", (logs / "warnings.txt").read_text())
        self.assertIn("50-probe\twarnings\t", (logs / "steps.tsv").read_text())
        self.assertIn("@@maze-step 50-probe warnings ", self.out)

    def test_every_real_step_is_described_for_the_progress_bar(self):
        r = subprocess.run(["bash", str(DRIVER), "--list"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        listed = [l.split("\t") for l in r.stdout.splitlines()]
        steps = sorted(f.stem for f in STEPS.glob("*.sh") if not is_library(f))
        self.assertEqual([l[0] for l in listed], steps)
        for name, timeout, weight, title, title_tr in listed:
            self.assertRegex(timeout, r"^\d+$", name)
            self.assertRegex(weight, r"^\d+$", name)
            self.assertTrue(title and title_tr, name)

    def test_paru_is_built_first(self):
        r = self.run_steps(extra_steps={"50-probe": 'log "AUR=${CURATED_AUR[*]}"\n'})
        self.assertIn("AUR=paru onlyoffice-bin", self.out)


class TestLiveResidue(DeployHarness):
    LIVE_ONLY = [
        "etc/sudoers.d/10-maze",
        "etc/polkit-1/rules.d/49-maze-calamares.rules",
        "etc/systemd/system/getty@tty1.service.d/autologin.conf",
        "etc/sddm.conf.d/10-maze-autologin.conf",
        "etc/firefox/policies/policies.json",
        "usr/local/bin/maze-calamares",
        "usr/share/applications/maze-calamares.desktop",
        "etc/ssh/sshd_config.d/10-archiso.conf",
        "etc/systemd/logind.conf.d/do-not-suspend.conf",
        "etc/systemd/journald.conf.d/volatile-storage.conf",
        "etc/systemd/resolved.conf.d/archiso.conf",
        "usr/local/bin/choose-mirror",
        "root/.automated_script.sh",
    ]

    def test_live_only_files_are_removed_and_safe_defaults_written(self):
        for f in self.LIVE_ONLY:
            self.write(f, "live\n")
        self.write("etc/motd", "live and install medium\n")
        self.cfg["installed"] = ["maze-installer", "calamares", "xorg-xhost"]
        r = self.run_steps("40-live-residue")
        self.assertEqual(r.returncode, 0, self.out)
        for f in self.LIVE_ONLY:
            self.assertFalse((self.target / f).exists(), f"{f} survived")
        self.assertIn("paru -Syu", self.read("etc/motd"))
        wheel = self.target / "etc/sudoers.d/10-maze-wheel"
        self.assertEqual(stat.S_IMODE(wheel.stat().st_mode), 0o440)
        self.assertIn("%wheel ALL=(ALL:ALL) ALL", wheel.read_text())
        self.assertNotIn("NOPASSWD", wheel.read_text())
        self.assertIn("pacman -Rns --noconfirm maze-installer calamares xorg-xhost", self.chroot_calls())


    def test_packaged_wheel_rule_is_not_duplicated(self):
        rule = "# packaged\n%wheel ALL=(ALL:ALL) ALL\n"
        self.write("etc/sudoers.d/00-maze-wheel", rule)
        r = self.run_steps("40-live-residue")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertFalse((self.target / "etc/sudoers.d/10-maze-wheel").exists())
        self.assertEqual(self.read("etc/sudoers.d/00-maze-wheel"), rule)


class TestDefaultBrowser(DeployHarness):
    PACKAGED = ("[Default Applications]\n"
                "x-scheme-handler/http=firefox.desktop\n"
                "x-scheme-handler/https=firefox.desktop\n"
                "text/html=firefox.desktop\n"
                "application/xhtml+xml=firefox.desktop\n"
                "x-scheme-handler/mailto=org.mozilla.Thunderbird.desktop\n"
                "\n[Added Associations]\n"
                "text/html=firefox.desktop;\n")

    def test_packaged_files_that_are_already_right_are_left_alone(self):
        for f in ("etc/xdg/mimeapps.list", "etc/skel/.config/mimeapps.list"):
            self.write(f, self.PACKAGED)
        self.write("etc/skel/.config/kdeglobals", "[General]\nBrowserApplication=firefox.desktop\n")
        r = self.run_steps("30-panel-browser")
        self.assertEqual(r.returncode, 0, self.out)
        for f in ("etc/xdg/mimeapps.list", "etc/skel/.config/mimeapps.list"):
            self.assertEqual(self.read(f), self.PACKAGED, f"{f} was rewritten")

    def test_a_wrong_default_is_still_corrected_and_mail_kept(self):
        self.write("etc/skel/.config/mimeapps.list",
                   "[Default Applications]\ntext/html=chromium.desktop\n"
                   "x-scheme-handler/mailto=org.mozilla.Thunderbird.desktop\n")
        r = self.run_steps("30-panel-browser")
        self.assertEqual(r.returncode, 0, self.out)
        m = self.read("etc/skel/.config/mimeapps.list")
        self.assertIn("text/html=firefox.desktop", m)
        self.assertNotIn("chromium", m)
        self.assertIn("x-scheme-handler/mailto=org.mozilla.Thunderbird.desktop", m)
        self.assertIn("x-scheme-handler/http=firefox.desktop", self.read("etc/xdg/mimeapps.list"))


class TestFullRun(DeployHarness):
    """Every step, in order, on a minimal target: the steps share variables, so
    a stage that stops defining one (or a removed helper still called somewhere)
    only shows up when they run together."""

    def test_all_steps_run_clean_on_a_minimal_target(self):
        self.write("etc/passwd", "root:x:0:0::/root:/bin/bash\ntest:x:1000:1000::/home/test:/bin/bash\n")
        self.write("etc/shadow", "root::19000::::::\ntest:$6$x:19000::::::\n")
        self.write("etc/hostname", "maze-test\n")
        self.write("etc/locale.conf", "LANG=en_US.UTF-8\nLC_TIME=tr_TR.UTF-8\n")
        self.write("etc/default/locale", "LANG=en_US.UTF-8\nLC_TIME=tr_TR.UTF-8\n")
        self.write("etc/kernel/cmdline", "quiet rw rootflags=subvol=/@ cryptdevice=UUID=abc:luks-abc root=/dev/mapper/luks-abc\n")
        self.write("etc/mkinitcpio.conf", "MODULES=()\nFILES=()\nHOOKS=(base udev autodetect modconf keyboard block encrypt filesystems)\n")
        self.write("etc/pacman.conf", "[options]\n#Color\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n")
        self.write("boot/loader/loader.conf", "timeout 3\n")
        self.write("usr/lib/modules/7.0.0-arch1-1/pkgbase", "linux\n")
        self.write("usr/lib/modules/7.0.0-arch1-1/vmlinuz", "k\n")
        self.write("boot/EFI/Linux/abc-7.0.0-arch1-1.efi", "MZ image\n")
        self.write("home/test/.config/kdeglobals", "[General]\nBrowserApplication=chromium.desktop\n")
        self.write("etc/sudoers.d/10-maze", "%wheel ALL=(ALL) NOPASSWD: ALL\n")
        r = self.run_steps(*[f.stem for f in STEPS.glob("*.sh")],
                           env={"MAZE_BOOT_GPU_DRV": "i915",
                                "MAZE_EFIVARS_DIR": str(self.tmp / "no-efivars")})
        self.assertNotIn("unbound variable", self.out)
        self.assertNotIn("command not found", self.out)
        self.assertEqual(r.returncode, 0, self.out[-4000:])
        summary = self.read("var/log/maze-install-summary.txt")
        for step in ("40-live-residue", "70-cmdline-uki", "98-keyring-final"):
            self.assertIn(step, summary)
        self.assertTrue(self.read("etc/shadow").startswith("root:!"))
        self.assertFalse((self.target / "etc/sudoers.d/10-maze").exists())
        self.assertNotIn("LC_TIME", self.read("etc/locale.conf"))
        self.assertFalse((self.target / "etc/default/locale").exists())
        self.assertIn("maze-test", self.read("etc/hosts"))
        self.assertIn("BrowserApplication=firefox.desktop", self.read("home/test/.config/kdeglobals"))


class TestDesktopFiles(DeployHarness):
    def test_build_hosts_screen_layout_never_reaches_new_users(self):
        self.write("etc/skel/.config/kwinoutputconfig.json", "{}\n")
        self.write("etc/skel/.local/share/kscreen/abc", "x\n")
        self.write("etc/skel/.config/kwinrc", """
            [Compositing]
            Backend=OpenGL

            [Tiling][1][2]
            padding=4
            """)
        self.write("etc/skel/.config/plasma-org.kde.plasma.desktop-appletsrc", """
            [Containments][1]
            ItemGeometries-1920x1080=Applet-1:0,0,10,10
            screenMapping=desktop:/x,0,host-DP-1
            """)
        r = self.run_steps("20-desktop-files")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertFalse((self.target / "etc/skel/.config/kwinoutputconfig.json").exists())
        self.assertFalse((self.target / "etc/skel/.local/share/kscreen").exists())
        kwinrc = self.read("etc/skel/.config/kwinrc")
        self.assertIn("[Compositing]", kwinrc)
        self.assertNotIn("[Tiling]", kwinrc)
        applets = self.read("etc/skel/.config/plasma-org.kde.plasma.desktop-appletsrc")
        self.assertNotIn("ItemGeometries-1920x1080", applets)
        self.assertIn("screenMapping=\n", applets)


class TestUserHomes(DeployHarness):
    PASSWD = ("root:x:0:0::/root:/bin/bash\n"
              "ghost:x:1001:1001:Ghost:/home/ghost:/usr/bin/zsh\n"
              "vm:x:1002:1002::/home/vm:/bin/bash\n")

    def test_login_screen_preselects_the_installed_user_not_ghost(self):
        self.write("etc/passwd", self.PASSWD)
        (self.target / "home/vm").mkdir()
        (self.target / "home/ghost").mkdir()
        r = self.run_steps("45-first-login", "50-user-homes")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(self.read("var/lib/sddm/state.conf"), "[Last]\nUser=vm\n")
        self.assertIn("Login screen preselects vm", self.out)
        self.assertNotIn("could not write", self.out)

    def test_a_remembered_session_is_kept(self):
        self.write("etc/passwd", self.PASSWD)
        self.write("var/lib/sddm/state.conf", "[Last]\nUser=maze\nSession=/usr/share/wayland-sessions/plasma.desktop\n")
        r = self.run_steps("45-first-login", "50-user-homes")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(self.read("var/lib/sddm/state.conf"),
                         "[Last]\nUser=vm\nSession=/usr/share/wayland-sessions/plasma.desktop\n")

    def test_ghost_home_is_not_treated_as_a_desktop_user(self):
        self.write("etc/passwd", self.PASSWD)
        self.write("etc/skel/.zshrc", "# maze\n")
        (self.target / "home/vm").mkdir()
        (self.target / "home/ghost").mkdir()
        r = self.run_steps("45-first-login", "50-user-homes")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertFalse((self.target / "home/ghost/.zshrc").exists())
        self.assertTrue((self.target / "home/vm/.zshrc").exists())
        self.assertFalse(any("ghost" in c for c in self.chroot_calls() if "gpasswd" in c))


    def test_edits_never_go_through_a_symlink_in_a_kept_home(self):
        self.write("etc/passwd", self.PASSWD)
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.target / "home/vm").mkdir()
        os.symlink(outside, self.target / "home/vm/.config")
        r = self.run_steps("45-first-login", "50-user-homes")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(list(outside.iterdir()), [], "root wrote through ~/.config")
        self.assertIn("symlinks: ~/.config", self.out)

    def test_a_kept_home_keeps_its_own_zshrc(self):
        self.write("etc/skel/.zshrc", "# Maze\n")
        self.write("home/test/.zshrc", "my aliases\n")
        self.run_steps("28-browser-functions", "50-user-homes")
        self.assertEqual(self.read("home/test/.zshrc"), "# Maze\n")
        self.assertEqual(self.read("home/test/.zshrc.before-maze"), "my aliases\n")
        self.run_steps("28-browser-functions", "50-user-homes")
        self.assertEqual(self.read("home/test/.zshrc.before-maze"), "my aliases\n")

    def test_a_planted_temp_link_is_not_written_through(self):
        victim = self.write("etc/victim", "keep\n", 0o600)
        self.write("home/test/.config/mimeapps.list", "[Default Applications]\n")
        (self.target / "home/test/.config/mimeapps.list.maze-tmp").symlink_to(victim)
        self.run_steps("28-browser-functions", "50-user-homes")
        self.assertEqual(victim.read_text(), "keep\n")
        self.assertIn("firefox", self.read("home/test/.config/mimeapps.list"))

    def test_a_linked_ssh_folder_is_left_alone(self):
        d = self.target / "etc/other"
        d.mkdir()
        (d / "f").write_text("x")
        d.chmod(0o755); (d / "f").chmod(0o644)
        (self.target / "home/test").mkdir(parents=True, exist_ok=True)
        (self.target / "home/test/.ssh").symlink_to(d)
        self.run_steps("28-browser-functions", "50-user-homes")
        self.assertEqual((d.stat().st_mode & 0o777, (d / "f").stat().st_mode & 0o777), (0o755, 0o644))

    def test_ghost_is_kept_out_of_the_maze_app_groups(self):
        self.write("etc/passwd", self.PASSWD)
        (self.target / "home/vm").mkdir()
        (self.target / "home/ghost").mkdir()
        self.run_steps("92-maze-apps")
        calls = [c for c in self.chroot_calls() if "usermod -aG" in c]
        self.assertFalse(any(c.rstrip().endswith(" ghost") for c in calls), calls)


class TestRootLock(DeployHarness):
    def test_an_empty_root_password_is_locked(self):
        self.write("etc/shadow", "root::19000::::::\nbin:!*:19000::::::\n")
        r = self.run_steps("55-root-lock")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertTrue(self.read("etc/shadow").startswith("root:!:"))

    def test_root_that_cannot_be_locked_fails_the_install(self):
        self.write("etc/shadow", "root::19000::::::\n")
        self.cfg["passwd_fail"] = True
        (self.target / "etc").chmod(0o555)       # the sed fallback cannot write either
        r = self.run_steps("55-root-lock")
        self.assertEqual(r.returncode, 1, self.out)
        self.assertIn("could not lock root", self.out)


class TestCmdlineAndInitramfs(DeployHarness):
    CALAMARES_CMDLINE = ("quiet rw rootflags=subvol=/@ "
                         "cryptdevice=UUID=abc:luks-abc root=/dev/mapper/luks-abc\n")

    def prepare(self, hooks="base udev autodetect microcode modconf keyboard block encrypt filesystems"):
        self.write("etc/kernel/cmdline", self.CALAMARES_CMDLINE)
        self.write("etc/mkinitcpio.conf", f"""
            MODULES=()
            FILES=(/crypto_keyfile.bin)
            HOOKS=({hooks})
            #COMPRESSION="xz"
            """)
        self.write("boot/loader/loader.conf", "timeout 5\nconsole-mode max\n")
        self.write("usr/bin/maze-enable-rollback", "#!/bin/sh\n", mode=0o755)

    def test_cmdline_gets_maze_params_once_and_trim_on_luks(self):
        self.prepare()
        r = self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertEqual(r.returncode, 0, self.out)
        toks = self.read("etc/kernel/cmdline").split()
        for p in ("apparmor=1", "security=apparmor", "splash",
                  "lsm=landlock,lockdown,yama,integrity,apparmor,bpf"):
            self.assertEqual(toks.count(p), 1, p)
        self.assertEqual(toks.count("quiet"), 1)
        self.assertIn("root=/dev/mapper/luks-abc", toks)
        self.assertIn("cryptdevice=UUID=abc:luks-abc:allow-discards", toks)

    def test_verbose_boot_and_no_apparmor_from_the_options_page(self):
        self.prepare()
        r = self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", security="none",
                           env={"MAZE_BOOT_GPU_DRV": "i915", "MAZE_OPTIONS": "opt-verbose-boot"})
        self.assertEqual(r.returncode, 0, self.out)
        toks = self.read("etc/kernel/cmdline").split()
        for gone in ("quiet", "splash", "apparmor=1", "security=apparmor"):
            self.assertNotIn(gone, toks)
        self.assertIn("lsm=landlock,lockdown,yama,integrity,bpf", toks)
        self.assertIn("root=/dev/mapper/luks-abc", toks)

    def test_rollback_mode_is_requested_on_btrfs(self):
        self.prepare()
        self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertIn("maze-enable-rollback --apply --no-rebuild", self.chroot_calls())

    def test_screen_console_is_named_so_the_stub_adds_no_serial_console(self):
        self.prepare()
        self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        toks = self.read("etc/kernel/cmdline").split()
        self.assertEqual([t for t in toks if t.startswith("console=")], ["console=tty0"])

    def test_an_existing_console_is_kept(self):
        self.prepare()
        self.write("etc/kernel/cmdline", self.CALAMARES_CMDLINE.strip() + " console=ttyS0,115200\n")
        self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        toks = self.read("etc/kernel/cmdline").split()
        self.assertEqual([t for t in toks if t.startswith("console=")], ["console=ttyS0,115200"])

    def test_missing_subvol_pins_make_the_root_the_btrfs_default(self):
        # kpmcore 26.12: Calamares wrote neither rootflags=subvol= nor an fstab
        # subvol= and the installed system stopped at "/sbin/init does not exist".
        self.prepare()
        self.write("etc/kernel/cmdline", "quiet rw cryptdevice=UUID=abc:luks-abc root=/dev/mapper/luks-abc\n")
        self.write("etc/fstab", "UUID=x / btrfs defaults,noatime 0 0\n")
        self.cfg["root_opts"] = "rw,noatime,compress=zstd:1,subvolid=256,subvol=/@"
        r = self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertTrue(any(c.startswith("HOST btrfs subvolume set-default 256 ") for c in self.chroot_calls()),
                        self.chroot_calls())
        self.assertIn("set it as the btrfs default (id 256)", self.out)

    def test_pinned_root_leaves_the_btrfs_default_alone(self):
        self.prepare()
        self.write("etc/fstab", "UUID=x / btrfs subvol=/@,defaults 0 0\n")
        self.cfg["root_opts"] = "rw,subvolid=256,subvol=/@"
        self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertFalse(any("subvolume set-default" in c for c in self.chroot_calls()), self.chroot_calls())

    def test_rollback_is_not_requested_off_btrfs(self):
        self.prepare()
        self.cfg["fstype"] = "ext4"
        self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertNotIn("maze-enable-rollback --apply --no-rebuild", self.chroot_calls())

    def test_keyfile_is_never_packed_and_boot_is_immediate(self):
        self.prepare()
        self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        mk = self.read("etc/mkinitcpio.conf")
        self.assertNotIn("crypto_keyfile.bin", mk)
        self.assertEqual(mk.count('COMPRESSION="zstd"'), 1)
        loader = self.read("boot/loader/loader.conf")
        self.assertIn("timeout 0", loader)
        self.assertIn("console-mode keep", loader)

    def test_igpu_panel_drops_kms_and_pins_its_driver(self):
        self.prepare(hooks="base udev autodetect microcode kms modconf keyboard block encrypt filesystems")
        self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "i915"})
        mk = self.read("etc/mkinitcpio.conf")
        self.assertIn("MODULES=(i915)", mk)
        self.assertNotRegex(mk, r"HOOKS=\([^)]*\bkms\b")

    def test_nouveau_panel_keeps_kms(self):
        self.prepare(hooks="base udev autodetect microcode kms modconf keyboard block encrypt filesystems")
        self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "nouveau"})
        self.assertRegex(self.read("etc/mkinitcpio.conf"), r"HOOKS=\([^)]*\bkms\b")

    def test_nouveau_panel_with_the_installed_nvidia_driver_drops_kms(self):
        # The live medium reports nouveau; 58-nvidia-driver installed nvidia.
        self.prepare(hooks="base udev autodetect microcode kms modconf keyboard block encrypt filesystems")
        self.cfg["installed"] = ["nvidia-open", "nvidia-utils"]
        self.write("etc/modprobe.d/.keep", "")
        self.run_steps("60-gpu-keyboard", "65-initramfs", env={"MAZE_BOOT_GPU_DRV": "nouveau"})
        mk = self.read("etc/mkinitcpio.conf")
        self.assertNotRegex(mk, r"HOOKS=\([^)]*\bkms\b")
        self.assertRegex(mk, r"HOOKS=\([^)]*\bencrypt\b")

    def test_consolefont_is_dropped_without_a_console_font(self):
        # Calamares always adds it; with no FONT= it only prints a warning on
        # every UKI build.
        self.prepare(hooks="base udev autodetect microcode modconf block keyboard keymap consolefont encrypt filesystems")
        self.write("etc/vconsole.conf", "KEYMAP=trq\n")
        self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "i915"})
        mk = self.read("etc/mkinitcpio.conf")
        self.assertNotRegex(mk, r"HOOKS=\([^)]*\bconsolefont\b")
        self.assertRegex(mk, r"HOOKS=\([^)]*\bkeymap\b")

    def test_consolefont_stays_when_a_font_is_configured(self):
        self.prepare(hooks="base udev autodetect microcode modconf block keyboard keymap consolefont encrypt filesystems")
        self.write("etc/vconsole.conf", "KEYMAP=trq\nFONT=ter-v16n\n")
        self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertRegex(self.read("etc/mkinitcpio.conf"), r"HOOKS=\([^)]*\bconsolefont\b")

    def _ship_mkinitcpio_hooks_helper(self):
        src = ROOT.parent / "maze-secureboot" / "maze-secureboot" / "usr" / "lib" / "maze-secureboot" / "mkinitcpio-hooks"
        if not src.exists():
            self.skipTest("maze-secureboot source tree not next to maze-installer")
        dst = self.target / "usr/lib/maze-secureboot/mkinitcpio-hooks"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)

    def test_arch_preset_hooks_are_masked_when_every_preset_is_empty(self):
        self.prepare(hooks="base udev autodetect microcode modconf block keyboard encrypt filesystems")
        self._ship_mkinitcpio_hooks_helper()
        for k in ("linux", "linux-lts"):
            self.write(f"etc/mkinitcpio.d/{k}.preset", 'ALL_config="/etc/mkinitcpio.conf"\nPRESETS=()\n')
        r = self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertEqual(r.returncode, 0, self.out)
        for h in ("90-mkinitcpio-install.hook", "60-mkinitcpio-remove.hook"):
            p = self.target / "etc/pacman.d/hooks" / h
            self.assertTrue(p.is_symlink(), h)
            self.assertEqual(os.readlink(p), "/dev/null")

    def test_arch_preset_hooks_stay_when_a_preset_builds_images(self):
        # The ISO build and a restored stock preset both rely on Arch's hook.
        self.prepare(hooks="base udev autodetect microcode modconf block keyboard encrypt filesystems")
        self._ship_mkinitcpio_hooks_helper()
        self.write("etc/mkinitcpio.d/linux.preset", 'ALL_config="/etc/mkinitcpio.conf"\nPRESETS=()\n')
        self.write("etc/mkinitcpio.d/linux-lts.preset", "PRESETS=('default')\ndefault_image=/boot/x.img\n")
        self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertFalse((self.target / "etc/pacman.d/hooks/90-mkinitcpio-install.hook").is_symlink())
        self.assertIn("still active", self.out)

    def _pci(self, name, vendor, cls):
        d = self.tmp / "pci" / name
        d.mkdir(parents=True)
        (d / "vendor").write_text(vendor + "\n")
        (d / "class").write_text(cls + "\n")
        return str(self.tmp / "pci")

    def test_broadcom_wl_is_removed_without_broadcom_wireless(self):
        self.prepare()
        self.cfg["installed"] = ["broadcom-wl-dkms", "dkms", "linux-headers", "linux-lts-headers"]
        pci = self._pci("0000:02:00.0", "0x8086", "0x028000")   # Intel Wi-Fi
        self._pci("0000:03:00.0", "0x14e4", "0x020000")         # Broadcom ETHERNET: not wl's
        r = self.run_steps("60-gpu-keyboard", env={"MAZE_PCI_DEVICES": pci})
        self.assertEqual(r.returncode, 0, self.out)
        calls = self.chroot_calls()
        self.assertIn("pacman -Rns --noconfirm broadcom-wl-dkms", calls)
        for p in ("dkms", "linux-headers", "linux-lts-headers"):
            self.assertIn(f"pacman -Rns --noconfirm {p}", calls)

    def test_broadcom_wl_stays_with_broadcom_wireless(self):
        self.prepare()
        # linux-lts-headers missing: the one present must still be marked.
        self.cfg["installed"] = ["broadcom-wl-dkms", "linux-headers"]
        pci = self._pci("0000:02:00.0", "0x14e4", "0x028000")   # BCM43xx
        self.run_steps("60-gpu-keyboard", env={"MAZE_PCI_DEVICES": pci})
        calls = self.chroot_calls()
        self.assertFalse(any(c.startswith("pacman -Rns") for c in calls), calls)
        self.assertIn("pacman -D --asexplicit linux-headers", calls)
        self.assertNotIn("pacman -D --asexplicit linux-lts-headers", calls)

    def test_system_packages_are_marked_explicit(self):
        self.prepare()
        self.cfg["installed"] = ["maze-meta", "maze-tools", "linux-lts", "maze-ai"]
        r = self.run_steps("98-keyring-final")
        self.assertEqual(r.returncode, 0, self.out)
        marked = {c.split()[-1] for c in self.chroot_calls() if c.startswith("pacman -D --asexplicit")}
        # Not the apps (they stay removable), and nothing that is missing.
        self.assertEqual(marked, {"maze-meta", "maze-tools", "linux-lts"})

    def test_a_missing_encrypt_hook_is_forced_in(self):
        self.prepare(hooks="base udev autodetect microcode modconf keyboard block filesystems")
        r = self.run_steps("60-gpu-keyboard", "65-initramfs", "70-cmdline-uki", env={"MAZE_BOOT_GPU_DRV": "i915"})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertRegex(self.read("etc/mkinitcpio.conf"), r"HOOKS=\([^)]*\bencrypt filesystems\b")

    def test_luks_root_without_encrypt_hook_fails_the_install(self):
        # 70 alone (no 65 to repair HOOKS) — the last line of defence.
        self.prepare(hooks="base udev autodetect modconf block filesystems")
        r = self.run_steps("60-gpu-keyboard", "70-cmdline-uki",
                           extra_steps={"61-luks": "# @exports ROOT_IS_LUKS mkconf\nROOT_IS_LUKS=1\nmkconf=\"${TARGET}/etc/mkinitcpio.conf\"\n"})
        self.assertEqual(r.returncode, 1, self.out)
        self.assertIn("'encrypt' hook MISSING", self.out)


class TestPacmanConf(DeployHarness):
    def test_pacman_conf_is_tuned_and_build_repos_removed(self):
        self.write("etc/pacman.conf", """
            [options]
            #ParallelDownloads = 5
            #Color
            #VerbosePkgLists

            [maze-aur]
            SigLevel = Optional TrustAll
            Server = file:///home/builder/MazeLinux/localrepo

            [core]
            Include = /etc/pacman.d/mirrorlist

            [blackarch]
            Include = /etc/pacman.d/blackarch-mirrorlist

            [extra]
            Include = /etc/pacman.d/mirrorlist
            """)
        r = self.run_steps("90-pacman")
        self.assertEqual(r.returncode, 0, self.out)
        conf = self.read("etc/pacman.conf")
        self.assertIn("ParallelDownloads = 15", conf)
        self.assertRegex(conf, r"(?m)^Color$")
        self.assertRegex(conf, r"(?m)^ILoveCandy$")
        self.assertNotIn("[maze-aur]", conf)
        self.assertNotIn("localrepo", conf)
        self.assertNotIn("[blackarch]", conf)
        # The sections after the removed ones must survive intact.
        self.assertIn("[core]", conf)
        self.assertIn("[extra]", conf)
        self.assertLess(conf.index("[mazelinux]"), conf.index("[core]"))
        # Main repo first, backup server second, both inside [mazelinux].
        section = conf[conf.index("[mazelinux]"):conf.index("[core]")]
        self.assertEqual(re.findall(r"(?m)^Server = (.+)$", section), self.SERVERS)

    SERVERS = ["https://repo.mazelinux.com.tr/packages",
               "https://repo2.mazelinux.com.tr/packages"]

    def test_repo_is_appended_when_there_is_no_core_section(self):
        self.write("etc/pacman.conf", "[options]\nColor\n")
        r = self.run_steps("90-pacman")
        self.assertEqual(r.returncode, 0, self.out)
        conf = self.read("etc/pacman.conf")
        section = conf[conf.index("[mazelinux]"):]
        self.assertEqual(re.findall(r"(?m)^Server = (.+)$", section), self.SERVERS)

    def test_inherited_repo_section_is_left_alone(self):
        self.write("etc/pacman.conf", """
            [options]
            Color

            [mazelinux]
            SigLevel = Required DatabaseOptional
            Server = https://repo.mazelinux.com.tr/packages
            Server = https://repo2.mazelinux.com.tr/packages

            [core]
            Include = /etc/pacman.d/mirrorlist
            """)
        r = self.run_steps("90-pacman")
        self.assertEqual(r.returncode, 0, self.out)
        conf = self.read("etc/pacman.conf")
        self.assertEqual(conf.count("[mazelinux]"), 1)
        self.assertEqual(re.findall(r"(?m)^Server = (.+)$", conf), self.SERVERS)


class TestSystemSync(DeployHarness):
    PROBE = 'sync_upgrade_target; log "sync rc=$?"\n'

    def test_keyring_upgraded_only_when_the_repo_is_newer(self):
        self.cfg["newer"] = ["archlinux-keyring"]
        self.run_steps(extra_steps={"50-probe": self.PROBE})
        calls = self.chroot_calls()
        self.assertIn("pacman -S --noconfirm --needed archlinux-keyring", calls)
        self.assertFalse(any("mazelinux-keyring" in c and c.startswith("pacman -S ") for c in calls),
                         "a keyring the repo does not have newer must not be (re)installed — that downgrades it")
        self.assertIn("sync rc=0", self.out)

    def test_offline_gives_up_without_installing(self):
        self.cfg["sy_rc"] = 1
        self.run_steps(extra_steps={"50-probe": self.PROBE},
                       env={"PATH": f"{self.bin}:{os.environ['PATH']}"})
        self.assertIn("sync rc=1", self.out)
        self.assertFalse(any(c.startswith("pacman -Su") for c in self.chroot_calls()))


class TestBootVerification(DeployHarness):
    def esp_image(self, rel="boot/EFI/Linux/abc-7.0.0-arch1-1.efi"):
        p = self.target / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"MZ" + b"\0" * 64)
        return p

    LUKS = {"61-luks": "# @exports ROOT_IS_LUKS\nROOT_IS_LUKS=1\n"}

    def test_a_keyfile_inside_a_boot_image_fails_the_install(self):
        self.esp_image()
        self.cfg["initrd_list"] = ["init", "crypto_keyfile.bin"]
        r = self.run_steps("26-secureboot-function", "96-verify-boot", extra_steps=self.LUKS)
        self.assertEqual(r.returncode, 1, self.out)
        self.assertIn("LUKS keyfile is inside a boot image", self.out)

    def test_clean_boot_images_pass(self):
        self.esp_image()
        (self.target / "boot/EFI/BOOT").mkdir(parents=True)
        (self.target / "boot/EFI/BOOT/grubx64.efi.maze-kver").write_text("7.0.0-arch1-1\n")
        self.write("usr/lib/modules/7.0.0-arch1-1/vmlinuz", "k\n")
        r = self.run_steps("26-secureboot-function", "96-verify-boot", extra_steps=self.LUKS,
                           env={"MAZE_EFIVARS_DIR": str(self.tmp / "no-efivars")})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("no keyfile inside the 1 boot image(s)", self.out)
        self.assertNotIn("could not be inspected", self.out)

    def test_a_pinned_lts_boot_image_is_expected_not_warned(self):
        # 72-default-kernel pinned linux-lts: grubx64.efi carries LTS while
        # mainline is newer — that is the intended state, not "not the newest".
        self.esp_image("boot/EFI/BOOT/grubx64.efi")
        for kver, base in (("7.3.6-arch1-1", "linux"), ("6.18.65-1-lts", "linux-lts")):
            self.write(f"usr/lib/modules/{kver}/pkgbase", base + "\n")
            self.write(f"usr/lib/modules/{kver}/vmlinuz", "k\n")
        self.write("etc/maze/kernel-default", "linux-lts\n")
        self.write("var/lib/maze-secureboot/MOK.crt", "crt\n")
        self.write("boot/EFI/BOOT/BOOTX64.EFI", "shim\n")
        self.cfg["uname"] = "6.18.65-1-lts"
        r = self.run_steps("26-secureboot-function", "96-verify-boot",
                           extra_steps={"61-sb": '# @exports MAZE_SB_ESP ROOT_IS_LUKS\nMAZE_SB_ESP="/boot"\nROOT_IS_LUKS=0\n'})
        self.assertIn("default kernel is pinned to linux-lts (6.18.65-1-lts)", self.out)
        self.assertIn("grubx64.efi boots 6.18.65-1-lts — matches", self.out)
        self.assertNotIn("is also installed", self.out)

    def test_boot_image_for_a_missing_kernel_fails_the_install(self):
        grub = self.esp_image("boot/EFI/BOOT/grubx64.efi")
        mods = self.target / "usr/lib/modules/7.1.0-arch1-1"
        mods.mkdir(parents=True)
        (mods / "vmlinuz").write_text("k")
        self.write("var/lib/maze-secureboot/MOK.crt", "crt\n")
        self.write("boot/EFI/BOOT/BOOTX64.EFI", "shim\n")
        self.cfg["uname"] = "7.0.0-arch1-1"          # the image boots a kernel that is gone
        r = self.run_steps("26-secureboot-function", "96-verify-boot",
                           extra_steps={"61-sb": '# @exports MAZE_SB_ESP\nMAZE_SB_ESP="/boot"\n'})
        self.assertEqual(r.returncode, 1, self.out)
        self.assertIn("this install will NOT boot", self.out)
        self.assertTrue((self.target / "var/lib/maze-secureboot/BOOT-STATUS.txt").exists())
        self.assertTrue(grub.exists())

    def test_boot_menu_layout_checks_the_menu_and_the_default_kernel(self):
        # maze-secureboot >= 3.0: shim + signed systemd-boot in EFI/maze, the
        # default kernel's UKI carries a boot-counting suffix.
        self.esp_image("boot/EFI/maze/grubx64.efi")
        self.esp_image("boot/EFI/Linux/abc-7.3.6-arch1-1+3.efi")
        self.write("boot/EFI/maze/shimx64.efi", "shim\n")
        self.write("boot/EFI/maze/default-kernel", "7.3.6-arch1-1\n")
        self.write("var/lib/maze-secureboot/layout", "maze\n")
        self.write("var/lib/maze-secureboot/MOK.crt", "crt\n")
        self.write("usr/lib/modules/7.3.6-arch1-1/pkgbase", "linux\n")
        self.write("usr/lib/modules/7.3.6-arch1-1/vmlinuz", "k\n")
        self.cfg["uname"] = "7.3.6-arch1-1"
        r = self.run_steps("26-secureboot-function", "96-verify-boot",
                           extra_steps={"61-sb": '# @exports MAZE_SB_ESP ROOT_IS_LUKS\nMAZE_SB_ESP="/boot"\nROOT_IS_LUKS=0\n'})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("abc-7.3.6-arch1-1+3.efi boots 7.3.6-arch1-1 — matches", self.out)
        self.assertIn("VERIFIED — the boot menu and abc-7.3.6-arch1-1+3.efi validly signed", self.out)

    def test_boot_menu_layout_without_the_menu_is_reported(self):
        self.esp_image("boot/EFI/Linux/abc-7.3.6-arch1-1.efi")
        self.write("boot/EFI/maze/shimx64.efi", "shim\n")
        self.write("boot/EFI/maze/default-kernel", "7.3.6-arch1-1\n")
        self.write("var/lib/maze-secureboot/layout", "maze\n")
        self.write("var/lib/maze-secureboot/MOK.crt", "crt\n")
        self.write("usr/lib/modules/7.3.6-arch1-1/vmlinuz", "k\n")
        self.cfg["uname"] = "7.3.6-arch1-1"
        self.run_steps("26-secureboot-function", "96-verify-boot",
                       extra_steps={"61-sb": '# @exports MAZE_SB_ESP ROOT_IS_LUKS\nMAZE_SB_ESP="/boot"\nROOT_IS_LUKS=0\n'})
        self.assertIn("the boot menu (EFI/maze/grubx64.efi) was never produced", self.out)
        self.assertIn("this install will NOT boot", self.out)

    SB = {"61-sb": '# @exports MAZE_SB_ESP ROOT_IS_LUKS\nMAZE_SB_ESP="/boot"\nROOT_IS_LUKS=0\n'}

    def good_chain(self, kver="7.3.6-arch1-1"):
        self.esp_image("boot/EFI/maze/grubx64.efi")
        self.esp_image(f"boot/EFI/Linux/abc-{kver}.efi")
        self.write("boot/EFI/maze/shimx64.efi", "shim\n")
        self.write("boot/EFI/maze/default-kernel", kver + "\n")
        self.write("var/lib/maze-secureboot/layout", "maze\n")
        self.write("var/lib/maze-secureboot/MOK.crt", "crt\n")
        self.write(f"usr/lib/modules/{kver}/pkgbase", "linux\n")
        self.write(f"usr/lib/modules/{kver}/vmlinuz", "k\n")
        self.cfg["uname"] = kver

    def verify(self, sb_on=False, extra=None):
        efivars = self.tmp / "efivars"
        efivars.mkdir(exist_ok=True)
        (efivars / "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c").write_bytes(
            b"\x06\0\0\0" + (b"\1" if sb_on else b"\0"))
        return self.run_steps("26-secureboot-function", "96-verify-boot",
                              extra_steps=self.SB if extra is None else extra,
                              env={"MAZE_EFIVARS_DIR": str(efivars)})

    def test_a_missing_part_fails_the_install_whatever_secure_boot_says(self):
        for gone in ("EFI/maze/shimx64.efi", "EFI/maze/grubx64.efi", "EFI/Linux/abc-7.3.6-arch1-1.efi"):
            self.good_chain()
            (self.target / "boot" / gone).unlink()
            self.assertEqual(self.verify().returncode, 1, gone + self.out)
            text = self.read("var/lib/maze-secureboot/BOOT-STATUS.txt")
            self.assertIn("maze-boot-check", text)
            self.assertFalse((self.target / "var/lib/maze-secureboot/SIGNING-STATUS.txt").exists(), gone)
        self.good_chain()                   # repaired: the note goes
        self.assertEqual(self.verify().returncode, 0, self.out)
        self.assertFalse((self.target / "var/lib/maze-secureboot/BOOT-STATUS.txt").exists())

    def test_an_unsigned_chain_is_critical_only_with_secure_boot_on(self):
        self.good_chain()
        (self.bin / "sbverify").write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.verify(sb_on=False).returncode, 0, self.out)
        self.assertIn("SIGNING VERIFICATION FAILED", self.out)
        self.assertEqual(self.verify(sb_on=True).returncode, 1, self.out)
        self.assertIn("Secure Boot is ON", self.out)
        self.assertIn("sudo maze-boot-check", self.read("var/lib/maze-secureboot/SIGNING-STATUS.txt"))

    def test_no_secure_boot_setup_at_all(self):
        self.good_chain()
        none = {"61-sb": "# @exports ROOT_IS_LUKS\nROOT_IS_LUKS=0\n"}
        self.assertEqual(self.verify(extra=none).returncode, 0, self.out)
        self.assertEqual(self.verify(sb_on=True, extra=none).returncode, 1, self.out)
        shutil.rmtree(self.target / "boot/EFI/Linux")
        self.assertEqual(self.verify(extra=none).returncode, 1, self.out)
        self.assertIn("no boot image for any installed kernel", self.out)

    def test_this_installs_image_is_checked_not_another_maze_on_the_esp(self):
        self.good_chain()
        self.write("etc/machine-id", "fff\n")
        self.esp_image("boot/EFI/Linux/fff-7.3.6-arch1-1+3.efi")
        self.assertEqual(self.verify().returncode, 0, self.out)
        self.assertIn("fff-7.3.6-arch1-1+3.efi boots", self.out)

    def test_a_second_kernel_without_an_image_is_reported(self):
        self.good_chain()
        self.write("usr/lib/modules/6.18.1-1-lts/vmlinuz", "k\n")
        self.assertEqual(self.verify().returncode, 0, self.out)
        self.assertIn("kernel 6.18.1-1-lts is installed but has no boot image", self.out)


class TestSharedEsp(DeployHarness):
    """26-secureboot-function: an ESP another system boots from."""

    def before(self, foreign=False, **files):
        d = self.tmp / "run/esp-before"
        for rel, text in files.items():
            p = d / rel.replace("__", "/").replace("_dot_", ".")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        d.mkdir(parents=True, exist_ok=True)
        if foreign:
            (d / "foreign").write_text("loader/entries/arch.conf\n")

    def probe(self, body):
        r = self.run_steps("26-secureboot-function", extra_steps={"80-probe": body})
        self.assertEqual(r.returncode, 0, self.out)

    def test_the_other_systems_loader_conf_comes_back_with_a_visible_menu(self):
        self.write("boot/loader/loader.conf", "default abc*\n")
        self.before(True, loader__loader_dot_conf="default arch.conf\ntimeout 0\nconsole-mode max\n")
        self.probe('shared_loader_conf "${TARGET}/boot"\n')
        text = self.read("boot/loader/loader.conf")
        self.assertIn("# Maze Linux boot menu", text)       # maze-sb-sign leaves it alone
        self.assertIn("default arch.conf\nconsole-mode max\ntimeout 5\n", text)
        self.before(True, loader__loader_dot_conf="timeout 9\n")
        self.probe('shared_loader_conf "${TARGET}/boot"\n')
        self.assertTrue(self.read("boot/loader/loader.conf").endswith("timeout 9\n"))

    def test_step_70_does_not_hide_a_shared_menu(self):
        self.write("etc/kernel/cmdline", "rw root=UUID=1\n")
        self.write("etc/mkinitcpio.conf", "HOOKS=(base encrypt)\n")
        self.write("boot/loader/loader.conf", "default abc*\n")
        self.before(True, loader__loader_dot_conf="default arch.conf\n")
        self.run_steps("26-secureboot-function", "70-cmdline-uki")
        self.assertIn("timeout 5", self.read("boot/loader/loader.conf"))

    def test_a_saved_boot_file_is_put_back(self):
        self.write("boot/EFI/BOOT/BOOTX64.EFI", "systemd-boot from bootctl\n")
        self.before(EFI__BOOT__BOOTX64_dot_EFI="windows loader\n")
        self.probe('esp_restore "${TARGET}/boot" EFI/BOOT/BOOTX64.EFI || warn "no"\n')
        self.assertEqual(self.read("boot/EFI/BOOT/BOOTX64.EFI"), "windows loader\n")


class TestKeyboardAtBoot(DeployHarness):
    def vconsole(self, layout, variant="", options=""):
        self.write("etc/mkinitcpio.conf", "HOOKS=(base keyboard encrypt filesystems)\n")
        self.write("etc/vconsole.conf", "KEYMAP=us\nXKBLAYOUT=old\n")
        self.write("etc/X11/xorg.conf.d/00-keyboard.conf",
                   f'Section "InputClass"\n        Option "XkbLayout" "{layout}"\n'
                   f'        Option "XkbVariant" "{variant}"\n'
                   + (f'        Option "XkbOptions" "{options}"\n' if options else "") + "EndSection\n")
        self.run_steps("65-initramfs", env={"MAZE_BOOT_GPU_DRV": "i915"})
        return self.read("etc/vconsole.conf")

    def test_the_x11_layout_reaches_the_passphrase_prompt(self):
        self.assertEqual(self.vconsole("cz"), "KEYMAP=us\nXKBLAYOUT=cz\n")
        self.assertEqual(self.vconsole("us", "colemak"), "KEYMAP=us\nXKBLAYOUT=us\nXKBVARIANT=colemak\n")

    def test_the_position_of_a_variant_is_kept(self):
        self.assertEqual(self.vconsole("us,rs", ",latin", "grp:alt_shift_toggle"),
                         "KEYMAP=us\nXKBLAYOUT=us,rs\nXKBVARIANT=,latin\nXKBOPTIONS=grp:alt_shift_toggle\n")

    def test_nothing_strange_is_written(self):
        self.assertEqual(self.vconsole("us$(id)"), "KEYMAP=us\nXKBLAYOUT=old\n")


class TestFirstBootEnrolment(DeployHarness):
    """prepare_first_boot_enrolment / sb_enabled_live (26-secureboot-function)."""

    def stub(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o755)

    def run_prepare(self, sb_on, label=""):
        efivars = self.tmp / "efivars"
        efivars.mkdir(exist_ok=True)
        (efivars / "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c").write_bytes(
            b"\x06\x00\x00\x00" + (b"\x01" if sb_on else b"\x00"))
        calls = self.tmp / "calls"
        self.stub("mokutil", f'echo "mokutil $*" >> "{calls}"\n')
        self.stub("fatlabel", f'echo "fatlabel $*" >> "{calls}"\n')
        self.stub("blkid", f'echo "{label}"\n')
        self.stub("sync", "exit 0\n")
        self.write("etc/locale.conf", 'LANG="tr_TR.UTF-8"\n')
        rundir = self.tmp / "run"
        probe = ('if sb_enabled_live; then prepare_first_boot_enrolment /dev/fake1; '
                 'else log "probe: secure boot off"; fi\n')
        r = self.run_steps("26-secureboot-function", extra_steps={"80-probe": probe},
                           env={"MAZE_EFIVARS_DIR": str(efivars),
                                "MAZE_INSTALL_RUNDIR": str(rundir)})
        self.assertEqual(r.returncode, 0, self.out)
        text = calls.read_text() if calls.exists() else ""
        return text, rundir / "sb-enroll-notice"

    def test_secure_boot_on_removes_countdown_labels_esp_and_flags_notice(self):
        calls, flag = self.run_prepare(sb_on=True, label="")
        self.assertIn("mokutil --timeout -1", calls)
        self.assertIn("fatlabel /dev/fake1 MAZE_SYSTEM", calls)
        self.assertEqual(flag.read_text(), "lang=tr_TR.UTF-8\nlabel=MAZE_SYSTEM\n")

    def test_secure_boot_off_touches_nothing(self):
        calls, flag = self.run_prepare(sb_on=False)
        self.assertEqual(calls, "")
        self.assertFalse(flag.exists())
        self.assertIn("probe: secure boot off", self.out)

    def test_a_shared_esp_keeps_its_own_label(self):
        calls, _ = self.run_prepare(sb_on=True, label="SYSTEM")
        self.assertIn("mokutil --timeout -1", calls)
        self.assertNotIn("fatlabel", calls)


class TestEnrolNotice(unittest.TestCase):
    """usr/share/maze/install/sb-enroll-notice."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        for name in ("kdialog", "systemctl"):
            p = self.bin / name
            p.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.calls}"\n')
            p.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_notice(self, *args, guide=None):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                   MAZE_INSTALL_RUNDIR=str(self.tmp), DISPLAY=":0",
                   MAZE_ENROLL_GUIDE=str(guide or self.tmp / "no-guide"))
        return subprocess.run(["bash", str(INSTALL / "sb-enroll-notice"), *args],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_shown_once_in_the_install_language(self):
        (self.tmp / "sb-enroll-notice").write_text("lang=tr_TR.UTF-8\n")
        self.assertEqual(self.run_notice().returncode, 0)
        self.assertEqual(self.run_notice().returncode, 0)
        calls = self.calls.read_text()
        self.assertEqual(calls.count("kdialog"), 1)
        self.assertIn("Enroll key from disk", calls)
        self.assertIn("USB belleği çıkarın", calls)

    def guide_stub(self, rc):
        g = self.tmp / "guide"
        g.write_text(f'#!/bin/sh\necho "guide $*" >> "{self.calls}"\nexit {rc}\n')
        g.chmod(0o755)
        return g

    def test_guide_gets_label_and_reboot(self):
        (self.tmp / "sb-enroll-notice").write_text("lang=tr_TR.UTF-8\nlabel=MAZE_SYSTEM\n")
        r = self.run_notice("--reboot", guide=self.guide_stub(0))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls.read_text()
        self.assertIn("guide --label MAZE_SYSTEM --reboot", calls)
        self.assertNotIn("kdialog", calls)
        self.assertIn("systemctl -i reboot", calls)

    def test_guide_failing_falls_back_to_the_text_dialog(self):
        (self.tmp / "sb-enroll-notice").write_text("lang=en_US.UTF-8\nlabel=SYSTEM\n")
        r = self.run_notice(guide=self.guide_stub(1))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls.read_text()
        self.assertIn("--label SYSTEM", calls)
        self.assertIn("kdialog", calls)

    @unittest.skipUnless(shutil.which("python3") and subprocess.run(
        ["python3", "-c", "import PySide6"], capture_output=True).returncode == 0, "no PySide6")
    def test_guide_renders_every_page(self):
        out = self.tmp / "render"
        r = subprocess.run(["python3", str(INSTALL / "sb-enroll-guide.py"), "--lang", "tr_TR.UTF-8",
                            "--render", str(out)],
                           env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(list(out.glob("page-*.png"))), 9)

    def test_no_flag_no_dialog_but_still_reboots(self):
        r = self.run_notice("--reboot")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls.read_text()
        self.assertNotIn("kdialog", calls)
        self.assertIn("systemctl -i reboot", calls)


class TestInstallReport(DeployHarness):
    """The first-login notification about the installation summary."""

    def report(self, summary):
        self.assertEqual(self.run_steps("97-install-report").returncode, 0, self.out)
        script = self.target / "usr/local/lib/maze/install-report"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertIn("Exec=/usr/local/lib/maze/install-report",
                      self.read("etc/xdg/autostart/maze-install-report.desktop"))
        home = self.tmp / "home"
        home.mkdir(exist_ok=True)
        (self.tmp / "summary.txt").write_text(summary)
        calls = self.tmp / "notify.log"
        (self.bin / "notify-send").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> {calls}\n')
        (self.bin / "notify-send").chmod(0o755)
        env = dict(os.environ, HOME=str(home), LANG="en_US.UTF-8", MAZE_REPORT_DELAY="0",
                   MAZE_INSTALL_SUMMARY=str(self.tmp / "summary.txt"),
                   PATH=f"{self.bin}:{os.environ['PATH']}")
        for _ in range(2):      # the second login must stay quiet
            subprocess.run([str(script)], env=env, timeout=30, check=True)
        return calls.read_text() if calls.exists() else ""

    def test_warnings_are_reported_once(self):
        out = self.report("step ...\n\nWarnings (2):\n  - [85-services] x\n  - [94-aur] y\n")
        self.assertEqual(out.count("The installation finished with 2 warning(s)"), 1, out)

    def test_critical_problems_are_reported(self):
        out = self.report("CRITICAL — this installation is NOT safe to use as it is:\n  - x\n\nNo warnings.\n")
        self.assertIn("The installation finished with problems", out)
        self.assertIn("dialog-warning", out)

    def test_a_clean_install_says_nothing(self):
        self.assertEqual(self.report("step ...\n\nNo warnings.\n"), "")


class TestOptionsPage(DeployHarness):
    """The installer's Options page arrives as MAZE_OPTIONS (+ the security CSV)."""

    def services(self, options, security="all"):
        r = self.run_steps("85-services", security=security, env={"MAZE_OPTIONS": options})
        self.assertEqual(r.returncode, 0, self.out)
        return self.chroot_calls()

    def test_without_the_page_every_service_is_as_before(self):
        r = self.run_steps("85-services")
        self.assertEqual(r.returncode, 0, self.out)
        calls = self.chroot_calls()
        for unit in ("ollama", "tor", "cups", "bluetooth", "apparmor", "firewalld"):
            self.assertIn("systemctl enable " + unit, calls)
        self.assertIn("systemctl disable sshd", calls)

    def test_unticked_services_are_disabled_and_ticked_ones_enabled(self):
        calls = self.services("opt-tor opt-sshd")
        self.assertIn("systemctl enable tor", calls)
        self.assertIn("systemctl enable sshd", calls)
        for unit in ("ollama", "cups", "bluetooth"):
            self.assertIn("systemctl disable " + unit, calls)
            self.assertNotIn("systemctl enable " + unit, calls)

    def test_no_audit_log_means_no_sentinel_and_no_mirror_timer(self):
        self.run_steps("85-services", env={"MAZE_OPTIONS": "opt-page-seen"}, security="none")
        calls = self.chroot_calls()
        self.assertIn("systemctl disable maze-sentinel.service maze-sentinel-setup.service", calls)
        self.assertIn("systemctl disable reflector.timer", calls)
        self.log.write_text("")
        self.run_steps("85-services")
        calls = self.chroot_calls()
        self.assertIn("systemctl enable reflector.timer", calls)
        self.assertNotIn("systemctl disable maze-sentinel.service maze-sentinel-setup.service", calls)

    def test_unticked_security_features_are_disabled(self):
        calls = self.services("", security="apparmor")
        self.assertIn("systemctl enable apparmor", calls)
        for unit in ("firewalld", "auditd", "clamav-freshclam"):
            self.assertIn("systemctl disable " + unit, calls)

    def test_app_choice_reaches_the_aur_step(self):
        probe = 'log "AUR=${CURATED_AUR[*]} REMOVE=${MAZE_AUR_REMOVE[*]}"\n'
        self.run_steps(extra_steps={"50-probe": probe},
                       env={"MAZE_OPTIONS": "opt-app-onlyoffice-bin"})
        self.assertIn("AUR=paru onlyoffice-bin REMOVE=", self.out)
        self.assertNotIn("joplin", self.out)

    def test_onlyoffice_unticked_is_removed(self):
        probe = 'log "AUR=${CURATED_AUR[*]} REMOVE=${MAZE_AUR_REMOVE[*]}"\n'
        self.run_steps(extra_steps={"50-probe": probe}, env={"MAZE_OPTIONS": "opt-sshd"})
        self.assertIn("AUR=paru REMOVE=onlyoffice-bin", self.out)

    # --- NVIDIA proprietary driver (58-nvidia-driver) -----------------------

    def nvidia(self, options="opt-nvidia-driver", device="0x2504", kernels=("linux", "linux-lts")):
        pci = self.tmp / "pci"
        shutil.rmtree(pci, ignore_errors=True)
        d = pci / "0000:01:00.0"
        d.mkdir(parents=True)
        (d / "vendor").write_text("0x10de\n")
        (d / "class").write_text("0x030000\n")
        (d / "device").write_text(device + "\n")
        for i, base in enumerate(kernels):
            kver = f"7.0.{i}-arch1-1"
            self.write(f"usr/lib/modules/{kver}/pkgbase", base + "\n")
            self.write(f"usr/lib/modules/{kver}/vmlinuz", "k\n")
        env = {"MAZE_PCI_DEVICES": str(pci)}
        if options is not None:
            env["MAZE_OPTIONS"] = options
        r = self.run_steps("58-nvidia-driver", env=env)
        self.assertEqual(r.returncode, 0, self.out)
        return self.chroot_calls()

    def test_nvidia_driver_installs_the_prebuilt_module_for_each_kernel(self):
        calls = self.nvidia()
        self.assertIn("pacman -S --noconfirm --needed nvidia-open nvidia-open-lts nvidia-utils", calls)
        self.assertIn("pacman -S --noconfirm --needed lib32-nvidia-utils", calls)
        self.assertFalse(any(c.startswith("pacman -Rns") for c in calls), calls)
        # The keyring is set up before the first database refresh (real install:
        # "Public keyring not found" made every -Sy here fail).
        self.assertLess(calls.index("pacman-key --init"), calls.index("pacman -Sy --noconfirm"))
        self.assertLess(calls.index("pacman-key --populate"), calls.index("pacman -Sy --noconfirm"))

    def test_nvidia_driver_follows_a_single_lts_kernel(self):
        calls = self.nvidia(kernels=("linux-lts",))
        self.assertIn("pacman -S --noconfirm --needed nvidia-open-lts nvidia-utils", calls)

    def test_nvidia_driver_is_off_unless_ticked(self):
        for opts in ("opt-tor", None):
            calls = self.nvidia(options=opts)
            self.assertFalse(any("nvidia" in c for c in calls), (opts, calls))

    def test_nvidia_driver_refuses_a_pre_turing_gpu(self):
        calls = self.nvidia(device="0x1c82")          # GP107, Pascal
        self.assertFalse(any("nvidia" in c for c in calls), calls)
        self.assertIn("older than Turing", self.out)

    def test_nvidia_driver_skips_a_kernel_with_no_prebuilt_module(self):
        calls = self.nvidia(kernels=("linux", "linux-zen"))
        self.assertFalse(any("nvidia" in c for c in calls), calls)
        self.assertIn("maze-gpu-driver --nvidia", self.out)

    def test_nvidia_driver_is_removed_again_when_no_module_exists(self):
        self.cfg["installed"] = ["nvidia-open", "nvidia-utils"]
        self.cfg["rc"] = {"modinfo": 1}
        calls = self.nvidia(kernels=("linux",))
        self.assertIn("pacman -Rns --noconfirm nvidia-open nvidia-utils", calls)

    def test_nvidia_packages_are_configured_by_the_gpu_step(self):
        # nvidia-open-lts alone must be recognised as "the installer added it".
        self.write("etc/modprobe.d/.keep", "")
        self.cfg["installed"] = ["nvidia-open-lts"]
        r = self.run_steps("60-gpu-keyboard")
        self.assertEqual(r.returncode, 0, self.out)
        self.assertIn("blacklist nouveau", self.read("etc/modprobe.d/nvidia.conf"))

    # --- Default kernel (72-default-kernel) ----------------------------------

    def kernels(self):
        for kver, base in (("7.3.5-arch1-1", "linux"), ("6.18.65-1-lts", "linux-lts")):
            self.write(f"usr/lib/modules/{kver}/pkgbase", base + "\n")
            self.write(f"usr/lib/modules/{kver}/vmlinuz", "k\n")

    def test_lts_kernel_option_pins_linux_lts(self):
        self.kernels()
        r = self.run_steps("72-default-kernel", env={"MAZE_OPTIONS": "opt-kernel-lts"})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(self.read("etc/maze/kernel-default"), "linux-lts\n")

    def test_without_the_lts_option_nothing_is_pinned(self):
        self.kernels()
        for opts in ("opt-tor", None):
            env = {"MAZE_OPTIONS": opts} if opts is not None else {}
            env["MAZE_PCI_DEVICES"] = self.gpus("0x8086")
            r = self.run_steps("72-default-kernel", env=env)
            self.assertEqual(r.returncode, 0, self.out)
            self.assertFalse((self.target / "etc/maze/kernel-default").exists(), opts)

    def gpus(self, *vendors):
        pci = self.tmp / "pci-gpus"
        shutil.rmtree(pci, ignore_errors=True)
        for i, v in enumerate(vendors):
            d = pci / f"0000:0{i}:00.0"
            d.mkdir(parents=True)
            (d / "vendor").write_text(v + "\n")
            (d / "class").write_text("0x030000\n")
            (d / "device").write_text("0x2d05\n")
        # a non-display NVIDIA device (audio) must not count as a GPU
        d = pci / "0000:09:00.1"
        d.mkdir(parents=True)
        (d / "vendor").write_text("0x10de\n")
        (d / "class").write_text("0x040300\n")
        return str(pci)

    def test_nvidia_only_desktop_on_nouveau_defaults_to_lts(self):
        self.kernels()
        r = self.run_steps("72-default-kernel",
                           env={"MAZE_OPTIONS": "opt-tor", "MAZE_PCI_DEVICES": self.gpus("0x10de")})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertEqual(self.read("etc/maze/kernel-default"), "linux-lts\n")
        self.assertIn("NVIDIA is the only GPU", self.out)

    def test_nvidia_with_an_igpu_keeps_mainline(self):
        self.kernels()
        for other in ("0x8086", "0x1002"):            # Intel / AMD iGPU (or any second GPU)
            r = self.run_steps("72-default-kernel",
                               env={"MAZE_OPTIONS": "", "MAZE_PCI_DEVICES": self.gpus("0x10de", other)})
            self.assertEqual(r.returncode, 0, self.out)
            self.assertFalse((self.target / "etc/maze/kernel-default").exists(), other)

    def test_amd_or_intel_only_keeps_mainline(self):
        self.kernels()
        r = self.run_steps("72-default-kernel", env={"MAZE_PCI_DEVICES": self.gpus("0x1002")})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertFalse((self.target / "etc/maze/kernel-default").exists())

    def test_nvidia_only_with_the_proprietary_driver_keeps_mainline(self):
        # 60-gpu-keyboard sets NVIDIA_PARAMS when nvidia is installed; 72 reads it.
        self.kernels()
        self.write("etc/modprobe.d/.keep", "")
        self.cfg["installed"] = ["nvidia-open", "nvidia-open-lts", "nvidia-utils"]
        r = self.run_steps("60-gpu-keyboard", "72-default-kernel",
                           env={"MAZE_OPTIONS": "opt-nvidia-driver", "MAZE_PCI_DEVICES": self.gpus("0x10de")})
        self.assertEqual(r.returncode, 0, self.out)
        self.assertFalse((self.target / "etc/maze/kernel-default").exists(), self.out)

    def test_without_the_page_the_aur_list_is_as_before(self):
        self.run_steps(extra_steps={"50-probe": 'log "AUR=${CURATED_AUR[*]} REMOVE=${MAZE_AUR_REMOVE[*]:-}"\n'})
        self.assertIn("AUR=paru onlyoffice-bin REMOVE=\n", self.out + "\n")

    def vpn(self, options):
        r = self.run_steps(extra_steps={"50-probe": "install_vpn_apps\n"}, env={"MAZE_OPTIONS": options})
        self.assertEqual(r.returncode, 0, self.out)
        return self.chroot_calls()

    def test_no_vpn_is_installed_unless_ticked(self):
        calls = self.vpn("opt-tor")
        self.assertFalse(any("vpn" in c for c in calls), calls)
        self.assertIn("No VPN selected", self.out)

    def test_mullvad_installs_app_and_daemon_and_enables_the_service(self):
        calls = self.vpn("opt-vpn-mullvad")
        self.assertIn("pacman -S --noconfirm --needed mullvad-vpn mullvad-vpn-daemon", calls)
        self.assertIn("systemctl enable mullvad-daemon.service", calls)
        self.assertFalse(any("proton" in c for c in calls), calls)

    def test_proton_installs_the_gtk_app_only(self):
        calls = self.vpn("opt-vpn-proton")
        self.assertIn("pacman -S --noconfirm --needed proton-vpn-gtk-app", calls)
        self.assertFalse(any("mullvad" in c for c in calls), calls)

    def test_both_vpns_can_be_ticked(self):
        calls = self.vpn("opt-vpn-mullvad opt-vpn-proton")
        self.assertIn("pacman -S --noconfirm --needed mullvad-vpn mullvad-vpn-daemon proton-vpn-gtk-app", calls)

    def test_a_failed_vpn_install_is_only_a_warning(self):
        self.cfg["rc"] = {"pacman-S": 1}
        calls = self.vpn("opt-vpn-proton")
        self.assertIn("could not install the VPN apps", self.out)
        self.assertNotIn("systemctl enable mullvad-daemon.service", calls)

    def test_mirrors_are_left_alone_when_ranking_fails(self):
        self.write("etc/pacman.d/mirrorlist", "Server = https://old.example/$repo/os/$arch\n")
        self.cfg["installed"] = ["reflector"]
        probe = "pick_fastest_mirrors\n"
        self.run_steps(extra_steps={"50-probe": probe}, env={"MAZE_OPTIONS": "opt-reflector"})
        self.assertEqual(self.read("etc/pacman.d/mirrorlist"), "Server = https://old.example/$repo/os/$arch\n")
        self.assertIn("could not rank the mirrors", self.out)
        self.assertFalse((self.target / "etc/pacman.d/mirrorlist.maze-new").exists())

    def rank(self, mirrors):
        self.write("etc/pacman.d/mirrorlist", "Server = https://old.example/$repo/os/$arch\n")
        self.cfg["mirrors"] = mirrors
        r = self.run_steps(extra_steps={"50-probe": "pick_fastest_mirrors\n"},
                           env={"MAZE_OPTIONS": "opt-reflector"})
        self.assertEqual(r.returncode, 0, self.out)
        left = [f.name for f in (self.target / "etc/pacman.d").glob("mirrorlist.*")]
        self.assertEqual(left, [])
        return self.read("etc/pacman.d/mirrorlist").splitlines()

    def test_the_ten_quickest_mirrors_are_kept_in_order(self):
        mirrors = {f"m{i}.example": round(3 - i * 0.2, 1) for i in range(12)}
        mirrors["dead.example"] = None
        self.assertEqual(self.rank(mirrors),
                         [f"Server = https://m{i}.example/$repo/os/$arch" for i in range(11, 1, -1)])

    def test_mirrors_are_left_alone_when_hardly_any_answers(self):
        lines = self.rank({"a.example": 0.1, "b.example": 0.2, "c.example": None, "d.example": None})
        self.assertEqual(lines, ["Server = https://old.example/$repo/os/$arch"])
        self.assertIn("could not rank the mirrors", self.out)



class TestCalamaresSequence(unittest.TestCase):
    """What etc/calamares/settings.conf runs on the target, and in which order."""

    def test_the_chosen_language_is_written_to_the_target(self):
        text = (ROOT / "maze-installer/etc/calamares/settings.conf").read_text()
        steps = re.findall(r"^  - (\S+)", text[text.index("\n- exec:"):], re.M)
        # After the copy (which brings the live en_US files) and before
        # mazedeploy (80-locale-hosts-luks edits the locale.conf it writes).
        self.assertIn("localecfg", steps)
        self.assertLess(steps.index("unpackfs"), steps.index("localecfg"))
        self.assertLess(steps.index("localecfg"), steps.index("mazedeploy"))

    def test_a_failed_install_stays_mounted_and_keeps_its_log(self):
        d = ROOT / "maze-installer/etc/calamares/modules"
        self.assertRegex((d / "umount.conf").read_text(), r"(?m)^emergency: false$")
        self.assertRegex((d / "preservefiles.conf").read_text(), r"(?m)^emergency: true$")

    def test_system_account_names_are_refused(self):
        text = (ROOT / "maze-installer/etc/calamares/modules/users.conf").read_text()
        names = set(re.search(r"forbidden_names: \[(.*?)\]", text, re.S).group(1).replace(",", " ").split())
        self.assertNotIn("maze", names)
        self.assertLessEqual({"git", "games", "mail", "tor", "cups", "video", "users", "ghost", "qlam"}, names)

    def test_the_chosen_keyboard_applies_while_passwords_are_typed(self):
        conf = (ROOT / "maze-installer/etc/calamares/modules/keyboard.conf").read_text()
        self.assertRegex(conf, r"(?m)^useLocale1: true$")


if __name__ == "__main__":
    unittest.main()
