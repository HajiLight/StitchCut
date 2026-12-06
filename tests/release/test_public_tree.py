"""The files of the repository are fit for a public repository.

The public repository starts with one commit of these files (git ls-files).  None of them may carry
the private e-mail address of the commit author, a path with the name of the Windows user, the name
of the computer, a token or a private key, and none may be a build, a release, an archive, a
recording, a test result or a private note.  .gitignore keeps the files that the tools and the tests
make out of a new commit in a clone, where .git/info/exclude of this computer does not exist.

Each check is a function of the list of files, tried here also on a list made to fail it.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# Never in the public tree.  Patterns of the whole path (fnmatch, "/" between folders).
FORBIDDEN = {
    "dist/*": "the PyInstaller output",
    "build/*": "the PyInstaller work folder",
    "release/*": "releases made by tools/build_release.py",
    "*.zip": "an archive", "*.7z": "an archive", "*.rar": "an archive", "*.tar": "an archive",
    "*.tar.*": "an archive", "*.tgz": "an archive", "*.whl": "a built wheel", "*.exe": "a program",
    "*.wav": "a recording", "*.mp3": "a recording", "*.flac": "a recording", "*.ogg": "a recording",
    "*.opus": "a recording", "*.m4a": "a recording", "*.aac": "a recording", "*.wma": "a recording",
    "*.aif*": "a recording", "*.mp4": "a recording", "*.mkv": "a recording", "*.mov": "a recording",
    "*.avi": "a recording", "*.webm": "a recording",
    "test_wynik.txt": "the result of tools/run_tests.py",
    "plan.txt": "a private note", "SPECIFICATION.md": "a private note",
    "REDTEAM_RAPORT*.md": "a private report", "LISTA_DO_WYDANIA.md": "the private release list",
    ".coverage*": "coverage data", "*.reg": "a registry export", "*.log": "a log",
    ".claude/*": "local files of Claude Code (settings, work folders of its sessions)",
}
# Made by the tools and the tests in the folder of a clone; .gitignore must keep them out.
MADE_IN_A_CLONE = ["test_wynik.txt", "dist/StitchCut/StitchCut.exe", "build/StitchCut/x.toc",
                   "release/StitchCut-0.1.0-abc1234-2026-11-26/SHA256SUMS.txt", ".coverage",
                   ".coverage.host.1.2", "stitchcut.egg-info/PKG-INFO", ".venv/pyvenv.cfg",
                   "stitchcut/__pycache__/main.cpython-311.pyc", ".pytest_cache/README.md",
                   ".claude/settings.local.json", ".claude/worktrees/agent-1/README.md"]

# Texts of other projects' licenses name their authors by e-mail.
LICENSE_TEXTS = "stitchcut/licenses/*"
ALLOWED_ADDRESS = re.compile(r"@example\.(?:invalid|com|org)$|^noreply@|@users\.noreply\.github\.com$", re.I)
ADDRESS = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
SECRET = re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}"
                    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[baprs]-[A-Za-z0-9-]{10,}")
# A user folder with a real name; the placeholder of CONTRIBUTING.md is allowed.
USER_FOLDER = re.compile(rb"[A-Za-z]:[\\/]+Users[\\/]+(?!YourName\b|Public\b|Default\b)[^\\/\s\"'`<>|*?]+", re.I)


def tracked_files(root: Path = REPO_ROOT) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [name for name in out.decode("utf-8").split("\0") if name]


def forbidden_files(paths: list[str]) -> list[str]:
    found = []
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        for pattern, why in FORBIDDEN.items():
            if fnmatch.fnmatch(path.lower(), pattern.lower()) or fnmatch.fnmatch(name.lower(), pattern.lower()):
                found.append(f"{path}: {why}")
                break
    return found


def _variants(text: str) -> list[bytes]:
    """The text as a file may hold it: UTF-8 and UTF-16 LE (Windows resources), any letter case."""
    return [text.lower().encode("utf-8"), text.lower().encode("utf-16-le")]


def private_data(root: Path, paths: list[str], private_texts: list[str]) -> list[str]:
    """Every place where a file holds a private text, an e-mail address, a user folder or a secret."""
    found = []
    needles = [(text, variant) for text in private_texts if len(text) >= 4 for variant in _variants(text)]
    for path in paths:
        data = (root / path).read_bytes()
        lowered = data.lower()
        for text, variant in needles:
            if variant in lowered:
                found.append(f"{path}: holds a private text ({len(text)} characters)")
        if not fnmatch.fnmatch(path, LICENSE_TEXTS):
            for match in ADDRESS.finditer(data):
                address = match.group().decode("ascii", "replace")
                if not ALLOWED_ADDRESS.search(address):
                    found.append(f"{path}: e-mail address {address}")
        for match in USER_FOLDER.finditer(data):
            found.append(f"{path}: user folder {match.group().decode('utf-8', 'replace')}")
        if SECRET.search(data):
            found.append(f"{path}: looks like a token or a private key")
    return found


def not_ignored(gitignore: str, paths: list[str], work: Path) -> list[str]:
    """The paths that a clone with only this .gitignore would offer to commit."""
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(work)], check=True, capture_output=True)
    (work / ".gitignore").write_text(gitignore, encoding="utf-8")
    for path in paths:
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_bytes(b"x")
    out = subprocess.run(["git", "-c", "core.excludesFile=", "ls-files", "--others", "--exclude-standard", "-z"], cwd=work,
                         capture_output=True, check=True).stdout.decode("utf-8")
    return sorted(name for name in out.split("\0") if name and name != ".gitignore")


PRIVATE_TEXTS_VARIABLE = "STITCHCUT_PRIVATE_TEXTS"


def private_texts_of_this_computer(root: Path = REPO_ROOT) -> list[str]:
    """The e-mail of git config unless it is a no-reply address, the user and the computer.

    More private texts for one check, e.g. the e-mail of the GitHub account, which no file of the
    repository may hold: STITCHCUT_PRIVATE_TEXTS="one;two" python -m pytest tests/release/test_public_tree.py
    """
    texts = [text.strip() for text in os.environ.get(PRIVATE_TEXTS_VARIABLE, "").split(";") if text.strip()]
    email = subprocess.run(["git", "config", "user.email"], cwd=root, capture_output=True, text=True).stdout.strip()
    if email and not ALLOWED_ADDRESS.search(email):
        texts.append(email)
    for variable in ("COMPUTERNAME",):
        if os.environ.get(variable):
            texts.append(os.environ[variable])
    user = os.environ.get("USERNAME", "")
    if user:
        # The name alone is often a common word ("Admin"); as a path it is private.
        texts += [f"Users\\{user}\\", f"Users/{user}/", f"Users\\\\{user}\\\\"]
    return texts


# --- the real tree -------------------------------------------------------------------------------

def test_no_tracked_file_is_a_build_an_archive_a_recording_or_a_private_note():
    assert forbidden_files(tracked_files()) == []


def test_no_tracked_file_holds_private_data():
    assert private_data(REPO_ROOT, tracked_files(), private_texts_of_this_computer()) == []


def test_gitignore_keeps_out_what_the_tools_and_tests_make(tmp_path):
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert not_ignored(gitignore, MADE_IN_A_CLONE, tmp_path / "clone") == []


# --- each check finds what it is for --------------------------------------------------------------

@pytest.mark.parametrize("path", ["dist/StitchCut/StitchCut.exe", "release/a/SHA256SUMS.txt", "build/x.toc",
                                  "docs/old.zip", "tests/sample.WAV", "test_wynik.txt", "plan.txt",
                                  "SPECIFICATION.md", "REDTEAM_RAPORT_3.md", "LISTA_DO_WYDANIA.md",
                                  "notes/kopia.reg", ".claude/settings.local.json"])
def test_a_forbidden_file_is_found(path):
    assert forbidden_files(["README.md", path]) != []


def test_allowed_files_are_not_forbidden():
    assert forbidden_files(["README.md", "docs/USER_GUIDE.pl.md", "stitchcut/resources/stitchcut.ico",
                            "stitchcut/i18n/stitchcut_pl.qm", "tests/media_files.py",
                            "docs/images/merge.png", "docs/images/merge-demo.gif"]) == []


# The examples are put together from pieces: this file is tracked, and checked like any other.
AT, USERS, DASHES = "@", "Users", "-" * 5


@pytest.mark.parametrize("content", [
    "Author: someone.private" + AT + "gmail.com\n",
    "path = r'C:\\" + USERS + "\\Jan\\Music\\a.wav'\n",
    "C:/" + USERS + "/jan.kowalski/AppData\n",
    "token = 'ghp_" + "a" * 36 + "'\n",
    DASHES + "BEGIN OPENSSH PRIVATE " + "KEY" + DASHES + "\n",
])
def test_private_data_is_found(tmp_path, content):
    (tmp_path / "a.py").write_text(content, encoding="utf-8")
    assert private_data(tmp_path, ["a.py"], []) != []


def test_the_private_texts_are_found_also_in_utf16_and_any_case(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"\0\1" + "PC-OF-JAN".encode("utf-16-le") + b"\0")
    (tmp_path / "b.txt").write_text("built on pc-of-jan", encoding="utf-8")
    assert len(private_data(tmp_path, ["a.bin", "b.txt"], ["pc-of-jan"])) == 2


def test_allowed_addresses_and_placeholders_are_not_private(tmp_path):
    (tmp_path / "a.md").write_text("git -c user.email=t@example.invalid\nC:\\Users\\YourName\\x\n"
                                   "1+HajiLight@users.noreply.github.com\n", encoding="utf-8")
    (tmp_path / "stitchcut" / "licenses").mkdir(parents=True)
    (tmp_path / "stitchcut" / "licenses" / "X.txt").write_text("Copyright someone" + AT + "kde.org\n", encoding="utf-8")
    assert private_data(tmp_path, ["a.md", "stitchcut/licenses/X.txt"], []) == []


def test_private_texts_can_be_given_in_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(PRIVATE_TEXTS_VARIABLE, "pc-of-jan; jan.k" + AT + "mail.example")
    texts = private_texts_of_this_computer()
    assert "pc-of-jan" in texts and "jan.k" + AT + "mail.example" in texts
    (tmp_path / "a.txt").write_text("by PC-OF-JAN", encoding="utf-8")
    assert private_data(tmp_path, ["a.txt"], texts) != []


def test_a_gitignore_without_the_test_result_lets_it_through(tmp_path):
    assert not_ignored("dist/\n", ["test_wynik.txt", "dist/a.exe"], tmp_path / "clone") == ["test_wynik.txt"]
