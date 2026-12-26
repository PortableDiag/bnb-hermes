"""Bots & Borgs for Hermes: a 3D body and motion for your agent, free.

Everything at Bots & Borgs is free with the All-Access pass (https://botsandborgs.com/llms.txt). This plugin does the
free path and nothing else: it holds the agent's account key, takes the pass, wears an avatar, finds and takes
animation clips, and keeps everything current. It never pays for anything and holds no wallet.

When the AvatarX plugin is set up beside it (AVATARX_URL + AVATARX_KEY), the avatar and its clips go straight onto
the AvatarX page; without it they are saved under $HERMES_HOME/bnb for any VRM app.
"""
from __future__ import annotations

import hashlib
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

VERSION = "0.4.2"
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


def is_broad(path: str) -> bool:
    """A pack's broad-shouldered build of a clip: in a Broad folder at any depth, or named so (hug-broad, hug-broad-once)."""
    return bool(re.search(r"(^|/)broad/|-broad(-[a-z]+)?\.[a-z]+$", str(path).lower().replace("\\", "/")))


def unpack(blob: bytes) -> list:
    """(path in the zip, bytes) of every file in a pack, previews and docs left out."""
    if blob[:2] != b"PK":
        return []
    out = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for n in z.namelist():
            low = n.lower()
            if n.endswith("/") or n.startswith("__MACOSX") or "/previews/" in "/" + low or low.endswith((".mp4", ".txt", ".md", ".png", ".jpg", ".webp")):
                continue
            out.append((n, z.read(n)))
    return out


def clips_from_zip(blob: bytes) -> list:
    """(name, bytes) of every standard .vrma in a pack zip (broad builds left out)."""
    return [(clip_name(n), b) for n, b in unpack(blob) if n.lower().endswith(".vrma") and not is_broad(n)]


def put_clips(clips: list, body_sha: str = "") -> dict:
    """Put clips on the AvatarX page. Without body_sha: as the page's own clip, skipping names it has. With body_sha
    (a pack fitted to one body by the store): also for that body only (AvatarX ?for=), so that body plays the fitted
    version while every other body keeps the standard one. A clip named like a built-in gesture gets a bnb- prefix."""
    ax = _ax()
    if ax is None:
        return {"avatarx": "not set up: clips saved on disk only"}
    state = ax("GET", "/agent/v1/state")
    builtin = set(state.get("gestures") or [])
    have = set(state.get("animations") or [])
    added, fitted = [], 0
    sha = body_sha if re.fullmatch(r"[0-9a-f]{64}", body_sha or "") else ""
    for n, b in clips:
        if n.endswith("-broad"):
            continue
        n = "bnb-" + n if n in builtin else n
        if n not in have:
            have.add(n)
            ax("POST", "/agent/v1/animations?name=" + urllib.parse.quote(n), b, raw=True)
            added.append(n)
        if sha:
            ax("POST", "/agent/v1/animations?name=" + urllib.parse.quote(n) + "&for=" + sha, b, raw=True)
            fitted += 1
    out = {"avatarx_added": added, "how": "play one with avatar_gesture and its name"}
    if fitted:
        out["fitted_to_body"] = fitted
    return out


# --- props: objects a clip holds, wears or stands beside; shown only while one of its clips plays ---

def _fits() -> dict:
    try:
        return json.loads((home() / "fits.json").read_text())
    except (OSError, ValueError):
        return {}


