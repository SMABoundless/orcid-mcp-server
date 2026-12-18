"""The query sent to ORCID for each kind of search. Offline."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from orcid_mcp_server import server  # noqa: E402

NAME_FIELDS = ("given-and-family-names", "credit-name", "other-names")


def name_query(words):
    return " OR ".join(f"{field}:({words})" for field in NAME_FIELDS)


class NameQueryTest(unittest.TestCase):
    def test_every_word_of_a_name_is_tied_to_the_name_fields(self):
        # Ungrouped, "Haak" was looked for anywhere in the record
        self.assertEqual(server._build_query("Laurel Haak", "name"), name_query("Laurel AND Haak"))

    def test_family_name_first_gives_the_same_words(self):
        self.assertEqual(server._build_query("Haak, Laurel L.", "name"), name_query("Haak AND Laurel AND L"))

    def test_name_is_the_default_and_the_fallback(self):
        self.assertEqual(server._build_query("Haak"), name_query("Haak"))
        self.assertEqual(server._build_query("Haak", "no-such-type"), name_query("Haak"))

    def test_characters_solr_reads_as_syntax_are_escaped(self):
        self.assertEqual(server._build_query("Sample-Example", "name"), name_query("Sample\\-Example"))
        self.assertEqual(server._build_query("O'Neil (Jr)", "name"), name_query("O'Neil AND \\(Jr\\)"))

    def test_and_or_not_in_a_name_are_words(self):
        self.assertEqual(server._build_query("Or Not", "name"), name_query("Or AND Not"))
        self.assertEqual(server._build_query("OR NOT", "name"), name_query("or AND not"))

    def test_an_orcid_id_finds_that_record(self):
        for typed in ("0000-0002-1825-0097", "https://orcid.org/0000-0002-1825-0097", "0000000218250097"):
            with self.subTest(typed=typed):
                self.assertEqual(server._build_query(typed, "name"), "orcid:0000-0002-1825-0097")
        self.assertEqual(server._build_query("0000-0001-5109-370x", "name"), "orcid:0000-0001-5109-370X")

    def test_nothing_to_search_for(self):
        for typed in ("", "   ", " , . "):
            with self.subTest(typed=typed):
                self.assertEqual(server._build_query(typed, "name"), "")


class OtherQueryTest(unittest.TestCase):
    def test_an_organisation_name_is_a_phrase(self):
        # Unquoted, "University" matched every record with that word in it
        self.assertEqual(
            server._build_query("  Northwestern   University ", "affiliation"),
            'affiliation-org-name:"Northwestern University"',
        )

    def test_a_keyword_is_a_phrase(self):
        self.assertEqual(server._build_query("machine learning", "keyword"), 'keyword:"machine learning"')

    def test_quotes_inside_a_phrase_are_escaped(self):
        self.assertEqual(
            server._build_query('The "Example" Institute', "affiliation"),
            'affiliation-org-name:"The \\"Example\\" Institute"',
        )

    def test_a_doi_is_a_phrase(self):
        self.assertEqual(server._build_query("10.1087/20120404", "doi"), 'doi-self:"10.1087/20120404"')

    def test_an_advanced_query_is_sent_as_written(self):
        query = "family-name:Einstein AND keyword:Relativity"
        self.assertEqual(server._build_query(f" {query} ", "advanced"), query)


class CopiesTest(unittest.TestCase):
    def test_the_two_copies_of_the_server_are_the_same(self):
        # server.py at the root is what the README's setup runs; the package is what PyPI installs
        self.assertEqual(
            (ROOT / "server.py").read_text(encoding="utf-8"),
            (ROOT / "src" / "orcid_mcp_server" / "server.py").read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
