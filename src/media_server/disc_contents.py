"""What each title on a film disc is: the film, a second film, or an extra.

A scan offers three facts about a title: how long it runs, how big it is, and
whether MakeMKV's playlist detection flagged it as the main feature. Nothing on
the disc says "Deleted Scenes". Everything here is read off those three numbers,
so it is built to be wrong in the cheap direction: an extra filed under the
wrong heading is renamed in a second, while a film left on the disc is not
missed until somebody goes looking for it.

The folder names are Plex's. Its scanner recognises this exact set and ignores
anything else, so they are spellings rather than decisions. The full set is
Behind The Scenes, Deleted Scenes, Featurettes, Interviews, Scenes, Shorts,
Trailers and Other; only three are used here, because runtime cannot tell a
deleted scene from an interview and inventing a heading reads as knowledge the
disc never gave us.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .makemkv import DiscScan, DiscTitle
from .title_roles import TitleRole

BEHIND_THE_SCENES_FOLDER = "Behind The Scenes"
FEATURETTES_FOLDER = "Featurettes"
OTHER_FOLDER = "Other"

# How far apart two runtimes can be and still be the same film. A commentary
# version is cut from the same master as the film, so the two normally match to
# the second; a few seconds of slack covers the discs that reauthor the end
# logo.
SAME_FILM_TOLERANCE_SECONDS = 3

# Shorter than this and a title is a menu loop, a studio sting or an FBI
# warning. A DVD carries dozens of them and from a scan they look exactly like
# short extras.
MINIMUM_EXTRA_SECONDS = 5 * 60

# Past this an extra is a making-of documentary rather than a featurette. The
# line is a guess, but it is a guess about which shelf to put something on
# rather than about whether to keep it.
LONG_EXTRA_SECONDS = 30 * 60

COMMENTARY_NAME = "Commentary"

# What a title gets called when it runs long enough to be a film but is not the
# film. It reads oddly on purpose: this is the one guess here that could be
# hiding a whole second feature, and the name is what makes that visible from a
# folder listing rather than only from the rip log.
FEATURE_LENGTH_EXTRA_NAME = "Feature Length Title"


@dataclass(frozen=True)
class PlannedTitle:
    """One title worth ripping, and what the library should make of it."""

    title: DiscTitle
    role: TitleRole = TitleRole()

    # Whether this is an extra that could just as well be a second film. Only
    # true for a title long enough to be one and not the film's own length: a
    # commentary version always runs feature length, and it is the case this is
    # built to handle rather than a case anyone needs warning about.
    is_possibly_a_film: bool = False

    @property
    def is_extra(self) -> bool:
        return self.role.is_extra

    def describe(self) -> str:
        """How this title is about to be filed, for the rip log."""
        if self.is_extra:
            return f"{self.role.extra_folder}/{self.role.extra_name}"
        if self.role.feature_number:
            return f"feature {self.role.feature_number}"
        return "the film"


def plan_film_contents(
    disc_scan: DiscScan,
    minimum_feature_seconds: int,
    is_double_feature: bool = False,
    is_main_feature_only: bool = False,
) -> list[PlannedTitle]:
    """Decide what to take off a film disc, in the order the titles sit on it.

    Disc order is not cosmetic. The encoder matches the files it finds in
    staging against this plan by position, and the rip names staging folders
    after title ids, so a plan sorted any other way renames every file after
    the first one it disagrees about.
    """
    distinct_titles = without_repeated_titles(disc_scan.titles)
    longest = replace(disc_scan, titles=distinct_titles).feature_title()
    if longest is None:
        return []

    feature = _the_film_among(distinct_titles, longest)

    if is_main_feature_only:
        return [PlannedTitle(title=feature)]

    if is_double_feature:
        planned = _films_on_one_disc(
            distinct_titles, minimum_feature_seconds, feature
        )
    else:
        planned = _the_film_and_its_extras(
            distinct_titles, feature, minimum_feature_seconds
        )

    return sorted(planned, key=lambda planned_title: planned_title.title.title_id)


def without_repeated_titles(titles: list[DiscTitle]) -> list[DiscTitle]:
    """One title per distinct runtime and size, keeping the first of any repeats.

    A multi-angle DVD lists every angle as its own title, and from a scan they
    are indistinguishable: the same runtime to the second and the same size to
    the byte. Star Wars does exactly this, and taking every angle put the film
    on the shelf three times at seven gigabytes a copy.

    Size has to match as well as runtime, because a commentary version runs the
    same length as the film and differs only in carrying another audio track.
    Collapsing on runtime alone threw the film away and kept the commentary.

    A title whose size the scan did not report matches nothing, including
    another title of unknown size. Two unrelated eight minute featurettes would
    otherwise look like the same one twice.
    """
    already_seen: set[tuple[int, int]] = set()
    distinct_titles = []
    for title in titles:
        shape = (title.length_seconds, title.size_bytes)
        if title.size_bytes and shape in already_seen:
            continue
        already_seen.add(shape)
        distinct_titles.append(title)
    return sorted(distinct_titles, key=lambda title: title.title_id)


def _films_on_one_disc(
    distinct_titles: list[DiscTitle],
    minimum_feature_seconds: int,
    feature: DiscTitle,
) -> list[PlannedTitle]:
    """Every feature-length title, each its own film.

    No extras come off a disc read this way. An extra belongs to one of the
    films and nothing in a scan says which, so filing it under either is a coin
    toss that puts a second film's making-of in the first film's folder.
    """
    feature_titles = [
        title
        for title in distinct_titles
        if title.length_seconds >= minimum_feature_seconds
    ]
    if len(feature_titles) < 2:
        return [PlannedTitle(title=feature)]

    return [
        PlannedTitle(title=title, role=TitleRole(feature_number=feature_number))
        for feature_number, title in enumerate(feature_titles, start=1)
    ]


def _the_film_and_its_extras(
    distinct_titles: list[DiscTitle],
    feature: DiscTitle,
    minimum_feature_seconds: int,
) -> list[PlannedTitle]:
    """The film, plus everything else on the disc worth keeping beside it.

    A title running the film's length is the commentary version: the same
    picture with another audio track, which is why it is a different size. It
    is kept as an extra rather than as a film, so Plex shows one District 9
    with a second thing attached instead of two District 9s that have to be
    told apart by playing them.

    This is also where a genuine double feature goes wrong, and the only reason
    --double-feature exists. Getting it wrong this way still rips both films;
    one of them is just filed as an extra and has to be moved.
    """
    planned = [PlannedTitle(title=feature)]
    commentary_count = 0

    for title in distinct_titles:
        if title.title_id == feature.title_id:
            continue

        if _is_the_same_length(title, feature):
            commentary_count += 1
            planned.append(
                PlannedTitle(
                    title=title,
                    role=TitleRole(
                        extra_folder=OTHER_FOLDER,
                        extra_name=_commentary_name(commentary_count),
                    ),
                )
            )
            continue

        if title.length_seconds >= minimum_feature_seconds:
            planned.append(
                PlannedTitle(
                    title=title,
                    role=TitleRole(
                        extra_folder=OTHER_FOLDER,
                        extra_name=_feature_length_name(title),
                    ),
                    is_possibly_a_film=True,
                )
            )
            continue

        if title.length_seconds < MINIMUM_EXTRA_SECONDS:
            continue

        planned.append(
            PlannedTitle(
                title=title,
                role=TitleRole(
                    extra_folder=_folder_for(title),
                    extra_name=_extra_name(title),
                ),
            )
        )

    return planned


def _the_film_among(titles: list[DiscTitle], longest: DiscTitle) -> DiscTitle:
    """Which of several titles of the same length is the film, not a commentary.

    MakeMKV's own flag settles it when the disc gave it one. Failing that the
    smallest wins, because a commentary version is the same picture with
    another audio track laid over it and so is always the larger file. Going on
    length alone decided this on whichever version happened to carry two more
    seconds of closing logo, which is a coin toss over which District 9 ends up
    in the library.
    """
    if longest.is_main_feature:
        return longest

    same_length = [title for title in titles if _is_the_same_length(title, longest)]
    return min(same_length, key=lambda title: (title.size_bytes, title.title_id))


def _is_the_same_length(title: DiscTitle, feature: DiscTitle) -> bool:
    difference = abs(title.length_seconds - feature.length_seconds)
    return difference <= SAME_FILM_TOLERANCE_SECONDS


def _folder_for(title: DiscTitle) -> str:
    if title.length_seconds >= LONG_EXTRA_SECONDS:
        return BEHIND_THE_SCENES_FOLDER
    return FEATURETTES_FOLDER


def _commentary_name(commentary_count: int) -> str:
    if commentary_count == 1:
        return COMMENTARY_NAME
    return f"{COMMENTARY_NAME} {commentary_count}"


def _feature_length_name(title: DiscTitle) -> str:
    return f"{FEATURE_LENGTH_EXTRA_NAME} {title.title_id:02d} ({_minutes(title)}m)"


def _extra_name(title: DiscTitle) -> str:
    """Something tellable apart in a folder listing without playing it.

    The runtime is the only distinguishing thing a scan knows, and it is enough
    in practice: the twelve minute making-of is recognisable among four
    featurettes, and renaming it afterwards is a keystroke rather than a hunt.
    """
    return f"Title {title.title_id:02d} ({_minutes(title)}m)"


def _minutes(title: DiscTitle) -> int:
    return title.length_seconds // 60