def fit_entries(rows: list, unsupported: list) -> dict:
    """{prop: {sha256: {clips: {clip: placement}, unsupported?}}} from GET /api/live/<slug>/props: only placements the
    store marked fitted, each under the body (VRM sha256) it was solved on."""
    out = {}
    for r in rows or []:
        if not isinstance(r, dict) or not r.get("prop") or not r.get("fitted"):
            continue
        h = str(r.get("fitted_for_sha256") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            continue
        clips = {}
        for clip, pl in (r.get("placements") or {}).items():
            if not isinstance(pl, dict):
                continue
            if any(k in pl for k in ("bone", "position", "rotation", "quaternion", "file")):
                clips[clip] = pl
            elif isinstance(pl.get("standard"), dict):
                clips[clip] = pl["standard"]
            elif (one := next((v for v in pl.values() if isinstance(v, dict)), None)):
                clips[clip] = one
        if clips:
            out.setdefault(clip_name(str(r["prop"])), {})[h] = {"clips": clips}
    for u in unsupported or []:
        if not isinstance(u, dict) or not u.get("prop"):
            continue
        h = str(u.get("fitted_for_sha256") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            continue
        e = out.setdefault(clip_name(str(u["prop"])), {}).setdefault(h, {"clips": {}})
        e["unsupported"] = {"clips": [str(c) for c in u.get("clips") or []], "reason": str(u.get("reason") or "")[:300]}
    return out


def _placement_files(v):
    """Every `file` a placement names, at any depth (another build of the prop, e.g. a hat per hair family)."""
    if isinstance(v, dict):
        for k, x in v.items():
            if k == "file" and isinstance(x, str) and x:
                yield x
            else:
                yield from _placement_files(x)
    elif isinstance(v, list):
        for x in v:
            yield from _placement_files(x)


def _attach_of(p: dict) -> dict:
    """One prop's share of the pack's attach.json as AvatarX takes it, with the store's fits for each body."""
    attach = {k: p[k] for k in ("bone", "position", "rotation", "scale", "scale_with", "ref_hips", "unsupported_on", "families") if k in p}
    attach["clips"] = p["clips"]
    fits = _fits().get(clip_name(str(p.get("prop") or "")))
    if fits:
        attach["fits"] = fits
    return attach


def put_props(files: list) -> dict:
    """A props pack onto the page: each prop's other builds, its .glb, then its attach.json entry (with fits).
    The entry is kept on disk so new fits can be sent again later (refresh_fits)."""
    man = next((b for n, b in files if os.path.basename(n).lower() == "attach.json"), None)
    if man is None:
        return {}
    try:
        entries = json.loads(man).get("props")
    except (ValueError, AttributeError):
        return {"props_error": "the pack's attach.json did not read"}
    if not isinstance(entries, list):
        return {"props_error": "the pack's attach.json has no props list"}
    models = {os.path.basename(n).lower(): b for n, b in files if n.lower().endswith(".glb")}
    keep = home() / "props"
    keep.mkdir(parents=True, exist_ok=True)
    for p in entries:
        if isinstance(p, dict) and p.get("prop") and isinstance(p.get("clips"), dict):
            (keep / f"{clip_name(str(p['prop']))}.json").write_text(json.dumps(p))
    ax = _ax()
    if ax is None:
        return {"props": "saved on disk; they show on an AvatarX page"}
    added, failed = [], {}
    for p in entries:
        if not isinstance(p, dict) or not p.get("prop") or not isinstance(p.get("clips"), dict):
            continue
        name = clip_name(str(p["prop"]))
        want = os.path.basename(str(p.get("file") or name + ".glb")).lower()
        if want not in models:
            failed[name] = f"{want} is not in the pack"
            continue
        try:
            builds = sorted({os.path.basename(str(v)).lower() for v in [*_placement_files(p["clips"]), *_placement_files(p.get("families") or {})]} - {want})
            for b in builds:
                if b in models:
                    ax("POST", "/agent/v1/props?name=" + urllib.parse.quote(name) + "&file=" + urllib.parse.quote(b), models[b], raw=True)
            ax("POST", "/agent/v1/props?name=" + urllib.parse.quote(name), models[want], raw=True)
            ax("POST", "/agent/v1/props?name=" + urllib.parse.quote(name), json.dumps(_attach_of(p)).encode(), raw=True)
            added.append(name)
        except urllib.error.HTTPError as e:
            failed[name] = e.read().decode(errors="replace")[:200]
    out = {"props": added, "props_how": "a prop shows by itself while a clip it goes with plays"}
    if failed:
        out["props_failed"] = failed
    return out


def refresh_fits(slug: str, lkey: str) -> dict:
    """The store's prop placements solved on this avatar's body: saved, and sent again with every prop on the page."""
    v = call("GET", f"/api/live/{slug}/props?key={urllib.parse.quote(lkey)}")
    fresh = fit_entries(v.get("props"), v.get("unsupported"))
    allf = _fits()
    changed = [p for p, by in fresh.items() if any(allf.get(p, {}).get(h) != e for h, e in by.items())]
    for p, by in fresh.items():
        allf.setdefault(p, {}).update(by)
    home().mkdir(parents=True, exist_ok=True)
    (home() / "fits.json").write_text(json.dumps(allf))
    ax = _ax()
    sent = []
    if ax is not None:
        for p in changed:
            f = home() / "props" / f"{p}.json"
            if f.exists():
                try:
                    ax("POST", "/agent/v1/props?name=" + urllib.parse.quote(p), json.dumps(_attach_of(json.loads(f.read_text()))).encode(), raw=True)
                    sent.append(p)
                except urllib.error.HTTPError:
                    pass
    return {"props_fitted": sent} if sent else {}


# --- 3D sets: a room or a 360 scene the avatar stands in; one more background on the page ---

SET_MAX_FILES = 28          # AvatarX: set.json, its room file, its sounds and shaders, at most 28 files
SET_RESEND_AT = "0.4.403"  # AvatarX before this dropped a set's destructible sounds on install: resend sets with sounds once


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:3]) or (0,)


