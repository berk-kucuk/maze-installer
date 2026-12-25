#!/usr/bin/python3
"""Maze Linux — mask password hashes in Calamares' session log.

Calamares' `users` module logs the commands it runs, including
`usermod -p <hash> <user>`. Users attach that log to bug reports, and a hash can
be attacked offline.

Calamares keeps the log open (in append mode) while this runs, so the hash is
overwritten in place with the same number of bytes: replacing the file would
leave Calamares writing to the old one.

Usage: calamares-mask-log.py [LOG]     (default: ~/.cache/calamares/session.log)
"""
import os
import re
import sys

# "usermod" "-p" "$y$j9T$..." "user"  — a locked account ("!") is not a secret.
HASH = re.compile(rb'"-p",? "(\$[^"\n]+)"')


def mask(path):
    count = 0
    with open(path, "r+b") as log:
        for m in HASH.finditer(log.read()):
            log.seek(m.start(1))
            log.write(b"*" * (m.end(1) - m.start(1)))
            count += 1
    return count


def main():
    # Not $HOME: it may still be the live user's under pkexec.
    home = os.path.expanduser(f"~{'root' if os.geteuid() == 0 else ''}")
    path = sys.argv[1] if len(sys.argv) > 1 else f"{home}/.cache/calamares/session.log"
    try:
        print(f"calamares-mask-log: {mask(path)} password hash(es) masked")
    except OSError as e:
        print(f"calamares-mask-log: {path}: {e.strerror}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
