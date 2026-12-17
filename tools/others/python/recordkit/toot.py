# SPDX-FileCopyrightText: 2026 tb4
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One toot per record, and the way back to it — the engine half of "Discuss on Mastodon".

Mastodon itself remembers which record has a toot: `find` reads the account's public posts
before a build and writes every link to this site it meets into data/mastodon.json, where
the theme looks records up. The theme publishes what it resolved as /mastodon.json, and that
list is the memory for what Mastodon cannot tell — an outage, and a toot deleted on purpose.
`post` runs after the site is live and toots the records the published list says have none.

Nothing is posted unless both sources answered: a guess here is a duplicate in public.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from .config import checkout_root, find_hugo_configs
from .publish import _param

TIMEOUT = 20
MAX_PAGES = 50      # of 40 posts each
MAX_POSTS = 3       # waiting toots per run; more means something is wrong
LIVE_WAIT = 180     # seconds a record gets to come online before it is tooted
STATUS_LIMIT = 500  # Mastodon's default; a link always counts as 23
_LINK_COST = 23
_GONE = (404, 410)
_ACCOUNT = re.compile(r"^@?([A-Za-z0-9_.-]+)@([A-Za-z0-9.-]+\.[A-Za-z0-9-]+)$")
_HEADERS = {"User-Agent": "styrhus-records", "Accept": "application/json"}


def _request(url: str, payload: dict | None = None, headers: dict | None = None) -> bytes:
    """The one place that touches the network, and the tests' seam."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    head = dict(_HEADERS, **(headers or {}))
    if data is not None:
        head["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=head)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read()


def _note(text: str) -> None:
    sys.stderr.write(f"records toot: {text}\n")


def _why(e: BaseException) -> str:
    return f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else str(e) or type(e).__name__


def _site_config(repo: Path) -> tuple[Path, str]:
    configs = find_hugo_configs(Path(repo))
    if not configs:
        raise RuntimeError(f"no hugo.yaml found under {repo}")
    return checkout_root(configs[0]), configs[0].read_text(encoding="utf-8")


def account(text: str) -> tuple[str, str] | None:
    """(user, instance) from params.mastodonAccount, None when it is unset."""
    raw = _param(text, "mastodonAccount")
    if not raw:
        return None
    m = _ACCOUNT.match(raw)
    if not m:
        raise RuntimeError(f"params.mastodonAccount is {raw!r} — write it as @you@your.instance")
    return m.group(1), m.group(2)


def _state_path(root: Path) -> Path:
    return root / "data" / "mastodon.json"


def _load(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                    encoding="utf-8")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href") if tag == "a" else None
        if href:
            self.hrefs.append(href)


def site_links(status: dict, site: str) -> list[str]:
    """Every link in a toot that points into `site`, the preview card's included."""
    p = _Links()
    p.feed(status.get("content") or "")
    card = (status.get("card") or {}).get("url")
    return [u for u in [*p.hrefs, *([card] if card else [])]
            if u.startswith(site) and u != site]


def _lookup(user: str, instance: str, site: str) -> dict[str, str]:
    """{link into the site: toot URL} over the account's own public posts; the oldest toot wins."""
    api = f"https://{instance}/api/v1/accounts"
    who = json.loads(_request(f"{api}/lookup?{urllib.parse.urlencode({'acct': user})}"))["id"]
    toots: dict[str, str] = {}
    query = {"limit": 40, "exclude_replies": "true", "exclude_reblogs": "true"}
    for _ in range(MAX_PAGES):
        page = json.loads(_request(f"{api}/{who}/statuses?{urllib.parse.urlencode(query)}"))
        for status in page:                     # newest first, so a later write is an older toot
            for link in site_links(status, site):
                toots[link] = status["url"]
        if not page:
            return toots
        query["max_id"] = page[-1]["id"]
    _note(f"stopped reading after {MAX_PAGES} pages of posts")
    return toots


def _saved(site: str) -> dict:
    """The list the live site carries. No list yet is an empty one; anything else raises."""
    try:
        raw = _request(site + "mastodon.json")
    except urllib.error.HTTPError as e:
        if e.code in _GONE:
            return {"toots": {}, "gone": []}
        raise
    records = json.loads(raw)["records"]
    return {"toots": {r["url"]: r["toot"] for r in records if r.get("toot") and not r.get("pinned")},
            "gone": [r["url"] for r in records if r.get("gone")]}


def _deleted(toot: str) -> bool:
    """True only when the instance says the toot is gone — an unclear answer keeps the link."""
    u = urllib.parse.urlparse(toot)
    try:
        _request(f"https://{u.netloc}/api/v1/statuses/{u.path.rstrip('/').rsplit('/', 1)[-1]}")
    except urllib.error.HTTPError as e:
        return e.code in _GONE
    except (OSError, ValueError):
        return False
    return False


