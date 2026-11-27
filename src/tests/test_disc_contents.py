import unittest

from media_server.disc_contents import (
    plan_film_contents,
    without_repeated_titles,
)
from media_server.makemkv import DiscScan, DiscTitle

FEATURE_SECONDS = 65 * 60


def build_title(
    title_id: int,
    length_seconds: int,
    size_bytes: int = 1_000_000_000,
    is_main_feature: bool = False,
) -> DiscTitle:
    return DiscTitle(
        title_id=title_id,
        length_seconds=length_seconds,
        size_bytes=size_bytes,
        is_main_feature=is_main_feature,
    )


def build_scan(*titles: DiscTitle) -> DiscScan:
    return DiscScan(disc_label="DISTRICT_9", titles=list(titles))


def plan_for(scan: DiscScan, **overrides):
    return plan_film_contents(
        scan, minimum_feature_seconds=FEATURE_SECONDS, **overrides
    )


class TheFilmItselfTests(unittest.TestCase):
    def test_a_disc_holding_one_film_and_junk_yields_only_the_film(self):
        scan = build_scan(
            build_title(0, 6734),
            build_title(1, 7),
            build_title(2, 26),
        )

        planned = plan_for(scan)

        self.assertEqual([entry.title.title_id for entry in planned], [0])
        self.assertFalse(planned[0].is_extra)

    def test_an_empty_disc_plans_nothing(self):
        planned = plan_for(build_scan())

        self.assertEqual(planned, [])

    def test_makemkvs_own_flag_beats_the_longest_title(self):
        """A play-all playlist runs longer than the film and is not the film."""
        scan = build_scan(
            build_title(0, 10_000),
            build_title(1, 6734, is_main_feature=True),
        )

        planned = plan_for(scan)
        the_film = [entry for entry in planned if not entry.is_extra]

        self.assertEqual([entry.title.title_id for entry in the_film], [1])

    def test_main_feature_only_leaves_every_extra_on_the_disc(self):
        scan = build_scan(
            build_title(0, 6734),
            build_title(1, 1200),
            build_title(2, 700),
        )

        planned = plan_for(scan, is_main_feature_only=True)

        self.assertEqual([entry.title.title_id for entry in planned], [0])


class CommentaryVersionTests(unittest.TestCase):
    """District 9: the same picture twice, differing only in an audio track."""

    def test_a_title_of_the_films_length_is_filed_beside_it_as_an_extra(self):
        scan = build_scan(
            build_title(0, 6734, size_bytes=6_000_000_000),
            build_title(1, 6734, size_bytes=6_800_000_000),
        )

        planned = plan_for(scan)

        self.assertFalse(planned[0].is_extra)
        self.assertEqual(planned[1].role.extra_folder, "Other")
        self.assertEqual(planned[1].role.extra_name, "Commentary")

    def test_a_few_seconds_of_difference_is_still_the_same_film(self):
        scan = build_scan(
            build_title(0, 6734, size_bytes=6_000_000_000),
            build_title(1, 6736, size_bytes=6_800_000_000),
        )

        planned = plan_for(scan)

        self.assertEqual(planned[1].role.extra_name, "Commentary")

    def test_the_smaller_of_two_same_length_titles_is_taken_as_the_film(self):
        """The commentary carries an extra audio track, so it is the larger file.

        Deciding on length instead let two seconds of closing logo choose which
        District 9 went into the library as the film.
        """
        scan = build_scan(
            build_title(0, 6736, size_bytes=6_800_000_000),
            build_title(1, 6734, size_bytes=6_000_000_000),
        )

        planned = plan_for(scan)
        the_film = [entry for entry in planned if not entry.is_extra]

        self.assertEqual([entry.title.title_id for entry in the_film], [1])

    def test_makemkvs_flag_still_wins_over_the_smaller_file(self):
        scan = build_scan(
            build_title(0, 6736, size_bytes=6_800_000_000, is_main_feature=True),
            build_title(1, 6734, size_bytes=6_000_000_000),
        )

        planned = plan_for(scan)
        the_film = [entry for entry in planned if not entry.is_extra]

        self.assertEqual([entry.title.title_id for entry in the_film], [0])

    def test_a_second_commentary_is_numbered_rather_than_overwriting_the_first(self):
        scan = build_scan(
            build_title(0, 6734, size_bytes=6_000_000_000),
            build_title(1, 6734, size_bytes=6_800_000_000),
            build_title(2, 6734, size_bytes=6_900_000_000),
        )

        planned = plan_for(scan)

        self.assertEqual(
            [entry.role.extra_name for entry in planned if entry.is_extra],
            ["Commentary", "Commentary 2"],
        )


