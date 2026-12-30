#!/usr/bin/env python3
"""
ORCID MCP Server for Claude Desktop

Provides Claude Desktop with tools to search the ORCID registry,
read researcher profiles, retrieve works, and export citations.

ORCID Public API v3.0 docs:
  https://github.com/ORCID/ORCID-Source/blob/main/orcid-api-web/README.md
"""

import html
import os
import pathlib
import re
import sys
import unicodedata
from importlib.metadata import PackageNotFoundError, version as _installed_version
from typing import Optional
try:
    # mcp 2.x renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    # mcp 1.x
    from mcp.server.fastmcp import FastMCP
import httpx

# ── Configuration ──────────────────────────────────────────────────────────

# Credentials are optional. ORCID's Public API answers without them (25,000
# reads a day); a free public API client raises that to 100,000 a day.
CLIENT_ID = os.environ.get("ORCID_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("ORCID_CLIENT_SECRET", "").strip()
BASE_URL = "https://pub.orcid.org/v3.0"
TOKEN_URL = "https://orcid.org/oauth/token"

PACKAGE = "orcid-mcp-server"


def _checkout_version(folder: pathlib.Path) -> Optional[str]:
    """The version in this project's pyproject.toml in `folder`, or None.

    Another project's pyproject.toml is not ours to read a version from.
    """
    try:
        text = (folder / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return None
    table = re.search(r"(?ms)^\[project\]$(.*?)^\[", text + "\n[")
    if not table or not re.search(rf'(?m)^name\s*=\s*"{re.escape(PACKAGE)}"\s*$', table.group(1)):
        return None
    found = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', table.group(1))
    return found.group(1) if found else None


def _server_version() -> str:
    """This server's version, as it reports it to a client.

    A checkout says it in pyproject.toml: beside this file for server.py at the
    root, two folders up for the package under src/. An installed package has
    no pyproject.toml near it and is asked through its metadata.
    """
    here = pathlib.Path(__file__).resolve().parent
    for folder in (here, here.parent, here.parent.parent):
        found = _checkout_version(folder)
        if found:
            return found
    try:
        return _installed_version(PACKAGE)
    except PackageNotFoundError:
        return "unknown"


def _create_server() -> FastMCP:
    """The server, reporting its own version.

    Left alone, mcp 2.x reports an empty version and mcp 1.x reports the SDK's.
    """
    try:
        return FastMCP("ORCID", version=_server_version())
    except TypeError:
        # mcp 1.x takes no version
        server = FastMCP("ORCID")
        server._mcp_server.version = _server_version()
        return server


mcp = _create_server()

# ── Token management ──────────────────────────────────────────────────────

_access_token: str = ""
# True once ORCID has refused the credentials, so they are not tried again on every request
_token_refused: bool = False


def _warn(message: str) -> None:
    """Log to stderr; stdout carries the MCP protocol."""
    print(f"Warning: {message}", file=sys.stderr)


async def _get_token() -> str:
    """
    The /read-public access token for the credentials, or "" when none are
    set, ORCID refused them, or the token service could not be reached.
    """
    global _access_token, _token_refused
    if _access_token:
        return _access_token
    if not (CLIENT_ID and CLIENT_SECRET) or _token_refused:
        return ""

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                TOKEN_URL,
                data={
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "grant_type": "client_credentials",
                    "scope": "/read-public",
                },
                headers={"Accept": "application/json"},
            )
        token = resp.json().get("access_token") if resp.status_code == 200 else None
        if isinstance(token, str) and token:
            _access_token = token
            return _access_token
        _token_refused = True
        _warn(
            f"ORCID did not accept ORCID_CLIENT_ID and ORCID_CLIENT_SECRET (HTTP {resp.status_code}). "
            "Requests go without credentials, which ORCID allows."
        )
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        # The token service being unreachable should not stop a read that needs no token
        _warn(f"could not get an ORCID token ({str(e) or type(e).__name__}). This request goes without credentials.")
    return ""


async def _get(url: str, params: dict = None) -> dict:
    """GET from the ORCID API, with a token when credentials are set."""
    global _access_token, _token_refused
    token = await _get_token()
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url, headers=headers, params=params or {})
        if resp.status_code == 401 and token:
            # A token ORCID has stopped accepting: ask once more without it
            _access_token = ""
            _token_refused = True
            _warn("ORCID no longer accepts the token. Requests go without credentials, which ORCID allows.")
            del headers["Authorization"]
            resp = await client.get(url, headers=headers, params=params or {})
        resp.raise_for_status()
        return resp.json()


