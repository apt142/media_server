"""Turning titles into names that survive a filesystem and an SMB share."""

from __future__ import annotations

import re

# How wide the title number in a staging folder is padded. The transcode reads
# those folders back in sorted order and lines them up against what the rip
# decided each one was, and sorting is done on the name rather than the number,
# so the padding is what keeps title 100 from landing between title 1 and title
# 2 and renaming every file after it. Three digits covers any disc: a Blu-ray
# buried in decoy playlists runs to a few hundred titles, never thousands.
TITLE_NUMBER_DIGITS = 3

# Colons are the awkward one. Wikidata returns plenty of titles with them, and
# they break SMB for Windows clients as well as being forbidden by Plex.
UNSAFE_FILE_CHARACTERS = re.compile(r"[/\\:]+")
REPEATED_WHITESPACE = re.compile(r"\s+")

# A disc label is raw bytes, and a disc mastered in some other encoding decodes
# to replacement characters. Those are legal in a file name and useless in one,
# so they come out rather than travelling into the library.
UNREADABLE_CHARACTERS = re.compile(r"[\ufffd\x00-\x1f\x7f]+")


def title_folder_name(title_id: int) -> str:
    """Where one ripped title is staged, named so the folders sort in disc order."""
    return f"title-{title_id:0{TITLE_NUMBER_DIGITS}d}"


def safe_file_component(name: str) -> str:
    """Strip the characters that break folder and file names."""
    readable = UNREADABLE_CHARACTERS.sub("", name)
    without_separators = UNSAFE_FILE_CHARACTERS.sub(" ", readable)
    return REPEATED_WHITESPACE.sub(" ", without_separators).strip(" .")
