"""Offline tests: GitHub is replaced by a fake HTTP session."""
import os
import sys
import tempfile
import unittest
import zipfile

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import github_folder_downloader as g  # noqa: E402

COMMIT = "a" * 40
TREE = "b" * 40


class Resp:
    def __init__(self, status=200, data=None, content=b"", headers=None):
        self.status_code, self._data, self.content = status, data, content
        self.headers = headers or {}

    def json(self):
        return self._data


class Session:
    """Routes: list of (substring, Resp or exception). The first match wins."""

    def __init__(self, *routes):
        self.routes, self.calls = list(routes), []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        for part, result in self.routes:
            if part in url:
                if isinstance(result, Exception):
                    raise result
                return result
        return Resp(404)


def refs(space, *names):
    return Resp(data=[{"ref": f"refs/{space}/{n}"} for n in names])


def tree(*paths, truncated=False):
    return Resp(data={"truncated": truncated,
                      "tree": [{"path": p, "type": "blob", "sha": "s"} for p in paths]})


COMMIT_RESP = Resp(data={"sha": COMMIT, "commit": {"tree": {"sha": TREE}}})


class ParseTests(unittest.TestCase):
    def test_forms(self):
        p = g.parse_github_url
        self.assertEqual(p("https://github.com/o/r"), ("o", "r", None, []))
        self.assertEqual(p("https://github.com/o/r.git/"), ("o", "r", None, []))
        self.assertEqual(p("https://www.github.com/o/r/tree/main/a%20b/%23c?tab=x#y"),
                         ("o", "r", "tree", ["main", "a b", "#c"]))
        self.assertEqual(p("https://github.com/o/r/blob/main/f.py#L3"),
                         ("o", "r", "blob", ["main", "f.py"]))

    def test_rejects(self):
        for bad in ("https://example.com/o/r", "https://github.com.evil.test/o/r",
                    "https://github.com/o", "https://github.com/o/r/pull/1",
                    "https://github.com/o/r/tree/main/%2e%2e/x", "git@github.com:o/r.git"):
            self.assertIsNone(g.parse_github_url(bad), bad)


class RefTests(unittest.TestCase):
    def test_branch_with_slash(self):
        s = Session(("matching-refs/heads/feature", refs("heads", "feature/x", "feature/xy")))
        self.assertEqual(g.resolve_ref(g.GitHub(session=s), "o", "r", ["feature", "x", "docs"]),
                         ("heads/feature/x", "feature/x", "docs"))

    def test_tag_and_sha(self):
        s = Session(("matching-refs/heads/", refs("heads")),
                    ("matching-refs/tags/v1", refs("tags", "v1")),
                    ("matching-refs/tags/", refs("tags")))
        gh = g.GitHub(session=s)
        self.assertEqual(g.resolve_ref(gh, "o", "r", ["v1", "d"]), ("tags/v1", "v1", "d"))
        self.assertEqual(g.resolve_ref(gh, "o", "r", ["abc1234", "d"]), ("abc1234", "abc1234", "d"))
        with self.assertRaises(g.GitHubError):
            g.resolve_ref(gh, "o", "r", ["nope"])


class ListTests(unittest.TestCase):
    def files(self, path, *paths):
        gh = g.GitHub(session=Session(("git/trees", tree(*paths))))
        return g.list_files(gh, "o", "r", TREE, path)

    def test_prefix_is_whole_folder(self):
        self.assertEqual(self.files("docs", "docs/a", "docs-old/b", "x/docs/c"), [("docs/a", "a")])

    def test_single_file(self):
        self.assertEqual(self.files("d/f.py", "d/f.py", "d/g.py"), [("d/f.py", "f.py")])

    def test_truncated_tree_walks_to_folder(self):
        level = Resp(data={"tree": [{"path": "docs", "type": "tree", "sha": "DOCS"}]})
        s = Session((f"{TREE}?recursive=1", tree(truncated=True)),
                    ("DOCS?recursive=1", tree("a", "s/b")),
                    (TREE, level))
        self.assertEqual(g.list_files(g.GitHub(session=s), "o", "r", TREE, "docs"),
                         [("docs/a", "a"), ("docs/s/b", "s/b")])


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.dir.name, "o.zip")

    def tearDown(self):
        self.dir.cleanup()

    def session(self, second=Resp(content=b"two")):
        return Session(("matching-refs/heads/", refs("heads", "feature/x")),
                       ("/commits/heads/feature/x", COMMIT_RESP),
                       ("git/trees", tree("d/a b#%.txt", "d/two")),
                       ("a%20b%23%25.txt", Resp(content=b"one")),
                       ("/d/two", second))

    def test_end_to_end(self):
        s = self.session()
        n = g.download("https://github.com/o/r/tree/feature/x/d", self.out, "tok_123", s)
        self.assertEqual(n, 2)
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(z.read("a b#%.txt"), b"one")
            self.assertEqual(z.read("two"), b"two")
        raw = [(u, h) for u, h in s.calls if u.startswith(g.RAW)]
        self.assertTrue(all(f"/{COMMIT}/" in u for u, _ in raw))
        self.assertEqual(raw[0][1]["Authorization"], "Bearer tok_123")

    def test_failure_leaves_existing_file_and_no_partial(self):
        with open(self.out, "wb") as fh:
            fh.write(b"old")
        for failure in (Resp(500), requests.ConnectionError("x")):
            with self.assertRaises(g.GitHubError):
                g.download("https://github.com/o/r/tree/feature/x/d", self.out, None, self.session(failure))
            self.assertEqual(os.listdir(self.dir.name), ["o.zip"])
            with open(self.out, "rb") as fh:
                self.assertEqual(fh.read(), b"old")

    def test_default_branch(self):
        s = Session(("/commits/heads/main", COMMIT_RESP), ("git/trees", tree("f")),
                    (f"{COMMIT}/f", Resp(content=b"1")),
                    ("/repos/o/r", Resp(data={"default_branch": "main"})))
        self.assertEqual(g.download("https://github.com/o/r", self.out, session=s), 1)


class ErrorTests(unittest.TestCase):
    def message(self, resp, token=None):
        with self.assertRaises(g.GitHubError) as cm:
            g.GitHub(token, Session(("", resp))).api("/x", "thing")
        return str(cm.exception)

    def test_messages(self):
        limited = Resp(403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"})
        self.assertIn("rate limit", self.message(limited))
        self.assertIn("slow down", self.message(Resp(429, headers={"Retry-After": "5"})))
        self.assertIn("Access denied", self.message(Resp(403)))
        self.assertIn("private repository needs a token", self.message(Resp(404)))
        self.assertIn("401", self.message(Resp(401), "t"))

    def test_token_never_echoed(self):
        with self.assertRaises(g.GitHubError) as cm:
            g.GitHub("sec\nret")
        self.assertNotIn("sec", str(cm.exception))
        self.assertNotIn("tok_9", self.message(requests.ConnectionError("Bearer tok_9"), "tok_9"))


if __name__ == "__main__":
    unittest.main()
