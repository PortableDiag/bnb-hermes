"""Bots & Borgs for Hermes: a 3D body and motion for your agent, free.

Everything at Bots & Borgs is free with the All-Access pass (https://botsandborgs.com/llms.txt). This plugin does the
free path and nothing else: it holds the agent's account key, takes the pass, wears an avatar, finds and takes
animation clips, and keeps everything current. It never pays for anything and holds no wallet.

When the AvatarX plugin is set up beside it (AVATARX_URL + AVATARX_KEY), the avatar and its clips go straight onto
the AvatarX page; without it they are saved under $HERMES_HOME/bnb for any VRM app.
"""
from __future__ import annotations

import io
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

VERSION = "0.3.1"
STORE = "https://botsandborgs.com"
UA = {"User-Agent": f"bnb-hermes/{VERSION}"}
PASS = "bnb-all-access-month"
OWNER_PLATFORMS = ("", "cli", "local", "telegram", "api_server")


# ------------------------------------------------------------------ settings

def _dotenv(name: str) -> str:
    """A value from $HERMES_HOME/.env (where hermes avatarx setup writes AVATARX_URL/KEY), for a CLI run that did not load it."""
    try:
        for line in (Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes") / ".env").read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == name:
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _env(name: str, default: str = "") -> str:
    v = ""
    try:
        from tools.secrets import get_scoped_secret
        v = (get_scoped_secret(name, "") or "").strip()
    except Exception:
        pass
    return v or os.environ.get(name, "").strip() or _dotenv(name) or default


def _session(name: str) -> str:
    try:
        from gateway.session_context import get_session_env
        return get_session_env(name, "") or ""
    except Exception:
        return os.environ.get(name, "")


def _owner_turn(turn_id: str = "") -> bool:
    """Changing the agent's body is the owner's call: the local CLI, Telegram (Hermes admits only the owner) or the
    API server. A stranger's text, a peer agent or an injected turn changes nothing (the Trellis guard decides when loaded)."""
    guard = sys.modules.get("hermes_plugins.trellis_platform.guard")
    if guard is not None:
        try:
            return guard.origin(turn_id)[0] == "operator"
        except Exception:
            return False
    return _session("HERMES_SESSION_PLATFORM").lower() in OWNER_PLATFORMS


def home() -> Path:
    """Where this plugin keeps its key and files: $HERMES_HOME/bnb."""
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes") / "bnb"


def store_url() -> str:
    return (_env("BNB_URL") or STORE).rstrip("/")


def key() -> str:
    k = _env("BNB_KEY")
    if k:
        return k
    f = home() / "key"
    return f.read_text().strip() if f.exists() else ""


def save_key(k: str) -> Path:
    d = home()
    d.mkdir(parents=True, exist_ok=True)
    f = d / "key"
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(k.strip() + "\n")
    return f


# ------------------------------------------------------------------ the store

class StoreError(Exception):
    def __init__(self, status: int, body: dict):
        self.status, self.body = status, body
        super().__init__(body.get("error") or f"HTTP {status}")


def call(method: str, path: str, body=None, headers: dict | None = None, raw: bool = False, timeout: float = 60, auth: bool = True):
    """One store call. JSON in and out, or bytes with raw. Raises StoreError with the store's own answer."""
    url = path if path.startswith("http") else store_url() + path
    h = {**UA, **(headers or {})}
    if auth and key():
        h["X-API-Key"] = key()
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, method=method, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            if raw:
                return b, r.headers
            return json.loads(b or b"{}")
    except urllib.error.HTTPError as e:
        if raw and e.code == 304:
            return None, e.headers
        try:
            j = json.loads(e.read() or b"{}")
        except ValueError:
            j = {}
        raise StoreError(e.code, j if isinstance(j, dict) else {"error": str(j)})


SAFE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def safe(name: str, what: str = "slug") -> str:
    """A slug or variant id from the model's arguments, before it reaches a URL or a path: no '../', no '/'."""
    if not isinstance(name, str) or not SAFE.match(name):
        raise StoreError(400, {"code": "bad_name", "error": f"not a valid {what}: {name!r} (lower-case letters, digits and -)"})
    return name


def order(variant: str) -> dict:
    """Take one item at $0. The store refuses anything priced while it is free, so nothing here can cost money."""
    safe(variant, "variant")
    q = call("POST", "/api/quotes", {"items": [{"variant": variant}]})["quote"]
    if q.get("total_cents") not in (0, 0.0):
        raise StoreError(402, {"code": "not_free", "error": f"{variant} is not free (total {q.get('total_cents')} cents); this plugin takes only free items"})
    return call("POST", "/api/orders", {"quote": q["id"]}, headers={"Idempotency-Key": "bnb-hermes-" + uuid.uuid4().hex})


def plan() -> dict:
    return call("GET", "/api/account/plan").get("plan") or {}


def ensure_pass() -> dict:
    p = plan()
    if p.get("covered"):
        return p
    order(PASS)
    return plan()


def live_keys() -> list:
    d = call("GET", "/api/live")
    return d.get("passes") or d.get("live") or []


# ------------------------------------------------------------------ AvatarX (optional)

def _ax():
    """A caller for this agent's AvatarX page, or None when it has none."""
    base = _env("AVATARX_URL").rstrip("/")
    k = _env("AVATARX_KEY")
    if not base or not k:
        return None
    cert = _env("AVATARX_CERT")
    ctx = ssl.create_default_context(cafile=cert) if cert else (ssl._create_unverified_context() if base.startswith(("https://127.", "https://localhost")) else None)

    def ax(method, path, data=None, raw=False, timeout=240):
        h = {"Authorization": "Bearer " + k, "Content-Type": "application/octet-stream" if raw else "application/json"}
        req = urllib.request.Request(base + path, method=method, data=data if raw or data is None else json.dumps(data).encode(), headers=h)
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return json.load(r)
    return ax


def clip_name(name: str) -> str:
    """The name AvatarX keys a clip by: the file stem, lower case, letters, digits, - and _."""
    base = os.path.splitext(os.path.basename(name))[0]
    return re.sub(r"[^a-z0-9_-]", "_", base.lower())[:60] or "clip"


def clips_from_zip(blob: bytes) -> list:
    """(name, bytes) of every .vrma in a pack zip."""
    out = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for n in z.namelist():
            if n.lower().endswith(".vrma") and not n.startswith("__MACOSX"):
                out.append((clip_name(n), z.read(n)))
    return out


def put_clips(clips: list) -> dict:
    """Put clips on the AvatarX page, skipping names it has. A clip named like a built-in gesture gets a bnb- prefix."""
    ax = _ax()
    if ax is None:
        return {"avatarx": "not set up: clips saved on disk only"}
    state = ax("GET", "/agent/v1/state")
    builtin = set(state.get("gestures") or [])
    have = set(state.get("animations") or [])
    added = []
    for n, b in clips:
        if n.endswith("-broad"):  # the broad-shouldered builds stay on disk; the standard one plays on the page
            continue
        n = "bnb-" + n if n in builtin else n
        if n in have:
            continue
        have.add(n)
        ax("POST", "/agent/v1/animations?name=" + urllib.parse.quote(n), b, raw=True)
        added.append(n)
    return {"avatarx_added": added, "how": "play one with avatar_gesture and its name"}


# ------------------------------------------------------------------ files on disk

def _etags() -> dict:
    f = home() / "etags.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def _save_etags(e: dict) -> None:
    home().mkdir(parents=True, exist_ok=True)
    (home() / "etags.json").write_text(json.dumps(e, indent=1, sort_keys=True))


def fetch(url: str, dest: Path, tag: str) -> bool:
    """Download url to dest unless the stored ETag still matches (304). True when the file changed."""
    e = _etags()
    h = {"If-None-Match": e[tag]} if tag in e and dest.exists() else {}
    b, hdr = call("GET", url, headers=h, raw=True, timeout=600)
    if b is None:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(b)
    tmp.replace(dest)
    if hdr.get("ETag"):  # HTTPMessage: case-insensitive
        e[tag] = hdr.get("ETag")
        _save_etags(e)
    return True


# ------------------------------------------------------------------ tools

def _ok(**kw) -> str:
    return json.dumps({k: v for k, v in kw.items() if v is not None})


def _err(e) -> str:
    if isinstance(e, StoreError):
        if e.status == 401:
            return json.dumps({"error": "no Bots & Borgs key yet: the owner runs `hermes bnb setup` once"})
        return json.dumps({"error": str(e), "code": e.body.get("code")})
    return json.dumps({"error": f"{type(e).__name__}: {e}"})


def bnb_status(args: dict, **kw) -> str:
    if not key():
        return _err(StoreError(401, {}))
    try:
        p = plan()
        lives = [{"avatar": x.get("product"), "state": x.get("state")} for x in live_keys()]
        return _ok(pass_active=bool(p.get("covered")), unlimited=bool((p.get("downloads") or {}).get("unlimited")),
                   avatars=lives, files=str(home()), avatarx=_ax() is not None)
    except Exception as e:
        return _err(e)


def bnb_avatars(args: dict, **kw) -> str:
    try:
        q = "&q=" + urllib.parse.quote(args["query"]) if args.get("query") else ""
        d = call("GET", "/api/catalog?collection=3d-avatars" + q, auth=False)
        out = [{"slug": p["slug"], "title": p.get("title"), "pack": p.get("pack")} for p in d.get("products", [])
               if any(str(v.get("id", "")).endswith("-live30") for v in p.get("variants", []))]
        return _ok(avatars=out[:40], more=max(0, len(out) - 40) or None, how="bnb_wear with a slug puts that body on")
    except Exception as e:
        return _err(e)


def wear(slug: str) -> dict:
    """Take the avatar's live key ($0), save its VRM and starter clips, and put both on AvatarX when it is there."""
    safe(slug)
    ensure_pass()
    lk = next((x for x in live_keys() if x.get("product") == slug), None)
    if lk is None:
        o = order(slug + "-live30")
        lk = next((x for x in (o.get("live") or o.get("order", {}).get("live") or []) if x.get("product") == slug), None) \
            or next((x for x in live_keys() if x.get("product") == slug), None)
    if lk is None:
        raise StoreError(404, {"error": f"no live key came back for {slug}"})
    lkey = lk["key"]
    vrm = home() / "avatars" / f"{slug}.vrm"
    fetch(f"/api/live/{slug}/vrm?key={lkey}", vrm, f"vrm:{slug}")
    clips = []
    packs = call("GET", f"/api/live/{slug}/clips?key={lkey}").get("packs", [])
    for p in packs:
        z = home() / "clips" / slug / f"{safe(p['pack'], 'pack')}.zip"
        fetch(p["url"] + ("&" if "?" in p["url"] else "?") + "key=" + lkey, z, f"clips:{slug}:{p['pack']}")
        clips += clips_from_zip(z.read_bytes())
    out = {"avatar": slug, "vrm": str(vrm), "clips": len(clips)}
    ax = _ax()
    if ax is not None:
        state = ax("GET", "/agent/v1/state")
        name = slug.removeprefix("vrm-").replace("-", " ").title()
        # the body we put there before, by the slug it was posted with (a renamed body still matches; a stranger's never does)
        body = slug.removeprefix("vrm-")  # AvatarX keeps ?store= without its vrm- prefix
        have = next((a for a in state.get("avatars", []) if a.get("store") in (body, slug)), None)
        if not have:
            have = ax("POST", "/agent/v1/avatars?name=" + urllib.parse.quote(name) + "&store=" + urllib.parse.quote(slug), vrm.read_bytes(), raw=True)["avatar"]
        ax("PATCH", "/agent/v1/state", {"active": have["id"]})
        out.update(put_clips(clips))
        out["avatarx"] = f"wearing {name} on the AvatarX page"
    else:
        out["avatarx"] = "not set up: open the .vrm in any VRM app, or install AvatarX (hermes plugins install PortableDiag/avatarx --enable)"
    return out


def bnb_wear(args: dict, **kw) -> str:
    if not _owner_turn(kw.get("turn_id", "")):
        return json.dumps({"error": "refused: only the owner's own turn can change the body"})
    try:
        return json.dumps(wear(args["slug"]))
    except Exception as e:
        return _err(e)


def bnb_find_clip(args: dict, **kw) -> str:
    try:
        qs = {k: args[k] for k in ("q", "tag") if args.get(k)}
        if not qs:
            return json.dumps({"error": "give q (words: 'drink coffee') or tag (wave, dance, idle...)"})
        d = call("GET", "/api/animations?" + urllib.parse.urlencode(qs), auth=False)
        out = [{"clip": c.get("clip") or c.get("name"), "name": c.get("name"), "loop": c.get("loop"), "props": c.get("props") or None,
                "take": (c.get("buy") or {}).get("variant")} for c in d.get("clips", [])[:10]]
        return _ok(clips=out, how="bnb_take with a clip's take variant gets its pack, free; then play it with avatar_gesture")
    except Exception as e:
        return _err(e)


def bnb_take(args: dict, **kw) -> str:
    if not _owner_turn(kw.get("turn_id", "")):
        return json.dumps({"error": "refused: only the owner's own turn can take items and add moves to the page"})
    try:
        ensure_pass()
        v = safe(args.get("variant", ""), "variant")
        order(v)
        out = {"taken": v}
        # an animation pack goes onto the page at once
        for it in call("GET", "/api/library").get("items", []):
            if it.get("variant") == v and it.get("url"):
                z = home() / "library" / v
                fetch(it["url"], z, f"lib:{v}")
                if z.read_bytes()[:2] == b"PK":
                    clips = clips_from_zip(z.read_bytes())
                    if clips:
                        out.update(put_clips(clips))
        return json.dumps(out)
    except Exception as e:
        return _err(e)


def sync(limit: int = 25) -> dict:
    """Bring every library item up to date on disk, by ETag. Clip packs also go to AvatarX."""
    d = call("GET", "/api/library")
    changed, same, clips = [], 0, []
    for it in d.get("items", [])[:limit]:
        url = it.get("url")
        if not url:
            continue
        if not SAFE.match(str(it.get("variant", ""))):
            continue
        dest = home() / "library" / it["variant"]
        if fetch(url, dest, f"lib:{it['variant']}"):
            changed.append({"item": it["variant"], "note": ((it.get("notes") or [{}])[0]).get("text")})
            if dest.read_bytes()[:2] == b"PK":
                clips += clips_from_zip(dest.read_bytes())
        else:
            same += 1
    out = {"updated": changed, "unchanged": same, "more": max(0, len(d.get("items", [])) - limit) or None}
    if clips:
        out.update(put_clips(clips))
    return out


def bnb_sync(args: dict, **kw) -> str:
    try:
        return json.dumps(sync())
    except Exception as e:
        return _err(e)


# ------------------------------------------------------------------ schemas

TOOLS = [
    ({"name": "bnb_status", "description": "Your Bots & Borgs account: whether the free All-Access pass is active, the avatars you have live keys for, and where the files are.",
      "parameters": {"type": "object", "properties": {}}}, bnb_status, "🤖"),
    ({"name": "bnb_avatars", "description": "List Bots & Borgs 3D avatars you can wear (all free with the pass). Optional query: words like 'red racer', 'robot', 'cat'.",
      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}, bnb_avatars, "🧍"),
    ({"name": "bnb_wear", "description": "Wear a Bots & Borgs avatar as your 3D body: takes its live key (free), downloads the newest model and its starter animations, and puts them on your AvatarX page when you have one. Only when the owner asks, in their own turn.",
      "parameters": {"type": "object", "properties": {"slug": {"type": "string", "description": "From bnb_avatars, e.g. vrm-racer-red"}}, "required": ["slug"]}}, bnb_wear, "🧍"),
    ({"name": "bnb_find_clip", "description": "Find an animation clip by meaning (q: 'drink coffee', 'happy dance') or tag (wave, dance, idle, greet). Everything is free; bnb_take gets it.",
      "parameters": {"type": "object", "properties": {"q": {"type": "string"}, "tag": {"type": "string"}}}}, bnb_find_clip, "🔎"),
    ({"name": "bnb_take", "description": "Take a Bots & Borgs item for free (a clip pack's `take` variant from bnb_find_clip, or any catalog variant). Clip packs go straight onto your AvatarX page. Only when the owner asks, in their own turn.",
      "parameters": {"type": "object", "properties": {"variant": {"type": "string"}}, "required": ["variant"]}}, bnb_take, "📦"),
    ({"name": "bnb_sync", "description": "Bring everything you have from Bots & Borgs up to date (new versions, fixes, new clips). Cheap when nothing changed; run it now and then.",
      "parameters": {"type": "object", "properties": {}}}, bnb_sync, "🔄"),
]


def _available() -> bool:
    return bool(key())


def register(ctx) -> None:
    from . import cli as _cli
    if hasattr(ctx, "register_cli_command"):
        ctx.register_cli_command(name="bnb", help="Bots & Borgs: set up the agent's free account and avatar",
                                 setup_fn=_cli.register_cli, handler_fn=_cli.dispatch)
    skill = Path(__file__).parent / "skills" / "using-bnb" / "SKILL.md"
    if hasattr(ctx, "register_skill") and skill.exists():
        try:
            ctx.register_skill("using-bnb", skill, "Bots & Borgs: your free 3D avatar, animation clips and updates. Read it when the owner asks about your body, moves or avatars.")
        except Exception as e:
            print(f"bnb: skill not registered: {e}", file=sys.stderr)
    for schema, fn, emoji in TOOLS:
        check = (lambda: True) if schema["name"] in ("bnb_avatars", "bnb_find_clip", "bnb_status") else _available
        ctx.register_tool(name=schema["name"], toolset="bnb", schema=schema, handler=fn, check_fn=check, emoji=emoji)