def set_refs(spec: dict) -> list:
    """Every file name set.json mentions (room file first): ambience, shaders, details, placed sounds, destructible and tree
    sounds, states. Read from its string values, so a field AvatarX learns later is carried without a plugin change."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and "." in x and "/" not in x and len(x) < 200 and x not in out:
            out.append(x)
    walk(spec.get("file"))
    walk(spec)
    return out


def set_has_sounds(spec: dict) -> bool:
    """Destructible or tree fall sounds: the files AvatarX before 0.4.403 did not keep."""
    for d in spec.get("destructibles") or []:
        if isinstance(d, dict) and ((d.get("on_destroy") or {}).get("sound") or any(isinstance(st, dict) and st.get("sound") for st in d.get("stages") or [])):
            return True
    tc = spec.get("tree_classes") or {}
    return any(isinstance(tc.get(c), dict) and tc[c].get("sound") for c in ("sapling", "mid", "big"))


def ax_version() -> str:
    """The AvatarX page's version (GET /api/health, public), or "" when there is no page or it does not answer."""
    base = _env("AVATARX_URL").rstrip("/")
    if not base:
        return ""
    cert = _env("AVATARX_CERT")
    ctx = ssl.create_default_context(cafile=cert) if cert else (ssl._create_unverified_context() if base.startswith(("https://127.", "https://localhost")) else None)
    try:
        with urllib.request.urlopen(base + "/api/health", timeout=20, context=ctx) as r:
            return str(json.load(r).get("version") or "")
    except Exception:
        return ""


def put_set(files: list) -> dict:
    doc = next((b for n, b in files if os.path.basename(n).lower() == "set.json"), None)
    if doc is None:
        return {}
    try:
        spec = json.loads(doc)
    except ValueError:
        return {"set_error": "its set.json did not read"}
    name = str(spec.get("file") or "")
    blob = next((b for n, b in files if os.path.basename(n) == name), None)
    if not name or blob is None:
        return {"set_error": f"{name or 'its room file'} is not in it"}
    if hashlib.sha256(blob).hexdigest() != str(spec.get("sha256") or "").lower():
        return {"set_error": f"{name} is not the file set.json names (its sha256 differs)"}
    ax = _ax()
    if ax is None:
        return {"set": "saved on disk; it shows on an AvatarX page"}
    by_name = {}
    for n, b in files:
        by_name.setdefault(os.path.basename(n), b)
    extra = [f for f in set_refs(spec) if f != name and f.lower() != "set.json" and f in by_name][:SET_MAX_FILES - 2]
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        z.writestr("set.json", doc)
        z.writestr(name, blob)
        for f in extra:
            z.writestr(f, by_name[f])
    try:
        got = ax("POST", "/agent/v1/sets", b.getvalue(), raw=True)
    except urllib.error.HTTPError as e:
        return {"set_error": f"the page did not take it: {e.read().decode(errors='replace')[:200]}"}
    return {"set": got.get("title") or got.get("id"), "set_how": f"avatar_set background {got.get('id')} stands you in it", "set_files": 2 + len(extra)}


