#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["ruff"]
# ///
"""
Upgrade the vendored copy of BWIPP, by:

1. Downloading a release from GitHub, the latest by default.
2. Regenerating the barcode types in src/treepoem/data.py.
3. Adding a note to CHANGELOG.rst, listing any added or removed barcode types,
   under an "Unreleased" section that is created if necessary.
4. Committing to a new branch, pushing it, and opening a pull request.

Requires an authenticated GitHub CLI (gh). Run with:

    ./download_bwipp.py [version]
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import urllib.request
import zipfile
from collections.abc import Sequence
from pathlib import Path

BWIPP_REPO = "bwipp/postscriptbarcode"

BASE_DIR = Path(__file__).resolve().parent
BWIPP_DIR = BASE_DIR / "src" / "treepoem" / "postscriptbarcode"
BWIPP_PATH = BWIPP_DIR / "barcode.ps"
BARCODE_TYPES_PATH = BASE_DIR / "src" / "treepoem" / "data.py"
CHANGELOG_PATH = BASE_DIR / "CHANGELOG.rst"

EXCLUDED_FILES = {"barcode_with_sample.ps"}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "version",
        nargs="?",
        help="BWIPP version to download, defaulting to the latest release.",
    )
    args = parser.parse_args(argv)
    version: str = args.version or get_latest_version()

    # Compare with the last commit so that reruns see the same changes.
    old_bwipp = run_output(
        "git", "show", f"HEAD:{BWIPP_PATH.relative_to(BASE_DIR).as_posix()}"
    )
    if f"- Version {version}\n" in old_bwipp:
        print(f"BWIPP is already at {version}.")
        return 0

    print(f"Downloading BWIPP {version}")
    download_bwipp(version)

    print(f"Writing {BARCODE_TYPES_PATH.relative_to(BASE_DIR)}")
    old_types = parse_barcode_types(old_bwipp)
    new_types = parse_barcode_types(BWIPP_PATH.read_text(encoding="utf-8"))
    write_barcode_types(new_types)

    print(f"Updating {CHANGELOG_PATH.relative_to(BASE_DIR)}")
    update_changelog(
        version,
        added=sorted(new_types.keys() - old_types.keys()),
        removed=sorted(old_types.keys() - new_types.keys()),
    )

    print("Creating pull request")
    create_pull_request(version)

    return 0


def run(*args: str) -> None:
    subprocess.run(args, check=True, cwd=BASE_DIR)


def run_output(*args: str) -> str:
    return subprocess.run(
        args,
        check=True,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    ).stdout


def get_latest_version() -> str:
    return run_output(
        "gh",
        "release",
        "view",
        "--repo",
        BWIPP_REPO,
        "--json",
        "tagName",
        "--jq",
        ".tagName",
    ).strip()


def download_bwipp(version: str) -> None:
    url = f"https://github.com/{BWIPP_REPO}/releases/download/{version}/postscriptbarcode-monolithic-package-{version}.zip"
    with urllib.request.urlopen(url) as response:
        content = response.read()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        for name in archive.namelist():
            if name in EXCLUDED_FILES:
                continue
            path = Path(archive.extract(name, BWIPP_DIR))
            if path.is_file():
                # Match the pre-commit whitespace hooks, which would otherwise
                # modify the files and abort the commit.
                lines = [line.rstrip() for line in path.read_bytes().splitlines()]
                path.write_bytes(b"\n".join(lines).rstrip(b"\n") + b"\n")


def parse_barcode_types(bwipp: str) -> dict[str, str]:
    barcode_types: dict[str, str] = {}
    type_code: str | None = None
    description: str | None = None
    for line in bwipp.splitlines():
        if line.startswith("% --BEGIN ENCODER ") and line.endswith("--"):
            type_code = line.removeprefix("% --BEGIN ENCODER ").removesuffix("--")
        elif line.startswith("% --DESC: "):
            description = line.removeprefix("% --DESC: ").strip()
        elif line.startswith("% --END ENCODER ") and line.endswith("--"):
            assert type_code is not None
            assert description is not None
            barcode_types[type_code] = description
            type_code = description = None
    return dict(sorted(barcode_types.items()))


def write_barcode_types(barcode_types: dict[str, str]) -> None:
    lines = [
        "from __future__ import annotations",
        "",
        "",
        "class BarcodeType:",
        "    def __init__(self, type_code: str, description: str) -> None:",
        "        self.type_code = type_code",
        "        self.description = description",
        "",
        "",
        "# All supported barcode types, extracted from barcode.ps",
        "barcode_types: dict[str, BarcodeType] = {",
        *(
            f"    {type_code!r}: BarcodeType({type_code!r}, {description!r}),"
            for type_code, description in barcode_types.items()
        ),
        "}",
        "",
    ]
    BARCODE_TYPES_PATH.write_text("\n".join(lines), encoding="utf-8")
    run(sys.executable, "-m", "ruff", "format", str(BARCODE_TYPES_PATH))


def update_changelog(version: str, added: list[str], removed: list[str]) -> None:
    content = CHANGELOG_PATH.read_text(encoding="utf-8")

    first_line = f"* Upgrade vendored BWIPP to its {version} release.\n"
    if first_line in content:
        return

    entry = first_line
    for verb, type_codes in (("adds", added), ("removes", removed)):
        if type_codes:
            count = len(type_codes)
            noun = "barcode type" if count == 1 else "barcode types"
            names = ", ".join(f"``{type_code}``" for type_code in type_codes)
            entry += f"  This version {verb} {count} {noun}: {names}.\n"
    entry += "  You can read its changelog in the `treepoem repo <https://github.com/adamchainz/treepoem/blob/main/src/treepoem/postscriptbarcode/CHANGES>`__.\n\n"

    if not re.search(r"^(Pending|Unreleased)\n-+\n", content, re.MULTILINE):
        entry = f"Unreleased\n----------\n\n{entry}"

    latest_release = re.search(
        r"^\d+\.\d+\.\d+ \(\d{4}-\d{2}-\d{2}\)\n-+\n", content, re.MULTILINE
    )
    assert latest_release is not None
    pos = latest_release.start()
    CHANGELOG_PATH.write_text(content[:pos] + entry + content[pos:], encoding="utf-8")


def create_pull_request(version: str) -> None:
    branch = f"bwipp_{version}"
    title = f"Upgrade BWIPP to {version}"
    paths = [
        str(path.relative_to(BASE_DIR))
        for path in (BWIPP_DIR, BARCODE_TYPES_PATH, CHANGELOG_PATH)
    ]
    run("git", "switch", "--create", branch)
    run("git", "add", "--", *paths)
    run("git", "commit", "--message", title, "--", *paths)
    run("git", "push", "--set-upstream", "origin", branch)
    run("gh", "pr", "create", "--title", title, "--body", "")


if __name__ == "__main__":
    raise SystemExit(main())
