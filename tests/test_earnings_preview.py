import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import earnings_preview
import merge_reports


class EarningsPreviewTests(unittest.TestCase):
    def preview(self, **overrides):
        value = {
            "ticker": "ASML",
            "earnings_date": "2026-08-07",
            "date_source_title": "ASML financial calendar",
            "date_source_url": "https://www.asml.com/en/investors/financial-calendar",
            "consensus": [
                {"metric": "Revenue", "period": "Q3 2026", "value": "€6.5B", "source_title": "Consensus", "source_url": "https://example.test/consensus"},
                {"metric": "EPS", "period": "Q3 2026", "value": "€5.10", "source_title": "Consensus", "source_url": "https://example.test/consensus"},
            ],
            "guidance": [
                {"text": "Management maintained its outlook.", "source_title": "ASML results", "source_url": "https://www.asml.com/en/investors/results"},
            ],
            "key_metrics": [
                {"name": "Logic memory", "value": "Demand remains strong", "source_title": "ASML results", "source_url": "https://www.asml.com/en/investors/results"},
            ],
            "history": [
                {"quarter": "Q2 2026", "actual": "EPS €5.20", "estimate": "EPS €5.10", "price_reaction": "+2.1%", "source_title": "ASML Q2", "source_url": "https://www.asml.com/en/investors/q2"},
            ],
            "implied_move": {"value": "±4.5%", "source_title": "Options data", "source_url": "https://example.test/options"},
            "scenarios": [
                {"outlook": "Bull", "text": "Orders exceed the sourced consensus.", "source_title": "ASML results", "source_url": "https://www.asml.com/en/investors/results"},
                {"outlook": "Bear", "text": "Export restrictions weigh on orders.", "source_title": "ASML results", "source_url": "https://www.asml.com/en/investors/results"},
            ],
        }
        value.update(overrides)
        return value

    def test_prompt_defines_window_sources_language_and_no_recommendations(self):
        prompt = earnings_preview.build_prompt("2026-08-05")
        self.assertIn("from 2026-08-05 through 2026-08-12", prompt)
        self.assertIn("ASML Holding (ASML), Novartis (NVS)", prompt)
        self.assertIn("official investor-relations website", prompt)
        self.assertIn("buy/sell/wait recommendations", prompt)
        self.assertIn("Czech", prompt)
        indonesian = earnings_preview.build_prompt("2026-08-05", merge_reports.load_profile("id-islamic"))
        self.assertIn("Bahasa Indonesia", indonesian)

    def test_validate_accepts_complete_preview_and_canonicalizes_values(self):
        raw = self.preview(ticker="asme")
        raw["consensus"][0]["metric"] = "revenue"
        raw["scenarios"][0]["outlook"] = "bull"
        previews = earnings_preview.validate({"earnings_previews": [raw]}, "2026-08-05")
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["company"], "ASML Holding")
        self.assertEqual(previews[0]["ticker"], "ASML")
        self.assertEqual(previews[0]["consensus"][0]["metric"], "Revenue")
        self.assertEqual(previews[0]["scenarios"][0]["outlook"], "Bull")
        self.assertEqual(previews[0]["implied_move"]["value"], "±4.5%")

    def test_validate_accepts_novartis_with_its_official_domain(self):
        raw = self.preview(
            ticker="NVS", date_source_title="Novartis investor calendar",
            date_source_url="https://www.novartis.com/investors/calendar",
        )
        previews = earnings_preview.validate([raw], "2026-08-05")
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["company"], "Novartis")
        self.assertEqual(previews[0]["ticker"], "NVS")

    def test_validate_enforces_inclusive_date_window(self):
        for earnings_date, expected in (("2026-08-04", 0), ("2026-08-05", 1), ("2026-08-12", 1), ("2026-08-13", 0)):
            with self.subTest(earnings_date=earnings_date):
                previews = earnings_preview.validate([self.preview(earnings_date=earnings_date)], "2026-08-05")
                self.assertEqual(len(previews), expected)

    def test_validate_rejects_unknown_companies_and_unofficial_date_sources(self):
        unknown = self.preview(ticker="MSFT")
        unofficial = self.preview(date_source_url="https://example.test/calendar")
        insecure = self.preview(date_source_url="http://www.asml.com/en/investors/calendar")
        self.assertEqual(earnings_preview.validate([unknown, unofficial, insecure], "2026-08-05"), [])

    def test_validate_rejects_missing_values_and_null_sources(self):
        missing_consensus = self.preview(consensus=[])
        null_date_title = self.preview(date_source_title=None)
        self.assertEqual(earnings_preview.validate([missing_consensus, null_date_title], "2026-08-05"), [])
        null_value = self.preview()
        null_value["consensus"][0]["value"] = None
        previews = earnings_preview.validate([null_value], "2026-08-05")
        self.assertEqual(len(previews), 1)
        self.assertEqual([item["metric"] for item in previews[0]["consensus"]], ["EPS"])

    def test_validate_requires_substance_beyond_consensus(self):
        raw = self.preview(guidance=[], key_metrics=[], history=[], implied_move=None, scenarios=[])
        self.assertEqual(earnings_preview.validate([raw], "2026-08-05"), [])

    def test_validate_rejects_recommendations_and_price_targets_in_scenarios(self):
        raw = self.preview(scenarios=[
            {"outlook": "Bull", "text": "Buy before earnings.", "source_title": "Analysis", "source_url": "https://example.test/analysis"},
            {"outlook": "Bear", "text": "The price target is €500.", "source_title": "Analysis", "source_url": "https://example.test/analysis"},
        ])
        previews = earnings_preview.validate([raw], "2026-08-05")
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["scenarios"], [])

    def test_validate_deduplicates_companies_metrics_and_scenarios(self):
        raw = self.preview()
        raw["consensus"].append(raw["consensus"][0])
        raw["scenarios"].append(raw["scenarios"][0])
        previews = earnings_preview.validate([raw, self.preview()], "2026-08-05")
        self.assertEqual(len(previews), 1)
        self.assertEqual(len(previews[0]["consensus"]), 2)
        self.assertEqual(len(previews[0]["scenarios"]), 2)

    def test_generate_records_status_and_omission_reason(self):
        captured = {}

        def call(label, prompt, max_tokens):
            captured.update(label=label, prompt=prompt, max_tokens=max_tokens)
            return {"earnings_previews": []}, {"status": "ok", "attempts": 1}

        previews, status = earnings_preview.generate("2026-08-05", call)
        self.assertEqual(previews, [])
        self.assertEqual(captured["label"], "earnings")
        self.assertEqual(captured["max_tokens"], 3000)
        self.assertIn("2026-08-12", captured["prompt"])
        self.assertEqual(status["preview_count"], 0)
        self.assertEqual(status["window_days"], 7)
        self.assertIn("No earnings event", status["reason"])

    def test_render_localizes_escapes_and_omits_invalid_content(self):
        raw = self.preview()
        raw["guidance"][0]["text"] = "<script>alert(1)</script>"
        czech = earnings_preview.render([raw], "2026-08-05")
        self.assertIn("Náhled výsledků", czech)
        self.assertIn("Tržby", czech)
        self.assertIn("Tržby (Q3 2026)", czech)
        self.assertIn("€6.5B", czech)
        self.assertIn("Bull", czech)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", czech)
        self.assertNotIn("<script>", czech)
        self.assertIn("nikoli prognózy nebo investiční doporučení", czech)
        indonesian = earnings_preview.render([self.preview()], "2026-08-05", merge_reports.load_profile("id-islamic"))
        self.assertIn("Pratinjau laba", indonesian)
        self.assertIn("Pendapatan", indonesian)
        self.assertEqual(earnings_preview.render([], "2026-08-05"), "")
        self.assertEqual(earnings_preview.render([self.preview(date_source_url="https://example.test")], "2026-08-05"), "")

    def test_merge_and_main_include_valid_fixture_and_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            market = root / "market"
            news = root / "news"
            output = root / "output"
            market.mkdir()
            news.mkdir()
            (market / "index.html").write_text("<article><p>Market</p></article>", encoding="utf-8")
            (news / "index.html").write_text("<article></article>", encoding="utf-8")
            (market / "report.json").write_text(json.dumps({"date": "2026-08-05", "generated_at": "now"}), encoding="utf-8")
            (news / "report.json").write_text(json.dumps({"date": "2026-08-05", "generated_at": "now", "selected_items": 0}), encoding="utf-8")
            weather = root / "weather.json"
            wellbeing = root / "wellbeing.json"
            earnings = root / "earnings.json"
            weather.write_text("[]", encoding="utf-8")
            wellbeing.write_text("{}", encoding="utf-8")
            earnings.write_text(json.dumps({"earnings_previews": [self.preview()]}), encoding="utf-8")
            argv = [
                "merge_reports.py", "--market", str(market), "--news", str(news), "--output", str(output),
                "--weather-fixture", str(weather), "--wellbeing-fixture", str(wellbeing),
                "--earnings-fixture", str(earnings),
            ]
            with patch.object(sys, "argv", argv), patch.object(merge_reports, "fetch_calendar", side_effect=OSError("offline")), \
                 patch.object(merge_reports, "fetch_fx_rates", side_effect=OSError("offline")), \
                 patch.object(merge_reports, "fetch_air_quality", side_effect=OSError("offline")), \
                 patch.dict(merge_reports.os.environ, {"GROQ_API_KEY": "", "MISTRAL_API_KEY": "", "SERPAPI_API_KEY": ""}):
                merge_reports.main()
            page = (output / "index.html").read_text(encoding="utf-8")
            metadata = json.loads((output / "report.json").read_text(encoding="utf-8"))
            self.assertIn("Náhled výsledků", page)
            self.assertLess(page.index("Market"), page.index("Náhled výsledků"))
            self.assertEqual(metadata["earnings"]["status"], "fixture")
            self.assertEqual(metadata["earnings"]["preview_count"], 1)
            self.assertEqual(metadata["earnings_previews"][0]["ticker"], "ASML")


if __name__ == "__main__":
    unittest.main()
