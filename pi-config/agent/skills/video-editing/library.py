"""Resolve a pinned reference pack outside agent discovery. Never run upstream code."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

SOURCES = json.loads(Path(__file__).with_name("sources.json").read_text())
ROOT = Path.home() / ".local/share/megai-video/packs"
SUFFIXES = {".md", ".txt", ".py", ".sh", ".json", ".js", ".mjs", ".cjs", ".css", ".html",
            ".tsx", ".ts", ".png", ".jpg", ".gitignore", ".gitkeep"}


def git(directory, *args):
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
                                    *args], cwd=directory, timeout=110)


def pack(name, install):
    spec = SOURCES[name]
    pin = spec["commit"]
    selection = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
    dest = ROOT / f"{name}-{pin[:12]}-{selection}"
    if not dest.exists():
        if not install:
            raise SystemExit(f"Not cached. Run library.py --install {name}")
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
            tmp = Path(scratch)
            git(tmp, "clone", "-q", "--no-checkout", "--filter=blob:none", "--depth=1",
                "--revision=" + pin, f"https://github.com/{spec['repo']}.git", "pack")
            work = tmp / "pack"
            if git(work, "rev-parse", "HEAD").decode().strip() != pin:
                raise SystemExit(f"{name}: unexpected commit")
            # Check the tree before materialising any blobs. No audio, movies or submodules.
            paths = spec["paths"]
            for entry in git(work, "ls-tree", "-rz", "HEAD", "--", *paths).split(b"\0"):
                if not entry:
                    continue
                info, path = entry.decode().split("\t", 1)
                if name == "video-shotcraft" and path == "workbench/demosrc":
                    continue  # the one relative symlink is checked below
                if (info.split()[0] not in {"100644", "100755"} or
                        (Path(path).suffix or Path(path).name) not in SUFFIXES | {"LICENSE"}):
                    raise SystemExit(f"{name}: unexpected file: {path}")
            # Populate a sparse index in one pass: path-by-path restore can trigger
            # one network round trip per missing blob in a partial clone.
            git(work, "sparse-checkout", "set", "--no-cone", *("/" + path for path in paths))
            git(work, "read-tree", "-mu", "HEAD")
            if name == "video-shotcraft" and (work / "workbench/demosrc").resolve() != work / "demos":
                raise SystemExit("Invalid Shotcraft demo link")
            if not all((work / path).exists() for path in paths):
                raise SystemExit(f"{name}: missing required path in upstream tree")
            (work / ".git").rename(tmp / "metadata")
            work.rename(dest)
    if not all((dest / path).exists() for path in spec["paths"]):
        raise SystemExit(f"Incomplete pack: {dest}. Move it aside before reinstalling.")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="fetch missing packs from GitHub")
    parser.add_argument("name", choices=[*SOURCES, "all"])
    opts = parser.parse_args()
    try:
        for key in SOURCES if opts.name == "all" else [opts.name]:
            print(pack(key, opts.install))
    except (OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Cannot load {key}: {exc}\n")
