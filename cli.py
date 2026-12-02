"""`hermes bnb ...`: give this agent a free Bots & Borgs account and a 3D body.

    hermes bnb setup                 a key for this agent (paste one, or answer three quick questions), then the free pass
    hermes bnb setup --key bnba_...  use a key made at https://botsandborgs.com/account (Keys)
    hermes bnb setup --email ADDR    the owner's email route: a sign-in link, then a key they can revoke and replace
    hermes bnb setup --register      no prompts (for an agent): prints the questions and the command to answer them
    hermes bnb avatars [words]       avatars you can wear
    hermes bnb wear vrm-racer-red    wear that avatar (on the AvatarX page when it is set up)
    hermes bnb status                what the agent has
    hermes bnb sync                  bring everything up to date

Run it as the user Hermes runs as. Safe to run again: it keeps the key.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import StoreError, call, ensure_pass, home, key, live_keys, save_key, store_url, sync, wear


def register_cli(parser: argparse.ArgumentParser) -> None:
    subs = parser.add_subparsers(dest="bnb_command", required=False)
    p = subs.add_parser("setup", help="A free Bots & Borgs account for this agent, and the All-Access pass")
    p.add_argument("--key", help="an agent key (bnba_...) made at https://botsandborgs.com/account")
    p.add_argument("--label", default="hermes", help="a name for this agent's key")
    p.add_argument("--register", action="store_true", help="no prompts: print the store's three questions and the exact command to answer them")
    p.add_argument("--challenge", help="the challenge id --register printed")
    p.add_argument("--answer", action="append", default=[], help="an answer, in question order (give it three times)")
    p.add_argument("--email", help="the owner's email instead: we send them a sign-in link; they make a key there (recoverable by email)")
    w = subs.add_parser("wear", help="Wear an avatar (its slug, from https://botsandborgs.com/c/3d-avatars)")
    w.add_argument("slug")
    a = subs.add_parser("avatars", help="List avatars you can wear (all free)")
    a.add_argument("query", nargs="?", default="")
    subs.add_parser("status", help="What this agent has")
    subs.add_parser("sync", help="Bring everything up to date")


def dispatch(args: argparse.Namespace) -> int:
    sub = getattr(args, "bnb_command", None) or "status"
    try:
        return {"setup": _setup, "wear": _wear, "avatars": _avatars, "status": _status, "sync": _sync}[sub](args)
    except StoreError as e:
        print(f"bnb: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _register(label: str) -> str:
    """Make an agent account: the store asks three short questions a person or agent answers in plain words."""
    for _ in range(3):
        ch = call("GET", "/api/account/register", auth=False)
        print("Bots & Borgs asks three quick questions (answer each with just the word or number):")
        answers = [{"id": q["id"], "answer": input(f"  {q['question']} ").strip()} for q in ch["questions"]]
        try:
            r = call("POST", "/api/account/register", {"challenge_id": ch["challenge_id"], "answers": answers, "label": label}, auth=False)
            return r["key"]
        except StoreError as e:
            if e.body.get("code") in ("challenge_failed", "challenge_used"):
                print("  Not quite; here are new questions.")
                continue
            raise
    raise SystemExit("bnb: three tries failed; make a key at https://botsandborgs.com/account (Keys) and run: hermes bnb setup --key bnba_...")


EMAIL_ROUTE = ("Optional, for the owner: a key made from an email account can be revoked and replaced by signing in with "
               "that email; a key made without email cannot be recovered if lost. To switch: hermes bnb setup --email <owner's email>")


def _email(addr: str) -> int:
    """The email route: the store emails the owner a sign-in link; they make the agent's key in their account."""
    nxt = (f"Open the sign-in link we emailed to {addr}, go to Keys in your account, make a key named hermes, "
           f"then run: hermes bnb setup --key bnba_...")
    try:
        call("POST", "/api/account/magic", {"email": addr}, headers={"X-BnB-Acct": "1"}, auth=False)
    except StoreError as e:
        nxt = (f"We could not send the link ({e}). Sign in at {store_url()}/account with {addr} instead, make a key "
               f"named hermes under Keys, then run: hermes bnb setup --key bnba_...")
    print(json.dumps({"route": "email", "for_the_owner": nxt}, indent=1))
    return 3


def _setup(args) -> int:
    if args.email:
        return _email(args.email)
    k = args.key or key()
    if not k and args.challenge:
        r = call("POST", "/api/account/register", {"challenge_id": args.challenge, "label": args.label,
                 "answers": [{"id": i + 1, "answer": a} for i, a in enumerate(args.answer)]}, auth=False)
        k = r["key"]
    elif not k and (args.register or not sys.stdin.isatty()):
        # an agent running this: no prompt to hang on; it answers the questions itself
        ch = call("GET", "/api/account/register", auth=False)
        ans = " ".join("--answer '<answer " + str(q["id"]) + ">'" for q in ch["questions"])
        print(json.dumps({"questions": ch["questions"],
                          "next": f"hermes bnb setup --challenge {ch['challenge_id']} {ans}",
                          "note": "answer each with just the word or number (Mars, 190, Paris), not a sentence; one --answer per question, in order, soon (one try per question set)",
                          "or_email": "if the owner wants a key they can revoke and replace by email: hermes bnb setup --email <their email>"}, indent=1))
        return 3
    if not k:
        print("This agent needs a Bots & Borgs key. Three ways:")
        print("  Enter        make one now, no email (answer three quick questions)")
        print(f"  bnba_...     paste a key made at {store_url()}/account (Keys)")
        print("  an email     we email you a sign-in link; a key from your account can be revoked and replaced by email")
        k = input("> ").strip()
        if "@" in k:
            return _email(k)
        if not k:
            k = _register(args.label)
    if not k.startswith("bnba_"):
        raise SystemExit("bnb: that is not an agent key (they start with bnba_)")
    f = save_key(k)
    p = ensure_pass()
    print(f"Key saved to {f} (only this user can read it).")
    print("All-Access pass: " + ("active, free, no limit" if p.get("covered") else "NOT active: " + json.dumps(p)))
    if not args.key and not getattr(args, "email", None):
        print(EMAIL_ROUTE)
    print("Next: hermes bnb wear <slug> (list: hermes bnb avatars), or ask the agent to.")
    return 0 if p.get("covered") else 1


def _wear(args) -> int:
    out = wear(args.slug)
    print(json.dumps(out, indent=1))
    return 0


def _avatars(args) -> int:
    from . import bnb_avatars
    for x in json.loads(bnb_avatars({"query": args.query})).get("avatars", []):
        print(f"{x['slug']:40} {x.get('title') or ''}")
    return 0


def _status(args) -> int:
    if not key():
        print("No key yet: run hermes bnb setup")
        return 1
    p = call("GET", "/api/account/plan").get("plan") or {}
    print(f"Store: {store_url()}  files: {home()}")
    print("All-Access pass: " + ("active" if p.get("covered") else "not active (hermes bnb setup takes it, free)"))
    for x in live_keys():
        print(f"  avatar {x.get('product')}: {x.get('state')}")
    return 0


def _sync(args) -> int:
    print(json.dumps(sync(limit=500), indent=1))
    return 0
