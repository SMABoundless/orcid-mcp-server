"""RIS and BibTeX exports, and the authors they need. Offline: every reply is canned."""

import pathlib
import re
import sys
import unittest
from unittest import mock

import httpx

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from orcid_mcp_server import server  # noqa: E402

ORCID_ID = "0000-0002-1825-0097"


def contributors(*people):
    """Contributors as ORCID sends them; a person is a name or (name, role)."""
    pairs = [p if isinstance(p, tuple) else (p, None) for p in people]
    return {"contributor": [
        {"credit-name": {"value": name}, "contributor-attributes": {"contributor-role": role}} for name, role in pairs
    ]}


def work(code=1, title="A sample title", journal="A journal", people=None):
    """A made-up work: a summary, or a full work when people are given."""
    item = {
        "put-code": code,
        "type": "journal-article",
        "title": {"title": {"value": title}},
        "journal-title": {"value": journal},
        "publication-date": {"year": {"value": "2020"}},
        "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": f"10.5555/{code}"}]},
    }
    if people is not None:
        item["contributors"] = contributors(*people)
    return item


def ris(item, tag):
    return re.findall(rf"^{tag}  - (.*)$", server._work_to_ris(item), re.M)


def bibtex(item, field):
    found = re.search(rf"^  {field} = \{{(.*)\}},$", server._work_to_bibtex(item), re.M)
    return found[1] if found else None


def braces_pair_up(text):
    """BibTeX's own count: every brace, whatever stands before it."""
    depth = 0
    for c in text:
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