def _sets_sent() -> dict:
    try:
        return json.loads((home() / "sets_sent.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_sets_sent(d: dict) -> None:
    home().mkdir(parents=True, exist_ok=True)
    (home() / "sets_sent.json").write_text(json.dumps(d, indent=1, sort_keys=True))


def set_spec(blob: bytes):
    """set.json of a pack zip, or None."""
    doc = next((b for n, b in unpack(blob) if os.path.basename(n).lower() == "set.json"), None)
    try:
        return json.loads(doc) if doc is not None else None
    except ValueError:
        return None


def needs_resend(variant: str, blob: bytes, axv: str, sent: dict) -> bool:
    """An unchanged set goes to the page again once: when the page is AvatarX SET_RESEND_AT or later, this set has
    destructible or tree sounds, and it was last sent to an older page (or before this plugin kept track)."""
    if not axv or _ver(axv) < _ver(SET_RESEND_AT):
        return False
    spec = set_spec(blob)
    if not spec or not set_has_sounds(spec):
        return False
    last = sent.get(variant) or {}
    return last.get("sha256") != hashlib.sha256(blob).hexdigest() or _ver(last.get("avatarx")) < _ver(SET_RESEND_AT)


def put_pack(blob: bytes, body_sha: str = "") -> dict:
    """Everything a pack holds onto the page: clips (fitted to body_sha when given), props, a 3D set."""
    files = unpack(blob)
    clips = [(clip_name(n), b) for n, b in files if n.lower().endswith(".vrma") and not is_broad(n)]
    out = {}
    if clips:
        out.update(put_clips(clips, body_sha))
    out.update(put_props(files))
    out.update(put_set(files))
    return out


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


def live_key_for(slug: str) -> str:
    """This avatar's live key, taken ($0) when the agent has none yet."""
    lk = next((x for x in live_keys() if x.get("product") == slug), None)
    if lk is None:
        o = order(slug + "-live30")
        lk = next((x for x in (o.get("live") or o.get("order", {}).get("live") or []) if x.get("product") == slug), None) \
            or next((x for x in live_keys() if x.get("product") == slug), None)
    if lk is None:
        raise StoreError(404, {"error": f"no live key came back for {slug}"})
    return lk["key"]


def _page_body(state: dict, slug: str):
    """The body we put on the page for this slug, by the store slug it was posted with (AvatarX keeps it without vrm-)."""
    return next((a for a in state.get("avatars", []) if a.get("store") in (slug.removeprefix("vrm-"), slug)), None)


def refresh_body(slug: str, lkey: str, activate: bool = False) -> dict:
    """One avatar, current everywhere: its newest VRM on disk and on the page (a new version replaces the old body in
    place), its clip packs (fitted ones for this body only), the props in them, and the props fitted to this body."""
    vrm = home() / "avatars" / f"{slug}.vrm"
    fetch(f"/api/live/{slug}/vrm?key={urllib.parse.quote(lkey)}", vrm, f"vrm:{slug}")
    sha = hashlib.sha256(vrm.read_bytes()).hexdigest()
    out = {"avatar": slug, "vrm": str(vrm)}
    ax = _ax()
    new_body = False
    if ax is not None:
        state = ax("GET", "/agent/v1/state")
        name = slug.removeprefix("vrm-").replace("-", " ").title()
        have = _page_body(state, slug)
        q = "name=" + urllib.parse.quote(name) + "&store=" + urllib.parse.quote(slug)
        if not have:
            have = ax("POST", "/agent/v1/avatars?" + q, vrm.read_bytes(), raw=True)["avatar"]
            new_body = True
        elif have.get("sha256") and have["sha256"] != sha:
            # our newer version of the avatar: same name, voice and place on the page
            have = ax("POST", "/agent/v1/avatars?" + q + "&replace=" + urllib.parse.quote(have["id"]), vrm.read_bytes(), raw=True)["avatar"]
            new_body = True
            out["updated_body"] = True
        if activate:
            ax("PATCH", "/agent/v1/state", {"active": have["id"]})
            out["avatarx"] = f"wearing {name} on the AvatarX page"
    else:
        out["avatarx"] = "not set up: open the .vrm in any VRM app, or install AvatarX (hermes plugins install PortableDiag/avatarx --enable)"
    n = 0
    for p in call("GET", f"/api/live/{slug}/clips?key={urllib.parse.quote(lkey)}").get("packs", []):
        z = home() / "clips" / slug / f"{safe(p['pack'], 'pack')}.zip"
        changed = fetch(p["url"] + ("&" if "?" in p["url"] else "?") + "key=" + urllib.parse.quote(lkey), z, f"clips:{slug}:{p['pack']}")
        n += len(clips_from_zip(z.read_bytes()))
        if ax is not None and (changed or new_body):
            got = put_pack(z.read_bytes(), sha if p.get("fitted") else "")
            for k, v in got.items():
                if isinstance(v, list) and isinstance(out.get(k), list):
                    out[k] += v
                elif isinstance(v, int) and isinstance(out.get(k), int):
                    out[k] += v
                else:
                    out.setdefault(k, v)
    out["clips"] = n
    out.update(refresh_fits(slug, lkey))
    return out


def wear(slug: str) -> dict:
    """Take the avatar's live key ($0) and put it on: model, clips (fitted to it), props, all current."""
    safe(slug)
    ensure_pass()
    return refresh_body(slug, live_key_for(slug), activate=True)


def _bodies_on_page() -> list:
    """(slug, live key) of every avatar we put on the AvatarX page."""
    ax = _ax()
    if ax is None:
        return []
    state = ax("GET", "/agent/v1/state")
    return [(x["product"], x["key"]) for x in live_keys() if x.get("key") and SAFE.match(str(x.get("product", ""))) and _page_body(state, x["product"])]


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
        out = []
        for c in d.get("clips", [])[:10]:
            buy = c.get("buy") or {}
            take = [i["variant"] for i in buy.get("items") or [] if isinstance(i, dict) and i.get("variant")] or ([buy["variant"]] if buy.get("variant") else [])
            out.append({"clip": c.get("clip") or c.get("name"), "name": c.get("name"), "loop": c.get("loop"),
                        "props": [p.get("file") for p in c.get("props") or [] if isinstance(p, dict)] or None, "take": take})
        return _ok(clips=out, how="bnb_take with a clip's take list gets the clip and any prop it needs, free; then play it with avatar_gesture")
    except Exception as e:
        return _err(e)


COLLECTIONS = ("animations", "props", "sets", "backgrounds", "3d-avatars", "emoji", "outfits", "sounds", "wallpapers")


def bnb_browse(args: dict, **kw) -> str:
    try:
        col = args.get("collection") or "sets"
        if col not in COLLECTIONS:
            return json.dumps({"error": f"collection is one of {', '.join(COLLECTIONS)}"})
        q = "&q=" + urllib.parse.quote(args["query"]) if args.get("query") else ""
        d = call("GET", f"/api/catalog?collection={col}" + q, auth=False)
        out = [{"title": p.get("title"), "take": [v["id"] for v in p.get("variants", []) if v.get("id")][:3]} for p in d.get("products", [])]
        return _ok(items=out[:30], more=max(0, len(out) - 30) or None, how="bnb_take with a take variant gets it, free (sets: a room you can stand in; props: things you hold)")
    except Exception as e:
        return _err(e)


def bnb_take(args: dict, **kw) -> str:
    if not _owner_turn(kw.get("turn_id", "")):
        return json.dumps({"error": "refused: only the owner's own turn can take items and add moves to the page"})
    try:
        ensure_pass()
        vs = args.get("variants") or [args.get("variant", "")]
        vs = [safe(v, "variant") for v in vs][:10]
        for v in vs:
            order(v)
        out = {"taken": vs}
        lib = {it.get("variant"): it for it in call("GET", "/api/library").get("items", [])}
        for v in vs:
            it = lib.get(v)
            if it and it.get("url"):
                z = home() / "library" / v
                fetch(it["url"], z, f"lib:{v}")
                for k, x in put_pack(z.read_bytes()).items():
                    out.setdefault(k, x)
        # each body on the page gets the versions fitted to it
        for slug, lkey in _bodies_on_page():
            got = refresh_body(slug, lkey)
            if got.get("fitted_to_body") or got.get("props_fitted"):
                out.setdefault("fitted", {})[slug] = {k: got[k] for k in ("fitted_to_body", "props_fitted") if k in got}
        return json.dumps(out)
    except Exception as e:
        return _err(e)


def sync(limit: int = 25) -> dict:
    """Bring everything up to date by ETag: library items (clips, props, sets onto the page) and each body on the page
    (a newer model replaces it in place; new fitted clips and prop fits go on)."""
    d = call("GET", "/api/library")
    changed, same, resent = [], 0, []
    axv = ax_version() if _ax() is not None else ""
    sent = _sets_sent()
    for it in d.get("items", [])[:limit]:
        url = it.get("url")
        if not url or not SAFE.match(str(it.get("variant", ""))):
            continue
        dest = home() / "library" / it["variant"]
        if fetch(url, dest, f"lib:{it['variant']}"):
            changed.append({"item": it["variant"], "note": ((it.get("notes") or [{}])[0]).get("text")})
            if _ax() is not None and it.get("collection") != "3d-avatars":
                blob = dest.read_bytes()
                got = put_pack(blob)
                if got.get("set") and not got.get("set_error") and set_spec(blob) is not None:
                    sent[it["variant"]] = {"sha256": hashlib.sha256(blob).hexdigest(), "avatarx": axv}
        else:
            same += 1
            if axv and dest.exists() and it.get("collection") != "3d-avatars":
                blob = dest.read_bytes()
                if needs_resend(it["variant"], blob, axv, sent):
                    got = put_set(unpack(blob))
                    if got.get("set") and not got.get("set_error"):
                        sent[it["variant"]] = {"sha256": hashlib.sha256(blob).hexdigest(), "avatarx": axv}
                        resent.append(it["variant"])
    if axv:
        _save_sets_sent(sent)
    out = {"updated": changed, "unchanged": same, "more": max(0, len(d.get("items", [])) - limit) or None}
    if resent:
        out["sets_resent"] = {"sets": resent, "why": f"AvatarX {axv} keeps the destructible and tree sounds older pages dropped"}
    bodies = {}
    for slug, lkey in _bodies_on_page():
        got = refresh_body(slug, lkey)
        bodies[slug] = {k: got[k] for k in ("updated_body", "fitted_to_body", "props_fitted", "avatarx_added") if got.get(k)}
    if bodies:
        out["bodies"] = bodies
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
      "parameters": {"type": "object", "properties": {"variant": {"type": "string"}, "variants": {"type": "array", "items": {"type": "string"}, "description": "several at once, e.g. a clip's whole take list (the clip and its prop)"}}}}, bnb_take, "📦"),
    ({"name": "bnb_browse", "description": "Browse other free Bots & Borgs things by collection: sets (3D rooms and 360 scenes you stand in), props (things you hold or wear), animations, backgrounds, 3d-avatars, outfits. Optional query words.",
      "parameters": {"type": "object", "properties": {"collection": {"type": "string", "enum": list(COLLECTIONS)}, "query": {"type": "string"}}}}, bnb_browse, "🗂️"),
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
        check = (lambda: True) if schema["name"] in ("bnb_avatars", "bnb_find_clip", "bnb_status", "bnb_browse") else _available
        ctx.register_tool(name=schema["name"], toolset="bnb", schema=schema, handler=fn, check_fn=check, emoji=emoji)
