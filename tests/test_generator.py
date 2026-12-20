import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("generator", Path(__file__).parents[1] / "scripts" / "generate_report.py")
generator = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = generator
SPEC.loader.exec_module(generator)


class GeneratorTests(unittest.TestCase):
    def market_result(self, score=40):
        return {
            "key": "vix", "name": "VIX", "value": 20, "unit": "", "score": score,
            "weight": 100, "as_of": "2026-08-07", "note": "Volatility",
            "source_label": "CBOE", "series": ("VIXCLS",),
        }

    def test_threshold_interpolation(self):
        self.assertEqual(generator.bands(0, (0, 10, 20, 30, 40)), 0)
        self.assertEqual(generator.bands(15, (0, 10, 20, 30, 40)), 37.5)
        self.assertEqual(generator.bands(99, (0, 10, 20, 30, 40)), 100)

    def test_stability_score_is_inverted_risk_score(self):
        page, stability_score = generator.render_report("2026-08-07", [self.market_result(40)], [])
        self.assertEqual(stability_score, 60)
        self.assertIn("Stabilita trhu: 60/100.", page)
        self.assertNotIn("Riziko", page)
        self.assertNotIn("VIX", page)
        self.assertNotIn("Sledované tržní nástroje", page)

    def test_indonesian_profile_localizes_market_report(self):
        profile = generator.load_profile("id-islamic")
        page, stability_score = generator.render_report("2026-08-07", [self.market_result(40)], [], profile=profile)
        self.assertEqual(stability_score, 60)
        self.assertIn('lang="id"', page)
        self.assertIn("Stabilitas pasar: 60/100.", page)
        self.assertNotIn("Situasi pasar", page)
        self.assertNotIn("Cara membaca hasil", page)
        self.assertNotIn("VIX", page)

    def test_curve_uses_latest_shared_date(self):
        data = {
            "DGS10": [(date(2025, 1, 2), 4.5), (date(2025, 1, 3), 4.6)],
            "DGS2": [(date(2025, 1, 2), 4.0)],
        }
        self.assertEqual(generator.curve(data), (0.5, date(2025, 1, 2)))

    def test_drawdown_uses_trailing_peak(self):
        data = {"SP500": [(date(2025, 1, 1), 100), (date(2025, 1, 2), 120), (date(2025, 1, 3), 90)]}
        value, as_of = generator.drawdown(data)
        self.assertAlmostEqual(value, -25)
        self.assertEqual(as_of, date(2025, 1, 3))

    def test_change_and_pct_change(self):
        rows = [(date(2025, 1, day), value) for day, value in enumerate((100, 105, 110, 120), 1)]
        data = {"X": rows}
        self.assertEqual(generator.change(data, "X", 3)[0], 20)
        self.assertAlmostEqual(generator.pct_change(data, "X", 3)[0], 20)

    def test_yoy_uses_twelve_month_interval(self):
        rows = [(date(2024 + i // 12, i % 12 + 1, 1), 100 + i) for i in range(13)]
        value, as_of = generator.yoy({"CPI": rows}, "CPI")
        self.assertAlmostEqual(value, 12)
        self.assertEqual(as_of, date(2025, 1, 1))

    def test_render_report_omits_indicator_details_and_sources(self):
        result = self.market_result(50)
        result.update({"name": "Curve", "value": 0.1, "unit": " pp", "series": ("DGS10", "DGS2")})
        page, stability_score = generator.render_report("2025-01-02", [result], [])
        self.assertEqual(stability_score, 50)
        self.assertIn("Stabilita trhu: 50/100.", page)
        self.assertNotIn("/series/DGS10", page)
        self.assertNotIn("/series/DGS2", page)
        self.assertNotIn("Poslední hodnota", page)
        self.assertNotIn("Hlavní zdroje rizika", page)
        self.assertNotIn("Přehled ukazatelů", page)
        self.assertNotIn("<ul", page)
        self.assertNotIn("<table", page)
        self.assertNotIn("<style", page)
        self.assertNotIn("<h1", page)

    def test_incomplete_data_warning_does_not_name_indicators(self):
        page, _ = generator.render_report("2026-08-07", [self.market_result()], ["VIX unavailable"])
        self.assertIn("Skóre vychází z neúplných dat.", page)
        self.assertNotIn("VIX", page)
        self.assertNotIn("unavailable", page)

    def test_existing_report_is_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "index.html"
            metadata = Path(directory) / "report.json"
            report.write_text("original")
            metadata.write_text(json.dumps({"date": "2025-01-02"}))
            fixture = Path(directory) / "fixture.json"
            fixture.write_text(json.dumps({series: [["2025-01-02", 1]] for metric in generator.METRICS for series in metric.series}))
            simple_metric = generator.Metric(
                "simple", ("VIXCLS",), "Simple", "Test", 100, "", "Test",
                lambda data: generator.latest(data, "VIXCLS"), lambda value: 25, "Test",
            )
            with patch.object(generator, "METRICS", (simple_metric,)), patch.object(
                sys, "argv", ["generate_report.py", "--date", "2025-01-02", "--output", directory, "--fixture", str(fixture)]
            ):
                generator.main()
            self.assertNotEqual(report.read_text(), "original")
            self.assertIn("Stabilita trhu: 75/100.", report.read_text())
            saved = json.loads(metadata.read_text())
            self.assertEqual(saved["stability_score"], 75)
            self.assertNotIn("score", saved)
            self.assertNotIn("label", saved)

    def test_live_report_does_not_fetch_position_watchlist(self):
        with tempfile.TemporaryDirectory() as directory:
            simple_metric = generator.Metric(
                "simple", ("VIXCLS",), "Simple", "Test", 100, "", "Test",
                lambda data: generator.latest(data, "VIXCLS"), lambda value: 25, "Test",
            )
            with patch.object(generator, "METRICS", (simple_metric,)), patch.object(
                generator, "fetch_series", return_value=[(date(2025, 1, 2), 1)]
            ) as fetch, patch("urllib.request.urlopen", side_effect=AssertionError("unexpected position fetch")), patch.object(
                sys, "argv", ["generate_report.py", "--date", "2025-01-02", "--output", directory]
            ):
                generator.main()
            self.assertEqual(fetch.call_count, 1)
            self.assertIn("Stabilita trhu: 75/100.", (Path(directory) / "index.html").read_text())

    def test_future_report_date_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sys, "argv", ["generate_report.py", "--date", "2999-01-01", "--output", directory]):
                with self.assertRaisesRegex(SystemExit, "future"):
                    generator.main()


class _FakeResponse:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FetchSeriesTests(unittest.TestCase):
    def test_api_key_comes_from_environment(self):
        with patch.dict(generator.os.environ, {"FRED_API_KEY": "  secret-key  "}):
            self.assertEqual(generator.fred_api_key(), "secret-key")

    def test_fetch_series_uses_official_api_when_key_is_set(self):
        payload = {
            "count": 3,
            "observations": [
                {"date": "2025-01-02", "value": "4.5"},
                {"date": "2025-01-03", "value": "."},
                {"date": "2025-01-06", "value": "4.7"},
            ],
        }
        with patch.object(generator, "fred_api_key", return_value="key"), patch(
            "urllib.request.urlopen", return_value=_FakeResponse(json.dumps(payload).encode())
        ) as mock_open:
            rows = generator.fetch_series("DGS10")
        self.assertEqual(rows, [(date(2025, 1, 2), 4.5), (date(2025, 1, 6), 4.7)])
        url = mock_open.call_args[0][0].full_url
        self.assertIn("api.stlouisfed.org", url)
        self.assertIn("series_id=DGS10", url)

    def test_fetch_series_api_paginates(self):
        first = {"count": 3, "observations": [{"date": "2025-01-02", "value": "1"}, {"date": "2025-01-03", "value": "2"}]}
        second = {"count": 3, "observations": [{"date": "2025-01-06", "value": "3"}]}
        responses = [_FakeResponse(json.dumps(first).encode()), _FakeResponse(json.dumps(second).encode())]
        with patch.object(generator, "fred_api_key", return_value="key"), patch(
            "urllib.request.urlopen", side_effect=responses
        ) as mock_open:
            rows = generator.fetch_series("DGS2")
        self.assertEqual([value for _, value in rows], [1.0, 2.0, 3.0])
        self.assertEqual(mock_open.call_count, 2)
        self.assertIn("offset=2", mock_open.call_args[0][0].full_url)

    def test_fetch_series_api_error_raises_runtime_error(self):
        payload = {"error_code": 400, "error_message": "Bad Request. Variable api_key is not set."}
        with patch.object(generator, "fred_api_key", return_value="key"), patch(
            "urllib.request.urlopen", return_value=_FakeResponse(json.dumps(payload).encode())
        ):
            with self.assertRaisesRegex(RuntimeError, "api_key"):
                generator.fetch_series("DGS10")

    def test_fetch_series_falls_back_to_csv_without_key(self):
        csv_text = "observation_date,VIXCLS\n2025-01-02,20.5\n2025-01-03,21.0\n"
        with patch.object(generator, "fred_api_key", return_value=""), patch(
            "urllib.request.urlopen", return_value=_FakeResponse(csv_text.encode())
        ) as mock_open:
            rows = generator.fetch_series("VIXCLS")
        self.assertEqual(rows, [(date(2025, 1, 2), 20.5), (date(2025, 1, 3), 21.0)])
        self.assertIn("fredgraph.csv", mock_open.call_args[0][0].full_url)


if __name__ == "__main__":
    unittest.main()
