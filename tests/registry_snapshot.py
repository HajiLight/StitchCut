"""Reads a key of the current user's registry with everything under it, to compare before and after."""

from __future__ import annotations

import sys

STITCHCUT_KEY = r"Software\StitchCut"
# Qt's file window keeps the last folder here, shared by every Qt program (QFileDialog::saveSettings).
QT_SHARED_KEY = r"Software\QtProject"


def registry_tree(subkey: str) -> dict[str, dict[str, tuple[int, object]]] | None:
    """{key path: {value name: (type, data)}} for HKCU\\subkey and all its subkeys; None when absent."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey)
    except FileNotFoundError:
        return None
    with key:
        subkeys_count, values_count, _ = winreg.QueryInfoKey(key)
        values = {}
        for i in range(values_count):
            name, data, kind = winreg.EnumValue(key, i)
            values[name] = (kind, data)
        children = [winreg.EnumKey(key, i) for i in range(subkeys_count)]
    tree = {subkey: values}
    for child in children:
        tree.update(registry_tree(f"{subkey}\\{child}") or {})
    return tree
