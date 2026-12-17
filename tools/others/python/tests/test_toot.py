# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""`records toot` against a fake instance — no request here leaves the machine."""

import io
import json
import urllib.error
import urllib.parse

import pytest

from recordkit import toot

SITE = "https://me.example/"
API = "https://social.example/api/v1"


class Net:
    """Answers toot._request: the live list, the account's posts, single statuses, new toots."""

    def __init__(self):
        self.saved = None               # None = 404, int = that error, list = the records
        self.posts = []                 # newest first
        self.down = False
        self.existing = set()           # status ids that answer 200
        self.offline = set()            # record pages that answer 404
        self.sent = []
        self.username = "me"

    @staticmethod
    def error(url, code):
        return urllib.error.HTTPError(url, code, "no", {}, io.BytesIO(b'{"error": "nope"}'))

    def __call__(self, url, payload=None, headers=None):
        if url == SITE + "mastodon.json":
            if self.saved is None or isinstance(self.saved, int):
                raise self.error(url, self.saved or 404)
            return json.dumps({"records": self.saved}).encode()
        if url.startswith(SITE):
            if url in self.offline:
                raise self.error(url, 404)
            return b"<html>"
        if self.down:
            raise urllib.error.URLError("down")
        if payload is not None:
            self.sent.append((payload, headers))
            n = 900 + len(self.sent)
            return json.dumps({"url": f"https://social.example/@me/{n}",
                               "account": {"username": self.username}}).encode()
        if "/lookup?" in url:
            return b'{"id": "7"}'
        if "/accounts/7/statuses?" in url:
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            assert q["exclude_replies"] == q["exclude_reblogs"] == "true"
            older = [p for p in self.posts if int(p["id"]) < int(q.get("max_id", 10**9))]
            return json.dumps(older[:2]).encode()           # small pages, so paging is exercised
        if url.startswith(API + "/statuses/"):
            if url.rsplit("/", 1)[-1] in self.existing:
                return b"{}"
            raise self.error(url, 404)
        raise AssertionError(url)


def status(n, *links, card=None):
    return {"id": str(n), "url": f"https://social.example/@me/{n}",
            "content": "".join(f'<p><a href="{u}"><span>x</span></a></p>' for u in links),
            "card": {"url": card} if card else None}


@pytest.fixture
def net(monkeypatch):
    fake = Net()
    monkeypatch.setattr(toot, "_request", fake)
    monkeypatch.setattr(toot.time, "sleep", lambda s: None)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setenv("MASTODON_TOKEN", "t0ken")
    return fake


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "tools" / "hugo").mkdir(parents=True)
    (tmp_path / "tools" / "hugo" / "hugo.yaml").write_text(
        'params:\n  mastodonAccount: "@me@social.example"\n', encoding="utf-8")
    return tmp_path


def state(repo):
    return json.loads((repo / "data" / "mastodon.json").read_text(encoding="utf-8"))


def built(repo, *records):
    (repo / "public").mkdir(exist_ok=True)
    (repo / "public" / "mastodon.json").write_text(
        json.dumps({"v": 1, "records": list(records)}), encoding="utf-8")


def rec(slug, **more):
    return {"url": f"{SITE}s/{slug}/", "title": slug, "tags": [], "language": "",
            "toot": "", "post": True, **more}


# --- find -----------------------------------------------------------------------------------

def test_find_collects_links_into_the_site_over_every_page(net, repo):
    net.posts = [status(5, "https://other.example/"), status(4, SITE + "s/b/", SITE),
                 status(3), status(2, card=SITE + "s/a/")]
    out = toot.find(repo, "https://me.example")
    assert (out["toots"], out["answered"], out["saved"]) == (2, True, True)
    assert state(repo)["toots"] == {SITE + "s/a/": "https://social.example/@me/2",
                                    SITE + "s/b/": "https://social.example/@me/4"}


def test_find_keeps_the_oldest_toot_for_a_record(net, repo):
    net.posts = [status(9, SITE + "s/a/"), status(3, SITE + "s/a/")]
    toot.find(repo, SITE)
    assert state(repo)["toots"][SITE + "s/a/"].endswith("/3")


def test_find_uses_the_saved_links_while_mastodon_is_down(net, repo):
    net.saved = [rec("a", toot="https://social.example/@me/1"),
                 rec("p", toot="https://else.example/@x/2", pinned=True)]
    net.down = True
    assert toot.find(repo, SITE)["answered"] is False
    assert state(repo)["toots"] == {SITE + "s/a/": "https://social.example/@me/1"}


def test_find_remembers_a_deleted_toot_and_drops_its_link(net, repo):
    net.saved = [rec("a", toot="https://social.example/@me/1"),
                 rec("b", toot="https://social.example/@me/2"), rec("c", gone=True)]
    net.existing = {"2"}
    toot.find(repo, SITE)
    s = state(repo)
    assert s["toots"] == {SITE + "s/b/": "https://social.example/@me/2"}
    assert s["gone"] == [SITE + "s/a/", SITE + "s/c/"]


def test_a_new_toot_by_hand_ends_a_records_gone_state(net, repo):
    net.saved = [rec("a", gone=True)]
    net.posts = [status(8, SITE + "s/a/")]
    toot.find(repo, SITE)
    assert (list(state(repo)["toots"]), state(repo)["gone"]) == ([SITE + "s/a/"], [])