def _failure(e: Exception) -> str:
    """What to tell the user when a request failed for a reason other than an HTTP error status."""
    if isinstance(e, httpx.TimeoutException):
        # httpx gives a timeout no message of its own
        return "Error: ORCID did not answer in time. Try again shortly."
    # A dropped connection can come without a message too
    return f"Error: {str(e) or type(e).__name__}"


# ── Search queries ─────────────────────────────────────────────────────────
#
# ORCID's search is Solr. A field name applies only to the word straight after
# it, so `given-and-family-names:Laurel Haak` looks for Laurel in the name and
# Haak anywhere in the record, and `affiliation-org-name:Northwestern
# University` matches every record with "university" in it. So the words of a
# name are grouped, and organisation names and keywords are sent as phrases.

_SOLR_SPECIAL = re.compile(r'[+\-!(){}\[\]^"~*?:\\/]|&&|\|\|')
_ORCID_ID = re.compile(
    r"^(?:https?://)?(?:orcid\.org/)?(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])/?$"
)


def _escape_word(word: str) -> str:
    """A word as Solr takes it: its special characters escaped."""
    return _SOLR_SPECIAL.sub(lambda m: "\\" + m.group(0), word)


def _phrase(value: str) -> str:
    """Text as one Solr phrase."""
    return '"' + re.sub(r'([\\"])', r"\\\1", " ".join(value.split())) + '"'


def _name_words(value: str) -> list:
    """The words of a name: "Haak, Laurel L." gives Haak, Laurel, L."""
    words = [w.rstrip(".") for w in re.split(r"[\s,;]+", value)]
    # AND, OR and NOT are words in a name, not operators
    return [w.lower() if w in ("AND", "OR", "NOT") else w for w in words if w]


def _build_query(query: str, search_type: str = "name") -> str:
    """The Solr query for a search; "" when there is nothing to search for."""
    q = query.strip()
    if not q:
        return ""
    if search_type == "advanced":
        return q
    if search_type == "affiliation":
        return f"affiliation-org-name:{_phrase(q)}"
    if search_type == "keyword":
        return f"keyword:{_phrase(q)}"
    if search_type == "doi":
        return f"doi-self:{_phrase(q)}"

    # A name. An ORCID iD typed here finds that record.
    orcid = _ORCID_ID.match(q)
    if orcid:
        return "orcid:" + "-".join(orcid.groups()).upper()
    words = _name_words(q)
    if not words:
        return ""
    # Every word must be in the name, in any order, so "Haak, Laurel" finds
    # Laurel Haak. The name people publish under and their other names are
    # searched too: a middle initial is often only there.
    group = "(" + " AND ".join(_escape_word(w) for w in words) + ")"
    return f"given-and-family-names:{group} OR credit-name:{group} OR other-names:{group}"


# ── Helpers ────────────────────────────────────────────────────────────────

def _format_search_result(i: int, result: dict) -> str:
    """Format an expanded-search result."""
    orcid = result.get("orcid-id", "")
    given = result.get("given-names", "")
    family = result.get("family-names", "")
    credit = result.get("credit-name", "")
    institutions = result.get("institution-name", [])
    if isinstance(institutions, str):
        institutions = [institutions]

    name = credit if credit else f"{given} {family}".strip()
    line = f"{i}. {name}"
    if orcid:
        line += f"\n   ORCID: https://orcid.org/{orcid}"
    if institutions:
        line += f"\n   Affiliations: {'; '.join(institutions[:5])}"
    return line


def _format_work(i: int, work_summary: dict) -> str:
    """Format a single work summary from an ORCID record."""
    title_obj = work_summary.get("title", {})
    title = ""
    if title_obj:
        title_val = title_obj.get("title", {})
        title = title_val.get("value", "") if isinstance(title_val, dict) else str(title_val)

    work_type = work_summary.get("type", "")
    pub_date = work_summary.get("publication-date") or {}
    year = ""
    if pub_date and pub_date.get("year"):
        year = pub_date["year"].get("value", "")

    journal = work_summary.get("journal-title")
    journal_name = ""
    if journal:
        journal_name = journal.get("value", "") if isinstance(journal, dict) else str(journal)

    # External identifiers (DOI, etc.)
    ext_ids = work_summary.get("external-ids", {})
    ext_id_list = ext_ids.get("external-id", []) if ext_ids else []
    doi = ""
    for eid in ext_id_list:
        if eid.get("external-id-type") == "doi":
            doi = eid.get("external-id-value", "")
            break

    line = f"{i}. {title or 'Untitled'}"
    if journal_name:
        line += f"\n   Source: {journal_name}"
    if year:
        line += f"\n   Year: {year}"
    if work_type:
        line += f"\n   Type: {work_type}"
    if doi:
        line += f"\n   DOI: https://doi.org/{doi}"
    return line


