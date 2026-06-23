"""Local build helper: builds the portable and/or installer-mode binaries.

Usage:
    uv run python packaging/build.py            # both modes
    uv run python packaging/build.py portable   # one mode
    uv run python packaging/build.py installer

Outputs:
    dist_portable/ShotSync(.exe|.app)   -> data stored next to the binary (app/)
    dist_installer/ShotSync(.exe|.app)  -> data stored in the per-user profile
"""
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = os.path.join(REPO_ROOT, "packaging", "shotsync.spec")


def build(mode):
    env = dict(os.environ, SHOTSYNC_BUILD_MODE=mode)
    distpath = os.path.join(REPO_ROOT, f"dist_{mode}")
    workpath = os.path.join(REPO_ROOT, f"build_{mode}")
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm",
        "--distpath", distpath, "--workpath", workpath, SPEC,
    ]
    print(f"==> building {mode}: {' '.join(cmd)}")
    subprocess.run(cmd, check=True, cwd=REPO_ROOT, env=env)


def main():
    # Make sure icons exist before bundling.
    subprocess.run([sys.executable, os.path.join(REPO_ROOT, "packaging", "make_icons.py")],
                   check=True, cwd=REPO_ROOT)
    modes = sys.argv[1:] or ["portable", "installer"]
    for mode in modes:
        if mode not in ("portable", "installer"):
            raise SystemExit(f"unknown mode: {mode}")
        build(mode)
    print("done")


if __name__ == "__main__":
    main()
