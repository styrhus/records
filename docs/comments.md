# Let readers discuss on Mastodon

Each record can carry a small **Discuss on Mastodon** link to a post about it.
Readers reply from their own server, and the conversation lives there. The site
shows the link only: no replies, no script, nothing to moderate.

You need the Postkasse theme (`theme: Postkasse` in `tools/hugo/hugo.yaml`) and a
Mastodon account.

## Turn on the links

Add your account under `params:` in `tools/hugo/hugo.yaml`:

```yaml
params:
  mastodonAccount: "@you@your.instance"
```

Every build now reads the account's public posts. When one of them links to a
record, the record links back. Posts you wrote by hand count, old ones too. If
several posts link to the same record, the oldest is used. Replies and boosts are
ignored.

The link sits at the bottom of a record, beside `Comment` if you use that. It is
never in the PDF, EPUB or booklet.

## Let CI write the posts

1. In Mastodon, open **Preferences → Development → New application**. Tick only
   `write:statuses`, save, and copy the access token.
2. In your repository, add it as an Actions secret named `MASTODON_TOKEN`.
3. Set the day to start from:

   ```yaml
   params:
     mastodonAccount: "@you@your.instance"
     mastodonSince: 2026-12-18
   ```

After each deploy, CI posts about every record dated from that day on that has no
post yet. It then builds and deploys once more, so the link shows. A post is the
title, the link and the record's tags:

```
The one about the boat

https://you.example/s/N-GOF/

#boats #weather
```

Older records are never posted. Without `mastodonSince` or the secret, nothing is.

## One record at a time

In a record's front matter:

```yaml
mastodon: false                                  # no post and no link
mastodon: https://your.instance/@you/1134567890  # link to this post
```

An address works without `mastodonAccount` too.

## Good to know

- **More than three records waiting** stops the run, and nothing is posted. That
  protects your followers from a mistake. Move `mastodonSince` forward, or post
  them yourself with `records toot post --limit 10`.
- **Delete a post** and its link goes away with the next build. CI does not post
  that record again.
- **Unpublish a record** and its post stays up. Delete it in Mastodon.
- **Rename a record's file** and its address changes, so CI sees a new record. Put
  the old post's address in the front matter first.
- **Mastodon is down?** The site still publishes, with the links it already had.
  Posting waits for the next run.
- The site publishes its list of records and posts as `/mastodon.json`. That is
  how the next build remembers them.

## Try it first

```sh
./bin/build.sh
records toot post --dry-run
```

This prints the posts CI would write, and sends nothing.

## Other ways to publish

The Forgejo and Codeberg workflow (`.forgejo/workflows/pages.yml`) posts by
itself. The GitHub and GitLab ones show links but do not post yet. In a workflow of
your own, add these steps after the one that uploads the site, then repeat your
build and upload steps with the same `if:`:

```yaml
- name: Post to Mastodon
  id: toot
  run: PYTHONPATH=tools/others/python python3 -m recordkit toot post --out public
  env:
    MASTODON_TOKEN: ${{ secrets.MASTODON_TOKEN }}

- name: Build with the new toots
  if: steps.toot.outputs.posted != ''
  run: ./bin/build.sh public
```

With `records publish`, run `records toot post` afterwards and publish again.

See also: [make it awesome](awesome.md) and [publish anywhere](publish.md).
