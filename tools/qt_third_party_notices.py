#!/usr/bin/env python3
"""Writes stitchcut/licenses/Qt-third-party.txt from the official Qt source archives.

    python -I tools/qt_third_party_notices.py ARCHIVE.tar.xz [ARCHIVE.tar.xz ...]

Qt keeps the code of other authors that its libraries contain in folders with a
qt_attribution.json (name, version, license, copyright) and the license texts in LICENSES/.
This script copies them out of the archives whose libraries are in the release folder
(qtbase, qtsvg, qttranslations, pyside-setup), word for word.  It reads the
archives and writes nothing but the notices file: nothing is unpacked to disk and nothing from
the archives is run.  Entries that Qt marks as used only for tests, examples, the build or other
systems are kept too: naming more than is used is harmless, naming less is not.

Each license text is written once, at the end, and every entry names the texts that belong to it.
The script stops when an entry has no license text at all.
"""

from __future__ import annotations

import json
import posixpath
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = REPO_ROOT / "stitchcut" / "licenses" / "Qt-third-party.txt"
SEPARATOR = "=" * 78


class NoticeError(Exception):
    """An attribution entry that cannot be written correctly."""


def _entries(attribution: object) -> list[dict]:
    return attribution if isinstance(attribution, list) else [attribution]


def license_ids(expression: str) -> list[str]:
    """The license ids of an SPDX expression such as ``(FTL OR GPL-2.0-only) WITH x AND y``."""
    return [part for part in re.split(r"[()\s]+", expression or "") if part and part not in ("OR", "AND", "WITH")]


def _text(value: object) -> str:
    if isinstance(value, list):
        return "\n".join(str(v) for v in value)
    return str(value or "")


def collect(archives: list[Path]) -> str:
    texts: dict[str, int] = {}      # license text -> its number
    text_names: dict[int, str] = {}  # number -> where the text came from
    blocks: list[str] = []
    missing: list[str] = []

    def number_of(text: str, name: str) -> int:
        text = text.replace("\r\n", "\n").rstrip() + "\n"
        if text not in texts:
            texts[text] = len(texts) + 1
            text_names[texts[text]] = name
        return texts[text]

    for archive in archives:
        with tarfile.open(archive, "r:xz") as tar:
            members = {m.name: m for m in tar.getmembers() if m.isfile()}
            licenses = {PurePosixPath(n).stem: n for n in members
                        if len(PurePosixPath(n).parts) == 3 and PurePosixPath(n).parts[1] == "LICENSES"}

            def read(name: str) -> str:
                return tar.extractfile(members[name]).read().decode("utf-8", errors="replace")

            for path in sorted(n for n in members if PurePosixPath(n).name == "qt_attribution.json"):
                inner = "/".join(PurePosixPath(path).parts[1:])
                data = json.loads(read(path), strict=False)  # some files hold raw tabs in strings
                for entry in _entries(data):
                    numbers: list[int] = []
                    for license_id in license_ids(_text(entry.get("LicenseId"))):
                        if license_id in licenses:
                            numbers.append(number_of(read(licenses[license_id]), f"{archive.name}: {'/'.join(PurePosixPath(licenses[license_id]).parts[1:])}"))
                    for name in [entry.get("LicenseFile")] + list(entry.get("LicenseFiles") or []):
                        if name:
                            candidate = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
                            if candidate not in members:
                                raise NoticeError(f"{archive.name}: {inner} names {name}, which is not in the archive")
                            numbers.append(number_of(read(candidate), f"{archive.name}: {'/'.join(PurePosixPath(candidate).parts[1:])}"))
                    title = f"{entry.get('Name', '?')} {_text(entry.get('Version'))}".strip()
                    if not numbers:
                        missing.append(f"{archive.name}: {inner}: {title} ({_text(entry.get('LicenseId'))})")
                    blocks.append("\n".join([
                        SEPARATOR,
                        title,
                        f"Qt source archive: {archive.name}; file: {inner}",
                        f"Used in Qt: {_text(entry.get('QtUsage'))}",
                        f"License: {_text(entry.get('License'))} ({_text(entry.get('LicenseId'))})",
                        f"License texts: {', '.join(f'[{n}]' for n in dict.fromkeys(numbers))}",
                        "",
                        _text(entry.get("Copyright")).strip(),
                        "",
                    ]))
    if missing:
        raise NoticeError("entries without a license text:\n  " + "\n  ".join(missing))
    head = (
        "Third-party code in the Qt and PySide6 libraries of the StitchCut release folder\n\n"
        "Copied by tools/qt_third_party_notices.py, word for word, from the qt_attribution.json files and\n"
        "the license files of the official Qt source archives: " + ", ".join(a.name for a in archives) + ".\n"
        "Entries that Qt marks as used only for its tests, examples, build or other systems are included as well.\n"
        "Each entry names its license texts by number; the texts follow the entries, each one once.\n\n"
    )
    tail = [SEPARATOR, "LICENSE TEXTS", ""]
    for text, n in texts.items():
        tail += [SEPARATOR, f"[{n}] {text_names[n]}", "", text]
    return head + "\n".join(blocks) + "\n" + "\n".join(tail)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    try:
        notices = collect([Path(a) for a in argv])
    except NoticeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    OUT_FILE.write_text(notices, encoding="utf-8", newline="\n")
    print(f"Wrote {OUT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
