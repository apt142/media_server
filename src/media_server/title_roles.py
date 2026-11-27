"""What each file a job produces is, once the disc is out of the drive.

The rip is the only part of the pipeline that ever sees the disc, so it is the
only part that can say which file is the film and which is the making-of. The
transcode acts on that hours later and delivery later still, which is why this
is written into the catalogue rather than worked out again from the files.

Kept apart from both the disc and the library so neither has to import the
other: the catalogue stores these without knowing what MakeMKV is, and the
library builds paths from them without knowing what a disc is.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

EXTRA_FOLDER_KEY = "extra_folder"
EXTRA_NAME_KEY = "extra_name"
FEATURE_NUMBER_KEY = "feature_number"


@dataclass(frozen=True)
class TitleRole:
    """What the library should make of one finished file."""

    # Which of Plex's extras folders this belongs in. Empty means the file is a
    # film rather than something that sits beside one.
    extra_folder: str = ""

    # What to call an extra. The disc's own name for a title is the file name
    # MakeMKV would have written, which tells a person nothing.
    extra_name: str = ""

    # Which film this is when one disc holds more than one. Zero for a disc
    # with a single film on it, which is nearly all of them.
    feature_number: int = 0

    @property
    def is_extra(self) -> bool:
        return bool(self.extra_folder)


def roles_as_text(roles: Sequence[TitleRole]) -> str:
    """Flatten the roles for storage, or nothing at all when there are none.

    An empty string is the shape a job recorded before any of this existed, and
    the library reads it as "no plan was made, fall back to counting files".
    Writing "[]" instead would be a plan that says to produce nothing.
    """
    if not roles:
        return ""
    return json.dumps(
        [
            {
                EXTRA_FOLDER_KEY: role.extra_folder,
                EXTRA_NAME_KEY: role.extra_name,
                FEATURE_NUMBER_KEY: role.feature_number,
            }
            for role in roles
        ]
    )


def roles_from_text(stored_text: str) -> tuple[TitleRole, ...]:
    """Read back what the rip decided, or nothing if it never said.

    Unreadable text is treated as nothing said rather than as an error. The
    files themselves are fine either way, and refusing to transcode a job over
    a damaged catalogue field would strand work that only needs renaming.
    """
    if not stored_text:
        return ()
    try:
        stored_roles = json.loads(stored_text)
    except json.JSONDecodeError:
        return ()

    if not isinstance(stored_roles, list):
        return ()

    return tuple(
        _role_from(stored_role)
        for stored_role in stored_roles
        if isinstance(stored_role, dict)
    )


def _role_from(stored_role: dict) -> TitleRole:
    return TitleRole(
        extra_folder=str(stored_role.get(EXTRA_FOLDER_KEY, "")),
        extra_name=str(stored_role.get(EXTRA_NAME_KEY, "")),
        feature_number=int(stored_role.get(FEATURE_NUMBER_KEY, 0)),
    )