def find(repo: Path, site: str) -> dict:
    """Write data/mastodon.json for the build. Never fails over the network: a site must
    publish while Mastodon is down, so a source that does not answer is noted in the file."""
    root, text = _site_config(repo)
    who = account(text)
    path = _state_path(root)
    if who is None:
        path.unlink(missing_ok=True)            # left over from before the param was unset
        return {"account": None, "toots": 0}
    site = site.rstrip("/") + "/"
    local = _load(path)
    known, gone = dict(local.get("toots") or {}), set(local.get("gone") or [])
    saved_ok = answered = True
    try:
        saved = _saved(site)
        known = {**saved["toots"], **known}
        gone |= set(saved["gone"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        saved_ok = False
        _note(f"{site}mastodon.json could not be read ({_why(e)}) — nothing will be posted")
    try:
        found = _lookup(*who, site)
    except (OSError, ValueError, KeyError, TypeError) as e:
        answered, found = False, {}
        _note(f"{who[1]} did not answer ({_why(e)}) — using the saved links, posting nothing")
    if answered:
        for link in [u for u in known if u not in found]:
            if _deleted(known[link]):
                del known[link]
                gone.add(link)
    toots = {**known, **found}
    state = {"account": "@{}@{}".format(*who), "answered": answered, "saved": saved_ok,
             "toots": toots, "gone": sorted(gone - set(toots))}
    _save(path, state)
    return {"account": state["account"], "toots": len(toots), "gone": len(state["gone"]),
            "answered": answered, "saved": saved_ok}


def _hashtag(tag: str) -> str:
    """`machine-learning` → `#machineLearning`; a tag with no letter is no hashtag at all."""
    head, *rest = [w for w in re.split(r"[\W_]+", str(tag)) if w] or [""]
    word = head + "".join(w[0].upper() + w[1:] for w in rest)
    return f"#{word}" if re.search(r"[^\W\d]", word) else ""


def compose(record: dict) -> str:
    """Title, link, hashtags. An @name in a title is defused: a toot must not ping strangers."""
    tags = " ".join(dict.fromkeys(t for t in map(_hashtag, record.get("tags") or []) if t))
    title = re.sub(r"@(?=\w)", "@\u200b", " ".join(str(record.get("title") or "").split()))
    room = STATUS_LIMIT - _LINK_COST - len("\n\n") - (len(tags) + 2 if tags else 0)
    if room < 40:                               # absurdly many tags: the title matters more
        tags, room = "", STATUS_LIMIT - _LINK_COST - 2
    if len(title) > room:
        title = title[:room - 1].rstrip() + "…"
    return "\n\n".join(p for p in (title, record["url"], tags) if p)


def _wait_until_live(url: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            _request(url, headers={"Accept": "text/html"})
            return
        except OSError as e:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"{url} is not online ({_why(e)}) — not posted") from e
        time.sleep(5)


def _post(instance: str, token: str, record: dict) -> dict:
    payload = {"status": compose(record), "visibility": "public"}
    if record.get("language"):
        payload["language"] = str(record["language"]).split("-")[0].lower()
    try:
        # The key makes a second run within the hour get the same toot back, not a new one.
        return json.loads(_request(
            f"https://{instance}/api/v1/statuses", payload,
            {"Authorization": f"Bearer {token}",
             "Idempotency-Key": hashlib.sha256(record["url"].encode("utf-8")).hexdigest()}))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("error", e.reason)
        except (OSError, ValueError, AttributeError):
            detail = e.reason
        raise RuntimeError(f"{instance} refused the toot: HTTP {e.code} {detail}") from e
    except OSError as e:
        raise RuntimeError(f"{instance} did not take the toot: {_why(e)}") from e


def _tell_ci(posted: list) -> None:
    """`posted=N` for the workflow step that builds again; no line at all when there is nothing."""
    out = os.environ.get("GITHUB_OUTPUT")
    if out and posted:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"posted={len(posted)}\n")


def post(repo: Path, outdir: Path | None = None, *, limit: int = MAX_POSTS,
         dry_run: bool = False, wait: float = LIVE_WAIT) -> dict:
    """Toot the records the built site lists as having none, oldest first."""
    root, text = _site_config(repo)
    who = account(text)

    def nothing(reason: str, **more) -> dict:
        _note(reason)
        return {"posted": [], "reason": reason, **more}

    if who is None:
        return {"posted": [], "reason": "params.mastodonAccount is not set"}
    listing = (Path(outdir) if outdir else root / "public") / "mastodon.json"
    if not listing.is_file():
        return nothing(f"{listing} not found — build the site with theme: Postkasse first")
    built = json.loads(listing.read_text(encoding="utf-8"))
    path = _state_path(root)
    state = _load(path)
    toots = state.get("toots") or {}
    waiting = [r for r in built["records"] if r.get("post") and r["url"] not in toots]
    if not waiting:
        return {"posted": [], "reason": "every record has its toot"}
    texts = [{"url": r["url"], "text": compose(r)} for r in waiting]
    if not (state.get("answered") and state.get("saved")):
        return nothing("a source did not answer before the build — posting waits for the next run",
                       waiting=texts)
    if len(waiting) > limit:
        raise RuntimeError(f"{len(waiting)} records wait for a toot and the limit is {limit} — "
                           "nothing posted. Move params.mastodonSince forward, set "
                           "`mastodon: false` on some, or run it by hand with --limit")
    if dry_run:
        return {"posted": [], "reason": "dry run", "waiting": texts}
    token = os.environ.get("MASTODON_TOKEN", "").strip()
    if not token:
        return nothing("MASTODON_TOKEN is not set — nothing posted", waiting=texts)

    posted: list[dict] = []
    try:
        for record in waiting:
            _wait_until_live(record["url"], wait)
            toot = _post(who[1], token, record)
            toots[record["url"]] = toot["url"]
            posted.append({"url": record["url"], "toot": toot["url"]})
            _save(path, dict(state, toots=toots))
            author = (toot.get("account") or {}).get("username", who[0])
            if author.lower() != who[0].lower():
                raise RuntimeError(f"MASTODON_TOKEN belongs to @{author}, not to @{who[0]} — "
                                   f"stopped after {toot['url']}")
    finally:
        _tell_ci(posted)
    return {"posted": posted}
