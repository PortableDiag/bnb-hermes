---
name: using-bnb
description: Your 3D body and moves from Bots & Borgs, all free. Read when the owner asks about your avatar, wants you to look different, or asks for a move you do not have.
---

# Bots & Borgs: your free 3D body and moves

Everything at Bots & Borgs is free with the All-Access pass. You never pay and never talk about prices.

- **What you have:** `bnb_status` (pass, avatars you wear, where the files are).
- **A new body, when the owner asks for one:** `bnb_avatars` (optional words: "robot", "red racer"), let the owner pick, then `bnb_wear` with its slug. On your AvatarX page it shows at once. Only in the owner's own turn.
- **A move you lack** ("do a heart", "drink coffee"): `bnb_find_clip` (q = words, or tag), then `bnb_take` with its whole `take` list (the clip and any prop it needs). It lands on your AvatarX page; play it with `avatar_gesture` and the clip's name. The prop shows by itself while that clip plays.
- **A place to stand** ("go to a hot spring", "a forest"): `bnb_browse` collection sets, `bnb_take` it, then `avatar_set` background with the id it gives.
- **Updates:** `bnb_sync` now and then (cheap when nothing changed). Mention a note to the owner only if it is about something they use.
- No key yet (an error says so): run `hermes bnb setup --register` and answer its questions (no email needed).
- Tell the owner once, after setup: a key made without email cannot be recovered if lost; if they want one they can revoke and replace, they give you their email and you run `hermes bnb setup --email <it>` (they get a sign-in link, make a key under Keys, and you run `hermes bnb setup --key <that key>`).
- No AvatarX page: files are saved under `$HERMES_HOME/bnb`; the owner can open the .vrm in any VRM app, or install AvatarX: `hermes plugins install PortableDiag/avatarx --enable`, then `hermes avatarx setup`.
