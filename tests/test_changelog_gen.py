"""Tests for gen/changelog-gen.py. Standard library only. Invented fixtures only.

Run: python3 -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEN = os.path.join(ROOT, "gen", "changelog-gen.py")
SHA = "0123456789abcdef0123456789abcdef01234567"
spec = importlib.util.spec_from_file_location("changelog_gen", GEN)
cg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cg)
ALLOW = cg.load_allowlist()


def entry(date="2026-01-01", tag="New", title="Title", what="text", extra=(), vis="**Visibility:** public"):
    lines = ["## %s · %s %s" % (date, tag, title)]
    if vis is not None:
        lines.append(vis)
    if what is not None:
        lines.append("**What changed:** " + what)
    lines += list(extra)
    return "\n".join(lines) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "out")
        os.mkdir(self.out)
        self.n = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def src(self, text, raw=False):
        self.n += 1
        p = os.path.join(self.tmp, "src%d.md" % self.n)
        with open(p, "wb") as f:
            f.write(text if raw else text.encode("utf-8"))
        return p

    def run_pub(self, text=None, path=None, project="headvroom", pillar="onreb", out=None, raw=False, sha=SHA):
        path = path or self.src(text, raw)
        cmd = [sys.executable, GEN, "--source", path, "--project", project, "--pillar", pillar,
               "--title", "Test Project", "--sha", sha, "--out", out or self.out]
        return subprocess.run(cmd, capture_output=True, text=True)

    @staticmethod
    def read(path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def load(self, rel, out=None):
        with open(os.path.join(out or self.out, rel), encoding="utf-8") as f:
            return json.load(f)

    def listing(self, out=None):
        out = out or self.out
        r = []
        for d, _, fs in os.walk(out):
            for f in fs:
                r.append(os.path.relpath(os.path.join(d, f), out))
        return sorted(r)

    def all_text(self, out=None):
        out = out or self.out
        return "".join(self.read(os.path.join(out, f)) for f in self.listing(out))

    def items(self, rel="onreb/headvroom.json"):
        return self.load(rel)["items"]

    def assert_refused(self, proc, before=None):
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        if before is not None:
            self.assertEqual(self.listing(), before)


class TestFixtures(Base):
    def test_f1_no_mark_is_internal(self):
        p = self.run_pub(entry(what="INTERNAL-ONLY-1", vis=None))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.items(), [])
        self.assertNotIn("INTERNAL-ONLY-1", self.all_text())

    def test_f2_capital_public(self):
        p = self.run_pub(entry(vis="**Visibility:** Public"))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.items(), [])

    def test_f3_public_entry_control(self):
        p = self.run_pub(entry(what="PUBLIC-OK"))
        self.assertEqual(p.returncode, 0)
        it = self.items()
        self.assertEqual(len(it), 1)
        self.assertEqual(it[0]["content_text"], "PUBLIC-OK")
        self.assertIn("PUBLIC-OK", self.all_text())  # the detector can see the string
        self.assertEqual(sorted(it[0]), ["_changelog", "content_text", "date_published", "id", "tags", "title"])

    def test_f4_conflict_is_internal(self):
        p = self.run_pub(entry(extra=["**Visibility:** internal"]))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.items(), [])

    def test_f5_denylist_fails_closed(self):
        txt = entry(what="see ONR-123 and https://vault.onreb.ai/techops/x",
                    extra=["🔗 [x](https://vault.onreb.ai/techops/x)"])
        p = self.run_pub(txt)
        self.assert_refused(p, [])
        self.assertNotIn("ONR-123", p.stdout + p.stderr)
        self.assertNotIn("vault.onreb.ai", p.stdout + p.stderr)

    def test_f5_previous_output_unchanged(self):
        self.assertEqual(self.run_pub(entry(what="PUBLIC-OK")).returncode, 0)
        before = self.all_text()
        files = self.listing()
        p = self.run_pub(entry(what="bad ONR-123"))
        self.assert_refused(p, files)
        self.assertEqual(self.all_text(), before)

    def test_f6_links(self):
        txt = (entry(date="2026-01-03", title="A", extra=["🔗 [x](https://headvroom.com/x)"])
               + entry(date="2026-01-02", title="B", vis=None, what="INT")
               + entry(date="2026-01-01", title="C", extra=["🔗 [y](https://example.org/y)"]))
        self.assertEqual(self.run_pub(txt).returncode, 0)
        it = self.items()
        self.assertEqual(len(it), 2)
        self.assertEqual(it[0]["url"], "https://headvroom.com/x")
        self.assertNotIn("url", it[1])
        self.assertNotIn("INT", self.all_text().replace("INTERNAL", ""))

    def test_f7_unlisted_fields_do_not_ride_in(self):
        txt = entry(what="PUBLIC-OK", extra=["**Cost:** $9", "**Owner:** x", "**Internal note:** SECRET-A",
                                              "", "SECRET-B free paragraph"])
        self.assertEqual(self.run_pub(txt).returncode, 0)
        text = self.all_text()
        self.assertIn("PUBLIC-OK", text)
        for s in ("$9", "SECRET-A", "SECRET-B", '"x"'):
            self.assertNotIn(s, text)

    def test_f8_retraction(self):
        self.assertEqual(self.run_pub(entry(what="PUBLIC-OK")).returncode, 0)
        self.assertIn("PUBLIC-OK", self.all_text())
        self.assertEqual(self.run_pub(entry(what="PUBLIC-OK", vis=None)).returncode, 0)
        self.assertNotIn("PUBLIC-OK", self.all_text())
        self.assertEqual(self.load("all.json")["items"], [])
        self.assertEqual(self.load("index.json")["projects"][0]["count"], 0)

    def test_f9_lookalike_marks(self):
        cases = {
            "draft": "**Visibility:** public (draft)",
            "two spaces": "**Visibility:**  public",
            "capital I": "**Visibility:** pubIic",
            "cyrillic": "**Visibility:** \u0440ublic",
            "tab": "\t**Visibility:** public",
            "space indent": " **Visibility:** public",
            "blockquote": "> **Visibility:** public",
            "trailing space": "**Visibility:** public ",
            "nbsp": "**Visibility:**\u00a0public",
        }
        for name, mark in cases.items():
            with self.subTest(name):
                p = self.run_pub(entry(vis=mark))
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(self.items(), [], name)
        fence = "## 2026-01-01 · New T\n```\n**Visibility:** public\n```\n**What changed:** x\n"
        comment = "## 2026-01-01 · New T\n<!--\n**Visibility:** public\n-->\n**What changed:** x\n"
        inline = "## 2026-01-01 · New T\n<!-- **Visibility:** public -->\n**What changed:** x\n"
        for name, txt in (("fence", fence), ("comment", comment), ("inline comment", inline)):
            with self.subTest(name):
                self.assertEqual(self.run_pub(txt).returncode, 0)
                self.assertEqual(self.items(), [], name)

    def test_f9_crlf_valid_mark_is_public(self):
        txt = entry(what="CRLF-OK").replace("\n", "\r\n")
        self.assertEqual(self.run_pub(txt).returncode, 0)
        it = self.items()
        self.assertEqual(len(it), 1)
        self.assertEqual(it[0]["content_text"], "CRLF-OK")

    def test_f10_mark_spill(self):
        txt = entry(date="2026-01-02", title="A", what="A-TEXT", vis=None) + entry(date="2026-01-01", title="B", what="B-TEXT")
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual([i["title"] for i in self.items()], ["B"])
        self.assertNotIn("A-TEXT", self.all_text())

    def test_f10_mark_before_any_heading_does_not_count(self):
        txt = "**Visibility:** public\n" + entry(vis=None)
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual(self.items(), [])

    def test_f11_link_tricks(self):
        bad = ["http://headvroom.com/x", "https://headvroom.com.evil.org/x", "https://evil.org/?u=headvroom.com",
               "https://headvroom.com@evil.org/x", "//headvroom.com/x", "/relative/path",
               "https://headvroom.com:8443/x", "https://evil.org\\@headvroom.com/x",
               "https://HEADVROOM.com.evil.org/x"]
        txt = "".join(entry(date="2026-01-%02d" % (n + 1), title="T%d" % n, extra=["🔗 [l](%s)" % u])
                      for n, u in enumerate(bad))
        self.assertEqual(self.run_pub(txt).returncode, 0)
        it = self.items()
        self.assertEqual(len(it), len(bad))
        for i in it:
            self.assertNotIn("url", i)

    def test_f11_good_links_kept(self):
        txt = entry(extra=["🔗 [l](https://www.headvroom.com/a?b=1)"])
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual(self.items()[0]["url"], "https://www.headvroom.com/a?b=1")

    def test_f12_denylist_case_variants(self):
        for bad in ("CONNIE", "ThreadConnect", "onr-9", "Vault.Onreb.AI", "vault.chrisberno.dev"):
            with self.subTest(bad):
                out = os.path.join(self.tmp, "o_" + str(abs(hash(bad))))
                os.mkdir(out)
                p = self.run_pub(entry(what="before %s after" % bad), out=out)
                self.assert_refused(p)
                self.assertEqual(self.listing(out), [])
                self.assertNotIn(bad, p.stdout + p.stderr)

    def test_f12_denylist_in_title_and_problem(self):
        for txt in (entry(title="About Connie"), entry(extra=["**Problem:** see ONR-5"])):
            p = self.run_pub(txt)
            self.assert_refused(p, [])

    def test_f13_duplicate_titles(self):
        txt = entry(title="Same", what="one") + entry(title="Same", what="two") + entry(title="Same", what="three")
        self.assertEqual(self.run_pub(txt).returncode, 0)
        first = self.items()
        self.assertEqual([i["id"] for i in first],
                         ["headvroom:2026-01-01:same", "headvroom:2026-01-01:same-2", "headvroom:2026-01-01:same-3"])
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual(self.items(), first)


class TestHardenedDenylist(Base):
    """CL-S2 B1/B2: look-alike, spaced and encoded forms, internal hosts and secrets."""

    # Synthetic strings. Key-shaped values are obviously fake.
    BAD = [
        "\u0421onnie",                      # Cyrillic C
        "Con\u200bnie",                     # zero-width space
        "Con\u00adnie",                     # soft hyphen
        "\uff23onnie",                      # fullwidth C
        "Conn\u202eie",                    # bidi override
        "Conn&#105;e",                      # HTML entity
        "Conn&amp;#105;e",                  # double encoded
        "Thread Connect",
        "Thread\u00a0Connect",
        "TC Connie Flex",
        "ONR 123",
        "ONR\u2011123",                     # non-breaking hyphen
        "ONR\u2013123",                     # en dash
        "hub.onreb.ai/#changelog",
        "pi.tn.onreb.ai",
        "x.tn.onreb.ai",
        "100.97.62.115",
        "100.64.0.1",
        "100.127.255.254",
        "vault\u200b.onreb.ai",
        "xoxb-0000-fake",
        "xoxp-0000-fake",
        "AKIAFAKEFAKEFAKE1234",
        "sk-ant-api03-fake",
        "password=hunter2",
        "api_key: fake",
        "Token = fake",
        "someone@example.test",
        "\u0441\u043enn\u0456e",              # Cyrillic lookalikes
        "C\u03bf\u039dnie",                     # Greek omicron, capital Nu
        "Conni\u0301e",                    # combining acute accent
        "C\u00f6nnie",                      # precomposed o with diaeresis
    ]

    def _bad(self, bad):
        out = os.path.join(self.tmp, "o_%d" % self.n)
        os.mkdir(out)
        p = self.run_pub(entry(what="before %s after" % bad), out=out)
        self.assert_refused(p)
        self.assertEqual(self.listing(out), [])
        for frag in (bad, "fake", "hunter2", "example.test", "onreb.ai"):
            if frag in bad:
                self.assertNotIn(frag, p.stdout + p.stderr)
        return p

    def test_b1_refusals(self):
        for bad in self.BAD:
            with self.subTest(repr(bad)):
                self._bad(bad)

    def test_b1_in_title(self):
        for bad in ("Con\u200bnie", "Thread Connect", "ONR 123"):
            with self.subTest(repr(bad)):
                self.assert_refused(self.run_pub(entry(title="About " + bad)), [])

    def test_b2_title_and_names(self):
        for bad in ("Con\u200bnie x", "\u0421onnie", "Thread Connect"):
            with self.subTest(repr(bad)):
                feed = cg.project_feed("zz", "onreb", bad, [], "0123456")
                errs = cg.validate_public({"onreb/zz.json": feed}, ALLOW)
                self.assertTrue(errs)
                self.assertNotIn(bad, " ".join(errs))
        idx = {"projects": [{"project": "zz", "pillar": "onreb", "title": "Con\u200bnie x"}]}
        self.assertTrue(cg.validate_public({"index.json": idx}, ALLOW))

    def test_b2_slug_and_project_args(self):
        for kw in ({"project": "con\u200bnie"}, {"project": "\u0441onnie"}, {"pillar": "thread\u200bconnect"}):
            with self.subTest(kw):
                self.assert_refused(self.run_pub(entry(), **kw), [])

    def test_controls_still_publish(self):
        txt = (entry(date="2026-01-03", title="Nodes lock",
                     what="Locks cover API keys and agent connections. Version 4.1 ships on 100 nodes.",
                     extra=["**Shipped:** See https://headvroom.com/docs and www.headvroom.com for more."])
               + entry(date="2026-01-02", title="Economy of scale", what="Iconic nieces, a canonical conic, Annie."))
        p = self.run_pub(txt)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.items()), 2)

    def test_controls_urls_and_numbers(self):
        for ok in ("https://headvroom.com/x", "100.200.1.1", "100.63.0.1", "99.97.62.115", "ONE 12", "on r"):
            with self.subTest(ok):
                out = os.path.join(self.tmp, "c_%d" % self.n)
                os.mkdir(out)
                self.assertEqual(self.run_pub(entry(what="see %s ok" % ok), out=out).returncode, 0)

    def test_compare_copy_is_not_published(self):
        txt = entry(what="Caf\u00e9 \u0441heck")
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertIn("\u0441heck", self.all_text())


class TestRefusals(Base):
    def test_forbidden_names(self):
        for kw in ({"project": "connie"}, {"project": "ThreadConnect"}, {"pillar": "connie"},
                   {"pillar": "THREADCONNECT"}, {"project": "my-connie-x"}):
            with self.subTest(kw):
                p = self.run_pub(entry(), **kw)
                self.assert_refused(p, [])
                self.assertIn("refused", p.stderr)

    def test_control_headvroom_succeeds(self):
        self.assertEqual(self.run_pub(entry()).returncode, 0)

    def test_bad_slug_and_sha(self):
        self.assert_refused(self.run_pub(entry(), project="Head Vroom"), [])
        self.assert_refused(self.run_pub(entry(), project="../x"), [])
        self.assert_refused(self.run_pub(entry(), sha="XYZ"), [])

    def test_source_rules(self):
        self.assert_refused(self.run_pub(path=os.path.join(self.tmp, "missing.md")), [])
        self.assert_refused(self.run_pub(path=self.tmp), [])
        self.assert_refused(self.run_pub(b"\x00\x01\x02garbage\xff\xfe", raw=True), [])
        self.assert_refused(self.run_pub(b"## 2026-01-01 \xff\xfe bad", raw=True), [])
        big = self.src("x" * (cg.MAX_SOURCE_BYTES + 1))
        self.assert_refused(self.run_pub(path=big), [])
        inside = os.path.join(self.out, "src.md")
        with open(inside, "w") as f:
            f.write(entry())
        self.assertNotEqual(self.run_pub(path=inside).returncode, 0)
        os.remove(inside)
        bad_dir = os.path.join(self.tmp, "connie-stuff")
        os.mkdir(bad_dir)
        sp = os.path.join(bad_dir, "changelog.md")
        with open(sp, "w") as f:
            f.write(entry())
        self.assert_refused(self.run_pub(path=sp), [])

    def test_missing_out_dir(self):
        p = self.run_pub(entry(), out=os.path.join(self.tmp, "nope"))
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nope")))

    def test_empty_and_only_mark(self):
        # Hardening H4: a source with no entries at all is refused (see TestHardening).
        self.assert_refused(self.run_pub(""), [])
        self.assert_refused(self.run_pub("**Visibility:** public\n"), [])
        self.assertEqual(self.run_pub("## 2026-01-01 · New T\n**Visibility:** public\n").returncode, 0)
        self.assertEqual(len(self.items()), 1)

    def test_bad_date_heading_ignored(self):
        # Hardening H4: a bad-date heading leaves zero entries, so the run is refused.
        self.assert_refused(self.run_pub(entry(date="2026-13-45")), [])

    def test_validate_public_unit(self):
        feed = {"version": cg.FEED_VERSION, "title": "t", "home_page_url": "h", "feed_url": "f",
                "items": [{"id": "a", "title": "t", "content_text": "c", "date_published": "d", "tags": ["x"],
                           "cost": "$9", "_changelog": {"project": "p", "secret": "s"}}],
                "_changelog": {"project": "p", "pillar": "q"}}
        errs = cg.validate_public({"onreb/p.json": feed}, ALLOW)
        self.assertTrue(any("key cost" in e for e in errs), errs)
        self.assertTrue(any("_changelog.secret" in e for e in errs), errs)
        feed["items"][0] = {"id": "a", "title": "t", "content_text": "c", "date_published": "d", "tags": []}
        feed["_changelog"]["pillar"] = "Connie"
        errs = cg.validate_public({"onreb/p.json": feed}, ALLOW)
        self.assertTrue(errs)


class TestShape(Base):
    def test_ordering_ids_and_fields(self):
        txt = (entry(date="2026-02-01", tag="✨", title="Newest One!", what="n")
               + entry(date="2026-01-05", tag="Agents", title="Älter  entry", what="o",
                       extra=["**Problem:** p1", "**Shipped:** s1"])
               + entry(date="2026-03-01", tag="⚡\ufe0f", title="Latest", what="l"))
        self.assertEqual(self.run_pub(txt).returncode, 0)
        it = self.items()
        self.assertEqual([i["title"] for i in it], ["Latest", "Newest One!", "Älter  entry"])
        self.assertEqual(it[0]["id"], "headvroom:2026-03-01:latest")
        self.assertEqual(it[1]["id"], "headvroom:2026-02-01:newest-one")
        self.assertEqual(it[2]["id"], "headvroom:2026-01-05:alter-entry")
        self.assertEqual(it[0]["_changelog"]["kind"], "Improved")
        self.assertEqual(it[1]["_changelog"]["kind"], "New")
        self.assertNotIn("kind", it[2]["_changelog"])
        self.assertEqual(it[2]["_changelog"]["problem"], "p1")
        self.assertEqual(it[2]["_changelog"]["shipped"], "s1")
        self.assertEqual(it[2]["content_text"], "o")
        self.assertEqual(it[1]["tags"], ["✨"])
        self.assertEqual(it[0]["date_published"], "2026-03-01T00:00:00Z")

    def test_shipped_used_when_no_what_changed(self):
        txt = entry(what=None, extra=["**Problem:** P", "**Shipped:** S"])
        self.assertEqual(self.run_pub(txt).returncode, 0)
        it = self.items()[0]
        self.assertEqual(it["content_text"], "S")

    def test_ids_stable_across_runs(self):
        txt = entry(date="2026-01-01", title="One") + entry(date="2026-01-02", title="Two")
        self.run_pub(txt)
        a = self.all_text()
        self.run_pub(txt)
        self.assertEqual(self.all_text(), a)

    def test_feed_keys_within_allowlist(self):
        self.run_pub(entry())
        for rel in ("onreb/headvroom.json", "all.json", "index.json"):
            self.assertEqual(cg.validate_public({rel: self.load(rel)}, ALLOW), [])
        feed = self.load("onreb/headvroom.json")
        self.assertEqual(feed["version"], "https://jsonfeed.org/version/1.1")
        self.assertEqual(feed["_changelog"]["source_sha"], SHA)
        self.assertEqual(feed["feed_url"], "https://chrisberno.github.io/changelog-feed/onreb/headvroom.json")

    def test_all_capped_at_200(self):
        txt = "".join(entry(date="2026-01-01", title="E%03d" % n, what="t") for n in range(230))
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual(len(self.items()), 230)
        self.assertEqual(len(self.load("all.json")["items"]), 200)
        self.assertEqual(self.load("index.json")["projects"][0]["count"], 230)

    def test_two_projects_either_order_identical(self):
        a = entry(date="2026-02-01", title="Alpha") + entry(date="2026-01-01", title="Alpha old")
        b = entry(date="2026-02-01", title="Beta") + entry(date="2026-03-01", title="Beta new")
        outs = []
        for order in ((("a", "onreb", a), ("b", "dev", b)), (("b", "dev", b), ("a", "onreb", a))):
            out = os.path.join(self.tmp, "o%d" % len(outs))
            os.mkdir(out)
            for proj, pillar, text in order:
                p = self.run_pub(text, project=proj, pillar=pillar, out=out)
                self.assertEqual(p.returncode, 0, p.stderr)
            outs.append(out)
        for rel in ("all.json", "index.json", "onreb/a.json", "dev/b.json"):
            self.assertEqual(self.read(os.path.join(outs[0], rel)), self.read(os.path.join(outs[1], rel)), rel)
        idx = self.load("index.json", outs[0])["projects"]
        self.assertEqual([p["project"] for p in idx], ["b", "a"])  # newest entry first
        allitems = self.load("all.json", outs[0])["items"]
        self.assertEqual([i["title"] for i in allitems], ["Beta new", "Alpha", "Beta", "Alpha old"])

    def test_index_tie_by_project_name(self):
        for proj in ("zed", "abc"):
            self.assertEqual(self.run_pub(entry(date="2026-01-01"), project=proj).returncode, 0)
        self.assertEqual([p["project"] for p in self.load("index.json")["projects"]], ["abc", "zed"])

    def test_existing_bad_project_file_blocks_run(self):
        os.mkdir(os.path.join(self.out, "dev"))
        with open(os.path.join(self.out, "dev", "x.json"), "w") as f:
            f.write("{not json")
        before = self.listing()
        self.assert_refused(self.run_pub(entry()), before)

    def test_existing_tampered_project_file_blocks_run(self):
        self.assertEqual(self.run_pub(entry(), project="other").returncode, 0)
        path = os.path.join(self.out, "onreb", "other.json")
        feed = json.load(open(path))
        feed["items"][0]["internal_note"] = "x"
        json.dump(feed, open(path, "w"))
        before = self.all_text()
        p = self.run_pub(entry(), project="headvroom")
        self.assert_refused(p)
        self.assertEqual(self.all_text(), before)


class TestInternal(Base):
    def run_int(self, specs, out=None, titles=()):
        cmd = [sys.executable, GEN, "--internal", "--out", out or self.out]
        for s in specs:
            cmd += ["--source", s]
        for t in titles:
            cmd += ["--title", t]
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_internal_includes_everything(self):
        a = self.src(entry(title="Pub", what="PUB-TEXT") + entry(title="Hidden", what="INTERNAL-TEXT", vis=None,
                                                                    date="2026-02-01"))
        b = self.src(entry(title="Other", what="OTHER", date="2026-03-01", vis=None))
        out = os.path.join(self.tmp, "int")
        p = self.run_int(["onreb/headvroom=" + a, "dev/garage=" + b], out, ["headvroom=HeadVroom"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.listing(out), ["all.json", "dev/garage.json", "index.json", "onreb/headvroom.json"])
        text = self.all_text(out)
        for s in ("PUB-TEXT", "INTERNAL-TEXT", "OTHER"):
            self.assertIn(s, text)
        allf = self.load("all.json", out)
        self.assertRegex(allf["_changelog"]["generated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual([i["title"] for i in allf["items"]], ["Other", "Hidden", "Pub"])
        idx = self.load("index.json", out)
        self.assertIn("generated_at", idx)
        self.assertEqual(idx["projects"][0]["project"], "garage")
        self.assertEqual(idx["projects"][1]["title"], "HeadVroom")
        self.assertEqual(idx["projects"][1]["feed_url"], "onreb/headvroom.json")
        self.assertIn("generated_at", self.load("onreb/headvroom.json", out)["_changelog"])

    def test_internal_removes_stale_project_files(self):
        out = os.path.join(self.tmp, "int")
        a = self.src(entry())
        b = self.src(entry())
        self.assertEqual(self.run_int(["onreb/one=" + a, "onreb/two=" + b], out).returncode, 0)
        self.assertEqual(self.run_int(["onreb/one=" + a], out).returncode, 0)
        self.assertEqual(self.listing(out), ["all.json", "index.json", "onreb/one.json"])

    def test_internal_refuses_connie(self):
        a = self.src(entry())
        out = os.path.join(self.tmp, "int")
        for spec in ("onreb/connie=" + a, "connie/x=" + a, "onreb/threadconnect=" + a, "nopath", "x=" + a):
            with self.subTest(spec):
                self.assertNotEqual(self.run_int([spec], out).returncode, 0)
                self.assertFalse(os.path.exists(out))

    def test_internal_refuses_feed_checkout(self):
        a = self.src(entry())
        repo = os.path.join(self.tmp, "feedclone")
        os.makedirs(os.path.join(repo, "gen"))
        os.makedirs(os.path.join(repo, "sub"))
        for rel in ("allowlist.json", os.path.join("gen", "changelog-gen.py")):
            open(os.path.join(repo, rel), "w").close()
        for out in (repo, os.path.join(repo, "sub"), os.path.join(repo, "sub", "new", "deeper")):
            with self.subTest(out):
                p = self.run_int(["onreb/x=" + a], out)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertIn("public feed repo", p.stderr)
                self.assertEqual(self.listing(repo), ["allowlist.json", os.path.join("gen", "changelog-gen.py")])
        # a .git whose config names changelog-feed
        repo2 = os.path.join(self.tmp, "gitclone")
        os.makedirs(os.path.join(repo2, ".git"))
        with open(os.path.join(repo2, ".git", "config"), "w") as f:
            f.write('[remote "origin"]\n\turl = git@github.com:chrisberno/changelog-feed.git\n')
        self.assertEqual(self.run_int(["onreb/x=" + a], os.path.join(repo2, "snap")).returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(repo2, "snap")))
        # control: a normal out dir still works
        self.assertEqual(self.run_int(["onreb/x=" + a], os.path.join(self.tmp, "normal")).returncode, 0)

    def test_internal_duplicate_ids_get_suffix(self):
        a = self.src(entry(title="Same", vis=None) + entry(title="Same", vis=None))
        out = os.path.join(self.tmp, "int")
        self.assertEqual(self.run_int(["onreb/x=" + a], out).returncode, 0)
        self.assertEqual([i["id"] for i in self.load("onreb/x.json", out)["items"]],
                         ["x:2026-01-01:same", "x:2026-01-01:same-2"])


class TestHardening(Base):
    def run_int(self, specs, out):
        cmd = [sys.executable, GEN, "--internal", "--out", out]
        for sp in specs:
            cmd += ["--source", sp]
        return subprocess.run(cmd, capture_output=True, text=True)

    # H1 symlinks in the output
    def test_h1_symlinked_pillar_dir_refused_public(self):
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside)
        os.symlink(outside, os.path.join(self.out, "onreb"))
        p = self.run_pub(entry())
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(os.listdir(outside), [])
        self.assertEqual([f for f in os.listdir(self.out)], ["onreb"])

    def test_h1_symlinked_pillar_dir_other_pillar_refused(self):
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside)
        os.symlink(outside, os.path.join(self.out, "dev"))
        p = self.run_pub(entry(), pillar="onreb")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(os.listdir(outside), [])
        self.assertFalse(os.path.exists(os.path.join(self.out, "all.json")))

    def test_h1_symlinked_target_file_and_all_json_refused(self):
        outside = os.path.join(self.tmp, "victim.json")
        with open(outside, "w") as f:
            f.write("ORIGINAL")
        os.symlink(outside, os.path.join(self.out, "all.json"))
        p = self.run_pub(entry())
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(self.read(outside), "ORIGINAL")
        self.assertFalse(os.path.exists(os.path.join(self.out, "onreb")))

    def test_h1_symlinked_output_dir_refused(self):
        link = os.path.join(self.tmp, "linkout")
        os.symlink(self.out, link)
        p = self.run_pub(entry(), out=link)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(self.listing(), [])

    def test_h1_symlinked_pillar_refused_internal(self):
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside)
        out = os.path.join(self.tmp, "int")
        os.mkdir(out)
        os.symlink(outside, os.path.join(out, "onreb"))
        p = self.run_int(["onreb/x=" + self.src(entry())], out)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(os.listdir(outside), [])
        self.assertEqual(os.listdir(out), ["onreb"])

    # H2 symlink source
    def test_h2_symlink_source_refused_both_modes(self):
        real = self.src(entry())
        link = os.path.join(self.tmp, "link.md")
        os.symlink(real, link)
        self.assert_refused(self.run_pub(path=link), [])
        out = os.path.join(self.tmp, "int")
        self.assertEqual(self.run_int(["onreb/x=" + link], out).returncode, 2)
        self.assertFalse(os.path.exists(out))
        self.assertEqual(self.run_pub(path=real).returncode, 0)  # control

    # H3 length caps
    def test_h3_length_caps(self):
        self.assertEqual(ALLOW["caps"], {"title": 200, "tag": 40, "text": 4000})
        ok = [entry(title="t" * 200), entry(tag="g" * 40), entry(what="w" * 4000),
              entry(what=None, extra=["**Problem:** " + "p" * 4000, "**Shipped:** " + "s" * 4000])]
        for n, txt in enumerate(ok):
            with self.subTest(("ok", n)):
                self.assertEqual(self.run_pub(txt).returncode, 0)
        too_long = {"title": entry(title="t" * 201), "tag": entry(tag="g" * 41),
                    "text": entry(what="w" * 4001),
                    "problem": entry(extra=["**Problem:** " + "p" * 4001]),
                    "shipped": entry(extra=["**Shipped:** " + "s" * 4001])}
        for name, txt in too_long.items():
            with self.subTest(name):
                out = os.path.join(self.tmp, "c_" + name)
                os.mkdir(out)
                p = self.run_pub(txt, out=out)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertEqual(self.listing(out), [])

    # H4 no entries at all
    def test_h4_empty_source_keeps_last_good_feed(self):
        self.assertEqual(self.run_pub(entry(what="PUBLIC-OK")).returncode, 0)
        before = self.all_text()
        files = self.listing()
        for txt in ("", "\n\n", "just prose, no headings\n", "# Title only\n"):
            with self.subTest(txt):
                self.assert_refused(self.run_pub(txt), files)
                self.assertEqual(self.all_text(), before)

    def test_h4_entries_but_none_public_is_a_retraction(self):
        self.assertEqual(self.run_pub(entry(what="PUBLIC-OK")).returncode, 0)
        p = self.run_pub(entry(what="PUBLIC-OK", vis=None))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.items(), [])

    # H5 raw HTML
    def test_h5_raw_html_refused(self):
        for bad in ("a <script>x</script>", "a <SCRIPT src=x>", "go javascript:alert(1)", "JavaScript:x",
                    "data:text/html;base64,AAA", "DATA:TEXT/HTML,x"):
            with self.subTest(bad):
                for txt in (entry(what=bad), entry(title="T " + bad, what="ok"),
                            entry(what="ok", extra=["**Problem:** " + bad])):
                    out = os.path.join(self.tmp, "h_%d" % abs(hash((bad, txt))))
                    os.mkdir(out)
                    p = self.run_pub(txt, out=out)
                    self.assertEqual(p.returncode, 2, p.stderr)
                    self.assertEqual(self.listing(out), [])
                    self.assertNotIn(bad, p.stdout + p.stderr)

    def test_h5_other_text_passes_verbatim(self):
        txt = entry(what="a <b>bold</b> & <img src=x onerror=alert(1)> text")
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual(self.items()[0]["content_text"], "a <b>bold</b> & <img src=x onerror=alert(1)> text")

    # Round 3: whitespace, control and zero-width variants of the HTML refusal
    def test_h6_html_refusal_survives_whitespace_and_zero_width(self):
        variants = [
            "java\tscript:alert(1)", "java\x0bscript:x", "java\u2028script:x", "java\x85script:x", "java script:x", "j\u200bavascript:x",
            "javascript\u200b:x", "JAVA\u2060SCRIPT:x", "javascript :x", "java\x01script:x",
            "vbscript:x", "vb\tscript:x", "VBScript:x",
            "data: text/html,x", "data:\ttext/html", "data:\x0ctext/html", "data:\u2028text/html", "da\u200bta:text/html",
            "data:text\u200b/html", "DATA : TEXT / HTML",
            "< script>x", "<\tscript>", "<scr\u200bipt>", "\uff1cscript>",  # fullwidth <
            "\uff4aavascript:x",  # fullwidth j
        ]
        for n, bad in enumerate(variants):
            for where, txt in (("text", entry(what=bad)), ("title", entry(title="T " + bad, what="ok")),
                               ("problem", entry(what="ok", extra=["**Problem:** " + bad]))):
                with self.subTest((bad, where)):
                    out = os.path.join(self.tmp, "v_%d_%s" % (n, where))
                    os.mkdir(out)
                    p = self.run_pub(txt, out=out)
                    self.assertEqual(p.returncode, 2, p.stderr)
                    self.assertEqual(self.listing(out), [])

    def test_h6_real_newline_splits_the_line_and_second_part_is_dropped(self):
        txt = entry(what="java") .replace("**What changed:** java", "**What changed:** java\nscript:x")
        self.assertEqual(self.run_pub(txt).returncode, 0)
        self.assertEqual(self.items()[0]["content_text"], "java")
        self.assertNotIn("script", self.all_text())

    def test_h6_ordinary_prose_still_passes_and_text_unchanged(self):
        prose = "The javascript runtime and the data model work; a script runs. Use data from text and html."
        self.assertEqual(self.run_pub(entry(what=prose)).returncode, 0)
        self.assertEqual(self.items()[0]["content_text"], prose)
        self.assertEqual(cg.html_compare_copy("Java\tScript :\u200b"), "javascript:")


class TestAllowlistFile(unittest.TestCase):
    def test_allowlist_contents(self):
        self.assertEqual(ALLOW["link_hosts"][:2], ["headvroom.com", "www.headvroom.com"])
        self.assertIn("items", ALLOW["feed_keys"])
        self.assertNotIn("content_html", ALLOW["item_keys"])

    def test_committed_sample_fixture_runs(self):
        out = tempfile.mkdtemp()
        try:
            p = subprocess.run([sys.executable, GEN, "--source", os.path.join(ROOT, "tests", "fixtures", "sample-headvroom.md"),
                                "--project", "sample", "--pillar", "onreb", "--title", "Sample", "--sha", SHA, "--out", out],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            feed = json.load(open(os.path.join(out, "onreb", "sample.json")))
            self.assertEqual([i["title"] for i in feed["items"]], ["Invented public entry", "Invented fix"])
        finally:
            shutil.rmtree(out)


class TestWarnings(Base):
    """CL-9: a dated ## line that is not read as an entry says so on stderr."""
    W1 = "## 2026-12-09 QA-CANARY-W1 title\n"
    W2 = "## 2026-12-09 \u00b7 QA-CANARY-W2\n"
    W3 = "## 2026-02-30 \u00b7 Fix QA-CANARY-W3 Thing\n"
    PARSE = ("warning: headvroom: line %d looks like an entry heading (## and a date) but does not parse, "
             "so it is left out of every feed. Needs: ## YYYY-MM-DD \u00b7 tag Title\n")
    DATE = ("warning: headvroom: line %d has a date that is not a real calendar date, "
            "so it is left out of every feed\n")

    def both(self, text):
        a = self.run_pub(text)
        out2 = os.path.join(self.tmp, "int")
        os.makedirs(out2, exist_ok=True)
        b = subprocess.run([sys.executable, GEN, "--internal", "--out", out2, "--source",
                            "onreb/headvroom=" + self.src(text)], capture_output=True, text=True)
        return a, b

    def test_w1_w2_w3_exact_line_and_no_canary(self):
        for bad, msg in ((self.W1, self.PARSE), (self.W2, self.PARSE), (self.W3, self.DATE)):
            text = entry(title="Keep") + bad
            for p in self.both(text):
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(p.stderr, msg % 4, p.stderr)
                self.assertNotIn("QA-CANARY", p.stdout + p.stderr)

    def test_output_identical_to_file_without_heading(self):
        with_bad = entry(title="Keep") + self.W1 + "**What changed:** hidden\n"
        without = entry(title="Keep")
        a = self.run_pub(with_bad)
        feed_a = self.read(os.path.join(self.out, "onreb", "headvroom.json"))
        shutil.rmtree(self.out)
        os.mkdir(self.out)
        b = self.run_pub(without)
        feed_b = self.read(os.path.join(self.out, "onreb", "headvroom.json"))
        self.assertEqual(a.returncode, b.returncode)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(json.loads(feed_a)["items"], json.loads(feed_b)["items"])
        self.assertNotIn("QA-CANARY", feed_a)

    def test_only_bad_heading_public_warns_then_refuses(self):
        p = self.run_pub(self.W1)
        self.assertEqual(p.returncode, 2)
        self.assertIn("warning: headvroom: line 1 looks like", p.stderr)
        self.assertIn("no entries at all", p.stderr)
        self.assertNotIn("QA-CANARY", p.stdout + p.stderr)

    def test_fence_and_comment_do_not_warn(self):
        text = entry() + "```\n" + self.W1 + "```\n<!--\n" + self.W1 + "-->\n"
        for p in self.both(text):
            self.assertEqual(p.stderr, "")

    def test_valid_entry_after_bad_heading_is_published(self):
        p = self.run_pub(self.W1 + entry(title="After"))
        self.assertEqual(p.returncode, 0, p.stderr)
        feed = json.loads(self.read(os.path.join(self.out, "onreb", "headvroom.json")))
        self.assertEqual([i["title"] for i in feed["items"]], ["After"])

    def test_valid_headings_do_not_warn(self):
        for p in self.both("## 2026-12-09 \u00b7 Fix Valid heading\n**Visibility:** public\n**What changed:** x\n"):
            self.assertEqual(p.stderr, "")

    def test_sample_fixture_is_silent(self):
        p = subprocess.run([sys.executable, GEN, "--source", os.path.join(ROOT, "tests", "fixtures", "sample-headvroom.md"),
                            "--project", "sample", "--pillar", "onreb", "--title", "Sample", "--sha", SHA,
                            "--out", self.out], capture_output=True, text=True)
        self.assertEqual(p.stderr, "")


if __name__ == "__main__":
    unittest.main()