class NameTest(unittest.TestCase):
    def test_names_are_turned_family_name_first(self):
        # ORCID keeps names as typed; BibTeX reads the last word of "Groth P" as the family name
        for typed, ris_name, bibtex_name in (
            ("Laurel L. Haak", "Haak, Laurel L.", "Haak, Laurel L."),
            ("Haak, Laurel L.", "Haak, Laurel L.", "Haak, Laurel L."),
            ("Groth P", "Groth, P", "Groth, P"),
            ("Groth P.-T.", "Groth, P.-T.", "Groth, P.-T."),
            ("van der Berg JA", "van der Berg, JA", "van der Berg, JA"),
            ("Ludwig van Beethoven", "van Beethoven, Ludwig", "van Beethoven, Ludwig"),
            ("Washington R. De Carvalho", "De Carvalho, Washington R.", "De Carvalho, Washington R."),
            ("Martin FENNER", "FENNER, Martin", "FENNER, Martin"),
            ("J. K. LEE", "LEE, J. K.", "LEE, J. K."),
            ("Chun-Kai (Karl) Huang", "Huang, Chun-Kai (Karl)", "Huang, Chun-Kai (Karl)"),
            ("Clifford Jack Jr.", "Jack, Clifford, Jr.", "Jack, Jr., Clifford"),
            ("Jack, Clifford, Jr.", "Jack, Clifford, Jr.", "Jack, Jr., Clifford"),
            ("Pooja", "Pooja", "Pooja"),
            (" ORCID", "ORCID", "ORCID"),
            ("Impactstory team", "Impactstory team", "{Impactstory team}"),
            ("Health and Safety Group", "Health and Safety Group", "{Health and Safety Group}"),
            ("Declaration on Open Research", "Declaration on Open Research", "{Declaration on Open Research}"),
            ("Sample Declaration On Data", "Sample Declaration On Data", "{Sample Declaration On Data}"),
            ("R&D Lab", "R&D Lab", r"{R\&D Lab}"),
        ):
            with self.subTest(typed=typed):
                item = work(people=[typed])
                self.assertEqual(ris(item, "AU"), [ris_name])
                self.assertEqual(bibtex(item, "author"), bibtex_name)

    def test_capitals_are_initials_or_a_family_name(self):
        for typed, ris_name in (
            # Initials, as PubMed writes them
            ("Haak LL", "Haak, LL"), ("Wolfe LA", "Wolfe, LA"), ("Horst MA", "Horst, MA"), ("Kneyber MCJ", "Kneyber, MCJ"),
            ("Sartre J-P", "Sartre, J-P"), ("Hari Prasad H R", "Hari Prasad, H R"), ("Vivek R. S.", "Vivek, R. S."),
            # A family name in capitals
            ("Ilhak LEE", "LEE, Ilhak"), ("Dae Kyun KIM", "KIM, Dae Kyun"), ("Youn-suck KOH", "KOH, Youn-suck"),
            ("WEN-YU HU", "HU, WEN-YU"), ("CHIN-HUNG SUN", "SUN, CHIN-HUNG"), ("SMITH J", "SMITH, J"),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(ris(work(people=[typed]), "AU"), [ris_name])

    def test_a_capital_does_not_make_a_particle_of_a_name(self):
        for typed, ris_name in (
            # Particles in capitals
            ("Miriam Di Nunzio", "Di Nunzio, Miriam"), ("Toon Van Gorp", "Van Gorp, Toon"), ("Aziza Al Rawahi", "Al Rawahi, Aziza"),
            ("Chris Van den Haute", "Van den Haute, Chris"), ("PAULA DE LA FUENTE", "DE LA FUENTE, PAULA"),
            # Names that only look like particles
            ("Pham Van Quyet", "Quyet, Pham Van"), ("Hung Van Nguyen", "Nguyen, Hung Van"), ("Nguyễn Văn An", "An, Nguyễn Văn"),
            ("Dong Bin Lee", "Lee, Dong Bin"), ("Jong Do Seo", "Seo, Jong Do"), ("Van Morrison", "Morrison, Van"),
            ("Talha bin Sarwar", "bin Sarwar, Talha"),
            # Two family names joined
            ("José Ortega y Gasset", "Ortega y Gasset, José"), ("Ana Mara de Oliveira e Silva", "de Oliveira e Silva, Ana Mara"),
            ("Ralph E Horne", "Horne, Ralph E"),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(ris(work(people=[typed]), "AU"), [ris_name])

    def test_people_are_not_taken_for_groups(self):
        for typed, ris_name, bibtex_name in (
            ("Jan in 't Veld", "Veld, Jan in 't", "Veld, Jan in 't"),
            ("Phan The Duy", "Duy, Phan The", "Duy, Phan The"),
            ("on behalf of the COACT group", "on behalf of the COACT group", "{on behalf of the COACT group}"),
            ("Undiagnosed Diseases Network", "Undiagnosed Diseases Network", "{Undiagnosed Diseases Network}"),
            ("Women in Science Collaborators", "Women in Science Collaborators", "{Women in Science Collaborators}"),
            # A suffix where BibTeX puts it, and initials after a second comma
            ("Jack, Jr., Clifford", "Jack, Clifford, Jr.", "Jack, Jr., Clifford"),
            ("Grattan, K. T., V", "Grattan, K. T. V", "Grattan, K. T. V"),
        ):
            with self.subTest(typed=typed):
                item = work(people=[typed])
                self.assertEqual(ris(item, "AU"), [ris_name])
                self.assertEqual(bibtex(item, "author"), bibtex_name)

    def test_editors_are_not_authors(self):
        item = work(people=[("Jane Smith", "author"), ("Al Jones", "editor"), ("Bo Li", None)])
        self.assertEqual(ris(item, "AU"), ["Smith, Jane", "Li, Bo"])
        self.assertEqual(ris(item, "A2"), ["Jones, Al"])
        self.assertEqual(bibtex(item, "author"), "Smith, Jane and Li, Bo")
        self.assertEqual(bibtex(item, "editor"), "Jones, Al")

    def test_a_person_with_two_roles_is_one_author(self):
        item = work(people=[("Jane Smith", "writing"), ("Jane Smith", "software")])
        self.assertEqual(ris(item, "AU"), ["Smith, Jane"])

    def test_et_al_is_not_a_person(self):
        item = work(people=["Jane Smith", "et al."])
        self.assertEqual(ris(item, "AU"), ["Smith, Jane"])
        self.assertEqual(bibtex(item, "author"), "Smith, Jane and others")


class TextTest(unittest.TestCase):
    def test_every_ris_line_starts_with_a_tag(self):
        item = work(title="A title\n  on <b>two</b> lines", journal="Food &amp; Function", people=["Jane\nSmith"])
        for line in server._work_to_ris(item).splitlines():
            self.assertRegex(line, r"^[A-Z][A-Z0-9]  - ")
        self.assertEqual(ris(item, "TI"), ["A title on two lines"])
        self.assertEqual(ris(item, "JO"), ["Food & Function"])
        self.assertEqual(bibtex(item, "journal"), r"Food \& Function")

    def test_less_than_and_more_than_signs_are_text(self):
        self.assertEqual(ris(work(title="p < 0.05 and x > 3"), "TI"), ["p < 0.05 and x > 3"])

    def test_bibtex_special_characters_are_escaped(self):
        self.assertEqual(bibtex(work(title="50% of R&D_x {#1}"), "title"), r"50\% of R\&D\_x \{\#1\}")


class ExportToolTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        server._last_works = []
        self.paths = []
        self.summaries = [work(1), work(2)]
        self.full = {1: work(1, people=["Jane Smith"]), 2: work(2, people=["Jane Smith"])}
        self.works_status = self.full_status = 200

        def handler(request):
            path = request.url.path
            self.paths.append(path)
            if path.endswith("/works"):
                return httpx.Response(self.works_status, json={"group": [{"work-summary": [w]} for w in self.summaries]})
            codes = [int(c) for c in path.rsplit("/", 1)[1].split(",")]
            # A work ORCID can't return is an error among the others
            bulk = [{"work": self.full[c]} if c in self.full else {"error": {"response-code": 404}} for c in codes]
            return httpx.Response(self.full_status, json={"bulk": bulk})

        real_client = httpx.AsyncClient
        for patch in (
            mock.patch.object(server, "CLIENT_ID", ""),
            mock.patch.object(server.httpx, "AsyncClient",
                              lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(setattr, server, "_last_works", [])

    async def test_authors_come_from_the_full_works_in_one_request(self):
        await server.orcid_read_works(ORCID_ID)
        text = await server.orcid_export_ris()
        self.assertEqual(text.count("AU  - Smith, Jane"), 2)
        self.assertNotIn("Note:", text)
        await server.orcid_export_bibtex()
        # The second export needs no further request
        self.assertEqual(self.paths, [f"/v3.0/{ORCID_ID}/works", f"/v3.0/{ORCID_ID}/works/1,2"])

    async def test_at_most_100_works_are_asked_for_at_once(self):
        self.summaries = [work(n) for n in range(1, 251)]
        self.full = {n: work(n, people=["Jane Smith"]) for n in range(1, 251)}
        await server.orcid_read_works(ORCID_ID, count=250)
        text = await server.orcid_export_ris()
        self.assertEqual([p.count(",") + 1 for p in self.paths[1:]], [100, 100, 50])
        self.assertEqual(text.count("AU  - Smith, Jane"), 250)

    async def test_no_two_entries_share_a_key(self):
        await server.orcid_read_works(ORCID_ID)
        text = await server.orcid_export_bibtex()
        self.assertEqual(re.findall(r"^@\w+\{(.*),$", text, re.M), ["Smith2020Sample", "Smith2020Samplea"])

    async def test_works_without_authors_are_exported_and_counted(self):
        del self.full[2]
        await server.orcid_read_works(ORCID_ID)
        text = await server.orcid_export_bibtex()
        self.assertIn("Note: 1 of these records have no authors", text)
        self.assertEqual(re.findall(r"^@\w+\{(.*),$", text, re.M), ["Smith2020Sample", "orcid2020Sample"])

    async def test_works_are_still_exported_when_the_authors_cannot_be_read(self):
        self.full_status = 503
        await server.orcid_read_works(ORCID_ID)
        text = await server.orcid_export_ris()
        self.assertEqual(text.count("TY  - "), 2)
        self.assertIn("did not return the authors (HTTP 503), so 2 of these records have none", text)
        # The next export asks again
        self.full_status = 200
        self.assertEqual((await server.orcid_export_ris()).count("AU  - "), 2)

    async def test_a_failed_read_leaves_nothing_to_export(self):
        # The previous person's works used to stay, and were exported as if they were the new ones
        await server.orcid_read_works(ORCID_ID)
        self.works_status = 500
        self.assertIn("500", await server.orcid_read_works("0000-0001-5109-3700"))
        self.assertIn("No works to export", await server.orcid_export_ris())
        self.assertIn("No works to export", await server.orcid_export_bibtex())


class BraceTest(unittest.TestCase):
    def test_a_brace_without_its_partner_cannot_break_the_file(self):
        # BibTeX counts braces even after a backslash, so "\{" alone left the field open
        for text, written in (
            ("evidence {Ministry, 2004) shows", r"evidence \textbraceleft{}Ministry, 2004) shows"),
            ("a } b", r"a \textbraceright{} b"),
            ("a } b { c", r"a \textbraceright{} b \textbraceleft{} c"),
            ("{a {b} c", r"\textbraceleft{}a \{b\} c"),
            ("a {b} c", r"a \{b\} c"),
        ):
            self.assertEqual(server._bibtex_escape(text), written)
        used = set()
        works = [work(1, title="What the evidence {Ministry, 2004) shows"), work(2, title="The next one")]
        text = "\n\n".join(server._work_to_bibtex(w, used) for w in works)
        self.assertIn(r"title = {What the evidence \textbraceleft{}Ministry, 2004) shows},", text)
        self.assertTrue(braces_pair_up(text), "every brace in the file has its partner")
        self.assertEqual(text.count("\n@"), 1)


    def test_a_doi_is_written_as_it_stands_except_a_brace_without_its_partner(self):
        # LaTeX packages read these fields as they are, so "_", "%", "#" and "&" must not gain a backslash
        for text, written in (
            ("10.1007/978-3-030-12345-6_7", "10.1007/978-3-030-12345-6_7"),
            ("https://example.org/a_b?x=1&y=50%25#top", "https://example.org/a_b?x=1&y=50%25#top"),
            ("10.1000/a{b}c", "10.1000/a{b}c"),
            # BibTeX counts the braces all the same; one with no partner is written the way a web address writes it
            ("10.1000/a{b", "10.1000/a%7Bb"),
            ("10.1000/a}b{c", "10.1000/a%7Db%7Bc"),
        ):
            self.assertEqual(server._bibtex_verbatim(text), written)
        item = work(1)
        item["external-ids"]["external-id"][0]["external-id-value"] = "10.1000/a{b_c"
        used = set()
        text = "\n\n".join(server._work_to_bibtex(w, used) for w in (item, work(2)))
        self.assertIn("  doi = {10.1000/a%7Bb_c},", text)
        self.assertIn("  doi = {10.5555/2},", text)
        self.assertTrue(braces_pair_up(text), "every brace in the file has its partner")

    def test_a_year_that_is_not_a_number_cannot_break_the_entry(self):
        item = work(1)
        item["publication-date"]["year"]["value"] = "2020 {x"
        text = server._work_to_bibtex(item)
        self.assertTrue(text.startswith("@article{orcid2020xSample,"), text.splitlines()[0])
        self.assertIn(r"  year = {2020 \textbraceleft{}x},", text)
        self.assertTrue(braces_pair_up(text))

if __name__ == "__main__":
    unittest.main()
