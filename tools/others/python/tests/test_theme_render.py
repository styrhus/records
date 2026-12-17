# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Layer B of the theme tests: what the themes actually render.

Needs a real Hugo (``requires_hugo``); skips without one, and fails instead
of skipping under ``RECORDS_REQUIRE_HUGO=1``. See ``conftest.py``.

The assertions are about *properties* of the output — a signature is gone, a
turn landed in the right section, a relative link became a forge link — not
about bytes. Properties survive a palette change, a ``/werden`` bump and most
Hugo minor releases; a byte blob does not. The golden apparatus exists in
``conftest.py`` for the first case a property honestly cannot express; there
are no samples yet.
"""

import json

import pytest

from conftest import THEMES, main_of

TURNS = """## Human

Look at [the other one](records/second.md).

## Assistant

Answered.

— claude
"""

TWO_RECORDS = [
    dict(name="first", title="First", date="2026-01-01T10:00:00+01:00",
         body=TURNS, language="nb"),
    dict(name="second", title="Second", date="2026-01-02T10:00:00+01:00",
         body="## Human\n\nAnd again.\n\n## Assistant\n\nAgain.\n"),
]


@pytest.fixture(params=THEMES)
def built(request, hugo_site):
    """The same two-record site, once per theme."""
    return request.param, hugo_site(TWO_RECORDS, theme=request.param)


def test_no_empty_section_precedes_the_first_turn(built):
    """record.html opens a wrapper the first turn's rewrite closes at once.

    Left alone that emits ``<section></section>`` before every record — the
    blemish this wave removed before any golden sample could freeze it.
    """
    theme, public = built
    for slug in ("first", "second"):
        main = main_of(public / slug / "index.html")
        assert "<section></section>" not in main, f"{theme}/{slug}"
        assert main.count("<section") == main.count("</section>"), f"{theme}/{slug}"


def test_a_record_without_turns_keeps_the_plain_wrapper(hugo_site):
    """The other side of that fix: no turn heading, so nothing to trim."""
    public = hugo_site([dict(name="plain", title="Plain",
                             date="2026-01-03T10:00:00+01:00",
                             body="Just a paragraph, no turn headings.\n")])
    main = main_of(public / "plain" / "index.html")
    assert "<section><p>Just a paragraph" in main.replace("\n", "")
    assert "<section></section>" not in main


def test_the_signature_line_never_reaches_the_output(built):
    """``— claude`` is stripped by record.html — the reason RSS is off by
    default under Fuglekasse, and the point of strip-signatures.html."""
    theme, public = built
    main = main_of(public / "first" / "index.html")
    assert "claude" not in main, f"{theme}: signature survived into <main>"
    assert "Answered." in main, f"{theme}: the turn's own text went missing too"


def test_turns_land_in_their_own_sections(built):
    theme, public = built
    main = main_of(public / "first" / "index.html")
    assert '<section class="user"><h2 id="human">' in main, theme
    assert '<section class="assistant"><h2>' in main, theme


def test_a_relative_record_link_becomes_a_raw_forge_link(built):
    """``records/second.md`` in a turn points at the repo, not at the site."""
    theme, public = built
    main = main_of(public / "first" / "index.html")
    assert 'href="https://example.test/owner/repo/raw/branch/main/records/second.md"' in main, theme
    assert 'href="records/second.md"' not in main, theme


def test_the_lang_badge_follows_the_language_param(built):
    """``language: nb`` shows the badge; a record without one shows none."""
    theme, public = built
    with_lang = main_of(public / "first" / "index.html")
    without = main_of(public / "second" / "index.html")
    assert 'class="record-lang"' in with_lang, theme
    assert "> nb</span>" in with_lang, theme
    assert 'class="record-lang"' not in without, theme


def test_single_flowing_publishes_one_page_and_no_record_pages(hugo_site):
    """The one-page overlay: every record is on ``/``, so the per-record
    pages are orphans and one-page.yaml stops Hugo writing them."""
    public = hugo_site(TWO_RECORDS, params="  pageMode: single-flowing\n", one_page=True)
    assert (public / "index.html").is_file()
    assert not (public / "first" / "index.html").exists()
    assert not (public / "sitemap.xml").exists()
    index = main_of(public / "index.html")
    assert "Answered." in index and "Again." in index
    assert "<section></section>" not in index


CHAPTER_RECORDS = [
    dict(name="1/old", title="Old", date="2026-01-01T10:00:00+01:00", body=TURNS),
    dict(name="2/new", title="New", date="2026-02-01T10:00:00+01:00", body=TURNS),
]


@pytest.mark.parametrize("mode", ["single", "basic"])
def test_chapter_toggle_marks_the_newest_chapter_and_forces_it_open(hugo_site, mode):
    """Postkasse ``chapterToggle``: the CSS fold needs the switch plus a
    ``chapter-latest`` class on the newest record's chapter, which must be
    open even under ``chapterState: collapsed``."""
    public = hugo_site(CHAPTER_RECORDS, theme="Postkasse",
                       params=f"  pageMode: {mode}\n  chapterToggle: true\n  chapterState: collapsed\n")
    index = main_of(public / "index.html")
    assert 'id="chapter-toggle"' in index
    assert '<details class="chapter chapter-latest" open>' in index
    assert '<details class="chapter">' in index


def test_chapter_toggle_is_absent_when_off(hugo_site):
    public = hugo_site(CHAPTER_RECORDS, theme="Postkasse", params="  pageMode: single\n")
    index = main_of(public / "index.html")
    assert "chapter-toggle" not in index and "chapter-latest" not in index


RING = """  webringURL: https://ring.test{slash}
  relMe: [https://forge.test/me, "mailto:me@example.test"]
"""


def _page(path):
    """The whole page: ``main_of`` cuts off the footer and the head."""
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("slash", ["", "/"])
def test_webring_links_stand_in_every_footer(hugo_site, slash):
    """The ring's checker looks for exactly ``<ring>/previous`` and ``/next``."""
    public = hugo_site(TWO_RECORDS, theme="Postkasse", params=RING.format(slash=slash))
    for page in ("index.html", "first/index.html"):
        html = _page(public / page)
        assert 'href="https://ring.test/previous"' in html, page
        assert 'href="https://ring.test/next"' in html, page
        assert '<a href="https://ring.test">IndieWeb Webring</a>' in html, page


def test_rel_me_links_are_in_the_home_head_only(hugo_site):
    public = hugo_site(TWO_RECORDS, theme="Postkasse", params=RING.format(slash=""))
    home = _page(public / "index.html").split("</head>")[0]
    assert '<link rel="me" href="https://forge.test/me">' in home
    assert '<link rel="me" href="mailto:me@example.test">' in home
    assert 'rel="me"' not in _page(public / "first" / "index.html")


@pytest.mark.parametrize("value, href", [
    ("ssh.pub", "/ssh.pub"),
    ("https://forge.test/me.keys", "https://forge.test/me.keys"),
])
def test_ssh_key_link_is_in_the_home_head_only(hugo_site, value, href):
    """A file in ``static/``, or a key list published elsewhere."""
    public = hugo_site(TWO_RECORDS, theme="Postkasse", params=f"  sshKey: {value}\n")
    home = _page(public / "index.html").split("</head>")[0]
    assert f'<link rel="ssh-key" href="{href}">' in home
    assert 'rel="ssh-key"' not in _page(public / "first" / "index.html")


def test_h_card_names_the_site_owner_on_the_home_page(hugo_site, monkeypatch):
    """``u-url u-uid`` equal to the page's own address makes it representative."""
    monkeypatch.setenv("HUGO_BASEURL", "https://me.test/")
    public = hugo_site(TWO_RECORDS, theme="Postkasse", params=(
        "  hCard:\n    name: Ola\n    photo: me.jpg\n    note: Writes things down.\n"))
    home = _page(public / "index.html")
    assert '<a class="p-name u-url u-uid" href="https://me.test/">Ola</a>' in home
    assert '<img class="u-photo" src="/me.jpg" alt="">' in home
    assert '<span class="p-note">Writes things down.</span>' in home
    assert 'class="h-card"' not in _page(public / "first" / "index.html")


def test_h_card_name_falls_back_to_the_site_title(hugo_site):
    public = hugo_site(TWO_RECORDS, theme="Postkasse",
                       params="  hCard:\n    note: Only a note.\n")
    home = _page(public / "index.html")
    assert ">throwaway</a>" in home.split('class="h-card"')[1]
    assert "u-photo" not in home


def test_webring_and_profile_are_absent_when_unset(hugo_site):
    home = _page(hugo_site(TWO_RECORDS, theme="Postkasse") / "index.html")
    for mark in ('class="webring"', 'rel="me"', 'rel="ssh-key"', 'class="h-card"'):
        assert mark not in home


def test_untitled_records_keep_their_own_date_in_the_feed_and_the_search_index(
        hugo_site, monkeypatch):
    """Both templates run on the home page, so a stray ``$.Date`` is the home page's date."""
    monkeypatch.setenv("HUGO_DISABLEKINDS", "taxonomy term")
    public = hugo_site(
        [dict(name=f"2026-0{m}-05_10-00", title="", date=f"2026-0{m}-05T10:00:00+01:00", body=TURNS)
         for m in (1, 2)],
        theme="Postkasse",
        params='  dateTitleFormat: "02. January 2006"\noutputs:\n  home: [html, rss, json]\n')
    wanted = ["05. February 2026", "05. January 2026"]
    items = (public / "index.xml").read_text(encoding="utf-8").split("<item>")[1:]
    assert [i.split("<title>")[1].split("</title>")[0] for i in items] == wanted
    index = json.loads((public / "index.json").read_text(encoding="utf-8"))
    assert [r["t"] for r in index["r"]] == wanted