# ── Export ────────────────────────────────────────────────────────────────

_TAG = re.compile(r"</?(?:i|b|u|em|strong|sub|sup|scp|italic|bold|span|p|br)(?:\s[^<>]*)?/?>", re.IGNORECASE)


def _plain_text(value) -> str:
    """One line of plain text: no tags, no entities, no line breaks.

    RIS is read line by line, so a line break inside a value corrupts the record.
    """
    # Twice, because some records hold "&amp;amp;"
    text = html.unescape(html.unescape(str(value or "")))
    return " ".join(_TAG.sub("", text).split())


# Words that mark a group. Whole words only: "Studyvin" is a person.
_GROUP_WORDS = re.compile(
    r"(?<!\w)(?:groups?|grp|consorti(?:um|a)|collaborat(?:ions?|ives?|ors)|investigators|network|committee|council"
    r"|teams?|task ?force|working party|initiative|alliance|societ(?:y|ies)|association|foundation|federation"
    r"|organi[sz]ations?|commission|agency|ministry|department|division|institut(?:e|es|ion)?|universit(?:y|ies)"
    r"|hospitals?|cent(?:er|re|ers|res)|program(?:me)?|project|registry|library|libraries|research|declaration"
    r"|inc|ltd|llc|gmbh)(?!\w)|[&@]|\d{2}|\)$",
    re.IGNORECASE,
)
# "Declaration on Open Research": no person's name has these words in lower
# case. "in" is left to the Dutch: "Jan in 't Veld" is a person.
_GROUP_LINK = re.compile(
    r"\s(?:of|on|for|the|and)\s|\sin\s(?!['’]t\s|de[nr]?\s|het\s)|^(?:[Oo]n [Bb]ehalf [Oo]f|[Ff]or [Tt]he)\s"
)
_SUFFIX_WORDS = r"Jr\.?|Sr\.?|2nd|3rd|4th|II|III|IV"
_SUFFIX = re.compile(rf"(.+ .+?),? ({_SUFFIX_WORDS})")
_SUFFIX_ONLY = re.compile(_SUFFIX_WORDS)
# Words that belong with the family name that follows them: "van Gogh", "De La Cruz", "Al Rawahi"
_PARTICLES = {
    "van", "von", "der", "den", "de", "del", "della", "di", "da", "dos", "du", "la", "le",
    "ter", "ten", "ibn", "al", "el", "st", "st.",
}
# Particles only in lower case. With a capital they are as often a name: "Dong Bin Lee", "Jong Do Seo".
_LOWER_PARTICLES = {"bin", "do", "das"}
# "Ortega y Gasset", "Costa e Silva", "Puig i Cadafalch": two family names joined
_JOINS = {"y", "e", "i"}
# In a Vietnamese name "Van" and "Le" are names, not particles: "Hung Van Nguyen"
_VIETNAMESE = {
    "nguyen", "tran", "le", "pham", "hoang", "huynh", "phan", "vu", "vo", "dang", "bui", "do", "ho", "ngo",
    "duong", "ly", "dinh", "truong", "trinh", "doan", "luong", "dao", "cao", "lai", "lam", "mai", "thai",
    "chu", "luu", "phung", "quach", "kieu", "trieu", "giang", "vuong", "chau", "thi",
}
# Family names of three letters that are often written in capitals: "Ilhak LEE"
_CAPITAL_FAMILY = frozenset(
    "AHN BAE BAI BAO CAI CAO CHA CHO CHU CUI DAI FAN GAO GUO HAN HOU HUH JIA JIN JOO KIM KOH LAI LAM LAU LEE LEI"
    " LIM LIN LIU LUO MAO MIN MUN NAM NGO NOH PAN QIN QIU REN RYU SEO SHI SIN SON SUH SUN TAN TAO WAN WEI WON"
    " XIE YAN YAO YEO YIM YIN YOO YUN ZHU ZOU".split()
)


