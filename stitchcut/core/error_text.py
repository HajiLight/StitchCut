"""One readable sentence for an error of the operating system."""

from __future__ import annotations

import errno
from pathlib import Path

_NO_ACCESS = {
    "pl": "Brak uprawnień do zapisu w folderze {0}. Wybierz inny folder albo sprawdź jego uprawnienia.",
    "en": "No permission to write in the folder {0}. Choose another folder or check its permissions.",
}
_NOT_AVAILABLE = {
    "pl": "Folder {0} jest niedostępny: nie istnieje albo dysk lub zasób sieciowy nie odpowiada. Wybierz inny folder.",
    "en": "The folder {0} is not available: it does not exist, or the drive or network share does not respond. Choose another folder.",
}
_NO_SPACE = {
    "pl": "Za mało miejsca na dysku w folderze {0}. Zwolnij miejsce albo wybierz inny folder.",
    "en": "Not enough disk space in the folder {0}. Free some space or choose another folder.",
}
_TOO_LONG = {
    "pl": "Ścieżka lub nazwa pliku jest za długa dla systemu: {0}. Skróć nazwę albo wybierz krótszą ścieżkę.",
    "en": "The path or file name is too long for the system: {0}. Shorten the name or choose a shorter path.",
}
_BAD_NAME = {
    "pl": "Nazwa folderu lub pliku zawiera niedozwolone znaki: {0}.",
    "en": "The folder or file name has characters that are not allowed: {0}.",
}
_OTHER = {
    "pl": "System nie pozwolił zapisać pliku w folderze {0}.",
    "en": "The system did not allow saving the file in the folder {0}.",
}

_BY_WINERROR = {
    5: _NO_ACCESS,  # access denied
    2: _NOT_AVAILABLE,  # file not found
    3: _NOT_AVAILABLE,  # path not found
    15: _NOT_AVAILABLE,  # no such drive
    21: _NOT_AVAILABLE,  # drive not ready
    53: _NOT_AVAILABLE,  # network path not found
    64: _NOT_AVAILABLE,  # network name no longer available
    67: _NOT_AVAILABLE,  # network name not found
    1231: _NOT_AVAILABLE,  # network location cannot be reached
    39: _NO_SPACE,  # disk full
    112: _NO_SPACE,  # not enough space
    123: _BAD_NAME,  # invalid name
    206: _TOO_LONG,  # name too long
}
_BY_ERRNO = {
    errno.EACCES: _NO_ACCESS,
    errno.EPERM: _NO_ACCESS,
    errno.ENOENT: _NOT_AVAILABLE,
    errno.ENOSPC: _NO_SPACE,
    errno.ENAMETOOLONG: _TOO_LONG,
}


# The longest file or folder name the file systems of Windows, Linux and macOS take.
MAX_NAME_LENGTH = 255


def system_name_length(name: str) -> int:
    """The length of a name as Windows counts it for that limit: in UTF-16 units.

    An emoji or a rare CJK character outside the basic plane is one character in Python but
    two units for the system, so 130 emoji make a name of 260.
    """
    return len(name.encode("utf-16-le", "surrogatepass")) // 2


def _names_in(error: OSError) -> list[str]:
    paths = [p for p in (getattr(error, "filename", None), getattr(error, "filename2", None)) if p]
    return [part for p in paths for part in Path(str(p)).parts]


def _longer_than_the_system_takes(error: OSError) -> bool:
    from stitchcut.core.paths import path_length_limit

    limit = path_length_limit()
    paths = [p for p in (getattr(error, "filename", None), getattr(error, "filename2", None)) if p]
    return limit is not None and any(len(str(p)) > limit for p in paths)


def describe_os_error(error: OSError, folder: Path | str | None, language: str | None = None) -> str:
    """The sentence for the user.  The system's own text belongs in the details, not here."""
    if language is None:
        from stitchcut.i18n.catalog import get_application_language

        language = get_application_language()
    winerror = getattr(error, "winerror", None)
    texts = _BY_WINERROR.get(winerror) if winerror is not None else None
    # Windows answers 123 ("invalid name") also for a name longer than the system allows.
    if (winerror in (87, 123) or error.errno == errno.EINVAL) and any(system_name_length(name) > MAX_NAME_LENGTH for name in _names_in(error)):
        texts = _TOO_LONG
    # Without long paths in Windows a path over 259 characters is "not found", although it is there.
    if winerror in (2, 3, 206) and _longer_than_the_system_takes(error):
        texts = _TOO_LONG
    if texts is None:
        texts = _BY_ERRNO.get(error.errno, _OTHER)
    place = str(folder) if folder else "-"
    return texts["pl" if language == "pl" else "en"].format(place)
