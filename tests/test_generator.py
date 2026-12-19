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
    def test_threshold_interpolation(self):
        self.assertEqual(generator.bands(0, (0, 10, 20, 30, 40)), 0)
        self.assertEqual(generator.bands(15, (0, 10, 20, 30, 40)), 37.5)
        self.assertEqual(generator.bands(99, (0, 10, 20, 30, 40)), 100)

    def test_risk_labels_cover_boundaries(self):
        self.assertEqual(generator.risk_label(24.9)[0], "Nízké")
        self.assertEqual(generator.risk_label(25)[0], "Obezřetné")
        self.assertEqual(generator.risk_label(80)[0], "Kritické")
        self.assertEqual(generator.risk_label(80, "id")[0], "Kritis")

    def test_indonesian_profile_localizes_market_report(self):
        profile = generator.load_profile("id-islamic")
        result = {"key": "vix", "name": "VIX", "value": 20, "unit": "", "score": 40, "weight": 18, "as_of": "2026-08-07", "note": "Volatility", "source_label": "CBOE", "series": ("VIXCLS",)}
        page, _, _ = generator.render_report("2026-08-07", [result], [], "2026-08-07T06:00:00Z", profile=profile)
        self.assertIn('lang="id"', page)
        self.assertIn("Situasi pasar", page)
        self.assertIn("Cara membaca hasil", page)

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

    def test_render_report_links_every_source_series(self):
        result = {
            "name": "Curve", "weight": 100, "score": 50, "value": 0.1,
            "unit": " pp", "as_of": "2025-01-02", "note": "note",
            "source_label": "source", "series": ("DGS10", "DGS2"),
        }
        page, _, _ = generator.render_report("2025-01-02", [result], [], "2025-01-02T00:00:00Z")
        self.assertIn("/series/DGS10", page)
        self.assertIn("/series/DGS2", page)
        self.assertIn("Sledované tržní nástroje", page)
        self.assertNotIn("<style", page)
        self.assertNotIn("<h1", page)
        self.assertIn("Poslední hodnota: +0.10 pp. Riziko: 50/100.", page)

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
            self.assertIn("Tržní riziko", report.read_text())

    def test_stock_summary_calculates_euro_watchlist_fields(self):
        rows = [(date(2025, 1, day), 100 + day) for day in range(1, 29)]
        item = generator.stock_summary(generator.Instrument("TEST.IBIS2", "TEST.DE", "Test"), rows, "EUR")
        self.assertEqual(item["price"], 128)
        self.assertGreater(item["day"], 0)
        self.assertEqual(item["from_high"], 0)
        self.assertEqual(item["trend"], "Nad 50denním průměrem")

    def test_stock_summary_rejects_non_euro_quote(self):
        rows = [(date(2025, 1, 1), 100), (date(2025, 1, 2), 101)]
        with self.assertRaisesRegex(ValueError, "not EUR"):
            generator.stock_summary(generator.Instrument("TEST", "TEST", "Test"), rows, "USD")

    def test_watchlist_is_rendered_before_risk_drivers(self):
        result = {
            "name": "Risk", "weight": 100, "score": 25, "value": 1,
            "unit": "", "as_of": "2025-01-02", "note": "note",
            "source_label": "source", "series": ("TEST",),
        }
        stock = {
            "label": "SPYI.IBIS2", "name": "ETF", "price": 10, "day": 1,
            "month": 2, "from_high": -3, "trend": "Above 50-day avg.", "as_of": "2025-01-02",
        }
        page, _, _ = generator.render_report("2025-01-02", [result], [], "now", [stock])
        self.assertIn("€10.00", page)
        self.assertIn("Za den: +1.0 %. Za měsíc: +2.0 %.", page)
        self.assertNotIn("Above 50-day avg. As of", page)
        self.assertNotIn("<table", page)
        self.assertLess(page.index("Situace na trzích"), page.index("Souhrnné riziko"))
        self.assertLess(page.index("Souhrnné riziko"), page.index("Sledované tržní nástroje"))
        self.assertGreater(page.index("Datum přehledu"), page.index("Zdroje"))
        self.assertLess(page.index("Sledované tržní nástroje"), page.index("Hlavní zdroje rizika"))

    def test_market_situation_summarizes_watchlist_breadth_and_extremes(self):
        stocks = [
            {"label": "A", "day": 2, "month": 5, "from_high": -1, "trend": "Nad 50denním průměrem"},
            {"label": "B", "day": -1, "month": -4, "from_high": -9, "trend": "Pod 50denním průměrem"},
            {"label": "C", "day": 1, "month": 2, "from_high": -3, "trend": "Nad 50denním průměrem"},
        ]
        summary = generator.render_market_situation(stocks)
        self.assertIn("vzrostlo 2 z 3 nástrojů a 1 kleslo", summary)
        self.assertIn("medián změny činil +1.0 %", summary)
        self.assertIn("Nad 50denním průměrem je 2 z 3", summary)
        self.assertIn("Nejsilnější za měsíc: A (+5.0 %)", summary)
        self.assertIn("Nejslabší: B (-4.0 %)", summary)

    def test_requested_csg_and_crypto_symbols_are_configured(self):
        configured = {instrument.label: instrument.feed_symbol for instrument in generator.WATCHLIST}
        self.assertEqual(configured["NW0.IBIS2"], "NW0.DE")
        self.assertEqual(configured["BTC"], "BTC-EUR")
        self.assertEqual(configured["ADA"], "ADA-EUR")
        self.assertNotIn("N20.IBIS2", configured)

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
