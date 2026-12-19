#!/usr/bin/env python3
"""Delete old daily-briefing editions from Instapaper via API v2.

A bookmark is deleted only when ALL of these hold:
  - its URL starts with --url-prefix (this project's GitHub Pages site),
  - its title starts with one of the --title-prefix values (this project's
    edition titles),
  - it was saved more than --older-than-hours ago,
  - it is not liked (starred) and not filed into a custom folder.

Everything else in the account — including all bookmarks you added yourself —
is left untouched. Deletion is permanent (this is not archiving).

Auth: set INSTAPAPER_ACCESS_TOKEN to an API v2 personal access token from
https://www.instapaper.com/developers/applications (the token is never printed).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://www.instapaper.com/api/2"
USER_AGENT = "daily-world-briefing/1.0 (GitHub Actions; Instapaper sweep)"
PAGE_SIZE = 500
SECTIONS = ("home", "archive")


def api_request(token: str, method: str, path: str, params: dict | None = None, retries: int = 3) -> dict:
    url = f"{API_BASE}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        method=method,
        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    last_error = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
            return json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500:
                raise
            last_error = exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
        if attempt + 1 < retries:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Instapaper API {method} {path} failed: {last_error}")


def iter_section(token: str, section: str):
    """Yield every bookmark in one section (home or archive), paging through."""
    offset = 0
    while True:
        data = api_request(token, "GET", "/bookmarks", {"section": section, "limit": PAGE_SIZE, "offset": offset})
        bookmarks = data.get("bookmarks") or []
        yield from bookmarks
        offset += len(bookmarks)
        if not bookmarks or offset >= int(data.get("total") or 0):
            return


def select_candidates(bookmarks, url_prefix: str, title_prefixes: list[str], cutoff: float):
    """Split bookmarks into (candidates to delete, kept ours with a reason).

    Bookmarks that match neither the URL nor the title prefix are not ours and
    are ignored entirely. ``cutoff`` is a Unix timestamp: only bookmarks saved
    strictly before it are old enough to delete.
    """
    candidates, kept = [], []
    for bookmark in bookmarks:
        url = bookmark.get("url") or ""
        title = bookmark.get("title") or ""
        if not url.startswith(url_prefix):
            continue
        if not any(title.startswith(prefix) for prefix in title_prefixes):
            continue
        saved = int(bookmark.get("time") or 0)
        if bookmark.get("liked"):
            kept.append((bookmark, "liked"))
        elif bookmark.get("folder_id") is not None:
            kept.append((bookmark, "custom folder"))
        elif saved <= 0 or saved >= cutoff:
            kept.append((bookmark, "too recent"))
        else:
            candidates.append(bookmark)
    return candidates, kept


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url-prefix", required=True, help="Only bookmarks whose URL starts with this prefix are considered")
    parser.add_argument("--title-prefix", action="append", required=True, help="Edition title prefix; repeatable")
    parser.add_argument("--older-than-hours", type=float, default=48, help="Delete editions saved more than this many hours ago (default 48)")
    parser.add_argument("--max-deletes", type=int, default=100, help="Abort without deleting anything if more candidates than this appear (default 100)")
    parser.add_argument("--dry-run", action="store_true", help="List what would be deleted without deleting")
    args = parser.parse_args(argv)

    token = os.environ.get("INSTAPAPER_ACCESS_TOKEN", "").strip()
    if not token:
        print("INSTAPAPER_ACCESS_TOKEN is not set; cannot sweep.", file=sys.stderr)
        return 2

    cutoff = time.time() - args.older_than_hours * 3600
    bookmarks = []
    try:
        for section in SECTIONS:
            bookmarks.extend(iter_section(token, section))
    except urllib.error.HTTPError as exc:
        hint = " (check INSTAPAPER_ACCESS_TOKEN)" if exc.code in (401, 403) else ""
        print(f"Instapaper API returned HTTP {exc.code}{hint}; aborting sweep.", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"{exc}; aborting sweep.", file=sys.stderr)
        return 1

    candidates, kept = select_candidates(bookmarks, args.url_prefix, args.title_prefix, cutoff)
    for bookmark, reason in kept:
        print(f"Keeping #{bookmark.get('id')} {bookmark.get('title')!r} ({reason}).")
    if len(candidates) > args.max_deletes:
        print(f"Refusing to delete {len(candidates)} bookmarks (cap is {args.max_deletes}); check the prefixes.", file=sys.stderr)
        return 1

    failures = 0
    for bookmark in candidates:
        label = f"#{bookmark.get('id')} {bookmark.get('title')!r}"
        if args.dry_run:
            print(f"DRY-RUN: would delete {label}")
            continue
        try:
            api_request(token, "DELETE", f"/bookmarks/{int(bookmark['id'])}", retries=1)
            print(f"Deleted {label}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                print(f"Already gone: {label}")
            else:
                failures += 1
                print(f"Failed to delete {label}: HTTP {exc.code}", file=sys.stderr)
        except RuntimeError as exc:
            failures += 1
            print(f"Failed to delete {label}: {exc}", file=sys.stderr)

    action = "would delete" if args.dry_run else "deleted"
    print(f"Scanned {len(bookmarks)} bookmarks; {action} {len(candidates)} old edition(s); kept {len(kept)} of ours.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
