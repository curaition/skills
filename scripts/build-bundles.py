#!/usr/bin/env python3
"""Build installable .zip bundles from the skills in this repo.

Claude uploads one skill per .zip, and the zip must contain the skill FOLDER at
its root. A packaged skill therefore has no siblings — which is a problem for
the shared voice guide in `skills/_voice/`, since in the repo the chain skills
reach it as `../_voice/`.

So this script copies `_voice/` INTO each chain skill's bundle. The repo keeps
one canonical copy; the distributable carries a copy per bundle. Single source,
built distribution — edit `skills/_voice/`, rebuild, and every bundle updates.
The skills themselves check `_voice/` inside first, then `../_voice/` beside, so
the same SKILL.md works in both layouts.

The Gymshark skills share `_shared/` the same way. Its one canonical copy lives
in `gymshark-partner-pulse/_shared/`; this script copies it into the
`gymshark-market-pulse` bundle too, which reads `_shared/gymshark-config.md` but
has no copy of its own (CUR-2941).

Every bundle is checked before it is zipped: each `_shared/…`, `references/…`
or `_voice/…` file a skill's markdown names in backticks must be inside the
bundle. A bundle that names a file it does not ship fails the build.

Usage:
    python3 scripts/build-bundles.py            # build everything into dist/
    python3 scripts/build-bundles.py --check    # verify only, build nothing
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILLS = REPO / "skills"
DIST = REPO / "dist"

# Skills that resolve the shared voice guide. Everything else ships as-is:
# the Gymshark skills and digest carry their own client/product voice by design.
VOICE_CONSUMERS = {
    "cultural-scout",
    "daily-drop",
    "click-bait-scout",
    "user-needs-classifier",
    "story-packager",
    "linkedin-writer",
    "substack-writer",
}

# Folders a skill's bundle carries from elsewhere in the repo:
# skill -> [(source folder, folder name inside the bundle)].
BORROWED = {
    "gymshark-market-pulse": [
        (SKILLS / "gymshark-partner-pulse" / "_shared", "_shared"),
    ],
}

# Directories under skills/ that are shared resources, not skills.
NOT_A_SKILL = {"_voice"}

# A bundled file a skill's markdown names, e.g. `_shared/gymshark-config.md`
# or `../_shared/embed-protocol.md`. Folder mentions (trailing /) are skipped.
# Names used as examples, not files a bundle ships (_voice/README.md shows how
# to add a guide called acme-house).
EXAMPLE_REFS = {"_voice/acme-house.md"}
FILE_REF = re.compile(r"`((?:\.\./)*(?:_shared|_voice|references)/[\w./-]*\.\w+)`")

EXCLUDE = {".DS_Store", "__pycache__", ".pytest_cache"}


def skill_dirs() -> list[Path]:
    return sorted(
        d
        for d in SKILLS.iterdir()
        if d.is_dir() and d.name not in NOT_A_SKILL and not d.name.startswith(".")
    )


def check() -> list[str]:
    """Return a list of problems. Empty list means the tree is publishable."""
    problems = []
    voice = SKILLS / "_voice"

    if not (voice / "curaition-tone-of-voice.md").is_file():
        problems.append("skills/_voice/curaition-tone-of-voice.md is missing")

    for d in skill_dirs():
        if not (d / "SKILL.md").is_file():
            problems.append(f"{d.name}/ has no SKILL.md — Claude will reject the zip")
            continue
        head = (d / "SKILL.md").read_text(encoding="utf-8").lstrip()
        if not head.startswith("---"):
            problems.append(f"{d.name}/SKILL.md does not start with YAML frontmatter")
        elif f"name: {d.name}" not in head.split("---")[1]:
            problems.append(
                f"{d.name}/SKILL.md frontmatter name does not match its folder name"
            )
    return problems


def stage(src: Path, staged: Path) -> bool:
    """Lay out one skill's bundle in `staged`. Returns whether voice was folded in."""
    if staged.exists():
        shutil.rmtree(staged)
    staged.parent.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(*EXCLUDE)
    shutil.copytree(src, staged, ignore=ignore)

    bundled_voice = src.name in VOICE_CONSUMERS
    if bundled_voice:
        shutil.copytree(SKILLS / "_voice", staged / "_voice", ignore=ignore)
    for folder, name in BORROWED.get(src.name, []):
        shutil.copytree(folder, staged / name, ignore=ignore, dirs_exist_ok=True)
    return bundled_voice


def missing_refs(staged: Path) -> list[str]:
    """Files the bundle's markdown names that the bundle does not contain.

    A reference counts as shipped if it resolves from the naming file's folder
    or from the bundle root, with any leading ../ dropped (skills write these
    paths loosely, and `../_voice/` is the in-repo fallback for `_voice/`).
    """
    missing = []
    for md in sorted(staged.rglob("*.md")):
        for ref in sorted(set(FILE_REF.findall(md.read_text(encoding="utf-8")))):
            bare = re.sub(r"^(\.\./)+", "", ref)
            if bare in EXAMPLE_REFS:
                continue
            if not any(
                p.is_file() for p in (md.parent / ref, staged / bare, md.parent / bare)
            ):
                missing.append(f"{md.relative_to(staged.parent)} names `{ref}`")
    return missing


def bundle_problems() -> list[str]:
    """Stage every bundle in a temp folder and list files they name but lack."""
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        for d in skill_dirs():
            staged = Path(tmp) / d.name
            stage(d, staged)
            problems += [f"not in the bundle: {m}" for m in missing_refs(staged)]
    return problems


def build_one(src: Path, out: Path) -> tuple[int, bool]:
    """Zip one skill. Returns (file count, whether the voice guide was folded in)."""
    staged = DIST / "_staging" / src.name
    bundled_voice = stage(src, staged)

    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(staged.rglob("*")):
            if f.is_file():
                # arcname keeps the skill folder as the zip root, as Claude requires.
                z.write(f, Path(src.name) / f.relative_to(staged))
                count += 1
    shutil.rmtree(staged)
    return count, bundled_voice


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="verify only, build nothing")
    args = ap.parse_args()

    problems = check()
    if not problems:
        problems = bundle_problems()
    if problems:
        print("FAILED — fix these before building:\n")
        for p in problems:
            print(f"  · {p}")
        return 1

    if args.check:
        print(f"OK — {len(skill_dirs())} skills are publishable.")
        return 0

    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()

    print(f"Building into {DIST.relative_to(REPO)}/\n")
    for d in skill_dirs():
        out = DIST / f"{d.name}.zip"
        count, voiced = build_one(d, out)
        size = out.stat().st_size / 1024
        tag = "  + voice guide" if voiced else ""
        print(f"  {d.name:<26} {count:>3} files  {size:>7.1f} KB{tag}")

    staging = DIST / "_staging"
    if staging.exists():
        shutil.rmtree(staging)

    print(f"\n{len(skill_dirs())} bundles ready. Upload these .zip files to Claude.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
