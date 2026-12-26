"""Set sending: every file set.json names goes to AvatarX, and sets with destructible or tree sounds go again once when the
page is AvatarX 0.4.403 or later (older pages dropped those sounds on install). Run: python3 -m unittest discover -s tests"""
import hashlib, importlib.util, io, json, os, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bnb", HERE / "__init__.py", submodule_search_locations=[str(HERE)])
bnb = importlib.util.module_from_spec(spec); sys.modules["bnb"] = bnb; spec.loader.exec_module(bnb)

ROOM = b"glTF-room-bytes"


def pack(spec_extra=None, files=None):
    s = {"version": 1, "title": "Yard", "kind": "mesh", "file": "room.glb", "sha256": hashlib.sha256(ROOM).hexdigest()}
    s.update(spec_extra or {})
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("yard/set.json", json.dumps(s))
        z.writestr("yard/room.glb", ROOM)
        for n, d in (files or {}).items():
            z.writestr("yard/" + n, d)
        z.writestr("yard/README.txt", "docs")
    return b.getvalue()


SOUNDY = {"destructibles": [{"id": "wall", "on_destroy": {"sound": {"file": "crash.ogg"}}, "stages": [{"sound": "crack.ogg"}]}],
          "tree_classes": {"big": {"sound": {"file": "timber.ogg"}}}, "ambience": {"file": "wind.ogg", "volume": 0.5}}
SOUNDY_FILES = {"crash.ogg": b"OggS1", "crack.ogg": b"OggS2", "timber.ogg": b"OggS3", "wind.ogg": b"OggS4", "unused.ogg": b"OggS5"}


class Sets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"HERMES_HOME": self.tmp.name})
        self.env.start()
        self.posts = []

        def ax(method, path, data=None, raw=False, timeout=240):
            self.posts.append((method, path, data))
            return {"id": "set-1", "title": "Yard"}
        self.ax = mock.patch.object(bnb, "_ax", return_value=ax)
        self.ax.start()

    def tearDown(self):
        self.ax.stop(); self.env.stop(); self.tmp.cleanup()

    def sent_names(self):
        with zipfile.ZipFile(io.BytesIO(self.posts[-1][2])) as z:
            return sorted(z.namelist())

    def test_every_named_file_goes_with_the_set(self):
        got = bnb.put_set(bnb.unpack(pack(SOUNDY, SOUNDY_FILES)))
        self.assertEqual(got["set_files"], 6)
        self.assertEqual(self.sent_names(), ["crack.ogg", "crash.ogg", "room.glb", "set.json", "timber.ogg", "wind.ogg"], "unused files stay home")
        with zipfile.ZipFile(io.BytesIO(self.posts[-1][2])) as z:
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist()), "AvatarX takes stored zips")

    def test_the_file_cap_holds(self):
        many = {f"s{i}.ogg": b"OggS" for i in range(40)}
        spec_x = {"sounds": [{"id": f"s{i}", "file": f"s{i}.ogg"} for i in range(40)]}
        bnb.put_set(bnb.unpack(pack(spec_x, many)))
        self.assertEqual(len(self.sent_names()), bnb.SET_MAX_FILES)

    def test_sounds_detected(self):
        self.assertTrue(bnb.set_has_sounds(SOUNDY))
        self.assertTrue(bnb.set_has_sounds({"tree_classes": {"mid": {"sound": "fall.ogg"}}}))
        self.assertTrue(bnb.set_has_sounds({"destructibles": [{"stages": [{}, {"sound": "x.ogg"}]}]}))
        self.assertFalse(bnb.set_has_sounds({"ambience": {"file": "wind.ogg"}}), "ambience always installed")
        self.assertFalse(bnb.set_has_sounds({"destructibles": [{"id": "crate"}]}))

    def test_resend_once_on_a_new_enough_page(self):
        blob = pack(SOUNDY, SOUNDY_FILES)
        sha = hashlib.sha256(blob).hexdigest()
        self.assertTrue(bnb.needs_resend("yard", blob, "0.4.403", {}), "never tracked: send again")
        self.assertTrue(bnb.needs_resend("yard", blob, "0.5.0", {"yard": {"sha256": sha, "avatarx": "0.4.402"}}), "sent to an older page")
        self.assertFalse(bnb.needs_resend("yard", blob, "0.4.403", {"yard": {"sha256": sha, "avatarx": "0.4.403"}}), "already sent to a fixed page")
        self.assertFalse(bnb.needs_resend("yard", blob, "0.4.410", {"yard": {"sha256": sha, "avatarx": "0.4.405"}}), "later versions do not resend")
        self.assertFalse(bnb.needs_resend("yard", blob, "0.4.402", {}), "an older page would drop them again")
        self.assertFalse(bnb.needs_resend("yard", blob, "", {}), "no page")
        self.assertFalse(bnb.needs_resend("yard", pack({}, {}), "0.4.403", {}), "no destructible or tree sounds: nothing to fix")
        self.assertFalse(bnb.needs_resend("clip", b"PK\x05\x06" + b"\0" * 18, "0.4.403", {}), "not a set")

    def test_sync_resends_unchanged_sets_once(self):
        blob = pack(SOUNDY, SOUNDY_FILES)
        lib = home_lib = Path(self.tmp.name) / "bnb" / "library"
        lib.mkdir(parents=True)
        (lib / "set-yard").write_bytes(blob)
        library = {"items": [{"variant": "set-yard", "url": "/x", "collection": "sets"}, {"variant": "clip-wave", "url": "/y", "collection": "animations"}]}
        with mock.patch.object(bnb, "call", return_value=library), mock.patch.object(bnb, "fetch", return_value=False), \
                mock.patch.object(bnb, "ax_version", return_value="0.4.403"), mock.patch.object(bnb, "_bodies_on_page", return_value=[]):
            out = bnb.sync()
            self.assertEqual(out.get("sets_resent", {}).get("sets"), ["set-yard"])
            self.assertEqual(len(self.posts), 1)
            self.assertIn("crash.ogg", self.sent_names())
            out = bnb.sync()
            self.assertNotIn("sets_resent", out, "once only")
            self.assertEqual(len(self.posts), 1)
        saved = json.loads((Path(self.tmp.name) / "bnb" / "sets_sent.json").read_text())
        self.assertEqual(saved["set-yard"]["avatarx"], "0.4.403")

    def test_sync_on_an_old_page_does_not_resend(self):
        lib = Path(self.tmp.name) / "bnb" / "library"; lib.mkdir(parents=True)
        (lib / "set-yard").write_bytes(pack(SOUNDY, SOUNDY_FILES))
        with mock.patch.object(bnb, "call", return_value={"items": [{"variant": "set-yard", "url": "/x", "collection": "sets"}]}), \
                mock.patch.object(bnb, "fetch", return_value=False), mock.patch.object(bnb, "ax_version", return_value="0.4.400"), \
                mock.patch.object(bnb, "_bodies_on_page", return_value=[]):
            self.assertNotIn("sets_resent", bnb.sync())
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
