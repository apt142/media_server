import unittest

from media_server.title_roles import TitleRole, roles_as_text, roles_from_text


class RoundTripTests(unittest.TestCase):
    def test_what_goes_in_is_what_comes_back_out(self):
        roles = (
            TitleRole(),
            TitleRole(extra_folder="Other", extra_name="Commentary"),
            TitleRole(extra_folder="Featurettes", extra_name="Title 07 (12m)"),
            TitleRole(feature_number=2),
        )

        restored = roles_from_text(roles_as_text(roles))

        self.assertEqual(restored, roles)

    def test_no_roles_is_stored_as_nothing_rather_than_an_empty_plan(self):
        """A job with no plan falls back to counting files; an empty plan does not."""
        self.assertEqual(roles_as_text(()), "")


class UnusableStorageTests(unittest.TestCase):
    """A damaged field means nobody said, which is a shape the library handles."""

    def test_an_empty_column_reads_as_no_plan(self):
        self.assertEqual(roles_from_text(""), ())

    def test_text_that_is_not_a_plan_reads_as_no_plan(self):
        cases = ["not json at all", "{", '"a string"', "17"]

        for stored_text in cases:
            with self.subTest(stored_text=stored_text):
                self.assertEqual(roles_from_text(stored_text), ())

    def test_a_plan_missing_fields_fills_them_in(self):
        restored = roles_from_text('[{"extra_folder": "Other"}]')

        self.assertEqual(restored, (TitleRole(extra_folder="Other"),))