class ExtrasWorthKeepingTests(unittest.TestCase):
    def test_a_title_is_filed_by_how_long_it_runs(self):
        cases = [
            (4 * 60, ""),
            (5 * 60, "Featurettes"),
            (12 * 60, "Featurettes"),
            (29 * 60, "Featurettes"),
            (30 * 60, "Behind The Scenes"),
            (50 * 60, "Behind The Scenes"),
        ]

        for length_seconds, expected_folder in cases:
            with self.subTest(length_seconds=length_seconds):
                scan = build_scan(
                    build_title(0, 6734), build_title(1, length_seconds)
                )

                planned = plan_for(scan)
                extras = [entry for entry in planned if entry.is_extra]

                self.assertEqual(
                    [entry.role.extra_folder for entry in extras],
                    [expected_folder] if expected_folder else [],
                )

    def test_an_extra_is_named_with_its_runtime_so_it_can_be_told_apart(self):
        scan = build_scan(build_title(0, 6734), build_title(7, 12 * 60 + 40))

        planned = plan_for(scan)

        self.assertEqual(planned[1].role.extra_name, "Title 07 (12m)")

    def test_a_title_long_enough_to_be_a_film_is_named_as_such(self):
        """Filed as an extra, but named so nobody loses a second film in there."""
        scan = build_scan(build_title(0, 6734), build_title(1, 4324))

        planned = plan_for(scan)

        self.assertEqual(planned[1].role.extra_folder, "Other")
        self.assertEqual(planned[1].role.extra_name, "Feature Length Title 01 (72m)")

    def test_only_a_title_that_could_be_a_second_film_is_flagged_as_one(self):
        """The commentary runs feature length too, and is not the doubtful case."""
        scan = build_scan(
            build_title(0, 6734, size_bytes=6_000_000_000),
            build_title(1, 6734, size_bytes=6_800_000_000),
            build_title(2, 4324),
            build_title(3, 12 * 60),
        )

        planned = plan_for(scan)

        self.assertEqual(
            [entry.title.title_id for entry in planned if entry.is_possibly_a_film],
            [2],
        )


class DoubleFeatureTests(unittest.TestCase):
    def test_every_feature_length_title_becomes_a_film_of_its_own(self):
        scan = build_scan(build_title(0, 4324), build_title(1, 4360))

        planned = plan_for(scan, is_double_feature=True)

        self.assertEqual([entry.role.feature_number for entry in planned], [1, 2])

    def test_no_extras_come_off_a_disc_read_as_two_films(self):
        """Nothing says which film an extra belongs to, so none is guessed at."""
        scan = build_scan(
            build_title(0, 4324),
            build_title(1, 4360),
            build_title(2, 20 * 60),
        )

        planned = plan_for(scan, is_double_feature=True)

        self.assertEqual([entry.title.title_id for entry in planned], [0, 1])

    def test_one_film_on_the_disc_is_still_just_one_film(self):
        scan = build_scan(build_title(0, 6734), build_title(1, 20 * 60))

        planned = plan_for(scan, is_double_feature=True)

        self.assertEqual([entry.title.title_id for entry in planned], [0])
        self.assertEqual(planned[0].role.feature_number, 0)


class PlanOrderTests(unittest.TestCase):
    """The encoder matches files to the plan by position, so disc order is load bearing."""

    def test_the_plan_follows_the_disc_even_when_the_film_is_not_first(self):
        scan = build_scan(
            build_title(0, 20 * 60),
            build_title(1, 6734),
            build_title(2, 10 * 60),
        )

        planned = plan_for(scan)

        self.assertEqual([entry.title.title_id for entry in planned], [0, 1, 2])
        self.assertFalse(planned[1].is_extra)


class RepeatedTitleTests(unittest.TestCase):
    """Repeats match on the exact second and the exact byte, as angles do."""

    def test_every_copy_beyond_the_first_is_dropped(self):
        angles = [build_title(index, 7449, 7301444403) for index in range(3)]

        kept = without_repeated_titles(angles)

        self.assertEqual([title.title_id for title in kept], [0])

    def test_same_length_but_a_different_size_keeps_both(self):
        """This used to keep the larger, which threw films away.

        A commentary cut runs the film's exact length and is bigger for the
        extra audio track, so "keep the largest" reliably kept the commentary
        and dropped the film.
        """
        titles = [
            build_title(0, 7449, 7_000_000_000),
            build_title(1, 7449, 7_301_444_403),
        ]

        kept = without_repeated_titles(titles)

        self.assertEqual([title.title_id for title in kept], [0, 1])

    def test_titles_of_different_lengths_are_all_kept_in_disc_order(self):
        titles = [
            build_title(0, 4324, 3_000_000_000),
            build_title(1, 4360, 3_100_000_000),
        ]

        kept = without_repeated_titles(titles)

        self.assertEqual([title.title_id for title in kept], [0, 1])

    def test_titles_the_scan_gave_no_size_for_are_never_treated_as_repeats(self):
        """Two unrelated extras of the same length are not the same extra."""
        titles = [build_title(0, 740, size_bytes=0), build_title(1, 740, size_bytes=0)]

        kept = without_repeated_titles(titles)

        self.assertEqual([title.title_id for title in kept], [0, 1])

    def test_the_film_survives_being_the_second_of_two_identical_titles(self):
        """feature_title picks by MakeMKV's flag, which can sit on either copy."""
        scan = build_scan(
            build_title(0, 7449, 7301444403),
            build_title(1, 7449, 7301444403, is_main_feature=True),
        )

        planned = plan_for(scan)

        self.assertEqual(len(planned), 1)
        self.assertFalse(planned[0].is_extra)
