# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What Postkasse does with the toots `records toot find` wrote down. Needs a real Hugo."""

import json

import pytest

from conftest import REPO_ROOT

ACCOUNT = '  mastodonAccount: "@me@social.example"\n  mastodonSince: 2026-02-01\n'
BASE = "https://example.org/"     # Hugo's own default; the fixture sets none
LINK = "Discuss on Mastodon</a>"


def record(name, date, **more):
    return dict(name=name, title=name.title(), date=f"{date}T10:00:00+01:00",
                body="## Human\n\nHi.\n\n## Assistant\n\nHello.\n", **more)


RECORDS = [record("old", "2026-01-01"), record("tooted", "2026-02-01", tags="[a, b]"),
           record("fresh", "2026-02-02"), record("gone", "2026-02-03"),
           record("off", "2026-02-04", mastodon="false"),
           record("byhand", "2026-01-02", mastodon="https://else.example/@x/5")]


@pytest.fixture
def site(hugo_site, monkeypatch, tmp_path):
    """hugo_site with a data/mastodon.json in place — the fixture copies REPO_ROOT's data/."""
    def build(toots=None, gone=(), **kw):
        root = tmp_path / "fake-root"
        (root / "data").mkdir(parents=True)
        for f in ("data/models.json", "CURRENT"):
            (root / f).write_bytes((REPO_ROOT / f).read_bytes())
        (root / "tools" / "hugo").mkdir(parents=True)
        (root / "tools" / "hugo" / "one-page.yaml").write_bytes(
            (REPO_ROOT / "tools" / "hugo" / "one-page.yaml").read_bytes())
        if toots is not None:
            (root / "data" / "mastodon.json").write_text(
                json.dumps({"toots": toots, "gone": list(gone)}))
        monkeypatch.setattr("conftest.REPO_ROOT", root)
        return hugo_site(RECORDS, theme="Postkasse", **kw)
    return build


def listed(public):
    return {r["title"]: r for r in json.loads((public / "mastodon.json").read_text())["records"]}


def test_off_by_default(site):
    public = site()
    assert not (public / "mastodon.json").exists()
    assert LINK not in (public / "tooted" / "index.html").read_text()


def test_record_pages_link_to_their_toot(site):
    public = site({BASE + "tooted/": "https://social.example/@me/1"}, [BASE + "gone/"], params=ACCOUNT)
    page = (public / "tooted" / "index.html").read_text()
    assert f'<a href="https://social.example/@me/1">{LINK}' in page
    assert "https://else.example/@x/5" in (public / "byhand" / "index.html").read_text()
    for name in ("old", "fresh", "gone", "off"):
        assert LINK not in (public / name / "index.html").read_text(), name
    records = listed(public)
    assert [n for n, r in records.items() if r["post"]] == ["Fresh"]
    assert [n for n, r in records.items() if r["gone"]] == ["Gone"]
    assert [n for n, r in records.items() if r["pinned"]] == ["Byhand", "Off"]
    assert records["Tooted"]["tags"] == ["a", "b"]


def test_without_since_nothing_is_marked_for_posting(site):
    public = site({}, params='  mastodonAccount: "@me@social.example"\n')
    assert not any(r["post"] for r in listed(public).values())


@pytest.mark.parametrize("mode", ["single", "single-flowing"])
def test_one_page_modes_use_the_share_page(site, mode):
    """The listed address is the share page that exists, and a toot to the #slug counts too."""
    public = site({BASE + "#tooted": "https://social.example/@me/1"}, one_page=True,
                  params=ACCOUNT + f"  pageMode: {mode}\n  commentURL: https://forge.example/new\n")
    home = (public / "index.html").read_text()
    assert home.count(LINK) == 2                                # tooted and byhand
    assert ("Comment</a> · <a" in home) is (mode == "single")
    for r in listed(public).values():
        assert r["url"].startswith(BASE + "s/")
        assert (public / r["url"].removeprefix(BASE) / "index.html").is_file()


def test_a_front_matter_value_that_is_no_address_is_not_linked(hugo_site):
    public = hugo_site([record("bad", "2026-01-01", mastodon='"javascript:alert(1)"')],
                       theme="Postkasse")
    assert LINK not in (public / "bad" / "index.html").read_text()
