# Join a webring

A webring is a circle of websites. Every member carries two small links, one to
the previous site and one to the next, so a reader can wander from one personal
site to another with no search engine in between. The idea is from 1994, and it
still works.

The [IndieWeb Webring](https://xn--sr8hvo.ws) (🕸💍.ws) is the ring for people who
publish on their own domain. Marty McGuire started it in 2018 and still runs it.
Joining is free, and members agree to the
[IndieWeb code of conduct](https://indieweb.org/code-of-conduct).

## What you need

- **The Postkasse theme.** Set `theme: Postkasse` in `tools/hugo/hugo.yaml`.
  Fuglekasse stays minimal and ignores these settings.
- **A site at the root of a domain**, like `https://you.example/`. See
  [why the domain root](#why-the-domain-root) if yours lives in a subfolder.
- **A way to prove the site is yours**: an account at Codeberg, GitHub or GitLab,
  an email address, or [an SSH key](#sign-in-with-an-ssh-key) if you want no
  account involved.

## Set it up

Add this under `params:` in `tools/hugo/hugo.yaml`:

```yaml
params:
  webringURL: https://xn--sr8hvo.ws
  relMe: [https://codeberg.org/you]
```

Copy the ring's address as it stands. `xn--sr8hvo.ws` is the plain-text spelling
of 🕸💍.ws, and the ring's link check does not recognise the emoji spelling.

`webringURL` puts `← IndieWeb Webring →` in the footer of every page. `relMe`
lists the profiles that are you, as hidden links on the front page.

Then, in this order:

1. **Link back.** Add your site's address to the profile you listed. The link has
   to go both ways, or anyone could claim to be you. An email address
   (`relMe: ["mailto:you@example.com"]`) skips this step: you get a code by mail.
   It does put the address in your page's source, where spam robots can find it.
2. **Publish**, and check that the arrows show in the footer.
3. **Sign in** at [the ring](https://xn--sr8hvo.ws) with your site's address. It
   sends you to your profile's login to confirm that the site is yours.
4. **Press "Check links now!"** on the dashboard. It should say your site is
   active.

## Sign in with an SSH key

This way needs no account and no link to a profile. You publish a public key on
your site and prove that you hold the private one. It replaces `relMe` and step 1
above; you still need `webringURL`.

Make a key just for this, with an empty comment so it carries no name:

```sh
ssh-keygen -t ed25519 -C "" -f ~/.ssh/indielogin
cp ~/.ssh/indielogin.pub static/ssh.pub
```

Run the second line from the top of your repo. Only the `.pub` file goes there;
the other one is the private key and stays on your machine. You could use a key
you already have, but then anyone can match it with the same key elsewhere, on
your forge profile for instance.

Point to the key from your front page. Create
`tools/hugo/layouts/_partials/head-extra.html`, or add the line if you already
have the file:

```html
{{ if .IsHome }}<link rel="ssh-key" href="/ssh.pub">{{ end }}
```

Publish, and sign in at [the ring](https://xn--sr8hvo.ws) with your site's
address. When the page asks for your SSH key, leave it open and run this with your
own domain:

```sh
ssh -i ~/.ssh/indielogin you.example@ssh.indielogin.com
```

The first time, `ssh` asks whether you trust the server. Compare the fingerprint
with the one on [IndieLogin's SSH page](https://indielogin.com/setup/ssh-key).
Then it shows which sign-in you are about to confirm. If it is the one you just
started, press Enter, and the page in your browser carries on by itself.

IndieLogin is the service the ring uses for signing in. It sees only that you hold
the private key, never the key itself.

## Say who you are

The ring has a [directory](https://xn--sr8hvo.ws/directory) of members who have a
profile on their front page. To appear there, add one:

```yaml
params:
  hCard:
    name: Your Name
    photo: me.jpg
    note: A short bio.
```

It shows as a small line in the front page's footer. `photo` is a file in the
repo's `static/` folder. Every field is optional, and without a `name` the line
shows the site's title.

Behind it is an [h-card](https://indieweb.org/h-card), a common way to mark up a
profile, so other IndieWeb tools can read it too.

Publish, then press "Check for updated profile" on the ring's dashboard. Press it
again whenever you change something here.

This is public: name, photo and bio stand on your front page, and the ring keeps
a copy. "Remove my profile" on the dashboard takes you out of the directory. You
can be a member without any of it.

## Staying in, and leaving

The ring comes back to look for the arrows: often in the first weeks, then about
once a month. If they are gone, or your site is down, it stops sending readers to
you. Put them back and the next check lets you in again. After about three months
without them it stops looking, and you have to press "Check links now!" yourself.

To leave, remove `webringURL`, publish, and press "Check links now!" so the ring
notices at once.

## Why the domain root

When a reader clicks an arrow, the ring looks at which site they came from to
find your neighbours. Browsers pass on only the domain, not the rest of the
address. From `https://you.codeberg.page/records/` the ring sees
`https://you.codeberg.page/`, does not know it, and sends the reader to a random
member instead.

The links still work that way, they just lead nowhere in particular. A custom
domain fixes it, and so does a repository named `pages`, which Codeberg serves at
the root. See [publish anywhere](publish.md).

## Other rings

Any ring whose links end in `/previous` and `/next` works the same way. Give its
address and name:

```yaml
params:
  webringURL: https://ring.example
  webringName: The Example Ring
```

One ring at a time. How you sign up is up to that ring.

## Good to know

- All of it is off until you set it.
- The PDF, EPUB and booklet never carry the ring or the profile, and the ring
  links are left out when someone prints a page.
- The same `relMe` links help elsewhere: Mastodon, for one, uses them to show a
  profile link as verified. Mastodon cannot sign you in to the ring, though, so
  list it beside one of the others.

See also: [make it awesome](awesome.md) for the rest of the footer, and
[publish anywhere](publish.md).
