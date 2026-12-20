#!/usr/bin/env python3
"""Fetch public FRED data and generate a static daily market-stability briefing."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).parent))
from profiles import DEFAULT_PROFILE, load_profile

FRED_API = "https://api.stlouisfed.org/fred/series/observations"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"
USER_AGENT = "daily-world-briefing/1.0 (GitHub Actions; public-data reader)"


@dataclass(frozen=True)
class Metric:
    key: str
    series: tuple[str, ...]
    name: str
    section: str
    weight: float
    unit: str
    source_label: str
    transform: Callable[[dict[str, list[tuple[date, float]]]], tuple[float, date]]
    score: Callable[[float], float]
    note: str


def latest(data, series):
    d, v = data[series][-1]
    return v, d


def curve(data):
    shared = sorted(set(dict(data["DGS10"])) & set(dict(data["DGS2"])))
    if not shared:
        raise ValueError("No shared observation date for DGS10 and DGS2")
    d = shared[-1]
    return dict(data["DGS10"])[d] - dict(data["DGS2"])[d], d


def drawdown(data):
    values = data["SP500"][-252:]
    d, current = values[-1]
    peak = max(v for _, v in values)
    return 100 * (current / peak - 1), d


def volatility(data):
    values = data["SP500"][-31:]
    returns = [math.log(values[i][1] / values[i - 1][1]) for i in range(1, len(values))]
    return statistics.stdev(returns) * math.sqrt(252) * 100, values[-1][0]


def change(data, series, periods):
    values = data[series]
    if len(values) <= periods:
        raise ValueError(f"Not enough observations for {series}")
    return values[-1][1] - values[-1 - periods][1], values[-1][0]


def pct_change(data, series, periods):
    values = data[series]
    if len(values) <= periods:
        raise ValueError(f"Not enough observations for {series}")
    return 100 * (values[-1][1] / values[-1 - periods][1] - 1), values[-1][0]


def yoy(data, series):
    values = data[series]
    if len(values) < 13:
        raise ValueError(f"Not enough observations for {series}")
    return 100 * (values[-1][1] / values[-13][1] - 1), values[-1][0]


def bands(value, boundaries):
    """Linearly interpolate a 0–100 risk score through five threshold points."""
    points = [(boundaries[i], i * 25.0) for i in range(5)]
    if value <= points[0][0]:
        return 0.0
    if value >= points[-1][0]:
        return 100.0
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= value <= x1:
            return y0 + (value - x0) * (y1 - y0) / (x1 - x0)
    raise AssertionError("unreachable")


METRICS = (
    Metric("vix", ("VIXCLS",), "VIX", "Market stress", 18, "", "CBOE via FRED", lambda d: latest(d, "VIXCLS"), lambda v: bands(v, (12, 17, 22, 30, 45)), "Equity-implied volatility"),
    Metric("drawdown", ("SP500",), "S&P 500 drawdown", "Market stress", 14, "%", "S&P Dow Jones Indices via FRED", drawdown, lambda v: bands(-v, (0, 5, 10, 20, 35)), "From trailing 252-session high"),
    Metric("volatility", ("SP500",), "S&P 500 realized vol.", "Market stress", 10, "%", "S&P Dow Jones Indices via FRED", volatility, lambda v: bands(v, (8, 13, 18, 25, 40)), "30-session annualized volatility"),
    Metric("hy_oas", ("BAMLH0A0HYM2",), "US high-yield spread", "Credit & liquidity", 18, "%", "ICE BofA via FRED", lambda d: latest(d, "BAMLH0A0HYM2"), lambda v: bands(v, (2.5, 3.5, 5, 7.5, 11)), "Option-adjusted spread"),
    Metric("nfci", ("NFCI",), "Chicago Fed NFCI", "Credit & liquidity", 10, "", "Federal Reserve Bank of Chicago via FRED", lambda d: latest(d, "NFCI"), lambda v: bands(v, (-0.8, -0.4, 0, 0.5, 1.2)), "Above zero means tighter conditions"),
    Metric("curve", ("DGS10", "DGS2"), "US 10Y–2Y curve", "Macro", 8, " pp", "Federal Reserve Board via FRED", curve, lambda v: bands(-v, (-1.5, -0.5, 0, 0.5, 1.5)), "Inversion raises cyclical risk"),
    Metric("unemployment", ("UNRATE",), "Unemployment change", "Macro", 8, " pp", "U.S. Bureau of Labor Statistics via FRED", lambda d: change(d, "UNRATE", 3), lambda v: bands(v, (-0.2, 0, 0.3, 0.6, 1.2)), "Change over three monthly observations"),
    Metric("inflation", ("CPIAUCSL",), "US CPI inflation", "Macro", 8, "%", "U.S. Bureau of Labor Statistics via FRED", lambda d: yoy(d, "CPIAUCSL"), lambda v: bands(v, (1, 2, 3, 5, 8)), "Year-over-year"),
    Metric("oil", ("DCOILBRENTEU",), "Brent oil shock", "Commodities", 6, "%", "U.S. EIA via FRED", lambda d: pct_change(d, "DCOILBRENTEU", 20), lambda v: bands(abs(v), (0, 5, 10, 20, 35)), "Absolute 20-observation price move"),
)


def fred_api_key() -> str:
    """Official FRED API key from the FRED_API_KEY env var or a local .fred-api-key file."""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if key:
        return key
    key_file = Path(__file__).resolve().parents[1] / ".fred-api-key"
    if key_file.is_file():
        return key_file.read_text(encoding="utf-8").strip()
    return ""


def fetch_series(series_id: str, retries: int = 3) -> list[tuple[date, float]]:
    """Fetch one FRED series; uses the official API when a key is configured."""
    api_key = fred_api_key()
    if api_key:
        return _fetch_series_api(series_id, api_key, retries)
    return _fetch_series_csv(series_id, retries)


def _fetch_series_api(series_id: str, api_key: str, retries: int) -> list[tuple[date, float]]:
    result: list[tuple[date, float]] = []
    offset = 0
    while True:
        query = urllib.parse.urlencode({
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "order_by": "observation_date",
            "sort_order": "asc",
            "limit": 100000,
            "offset": offset,
        })
        request = urllib.request.Request(f"{FRED_API}?{query}", headers={"User-Agent": USER_AGENT})
        payload, last_error = None, None
        for attempt in range(retries):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    payload = json.loads(response.read())
                break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:200]
                if 400 <= exc.code < 500 and exc.code != 429:
                    raise RuntimeError(f"Could not fetch {series_id}: FRED API HTTP {exc.code}: {body}")
                last_error = exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
            if attempt + 1 < retries:
                time.sleep(2 ** attempt)
        if payload is None:
            raise RuntimeError(f"Could not fetch {series_id}: {last_error}")
        if "error_code" in payload:
            raise RuntimeError(f"Could not fetch {series_id}: FRED API error {payload['error_code']}: {payload.get('error_message', '')}")
        observations = payload.get("observations") or []
        for observation in observations:
            raw = observation.get("value", ".")
            if raw in (None, "", "."):
                continue
            result.append((date.fromisoformat(observation["date"]), float(raw)))
        offset += len(observations)
        if not observations or offset >= int(payload.get("count", offset)):
            break
    if not result:
        raise RuntimeError(f"Could not fetch {series_id}: FRED API returned no observations")
    return result


def _fetch_series_csv(series_id: str, retries: int = 3) -> list[tuple[date, float]]:
    """Fallback: keyless graph CSV endpoint; FRED bot protection may answer HTTP 403."""
    request = urllib.request.Request(FRED_CSV.format(series_id), headers={"User-Agent": USER_AGENT})
    last_error = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read().decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(text)))
            result = []
            for row in rows:
                raw = row.get(series_id, ".")
                if raw not in (None, "", "."):
                    raw_date = row.get("observation_date") or row.get("DATE")
                    if not raw_date:
                        raise ValueError(f"Unexpected FRED CSV columns: {', '.join(row)}")
                    result.append((date.fromisoformat(raw_date), float(raw)))
            if not result:
                raise ValueError(f"FRED returned no observations for {series_id}")
            return result
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"Could not fetch {series_id}: {last_error}")


def render_report(report_date, results, failures, profile=None):
    profile = profile or load_profile()
    language = profile["language"]
    total_weight = sum(r["weight"] for r in results)
    risk_score = sum(r["score"] * r["weight"] for r in results) / total_weight
    stability_score = 100 - risk_score
    if failures:
        warning = ("<p><small>Skor berdasarkan data yang tidak lengkap.</small></p>" if language == "id"
                   else "<p><small>Skóre vychází z neúplných dat.</small></p>")
    else:
        warning = ""
    if language == "id":
        return f'''<!doctype html>
<html lang="id"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Stabilitas pasar — {report_date}</title></head><body><article>
<p><strong>Stabilitas pasar: {stability_score:.0f}/100.</strong></p>
{warning}
</article></body></html>''', stability_score
    return f'''<!doctype html>
<html lang="cs"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stabilita trhu — {report_date}</title><meta name="description" content="Celková stabilita trhu pro denní přehled {report_date}.">
</head><body><article>
<p><strong>Stabilita trhu: {stability_score:.0f}/100.</strong></p>
{warning}
</article></body></html>''', stability_score


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=date.today().isoformat(), help="Report date (YYYY-MM-DD)")
    parser.add_argument("--output", default="site", help="Static-site output directory")
    parser.add_argument("--fixture", help="Optional JSON fixture for offline tests")
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    args = parser.parse_args()
    profile = load_profile(args.profile)
    report_date = date.fromisoformat(args.date)
    if report_date > date.today():
        raise SystemExit(f"Report date {report_date} is in the future; refusing to publish.")
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "index.html"
    meta_path = out / "report.json"

    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text())
        data = {k: [(date.fromisoformat(d), float(v)) for d, v in rows] for k, rows in raw.items()}
    else:
        data = {}
        for series in sorted({s for metric in METRICS for s in metric.series}):
            try:
                data[series] = fetch_series(series)
                print(f"Fetched {series}: {len(data[series])} observations")
            except RuntimeError as exc:
                print(f"WARNING: {exc}", file=sys.stderr)

    # A manually generated historical report must never look ahead. This also
    # removes any unexpectedly future-dated observation from a live response.
    data = {series: [(d, v) for d, v in rows if d <= report_date] for series, rows in data.items()}
    for series in [series for series, rows in data.items() if not rows]:
        del data[series]

    results, failures = [], []
    for metric in METRICS:
        if any(s not in data for s in metric.series):
            failures.append(f"{metric.name} unavailable")
            continue
        try:
            value, as_of = metric.transform(data)
            results.append({**metric.__dict__, "value": value, "as_of": as_of.isoformat(), "score": max(0, min(100, metric.score(value)))})
        except (ValueError, ZeroDivisionError, statistics.StatisticsError) as exc:
            failures.append(f"{metric.name}: {exc}")
    if sum(r["weight"] for r in results) < 50:
        raise SystemExit("Too few indicators were available (less than 50% of configured weight); refusing to publish.")

    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    page, stability_score = render_report(report_date.isoformat(), results, failures, profile)
    report_path.write_text(page, encoding="utf-8")
    meta_path.write_text(json.dumps({"date": report_date.isoformat(), "stability_score": stability_score, "generated_at": generated_at, "profile": profile["name"]}, indent=2) + "\n")
    print(f"Generated {report_path} with stability score {stability_score:.1f}")


if __name__ == "__main__":
    main()
