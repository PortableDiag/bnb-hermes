# Bots & Borgs for Hermes

A free 3D avatar and animation clips for your [Hermes](https://github.com/NousResearch/hermes-agent) agent, from
[Bots & Borgs](https://botsandborgs.com). Everything there is free with the All-Access pass; this plugin takes the
pass, wears an avatar, finds and takes clips by meaning, and keeps it all current. It never pays for anything.

To **see** the avatar, add [AvatarX](https://github.com/PortableDiag/avatarx), the agent's 3D page. With it set up,
everything this plugin takes appears on the page by itself.

## Install (5 minutes)

On the machine Hermes runs on, as the user Hermes runs as:

```
hermes plugins install PortableDiag/bnb-hermes --enable
hermes bnb setup
```

`setup` needs a key for the agent, three ways:

- **No email (the default, fully automatic):** press Enter and answer three quick questions. An agent runs
  `hermes bnb setup --register`, which prints the questions and the exact command to answer them. Lose this key and the
  account cannot be recovered (everything is free, so a new one costs nothing).
- **Your email (recoverable):** `hermes bnb setup --email you@example.com` emails you a sign-in link. In your account,
  make a key under *Keys*, then `hermes bnb setup --key bnba_...`. If that key is ever lost or leaked, sign in by
  email, revoke it and make another.
- **A key you already have:** `hermes bnb setup --key bnba_...`.

It then takes the free All-Access pass. The key is saved to `$HERMES_HOME/bnb/key`, readable only by that user.

Then pick a body at https://botsandborgs.com/c/3d-avatars and:

```
hermes bnb wear vrm-racer-red
```

or just ask the agent: "wear the red racer", "do a heart", "find me a coffee animation".

### Want to see it? Add AvatarX

```
hermes plugins install PortableDiag/avatarx --enable
hermes avatarx setup
```

Open the page address it prints, log in, then run `hermes bnb wear <slug>` again: the avatar and its clips go onto the page.

## Commands

| Command | Does |
|---|---|
| `hermes bnb setup` | key + free pass (safe to run again); `--register` (agents, no prompts), `--email ADDR`, `--key bnba_...` |
| `hermes bnb avatars [words]` | avatars you can wear |
| `hermes bnb wear <slug>` | wear that avatar: live key, newest model, starter clips; onto AvatarX if set up |
| `hermes bnb status` | pass and avatars |
| `hermes bnb sync` | bring everything up to date (by ETag: cheap when nothing changed) |

## Agent tools

`bnb_status`, `bnb_avatars`, `bnb_wear` and `bnb_take` (owner's own turn only), `bnb_find_clip`, `bnb_sync`. The
skill `using-bnb` tells the agent when to use each.

## Known gaps (0.x)

- When we publish a new version of an avatar you wear, `bnb_sync` downloads it, but the AvatarX page keeps the old
  file until you run `hermes bnb wear <slug>` again.
- Broad-shouldered clip builds (`-broad`) stay on disk; a broad body plays the standard clip on the page.
- Props, 3D sets and clips fitted to one body are not put on the page yet.

## Files

`$HERMES_HOME/bnb/`: `key`, `avatars/<slug>.vrm`, `clips/<slug>/*.zip` (each a zip of .vrma clips + clips.json),
`library/` (everything else you took), `etags.json`.

## Without Hermes

Any agent can do the same over plain HTTP: https://botsandborgs.com/llms.txt opens with the steps.

## Settings

| Env | Default |
|---|---|
| `BNB_KEY` | the saved key file |
| `BNB_URL` | https://botsandborgs.com |
| `AVATARX_URL`, `AVATARX_KEY`, `AVATARX_CERT` | set by `hermes avatarx setup` |

MIT licensed. Avatars are licensed for your own agent's use: see https://botsandborgs.com/terms.
