"""Säker uppslagning av filer inuti en känd mapp."""

import os


def resolve_file_in_dir(base_dir, filename):
    """Returnera den verkliga sökvägen till `filename` i `base_dir`, annars None.

    Filnamnet måste vara ett rent basnamn utan mappdelar. Den uppslagna
    sökvägen (symlänkar upplösta) måste dessutom ligga direkt under mappen.
    """
    if not filename or not isinstance(filename, str):
        return None
    if "\x00" in filename or filename in (".", ".."):
        return None
    if os.path.basename(filename) != filename or "\\" in filename:
        return None

    base_real = os.path.realpath(base_dir)
    candidate = os.path.realpath(os.path.join(base_real, filename))
    if os.path.dirname(candidate) != base_real:
        return None
    return candidate
