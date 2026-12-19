import contextlib
import importlib.util
import io
import json
import sys
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("instapaper_sweep", Path(__file__).parents[1] / "scripts" / "instapaper_sweep.py")
sweep = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = sweep
SPEC.loader.exec_module(sweep)

NOW = 1_800_000_000
URL_PREFIX = "https://janrajtr.github.io/daily-world-briefing/"
TITLE_PREFIX = "Denní přehled trhů a zdravého života"
ID_TITLE_PREFIX = "Ringkasan harian pasar dan hidup sehat"


def edition(bookmark_id, title, url, saved, liked=False, folder_id=None):
    return {"id": bookmark_id, "title": title, "url": url, "time": saved, "liked": liked, "folder_id": folder_id}


class _FakeResponse:
    def __init__(self, payload):
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class SelectCandidatesTests(unittest.TestCase):
    def test_only_our_old_unliked_editions_are_candidates(self):
        old = NOW - 49 * 3600
        recent = NOW - 47 * 3600
        bookmarks = [
            edition(1, f"{TITLE_PREFIX} — 2026-12-17", f"{URL_PREFIX}index.html?run=1", old),
            edition(2, f"{TITLE_PREFIX} — 2026-12-18", f"{URL_PREFIX}index.html?run=2", recent),
            edition(3, f"{TITLE_PREFIX} — 2026-12-16", f"{URL_PREFIX}index.html?run=3", old, liked=True),
            edition(4, f"{TITLE_PREFIX} — 2026-12-15", f"{URL_PREFIX}index.html?run=4", old, folder_id=7),
            edition(5, "My own article", "https://example.com/story", old),
            edition(6, "My own page on the same site", f"{URL_PREFIX}about", old),
            edition(7, f"{TITLE_PREFIX} — mirror", "https://evil.example.com/index.html?run=9", old),
        ]
        candidates, kept = sweep.select_candidates(bookmarks, URL_PREFIX, [TITLE_PREFIX], NOW - 48 * 3600)
        self.assertEqual([b["id"] for b in candidates], [1])
        self.assertEqual({b["id"]: reason for b, reason in kept}, {2: "too recent", 3: "liked", 4: "custom folder"})

    def test_age_boundary_is_strict(self):
        cutoff = NOW - 48 * 3600
        at_boundary = [edition(1, TITLE_PREFIX, f"{URL_PREFIX}index.html?run=1", cutoff)]
        candidates, kept = sweep.select_candidates(at_boundary, URL_PREFIX, [TITLE_PREFIX], cutoff)
        self.assertEqual(candidates, [])
        self.assertEqual(kept[0][1], "too recent")
        one_second_older = [edition(2, TITLE_PREFIX, f"{URL_PREFIX}index.html?run=2", cutoff - 1)]
        candidates, _ = sweep.select_candidates(one_second_older, URL_PREFIX, [TITLE_PREFIX], cutoff)
        self.assertEqual([b["id"] for b in candidates], [2])

    def test_indonesian_title_prefix_matches(self):
        old = NOW - 100 * 3600
        bookmarks = [edition(1, f"{ID_TITLE_PREFIX} — 2026-12-01", f"{URL_PREFIX}id/index.html?run=1", old)]
        candidates, _ = sweep.select_candidates(bookmarks, f"{URL_PREFIX}id/", [ID_TITLE_PREFIX], NOW - 48 * 3600)
        self.assertEqual([b["id"] for b in candidates], [1])


class ApiTests(unittest.TestCase):
    def test_iter_section_pages_through_all_bookmarks(self):
        pages = {0: {"bookmarks": [{"id": 1}, {"id": 2}], "total": 3}, 2: {"bookmarks": [{"id": 3}], "total": 3}}
        calls = []

        def fake_urlopen(request, timeout=0):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(request.full_url).query)
            calls.append(request)
            return _FakeResponse(pages[int(query["offset"][0])])

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ids = [b["id"] for b in sweep.iter_section("tok", "home")]
        self.assertEqual(ids, [1, 2, 3])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer tok")
        self.assertIn("section=home", calls[0].full_url)
        self.assertIn("limit=500", calls[0].full_url)

    def test_delete_uses_delete_method_and_bookmark_path(self):
        calls = []

        def fake_urlopen(request, timeout=0):
            calls.append(request)
            return _FakeResponse(b"")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            sweep.api_request("tok", "DELETE", "/bookmarks/123", retries=1)
        self.assertEqual(calls[0].get_method(), "DELETE")
        self.assertTrue(calls[0].full_url.endswith("/api/2/bookmarks/123"))
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer tok")


class MainTests(unittest.TestCase):
    def _run_main(self, argv, bookmarks, token="tok"):
        calls = []

        def fake_api(token_arg, method, path, params=None, retries=3):
            calls.append((method, path, params))
            if method == "GET":
                if params.get("section") == "home":
                    return {"bookmarks": bookmarks, "total": len(bookmarks)}
                return {"bookmarks": [], "total": 0}
            return {}

        env = {"INSTAPAPER_ACCESS_TOKEN": token} if token else {}
        stdout = io.StringIO()
        with patch.dict(sweep.os.environ, env, clear=True), patch.object(sweep, "api_request", side_effect=fake_api):
            with contextlib.redirect_stdout(stdout):
                code = sweep.main(argv)
        return code, calls, stdout.getvalue()

    def test_dry_run_deletes_nothing(self):
        old = time.time() - 100 * 3600
        bookmarks = [edition(1, f"{TITLE_PREFIX} — 2026-12-01", f"{URL_PREFIX}index.html?run=1", old)]
        code, calls, output = self._run_main(
            ["--url-prefix", URL_PREFIX, "--title-prefix", TITLE_PREFIX, "--dry-run"], bookmarks
        )
        self.assertEqual(code, 0)
        self.assertFalse(any(method == "DELETE" for method, _, _ in calls))
        self.assertIn("DRY-RUN: would delete #1", output)

    def test_real_run_deletes_only_our_old_editions(self):
        old = time.time() - 100 * 3600
        bookmarks = [
            edition(1, f"{TITLE_PREFIX} — 2026-12-01", f"{URL_PREFIX}index.html?run=1", old),
            edition(2, "My own article", "https://example.com/story", old),
            edition(3, f"{TITLE_PREFIX} — 2026-12-18", f"{URL_PREFIX}index.html?run=3", time.time() - 3600),
        ]
        code, calls, output = self._run_main(["--url-prefix", URL_PREFIX, "--title-prefix", TITLE_PREFIX], bookmarks)
        self.assertEqual(code, 0)
        deletes = [path for method, path, _ in calls if method == "DELETE"]
        self.assertEqual(deletes, ["/bookmarks/1"])
        self.assertIn("Deleted #1", output)
        self.assertIn("Keeping #3", output)

    def test_cap_aborts_without_deleting(self):
        old = time.time() - 100 * 3600
        bookmarks = [edition(i, f"{TITLE_PREFIX} — 2026-12-0{i}", f"{URL_PREFIX}index.html?run={i}", old) for i in (1, 2, 3)]
        code, calls, _ = self._run_main(
            ["--url-prefix", URL_PREFIX, "--title-prefix", TITLE_PREFIX, "--max-deletes", "2"], bookmarks
        )
        self.assertEqual(code, 1)
        self.assertFalse(any(method == "DELETE" for method, _, _ in calls))

    def test_missing_token_returns_error(self):
        code, calls, _ = self._run_main(["--url-prefix", URL_PREFIX, "--title-prefix", TITLE_PREFIX], [], token=None)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