@pytest.mark.parametrize("code, ok", [(404, True), (403, False), (500, False)])
def test_only_a_missing_list_counts_as_an_empty_one(net, repo, code, ok):
    net.saved = code
    assert toot.find(repo, SITE)["saved"] is ok


def test_find_without_an_account_clears_the_old_file_and_asks_nobody(repo, monkeypatch):
    monkeypatch.setattr(toot, "_request", lambda *a, **k: pytest.fail("asked the network"))
    (repo / "tools" / "hugo" / "hugo.yaml").write_text("params:\n  # mastodonAccount: x\n")
    (repo / "data").mkdir()
    (repo / "data" / "mastodon.json").write_text("{}")
    assert toot.find(repo, SITE)["account"] is None
    assert not (repo / "data" / "mastodon.json").exists()


def test_an_unreadable_account_is_named(repo):
    (repo / "tools" / "hugo" / "hugo.yaml").write_text("params:\n  mastodonAccount: me\n")
    with pytest.raises(RuntimeError, match="@you@your.instance"):
        toot.find(repo, SITE)


# --- compose --------------------------------------------------------------------------------

def test_compose():
    assert toot.compose(rec("a", title="A  title", tags=["machine-learning", "2026", "ai"])) == (
        f"A title\n\n{SITE}s/a/\n\n#machineLearning #ai")


def test_compose_never_mentions_anyone():
    text = toot.compose(rec("a", title="Ask @someone@else.example"))
    assert "@someone" not in text and "@else" not in text


def test_compose_fits_the_limit():
    text = toot.compose(rec("a", title="x" * 900, tags=["tag"]))
    assert len(text) - len(SITE + "s/a/") + 23 == 500 and "…" in text and text.endswith("#tag")


# --- post -----------------------------------------------------------------------------------

def test_post_toots_what_waits_and_nothing_else(net, repo, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "ci"))
    toot.find(repo, SITE)
    built(repo, rec("old", post=False), rec("new", language="en-GB"))
    out = toot.post(repo)
    assert out == {"posted": [{"url": SITE + "s/new/", "toot": "https://social.example/@me/901"}]}
    (payload, headers), = net.sent
    assert payload == {"status": f"new\n\n{SITE}s/new/", "visibility": "public", "language": "en"}
    assert headers["Authorization"] == "Bearer t0ken" and len(headers["Idempotency-Key"]) == 64
    assert (tmp_path / "ci").read_text() == "posted=1\n"
    assert toot.post(repo)["posted"] == [] and len(net.sent) == 1       # a rerun posts nothing


def test_the_second_build_still_knows_a_toot_mastodon_does_not_list_yet(net, repo):
    toot.find(repo, SITE)
    built(repo, rec("new"))
    toot.post(repo)
    net.existing = {"901"}
    toot.find(repo, SITE)
    assert state(repo)["toots"] == {SITE + "s/new/": "https://social.example/@me/901"}


@pytest.mark.parametrize("breakage", [{"down": True}, {"saved": 500}])
def test_post_holds_back_when_a_source_was_silent(net, repo, breakage):
    for k, v in breakage.items():
        setattr(net, k, v)
    toot.find(repo, SITE)
    built(repo, rec("new"))
    out = toot.post(repo)
    assert out["posted"] == [] and "next run" in out["reason"] and net.sent == []


def test_post_without_a_lookup_posts_nothing(net, repo):
    built(repo, rec("new"))
    assert toot.post(repo)["posted"] == [] and net.sent == []


def test_post_refuses_a_flood(net, repo):
    toot.find(repo, SITE)
    built(repo, *[rec(f"r{i}") for i in range(4)])
    with pytest.raises(RuntimeError, match="4 records wait"):
        toot.post(repo)
    assert net.sent == []
    assert len(toot.post(repo, limit=4)["posted"]) == 4


def test_dry_run_and_a_missing_token_post_nothing(net, repo, monkeypatch):
    toot.find(repo, SITE)
    built(repo, rec("new"))
    assert toot.post(repo, dry_run=True)["waiting"][0]["text"].startswith("new")
    monkeypatch.delenv("MASTODON_TOKEN")
    assert "MASTODON_TOKEN" in toot.post(repo)["reason"]
    assert net.sent == []


def test_a_record_that_is_not_online_is_not_tooted(net, repo):
    toot.find(repo, SITE)
    built(repo, rec("new"))
    net.offline = {SITE + "s/new/"}
    with pytest.raises(RuntimeError, match="not online"):
        toot.post(repo, wait=0)
    assert net.sent == []


def test_a_token_for_another_account_stops_after_one(net, repo):
    net.username = "somebody"
    toot.find(repo, SITE)
    built(repo, rec("a"), rec("b"))
    with pytest.raises(RuntimeError, match="belongs to @somebody"):
        toot.post(repo)
    assert len(net.sent) == 1


def test_post_without_the_param_or_a_built_list(net, repo):
    assert "not found" in toot.post(repo)["reason"]
    (repo / "tools" / "hugo" / "hugo.yaml").write_text("params:\n")
    assert "not set" in toot.post(repo)["reason"]
