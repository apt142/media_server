"""Turns whatever is in the drive into a staged job, then ejects the disc.

This is the drive-bound half of the pipeline and it deliberately stops once the
raw files are on disk. Popping the disc out at that point is what lets a stack
of discs be fed through in an afternoon while the transcodes catch up overnight.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from .configuration import Configuration
from .disc_classifier import (
    DiscClassifier,
    DiscVerdict,
    clean_disc_label,
    disc_number_from_label,
    season_from_disc_label,
    verdict_asked_for,
)
from .disc_contents import PlannedTitle, plan_film_contents, without_repeated_titles
from .disc_drive import DiscDrive
from .file_names import safe_file_component, title_folder_name
from .job_catalog import Job, JobCatalog, JobState, RippedDisc
from .film_lookup import FilmLookup
from .makemkv import (
    BackupResult,
    DiscScan,
    DiscTitle,
    MakeMkv,
    RipResult,
    explain_empty_scan,
    explain_failure,
    is_copy_unfinished,
)
from .title_roles import TitleRole
from .volume_space import space_at

RAW_FOLDER_NAME = "raw"

# Whole-disc copies, kept only for as long as the titles are being read out of
# one. Separate from the raw rips so the encoder never finds a copy and tries
# to treat it as work.
COPY_FOLDER_NAME = "disc-copies"

# The raw rip and the encode it feeds live side by side until the transcode
# finishes, so the peak need is more than the titles themselves.
SPACE_HEADROOM_MULTIPLIER = 1.3

# Anything running longer than the longest plausible episode is a feature
# rather than an extra. Borrowing the classifier's own ceiling keeps the two
# definitions from drifting apart.
FEATURE_LENGTH_SECONDS = DiscClassifier.LONGEST_EPISODE_SECONDS

# How far past its neighbours an episode has to run before it is worth
# remarking on. A double-length pilot clears this easily; the ordinary spread
# between a 42 and a 44 minute episode does not.
NOTABLY_LONGER_MULTIPLE = 1.5


@dataclass(frozen=True)
class RipSettings:
    """What to take off a film disc."""

    minimum_feature_seconds: int = FEATURE_LENGTH_SECONDS
    is_main_feature_only: bool = False

    # Whether a second feature-length title is a second film. Off by default,
    # because a disc offering two titles of film length is far more often one
    # film and its commentary version than it is two films, and reading a
    # commentary as a film puts two entries in Plex that can only be told apart
    # by playing them. Said out loud for the discs that really are two films,
    # where nothing readable off the disc could have worked it out.
    is_double_feature: bool = False

    # Rip a disc that has already been through, throwing away what the first
    # attempt produced. Off by default: feeding a stack of discs through means
    # putting the same one back in by mistake, and doing nothing is the right
    # answer to that far more often than ripping it twice is.
    is_rerip_allowed: bool = False

    # Override the film-or-show reading of the disc. Empty means let the disc
    # speak for itself, which is right nearly always; this is for the box set
    # whose label says nothing and whose episodes run to film length.
    forced_media_kind: str = ""

    # What to file the disc under, when the volume label is no help. Labels are
    # abbreviated, misspelled and sometimes just DVD_VIDEO, and nothing later
    # in the pipeline can recover a name the disc never carried.
    forced_title: str = ""

    # Which season this disc holds. Only a label that says so can be trusted
    # to know, and plenty do not, so a disc of season two would otherwise be
    # filed as season one and overwrite it episode for episode.
    forced_season_number: int | None = None

    # Copy the whole disc first and take the titles out of the copy, rather
    # than reading them off the disc. For the rare disc that stops the drive
    # part way through; it wants room for the entire disc, so it is asked for
    # rather than assumed.
    is_trying_harder: bool = False

    # Whether the finished file should carry the disc's subtitles. On by
    # default: the disc is only in the drive once, and a disc ripped without
    # them has to go back in to get them. They cost a few megabytes a track and
    # nothing at playback, since none of them is switched on.
    is_keeping_subtitles: bool = True

    @property
    def is_media_kind_forced(self) -> bool:
        return bool(self.forced_media_kind)

    @property
    def minimum_feature_minutes(self) -> int:
        return self.minimum_feature_seconds // 60


def copy_failure_message(backup: BackupResult) -> str:
    """Say why a whole-disc copy is not worth ripping from."""
    if is_copy_unfinished(backup.messages):
        return (
            "The copy is missing files the drive could not read, so the titles "
            "in it are not the disc's titles: the main feature goes first, "
            "leaving the extras behind looking like the whole disc. "
            f"{explain_failure(backup.messages)}"
        )
    return f"Could not copy the disc. {explain_failure(backup.messages)}"


@dataclass
class RipAttempt:
    """What came off a disc, and what MakeMKV said about what did not."""

    ripped_files: list[Path] = field(default_factory=list)

    # What each ripped file is, in step with ripped_files. A title that would
    # not decrypt adds to neither list, so the two cannot drift out of line and
    # leave the library naming the making-of after the film.
    ripped_roles: list[TitleRole] = field(default_factory=list)

    refusal_messages: list[str] = field(default_factory=list)


@dataclass
class RipOutcome:
    """What happened to one disc."""

    message: str
    job_id: int | None = None
    is_ripped: bool = False
    ripped_files: list[Path] = field(default_factory=list)

    @property
    def is_duplicate(self) -> bool:
        return not self.is_ripped and self.job_id is not None


class RipWorker:
    """Scans one disc, decrypts what is worth keeping, and records the job.

    MakeMKV is the authority on whether a disc is readable, so this does not
    ask the drive first. A disc that will not scan reports that plainly rather
    than being mistaken for an empty drive.
    """

    def __init__(
        self,
        configuration: Configuration,
        catalog: JobCatalog,
        makemkv: MakeMkv | None = None,
        drive: DiscDrive | None = None,
        announce=print,
        settings: RipSettings | None = None,
        film_lookup: FilmLookup | None = None,
    ):
        self.configuration = configuration
        self.catalog = catalog
        self.makemkv = makemkv or MakeMkv()
        self.drive = drive or DiscDrive()
        self.announce = announce
        self.settings = settings or RipSettings()
        # Handed in so tests reach no web service, and so a caller that wants
        # nothing to do with the network can pass None and get no year.
        self.film_lookup = film_lookup or FilmLookup()
        # Set afresh by whichever rip is asked for, and read only by _eject.
        self.is_reading_image = False

    def _eject(self) -> None:
        """Open the drive, unless this rip never touched it.

        Ripping an image leaves the drive shut: whatever is sitting in it is
        not what was read, and may well be the next disc waiting to go.
        """
        if self.is_reading_image:
            return
        self.drive.eject()

    def _where_the_disc_is(self) -> str:
        """Said at the end of a rip, where "the disc is out" would be untrue."""
        if self.is_reading_image:
            return "The image is done"
        return "The disc is out"

    def rip_disc_in_drive(self) -> RipOutcome:
        """Read the disc, rip it, record it, and eject it."""
        self.is_reading_image = False
        return self._rip_what_makemkv_can_read(self.makemkv)

    def rip_disc_image(self, image_file: Path) -> RipOutcome:
        """Rip an image of a disc, with the drive never involved.

        An image rescued from a disc the drive could not finish is read here
        exactly as the disc would have been, so it is classified, named, and
        recorded the same way and joins the encode queue alongside everything
        else. Where the rescue left holes, the titles covering them refuse and
        are reported; the rest of the disc still comes through.
        """
        if not image_file.is_file():
            return RipOutcome(message=f"There is no disc image at {image_file}.")

        self.is_reading_image = True
        self.announce(f"Reading the image at {image_file}. The drive is not involved.")
        return self._rip_what_makemkv_can_read(self.makemkv.reading_image(image_file))

    def _rip_what_makemkv_can_read(self, reader: MakeMkv) -> RipOutcome:
        """Identify whatever ``reader`` is pointed at, then rip what is on it."""
        disc_scan = reader.scan_disc()
        self._announce_makemkv_messages(disc_scan)

        if not disc_scan.has_titles:
            return RipOutcome(
                message=explain_empty_scan(disc_scan.messages)
            )

        self.announce(f'Disc label: "{disc_scan.disc_label or "unlabelled"}"')

        already_ripped = self.catalog.existing_job_for_disc(disc_scan.fingerprint())
        if already_ripped is not None:
            blocked = self._handle_disc_seen_before(already_ripped)
            if blocked is not None:
                return blocked

        verdict = self._verdict_for(disc_scan)
        self._announce_verdict(verdict)
        self._announce_naming(verdict)

        if self.settings.is_trying_harder:
            return self._rip_through_copy(disc_scan, verdict)
        return self._select_and_rip(disc_scan, verdict, disc_scan, reader)

    def _select_and_rip(
        self,
        disc_scan: DiscScan,
        verdict: DiscVerdict,
        title_scan: DiscScan,
        reader: MakeMkv,
    ) -> RipOutcome:
        """Choose what is worth keeping out of ``title_scan`` and read it.

        The disc is identified and named from ``disc_scan``, which always comes
        off the drive, while the titles come from wherever ``reader`` is
        pointed. Those are the same scan ordinarily and differ only when the
        disc has been copied first, where the label still has to match the one
        the catalogue already knows.
        """
        planned_titles = self._titles_to_rip(title_scan, verdict)
        if not planned_titles:
            return RipOutcome(message="Nothing on this disc looks worth ripping.")

        titles_to_rip = [planned.title for planned in planned_titles]
        self._announce_repeated_titles(title_scan, verdict)
        self._announce_plan(verdict, planned_titles)
        self._announce_long_episodes(verdict, titles_to_rip)

        if not self._has_room_for(title_scan.total_size_bytes(titles_to_rip)):
            return RipOutcome(message=self._no_room_message(titles_to_rip))

        return self._rip_and_record(disc_scan, verdict, planned_titles, reader)

    def _rip_through_copy(
        self, disc_scan: DiscScan, verdict: DiscVerdict
    ) -> RipOutcome:
        """Copy the whole disc, then take the titles out of the copy.

        The copy goes once the titles are out of it. Keeping it would double
        what every rip costs in staging, and the only thing it is good for is
        the rip that just happened.
        """
        if not self._has_room_for_copy(disc_scan):
            return RipOutcome(
                message="Not enough room in staging to copy the whole disc."
            )

        copy_path = self._copy_path_for(disc_scan)
        self.announce(
            "Copying the whole disc before ripping it. This takes longer than "
            "a normal rip and needs room for the entire disc."
        )
        backup = self.makemkv.back_up_disc(copy_path)
        for message in backup.messages:
            self.announce(f"  {message}")

        if not backup.is_backed_up:
            shutil.rmtree(copy_path, ignore_errors=True)
            return RipOutcome(message=copy_failure_message(backup))

        try:
            reader = self.makemkv.reading_from(copy_path)
            self.announce("Copied. Reading the titles out of the copy.")
            return self._select_and_rip(
                disc_scan, verdict, reader.scan_disc(), reader
            )
        finally:
            shutil.rmtree(copy_path, ignore_errors=True)

    def _verdict_for(self, disc_scan: DiscScan) -> DiscVerdict:
        """What the disc holds: what it looks like, unless told otherwise."""
        if self.settings.is_media_kind_forced:
            return verdict_asked_for(self.settings.forced_media_kind)
        return DiscClassifier(disc_scan).verdict()

    def _announce_verdict(self, verdict: DiscVerdict) -> None:
        if self.settings.is_media_kind_forced:
            self.announce(f"Treating this as {verdict.kind_name} because you said so.")
            return

        self.announce(verdict.describe())
        if not verdict.is_confident:
            self.announce("That is a guess rather than a certainty.")

    def _announce_naming(self, verdict: DiscVerdict) -> None:
        """Say what the disc is being filed as when that did not come off the label.

        A season given for a disc being ripped as a film has nowhere to go, so
        it is said out loud rather than dropped. Quietly ignoring an argument
        someone typed is how a box set ends up in the Movies folder with nobody
        able to say why.
        """
        if self.settings.forced_season_number is not None and not verdict.is_show:
            self.announce(
                "Ignoring --season, because this disc is being ripped as a film."
            )

        filed_as = self._describe_forced_naming(verdict)
        if filed_as:
            self.announce(f"Filing it under {filed_as}.")

    def _describe_forced_naming(self, verdict: DiscVerdict) -> str:
        described = []
        if self.settings.forced_title:
            described.append(f'"{self.settings.forced_title}"')
        if verdict.is_show and self.settings.forced_season_number is not None:
            described.append(f"season {self.settings.forced_season_number}")
        return ", ".join(described)

    def _handle_disc_seen_before(self, earlier_job: Job) -> RipOutcome | None:
        """Decide what to do about a disc that has already been through.

        None means the way is clear and the rip should carry on.
        """
        if not self.settings.is_rerip_allowed:
            self._eject()
            return RipOutcome(
                message=(
                    f"Already ripped this disc as #{earlier_job.job_id} "
                    f"{earlier_job.describe_title()}. Ejecting without doing it "
                    "again. Use --again to rip it over the top."
                ),
                job_id=earlier_job.job_id,
            )

        if earlier_job.state == JobState.ENCODING:
            # The encoder is reading these files right now, and deleting them
            # out from under it would fail the transcode rather than redo it.
            return RipOutcome(
                message=(
                    f"#{earlier_job.job_id} {earlier_job.describe_title()} is being "
                    "transcoded right now. Let it finish, or stop the encoder, "
                    "before ripping this disc again."
                ),
                job_id=earlier_job.job_id,
            )

        self._discard_earlier_rip(earlier_job)
        return None

    def _discard_earlier_rip(self, earlier_job: Job) -> None:
        """Clear the first attempt out of the way of the second.

        The record goes as well as the files. Leaving it would mean the new rip
        landing in the same folder as the old one's titles, and the disc still
        counting as a duplicate the next time it goes in the drive.

        Anything already delivered to the library is left alone. The new rip
        writes to the same paths and replaces it as it lands.
        """
        self.announce(
            f"Replacing #{earlier_job.job_id} {earlier_job.describe_title()}, "
            f"which was {earlier_job.state}."
        )
        earlier_job.remove_staged_files()
        self.catalog.forget_job(earlier_job.job_id)

    def _titles_to_rip(
        self, disc_scan: DiscScan, verdict: DiscVerdict
    ) -> list[PlannedTitle]:
        """Every episode on a TV disc, or the film and its extras on a film disc."""
        if verdict.is_show:
            return [
                PlannedTitle(title=episode)
                for episode in DiscClassifier(disc_scan).episodes_to_rip()
            ]

        return plan_film_contents(
            disc_scan,
            minimum_feature_seconds=self.settings.minimum_feature_seconds,
            is_double_feature=self.settings.is_double_feature,
            is_main_feature_only=self.settings.is_main_feature_only,
        )

    def _announce_repeated_titles(
        self, disc_scan: DiscScan, verdict: DiscVerdict
    ) -> None:
        """Say when the disc offered the same thing more than once."""
        if verdict.is_show:
            return

        repeat_count = len(disc_scan.titles) - len(
            without_repeated_titles(disc_scan.titles)
        )
        if not repeat_count:
            return

        self.announce(
            f"Skipping {repeat_count} title(s) that match another to the "
            "second and to the byte, so the disc is offering the same thing "
            "more than once."
        )

    def _announce_plan(
        self, verdict: DiscVerdict, planned_titles: list[PlannedTitle]
    ) -> None:
        """Say what each title is being taken as, and own up to the guesswork.

        Every heading here comes from a runtime, because a scan carries nothing
        else to go on. Showing the decision is what makes it correctable: a
        featurette filed as a making-of is a rename once somebody knows it
        happened, and silently invisible until then.
        """
        if verdict.is_show or len(planned_titles) < 2:
            return

        extra_count = sum(1 for planned in planned_titles if planned.is_extra)
        film_count = len(planned_titles) - extra_count

        if film_count > 1:
            self.announce(
                f"{film_count} titles run past "
                f"{self.settings.minimum_feature_minutes} minutes, and "
                "--double-feature says to take each as its own film."
            )
        if extra_count:
            self.announce(
                f"Taking {extra_count} extra(s) alongside the film. What each "
                "one is, is read off its runtime, so rename anything filed wrongly."
            )
        for planned in planned_titles:
            self.announce(
                f"  title {planned.title.title_id:02d} -> {planned.describe()}"
            )
        self._announce_possible_second_film(planned_titles)

    def _announce_possible_second_film(
        self, planned_titles: list[PlannedTitle]
    ) -> None:
        """Point at --double-feature when an extra is long enough to be a film.

        This is the one guess worth interrupting for. Everything else filed
        wrongly is a rename; this one can bury a whole second film in the first
        film's extras, where nobody goes looking.
        """
        if self.settings.is_double_feature:
            return

        possible_films = [
            planned for planned in planned_titles if planned.is_possibly_a_film
        ]
        if not possible_films:
            return

        named_titles = ", ".join(
            f"{planned.title.title_id:02d}" for planned in possible_films
        )
        subject = "Title" if len(possible_films) == 1 else "Titles"
        verb = "runs" if len(possible_films) == 1 else "run"

        self.announce(
            f"{subject} {named_titles} {verb} past "
            f"{self.settings.minimum_feature_minutes} minutes, so this could be a "
            "film rather than an extra. If the disc really holds two films, rip "
            "it again with --double-feature."
        )

    def _announce_long_episodes(
        self, verdict: DiscVerdict, titles_to_rip: list[DiscTitle]
    ) -> None:
        """Say when one episode is much longer than the others on the disc.

        This is the judgement most worth showing, because the alternative was
        silently dropping it and shifting every episode number after it.

        What makes it worth saying is standing out from its neighbours, not
        passing a fixed length. A miniseries where every episode runs past
        feature length has no odd one out, and announcing all of them would
        report a decision nobody made.
        """
        if not verdict.is_show or len(titles_to_rip) < 2:
            return

        typical_seconds = median(title.length_seconds for title in titles_to_rip)
        for title in titles_to_rip:
            if title.length_seconds > typical_seconds * NOTABLY_LONGER_MULTIPLE:
                self.announce(
                    f"Title {title.title_id} runs {title.length_seconds // 60} "
                    "minutes, well past the others. Taking it as a "
                    "double-length episode rather than skipping it."
                )

    def _no_room_message(self, titles_to_rip: list[DiscTitle]) -> str:
        """Point at the way out when it was the extra features that did not fit."""
        if len(titles_to_rip) < 2:
            return "Not enough room in staging to rip this disc."
        return (
            f"Not enough room in staging for {len(titles_to_rip)} titles. "
            "Let the queue drain, or use --main-feature-only to take just one."
        )

    def _has_room_for(
        self,
        needed_bytes: int,
        purpose: str = "for the raw rip and the encode that follows",
    ) -> bool:
        staging_space = space_at(self.configuration.staging_root)
        needed_with_headroom = int(needed_bytes * SPACE_HEADROOM_MULTIPLIER)
        if staging_space.has_room_for(needed_with_headroom):
            return True

        self.announce(
            f"  needs about {needed_with_headroom / 1024**3:.0f} GB, {purpose}"
        )
        self.announce(f"  free  {staging_space.free_gigabytes:.1f} GB in staging")
        return False

    def _rip_and_record(
        self,
        disc_scan: DiscScan,
        verdict: DiscVerdict,
        planned_titles: list[PlannedTitle],
        reader: MakeMkv,
    ) -> RipOutcome:
        staged_path = self._staged_path_for(disc_scan)
        # Staging is named after the disc, so every attempt at it lands here.
        # A rip that died part way through leaves a truncated file behind, and
        # the encoder takes everything it finds in this folder, so last time's
        # wreckage would be transcoded ahead of this time's rip.
        # Staging is named after the disc, so every attempt at it lands here.
        # A rip that died part way through leaves a truncated file and no job
        # to clean it up by, and the encoder takes everything it finds in this
        # folder, so last time's wreckage would transcode ahead of this rip.
        shutil.rmtree(staged_path, ignore_errors=True)
        attempt = self._rip_titles(planned_titles, staged_path, reader)

        if not attempt.ripped_files:
            shutil.rmtree(staged_path, ignore_errors=True)
            return RipOutcome(
                message=(
                    "MakeMKV produced no usable files. "
                    f"{explain_failure(attempt.refusal_messages)}"
                )
            )

        ripped_disc = self._ripped_disc_for(disc_scan, verdict, staged_path, attempt)
        job_id = self.catalog.record_ripped_disc(ripped_disc)
        self._eject()

        return RipOutcome(
            message=self._rip_message(job_id, attempt, ripped_disc),
            job_id=job_id,
            is_ripped=True,
            ripped_files=attempt.ripped_files,
        )

    def _rip_message(
        self, job_id: int, attempt: RipAttempt, ripped_disc: RippedDisc
    ) -> str:
        title_count = len(attempt.ripped_files)
        if not ripped_disc.is_needing_review:
            return (
                f"Ripped {title_count} title(s) as job #{job_id}. "
                f"{self._where_the_disc_is()} and the transcode is queued."
            )

        return (
            f"The film would not decrypt, but {title_count} of its extra(s) did. "
            f"{self._where_the_disc_is()}, and job #{job_id} is being held rather "
            "than transcoded: extras with no film to sit beside are invisible in "
            "Plex. Try the disc again with --again, or --try-harder, or drop the "
            f"job with: ./media-server forget {job_id}"
        )

    def _rip_titles(
        self, planned_titles: list[PlannedTitle], staged_path: Path, reader: MakeMkv
    ) -> RipAttempt:
        """Decrypt each title, carrying on past any that refuse.

        One bad episode should not cost the rest of the disc, so a title that
        will not decrypt is reported and skipped rather than ending the run.

        What MakeMKV said about the refusals is carried back out. When nothing
        at all came off the disc, those messages are the only thing that knows
        why.
        """
        attempt = RipAttempt()
        for planned in planned_titles:
            title = planned.title
            self.announce(f"Reading {title.describe()}")
            title_path = staged_path / title_folder_name(title.title_id)

            rip_result = reader.rip_title(title.title_id, title_path)
            if not rip_result.is_ripped:
                self._announce_refusal(title, rip_result)
                attempt.refusal_messages.extend(rip_result.messages)
                shutil.rmtree(title_path, ignore_errors=True)
                continue
            attempt.ripped_files.append(rip_result.ripped_file)
            attempt.ripped_roles.append(planned.role)

        return attempt

    def _announce_refusal(self, title: DiscTitle, rip_result: RipResult) -> None:
        """Pass on what MakeMKV said about a title it would not decrypt.

        Without this the failure is just "would not decrypt", which is the one
        thing the person already knows. The reason is always in the messages.
        """
        self.announce(f"  title {title.title_id} would not decrypt, skipping it")
        for message in rip_result.messages:
            self.announce(f"    {message}")

    def _ripped_disc_for(
        self,
        disc_scan: DiscScan,
        verdict: DiscVerdict,
        staged_path: Path,
        attempt: RipAttempt,
    ) -> RippedDisc:
        title = self.settings.forced_title or clean_disc_label(
            disc_scan.disc_label, is_show=verdict.is_show
        )
        season_number = self._season_number_for(disc_scan, verdict)

        return RippedDisc(
            disc_label=disc_scan.disc_label,
            media_kind=verdict.media_kind,
            staged_path=staged_path,
            is_needing_review=self._is_missing_the_film(verdict, attempt),
            title=title,
            year=self._release_year_for(title, verdict),
            part_number=self._part_number_for(disc_scan, verdict),
            disc_fingerprint=disc_scan.fingerprint(),
            disc_format=disc_scan.media_kind,
            is_keeping_subtitles=self.settings.is_keeping_subtitles,
            title_roles=self._title_roles_for(verdict, attempt),
            season_number=season_number,
            first_episode_number=self.catalog.next_episode_number_for(
                title, season_number
            ),
            episode_count=len(attempt.ripped_files),
        )

    def _is_missing_the_film(
        self, verdict: DiscVerdict, attempt: RipAttempt
    ) -> bool:
        """Whether a film disc gave up its extras but not the film itself.

        Before extras were ripped, a film that would not decrypt meant no files
        at all and the rip said so. Now the featurettes still come off, and the
        rip would otherwise report two titles and a queued transcode for a disc
        that did not hand over the one thing anybody wanted.

        Worse than the wrong message is where it ends up: Plex reads a folder
        with extras and no film as nothing at all, so the files would be
        delivered and never appear. Holding the job for review keeps it out of
        the encode queue until somebody decides whether to try the disc again.
        """
        if verdict.is_show or not attempt.ripped_roles:
            return False
        return all(role.is_extra for role in attempt.ripped_roles)

    def _title_roles_for(
        self, verdict: DiscVerdict, attempt: RipAttempt
    ) -> tuple[TitleRole, ...]:
        """What each ripped file is, on a film disc. A show numbers its own.

        Episodes are placed by episode number, so recording a row of empty
        roles for them would store a plan that says nothing while looking from
        the outside like one that says something.
        """
        if verdict.is_show:
            return ()
        return tuple(attempt.ripped_roles)

    def _release_year_for(self, title: str, verdict: DiscVerdict) -> str:
        """The year the film came out, when it can be looked up, else nothing.

        Only films. A show's folder is the series name with no year, so
        looking one up would cost a web request to throw the answer away.

        An empty year is a working answer, not a failure: the library already
        files a film without one. So nothing here is worth a warning that
        would read like something went wrong.
        """
        if verdict.is_show or not self.film_lookup:
            return ""

        match = self.film_lookup.best_match(title)
        if match is None:
            self.announce(f'Could not find a release year for "{title}".')
            return ""

        self.announce(f"Wikidata has this as {match.name} ({match.year}).")
        return match.year

    def _season_number_for(
        self, disc_scan: DiscScan, verdict: DiscVerdict
    ) -> int | None:
        if not verdict.is_show:
            return None
        if self.settings.forced_season_number is not None:
            return self.settings.forced_season_number
        return season_from_disc_label(disc_scan.disc_label)

    def _part_number_for(
        self, disc_scan: DiscScan, verdict: DiscVerdict
    ) -> int | None:
        """A disc number on a film is a part; on a TV disc it is just bookkeeping."""
        if verdict.is_show:
            return None
        return disc_number_from_label(disc_scan.disc_label)

    def _copy_path_for(self, disc_scan: DiscScan) -> Path:
        """Where the whole-disc copy goes while it is being read out of.

        Beside the raw rips rather than inside them, because the encoder walks
        the raw folder looking for work and a half-written disc copy is not it.
        """
        folder_name = safe_file_component(disc_scan.disc_label) or "unlabelled"
        return (
            self.configuration.staging_root
            / COPY_FOLDER_NAME
            / f"{folder_name}-{disc_scan.fingerprint()}"
        )

    def _has_room_for_copy(self, disc_scan: DiscScan) -> bool:
        """Room for the whole disc and for the titles taken out of it at once.

        The copy is deleted as soon as the titles are out, but both exist
        together in the middle, and that is the moment that has to fit. The
        disc's own size is estimated from its titles, which is the only measure
        a scan offers.
        """
        copy_bytes = disc_scan.total_size_bytes(disc_scan.titles)
        biggest_title_bytes = max(
            (title.size_bytes for title in disc_scan.titles), default=0
        )
        return self._has_room_for(
            copy_bytes + biggest_title_bytes,
            purpose="for the disc copy, the rip taken from it, and the encode",
        )

    def _staged_path_for(self, disc_scan: DiscScan) -> Path:
        """Where this disc's raw files go.

        The fingerprint is part of the folder name so two discs sharing a
        generic label cannot land on top of each other.
        """
        folder_name = safe_file_component(disc_scan.disc_label) or "unlabelled"
        return (
            self.configuration.staging_root
            / RAW_FOLDER_NAME
            / f"{folder_name}-{disc_scan.fingerprint()}"
        )

    def _announce_makemkv_messages(self, disc_scan: DiscScan) -> None:
        for message in disc_scan.messages:
            self.announce(f"  {message}")