def _fold(word: str) -> str:
    """A word without its accents, in lower case."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))
    return plain.replace("đ", "d").replace("Đ", "D").lower()


def _capitals(word: str, most: int) -> bool:
    return word.isalpha() and word.isupper() and len(word) <= most


def _is_initials(word: str) -> bool:
    """"P", "P.T." or "P.-T." as the first word of a name."""
    return _capitals(re.sub(r"[.\-]", "", word), 3)


def _is_last_initials(word: str, name: str) -> bool:
    """Initials as the last word: "P" in "Groth P", "LL" in "Haak LL", "KGS", "E.A.".

    Not capitals that are a family name: three that make a common one
    ("Ilhak LEE"), or the last word of a name all in capitals ("WEN-YU HU").
    """
    if "." in word:
        return _is_initials(word)
    letters = word.replace("-", "")
    if _capitals(letters, 1):
        return True
    if name == name.upper():
        return False
    return _capitals(letters, 3) and letters not in _CAPITAL_FAMILY


def _is_particle(words: list, index: int) -> bool:
    """Whether the word at `index` is a particle of the family name after it."""
    word = words[index]
    if word in _LOWER_PARTICLES:
        return True
    if word.lower() not in _PARTICLES:
        return False
    if word == word.lower():
        return True
    return not any(_fold(other) in _VIETNAMESE for i, other in enumerate(words) if i != index)


def _name_parts(name: str) -> tuple:
    """(family, given, suffix) of a name as people type it into ORCID.

    ORCID keeps an author as one piece of text, in any order: "Laurel L. Haak",
    "Haak, Laurel L." and "Haak LL" all occur. The whole name of a group, or of
    a person with a single name, is the family part. Splitting a name is a
    judgement: it is wrong for a family name of two words with nothing joining
    them ("Federico García Lorca"), and for a group with no telltale word.
    """
    name = _plain_text(name)
    if _GROUP_WORDS.search(name) or _GROUP_LINK.search(name):
        return name, "", ""
    suffix = ""
    match = _SUFFIX.fullmatch(name)
    if match:
        name, suffix = match.groups()
    if "," in name:
        family, *others = [part for part in (p.strip() for p in name.split(",")) if part] or [""]
        # BibTeX's order: "Jack, Jr., Clifford"
        if len(others) > 1 and _SUFFIX_ONLY.fullmatch(others[0]):
            suffix = others.pop(0)
        return family, " ".join(others), suffix

    words = name.split()
    if len(words) < 2:
        return name, "", ""
    # "Groth P" is family name first; in "J. K. LEE" the initials already came first
    if _is_last_initials(words[-1], name) and not _is_initials(words[0]):
        # "Hari Prasad H R": every initial at the end goes with the given names
        first = len(words) - 1
        while first > 1 and re.fullmatch(r"[^\W\d_]\.?", words[first - 1]) and words[first - 1][0].isupper():
            first -= 1
        return " ".join(words[:first]), " ".join(words[first:]), suffix
    # The family name is the last word, with the particles before it and any
    # family name joined to it
    at = len(words) - 1
    while at > 1:
        if _is_particle(words, at - 1):
            at -= 1
        elif at > 2 and words[at - 1] in _JOINS:
            at -= 2
        else:
            break
    return " ".join(words[at:]), " ".join(words[:at]), suffix


def _contributors(work: dict) -> tuple:
    """(authors, editors) of a full work, each name once and in order.

    Most records give no role. A person can be listed once for each role.
    """
    authors, editors = [], []
    for person in (work.get("contributors") or {}).get("contributor") or []:
        name = _plain_text((person.get("credit-name") or {}).get("value"))
        role = (person.get("contributor-attributes") or {}).get("contributor-role") or ""
        names = editors if role.lower() == "editor" else authors
        if name and name not in names:
            names.append(name)
    return authors, editors


def _is_et_al(name: str) -> bool:
    return re.fullmatch(r"et\.? al\.?", name, re.IGNORECASE) is not None


def _ris_name(name: str) -> str:
    """"Last, First, Suffix", the order RIS asks for."""
    return ", ".join(part for part in _name_parts(name) if part)


_BIBTEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


_LONE_BRACES = {"{": r"\textbraceleft{}", "}": r"\textbraceright{}"}


def _lone_braces(text: str) -> set:
    r"""The positions of the braces in a text that have no partner.

    BibTeX counts braces even after a backslash, so "\{" on its own would leave
    the field open and "\}" would close it early: either way the rest of the
    file is misread.
    """
    lone, opened = set(), []
    for i, c in enumerate(text):
        if c == "{":
            opened.append(i)
        elif c == "}":
            if opened:
                opened.pop()
            else:
                lone.add(i)
    lone.update(opened)
    return lone


def _bibtex_escape(text: str) -> str:
    r"""Text made safe for a BibTeX field.

    Paired braces become \{ and \}; a brace with no partner becomes a command.
    """
    lone = _lone_braces(text)
    return "".join(_LONE_BRACES[c] if i in lone else _BIBTEX_ESCAPES.get(c, c) for i, c in enumerate(text))


def _bibtex_verbatim(text: str) -> str:
    """A DOI or an address for a BibTeX field.

    LaTeX packages read these fields as they stand, so nothing in them is
    escaped. BibTeX still counts their braces, though, and one with no partner
    would leave the field open or close it early. Such a brace is written as
    %7B or %7D, the way a web address writes a brace, so a link made from the
    field still leads to the same place.
    """
    lone = _lone_braces(text)
    return "".join(("%7B" if c == "{" else "%7D") if i in lone else c for i, c in enumerate(text))


def _bibtex_name(name: str) -> str:
    """"Last, Suffix, First", the order BibTeX asks for.

    A group is braced; BibTeX would otherwise split its name into first and
    last names, and into two authors at any "and".
    """
    if _is_et_al(name):
        return "others"  # BibTeX's own word for "et al."
    family, given, suffix = _name_parts(name)
    if not given:
        text = _bibtex_escape(family)
        return f"{{{text}}}" if re.search(r"[\s,]", family) else text
    escaped = [_bibtex_escape(part) for part in (family, suffix, given) if part]
    return ", ".join(f"{{{p}}}" if re.search(r"\sand\s", p, re.IGNORECASE) else p for p in escaped)


# Letters that do not decompose into a plain letter and an accent
_ASCII_LETTERS = str.maketrans({
    "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ø": "o", "Ø": "O",
    "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ð": "d", "Ð": "D", "þ": "th", "Þ": "Th", "ı": "i",
})
_KEY_STOP_WORDS = {"a", "an", "the", "of", "on", "in", "for", "and", "to", "with", "from", "by", "at"}


def _ascii_letters(text: str) -> str:
    """The plain letters and digits of a text, for a citation key."""
    decomposed = unicodedata.normalize("NFKD", text.translate(_ASCII_LETTERS))
    return re.sub(r"[^A-Za-z0-9]", "", decomposed)


def _bibtex_key(names: list, year: str, title: str, used: set) -> str:
    """"Haak2012ORCID": first author, year and first main word of the title.

    A repeat gets a, b, c, because reference managers drop repeated keys.
    `used` holds the keys already given in this export, in lower case.
    """
    family = _ascii_letters(_name_parts(names[0])[0])[:40] if names else ""
    words = [_ascii_letters(w) for w in re.split(r"[\s\-‐–—/:]+", title)]
    word = next((w for w in words if w and w.lower() not in _KEY_STOP_WORDS), "")[:30]
    # A key is letters and digits only: anything else in the year would break the entry
    year = re.sub(r"[^0-9A-Za-z]", "", year or "")
    base = f"{family or 'orcid'}{year or 'nd'}{word[:1].upper()}{word[1:]}"
    key, n = base, 0
    while key.lower() in used:
        # a to z, then aa, ab and so on
        suffix, i = "", n
        while i >= 0:
            suffix = chr(ord("a") + i % 26) + suffix
            i = i // 26 - 1
        key, n = base + suffix, n + 1
    used.add(key.lower())
    return key


def _work_to_ris(work_summary: dict) -> str:
    """Convert an ORCID work to RIS format. Only a full work has its authors."""
    title_obj = work_summary.get("title", {})
    title = ""
    if title_obj:
        title_val = title_obj.get("title", {})
        title = _plain_text(title_val.get("value", "") if isinstance(title_val, dict) else title_val)

    work_type = work_summary.get("type", "")
    ris_type = "JOUR" if "journal" in work_type.lower() else "GEN"

    pub_date = work_summary.get("publication-date") or {}
    year = ""
    if pub_date and pub_date.get("year"):
        year = pub_date["year"].get("value", "")

    journal = work_summary.get("journal-title")
    journal_name = ""
    if journal:
        journal_name = _plain_text(journal.get("value", "") if isinstance(journal, dict) else journal)

    ext_ids = work_summary.get("external-ids", {})
    ext_id_list = ext_ids.get("external-id", []) if ext_ids else []
    doi = ""
    for eid in ext_id_list:
        if eid.get("external-id-type") == "doi":
            doi = _plain_text(eid.get("external-id-value"))
            break

    lines = [f"TY  - {ris_type}"]
    if title:
        lines.append(f"TI  - {title}")
    authors, editors = _contributors(work_summary)
    for tag, names in (("AU", authors), ("A2", editors)):
        lines.extend(f"{tag}  - {_ris_name(n)}" for n in names if not _is_et_al(n))
    if journal_name:
        lines.append(f"JO  - {journal_name}")
    if year:
        lines.append(f"PY  - {year}")
    if doi:
        lines.append(f"DO  - {doi}")
    lines.append("ER  - ")
    return "\n".join(lines)


def _work_to_bibtex(work_summary: dict, used_keys: set = None) -> str:
    """Convert an ORCID work to BibTeX format. Only a full work has its authors.

    Pass the same `used_keys` set for every work in an export, so that no two
    entries share a citation key.
    """
    title_obj = work_summary.get("title", {})
    title = ""
    if title_obj:
        title_val = title_obj.get("title", {})
        title = _plain_text(title_val.get("value", "") if isinstance(title_val, dict) else title_val)

    work_type = work_summary.get("type", "")
    bib_type = "article" if "journal" in work_type.lower() else "misc"

    pub_date = work_summary.get("publication-date") or {}
    year = ""
    if pub_date and pub_date.get("year"):
        year = pub_date["year"].get("value", "")

    journal = work_summary.get("journal-title")
    journal_name = ""
    if journal:
        journal_name = _plain_text(journal.get("value", "") if isinstance(journal, dict) else journal)

    ext_ids = work_summary.get("external-ids", {})
    ext_id_list = ext_ids.get("external-id", []) if ext_ids else []
    doi = ""
    for eid in ext_id_list:
        if eid.get("external-id-type") == "doi":
            doi = _plain_text(eid.get("external-id-value"))
            break

    authors, editors = _contributors(work_summary)
    key = _bibtex_key(authors or editors, year, title, set() if used_keys is None else used_keys)
    lines = [f"@{bib_type}{{{key},"]
    if title:
        lines.append(f"  title = {{{_bibtex_escape(title)}}},")
    for field, names in (("author", authors), ("editor", editors)):
        if names:
            lines.append(f"  {field} = {{{' and '.join(_bibtex_name(n) for n in names)}}},")
    if journal_name:
        lines.append(f"  journal = {{{_bibtex_escape(journal_name)}}},")
    if year:
        lines.append(f"  year = {{{_bibtex_escape(year)}}},")
    if doi:
        lines.append(f"  doi = {{{_bibtex_verbatim(doi)}}},")
    lines.append("}")
    return "\n".join(lines)


# ── Store last works results for export ──────────────────────────────────

_last_works: list = []
_last_orcid_id: str = ""

# ORCID returns at most this many full works for one request
_WORKS_PER_REQUEST = 100


async def _add_contributors(orcid_id: str, works: list) -> str:
    """
    Add the authors to works that lack them, in place, and return a note for
    the reader: "" when every work has authors.

    ORCID's list of works has no authors; only the full works do. They are
    kept, so a second export of the same works sends no request.
    """
    missing = [w for w in works if "contributors" not in w and w.get("put-code")]
    failure = ""
    for start in range(0, len(missing), _WORKS_PER_REQUEST):
        batch = missing[start:start + _WORKS_PER_REQUEST]
        codes = ",".join(str(w["put-code"]) for w in batch)
        try:
            data = await _get(f"{BASE_URL}/{orcid_id}/works/{codes}")
            full = {e["work"].get("put-code"): e["work"] for e in data.get("bulk") or [] if e.get("work")}
        except httpx.HTTPStatusError as e:
            failure = f"HTTP {e.response.status_code}"
            break
        except (httpx.HTTPError, ValueError) as e:
            failure = str(e) or type(e).__name__
            break
        for work in batch:
            if work["put-code"] in full:
                work["contributors"] = full[work["put-code"]].get("contributors")

    without = sum(1 for w in works if not any(_contributors(w)))
    if failure:
        return (
            f"Note: ORCID did not return the authors ({failure}), so {without} of these records have none. "
            "Export again to retry."
        )
    if without:
        return f"Note: {without} of these records have no authors, because the ORCID record lists none for them."
    return ""


# ── Tools ─────────────────────────────────────────────────────────────────

@mcp.tool()
async def orcid_search(
    query: str,
    search_type: str = "name",
    count: int = 25,
) -> str:
    """
    Search the ORCID registry for researchers.

    Args:
        query: Search terms (name, keyword, affiliation, DOI, ORCID iD)
        search_type: One of: name, affiliation, keyword, doi, advanced
                     - name: a researcher's name, in any order ("Laurel Haak" or "Haak, Laurel");
                       every word must be in the name. An ORCID iD finds that record.
                     - affiliation: an institution/organization name, matched as a phrase
                     - keyword: a keyword researchers gave on their record, matched as a phrase
                     - doi: finds the ORCID record linked to a specific DOI
                     - advanced: pass raw Solr query (e.g. "family-name:Einstein AND keyword:Relativity")
        count: Number of results (max 100, default 25)
    """
    solr_query = _build_query(query, search_type)
    if not solr_query:
        return "Nothing to search for: the query is empty."

    try:
        data = await _get(
            f"{BASE_URL}/expanded-search/",
            {"q": solr_query, "rows": min(count, 100), "start": 0},
        )

        results = data.get("expanded-result", [])
        total = data.get("num-found", 0)

        if not results:
            return f"No results found for: {query}"

        header = f"ORCID Search: {total} total results, showing {len(results)}\n"
        header += f"Query: {solr_query}\n"
        header += "=" * 60 + "\n\n"
        formatted = "\n\n".join(
            _format_search_result(i, r) for i, r in enumerate(results, 1)
        )
        return header + formatted
    except httpx.HTTPStatusError as e:
        return f"ORCID API error: {e.response.status_code} — {e.response.text}"
    except Exception as e:
        return _failure(e)


@mcp.tool()
async def orcid_read_record(orcid_id: str) -> str:
    """
    Read a researcher's full ORCID profile.

    Args:
        orcid_id: The ORCID iD (e.g. "0000-0002-1825-0097")
    """
    try:
        data = await _get(f"{BASE_URL}/{orcid_id}/record")

        # Person details
        person = data.get("person", {})
        name_obj = person.get("name", {})
        given = ""
        family = ""
        credit = ""
        if name_obj:
            gn = name_obj.get("given-names")
            given = gn.get("value", "") if isinstance(gn, dict) else (gn or "")
            fn = name_obj.get("family-name")
            family = fn.get("value", "") if isinstance(fn, dict) else (fn or "")
            cn = name_obj.get("credit-name")
            credit = cn.get("value", "") if isinstance(cn, dict) else (cn or "")

        bio_obj = person.get("biography")
        bio = ""
        if bio_obj:
            bio = bio_obj.get("content", "") if isinstance(bio_obj, dict) else str(bio_obj)

        # Keywords
        kw_obj = person.get("keywords", {})
        kw_list = kw_obj.get("keyword", []) if kw_obj else []
        keywords = [k.get("content", "") for k in kw_list if k.get("content")]

        # Researcher URLs
        urls_obj = person.get("researcher-urls", {})
        url_list = urls_obj.get("researcher-url", []) if urls_obj else []
        urls = [(u.get("url-name", ""), u.get("url", {}).get("value", "")) for u in url_list]

        # Emails
        emails_obj = person.get("emails", {})
        email_list = emails_obj.get("email", []) if emails_obj else []
        emails = [e.get("email", "") for e in email_list if e.get("email")]

        # Activities summary
        activities = data.get("activities-summary", {})

        # Employments
        emp_obj = activities.get("employments", {})
        emp_groups = emp_obj.get("affiliation-group", []) if emp_obj else []
        employments = []
        for group in emp_groups:
            summaries = group.get("summaries", [])
            for s in summaries:
                emp = s.get("employment-summary", {})
                org = emp.get("organization", {})
                org_name = org.get("name", "")
                role = emp.get("role-title", "")
                dept = emp.get("department-name", "")
                start = emp.get("start-date")
                end = emp.get("end-date")
                start_yr = start.get("year", {}).get("value", "") if start else ""
                end_yr = end.get("year", {}).get("value", "present") if end else "present"
                entry = org_name
                if role:
                    entry = f"{role}, {entry}"
                if dept:
                    entry += f" ({dept})"
                if start_yr:
                    entry += f" [{start_yr}–{end_yr}]"
                employments.append(entry)

        # Educations
        edu_obj = activities.get("educations", {})
        edu_groups = edu_obj.get("affiliation-group", []) if edu_obj else []
        educations = []
        for group in edu_groups:
            summaries = group.get("summaries", [])
            for s in summaries:
                edu = s.get("education-summary", {})
                org = edu.get("organization", {})
                org_name = org.get("name", "")
                role = edu.get("role-title", "")
                dept = edu.get("department-name", "")
                start = edu.get("start-date")
                end = edu.get("end-date")
                start_yr = start.get("year", {}).get("value", "") if start else ""
                end_yr = end.get("year", {}).get("value", "") if end else ""
                entry = org_name
                if role:
                    entry = f"{role}, {entry}"
                if dept:
                    entry += f" ({dept})"
                if start_yr:
                    entry += f" [{start_yr}–{end_yr}]" if end_yr else f" [{start_yr}–]"
                educations.append(entry)

        # Works count
        works_obj = activities.get("works", {})
        work_groups = works_obj.get("group", []) if works_obj else []
        works_count = len(work_groups)

        # Fundings count
        fund_obj = activities.get("fundings", {})
        fund_groups = fund_obj.get("group", []) if fund_obj else []
        fundings_count = len(fund_groups)

        # Build output
        display_name = credit if credit else f"{given} {family}".strip()
        output = f"Name: {display_name}\n"
        output += f"ORCID: https://orcid.org/{orcid_id}\n"
        if emails:
            output += f"Email: {'; '.join(emails)}\n"
        if bio:
            output += f"\nBiography:\n{bio}\n"
        if keywords:
            output += f"\nKeywords: {'; '.join(keywords)}\n"
        if urls:
            output += "\nLinks:\n"
            for name, url in urls:
                output += f"  - {name}: {url}\n" if name else f"  - {url}\n"
        if employments:
            output += f"\nEmployment ({len(employments)}):\n"
            for emp in employments:
                output += f"  - {emp}\n"
        if educations:
            output += f"\nEducation ({len(educations)}):\n"
            for edu in educations:
                output += f"  - {edu}\n"
        output += f"\nWorks: {works_count} items"
        if works_count > 0:
            output += " (use orcid_read_works to see them)"
        output += f"\nFunding: {fundings_count} items"

        return output
    except httpx.HTTPStatusError as e:
        return f"ORCID API error: {e.response.status_code} — {e.response.text}"
    except Exception as e:
        return _failure(e)


@mcp.tool()
async def orcid_read_works(
    orcid_id: str,
    count: int = 25,
) -> str:
    """
    Get publications from an ORCID researcher profile.

    Args:
        orcid_id: The ORCID iD (e.g. "0000-0002-1825-0097")
        count: Maximum number of works to return (default 25)
    """
    global _last_works, _last_orcid_id
    # If this request fails, an export must not return the previous works
    _last_works = []
    _last_orcid_id = orcid_id
    try:
        data = await _get(f"{BASE_URL}/{orcid_id}/works")
        groups = data.get("group", [])

        if not groups:
            return f"No works found for ORCID {orcid_id}"

        # Each group has work-summary entries; take the first summary per group
        works = []
        for group in groups[:count]:
            summaries = group.get("work-summary", [])
            if summaries:
                works.append(summaries[0])

        _last_works = works

        header = f"Works for ORCID {orcid_id}: {len(groups)} total, showing {len(works)}\n"
        header += "=" * 60 + "\n\n"
        formatted = "\n\n".join(
            _format_work(i, w) for i, w in enumerate(works, 1)
        )
        return header + formatted
    except httpx.HTTPStatusError as e:
        return f"ORCID API error: {e.response.status_code} — {e.response.text}"
    except Exception as e:
        return _failure(e)


@mcp.tool()
async def orcid_export_ris() -> str:
    """
    Export the most recent orcid_read_works results as RIS format.
    Save output as a .ris file and import into Zotero: File -> Import.
    """
    if not _last_works:
        return "No works to export. Run orcid_read_works first."
    works = _last_works
    note = await _add_contributors(_last_orcid_id, works)
    header = f"RIS Export ({len(works)} records) — Save as .ris and import into Zotero:"
    return "\n\n".join([header, *([note] if note else []), *(_work_to_ris(w) for w in works)])


@mcp.tool()
async def orcid_export_bibtex() -> str:
    """
    Export the most recent orcid_read_works results as BibTeX format.
    """
    if not _last_works:
        return "No works to export. Run orcid_read_works first."
    works = _last_works
    note = await _add_contributors(_last_orcid_id, works)
    header = f"BibTeX Export ({len(works)} records):"
    used_keys: set = set()
    return "\n\n".join([header, *([note] if note else []), *(_work_to_bibtex(w, used_keys) for w in works)])


# ── Run ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run()
