import importlib.util
import json
import sys
import unittest
import urllib.error
import urllib.parse
from datetime import date, timedelta
from io import BytesIO
from email.message import Message
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("merger", Path(__file__).parents[1] / "scripts" / "merge_reports.py")
merger = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = merger
SPEC.loader.exec_module(merger)


class MergeTests(unittest.TestCase):
    def sourced_content(self):
        return {
            "quote": {"text": "Ověřený citát", "author": "Autor", "work": "Dílo", "url": "https://example.test/quote"},
            "buddhist_teaching": {"text": "Ověřené učení", "author": "Lama", "work": "Výklad", "url": "https://example.test/teaching"},
            "meals": [
                {"meal": meal, "name": f"Fresh {meal}", "recipe": "Smíchejte přesně odměřené suroviny, dvacet minut je pečlivě vařte, dochuťte a podávejte teplé se zeleninou.", "source_title": "Recept", "source_url": f"https://example.test/{meal.lower()}"}
                for meal in ("Breakfast", "Lunch", "Snack", "Dinner")
            ],
            "longevity_tip": {"text": "Ověřený praktický tip.", "author": "WHO", "work": "Doporučení", "url": "https://example.test/tip"},
        }

    def test_combines_both_articles_into_one_semantic_article(self):
        market = "<html><body><article><p>Market component</p></article></body></html>"
        news = "<html><body><article><p><strong>Daily World Briefing — 2026-08-05.</strong> Intro.</p><h2>Today in brief</h2></article></body></html>"
        weather = [{"name": "Horoměřice", "condition": "Clear", "minimum_c": 15, "maximum_c": 25, "rain_probability": 10, "rain_mm": 0.4, "wind_kmh": 12, "sunrise": "05:32", "sunset": "20:36"}]
        page = merger.merge_pages(market, news, "2026-08-05", weather, self.sourced_content())
        self.assertEqual(page.count("<article>"), 1)
        self.assertEqual(page.count("<h1>"), 1)
        self.assertIn("Market component", page)
        self.assertIn("<h2>Myšlenka dne</h2>", page)
        self.assertIn("Ověřené učení", page)
        self.assertIn("Český překlad", page)
        self.assertIn("example.test/quote", page)
        self.assertLess(page.index("Myšlenka dne"), page.index("Market component"))
        self.assertIn("<h2>Ekonomické zprávy</h2>", page)
        self.assertIn("Today in brief", page)
        self.assertIn("<h3>Today in brief</h3>", page)
        self.assertNotIn("Daily World Briefing — 2026-08-05.</strong> Intro", page)
        self.assertLess(page.index("Ekonomické zprávy"), page.index("Market component"))
        self.assertIn("Dnešní počasí", page)
        self.assertIn("pravděpodobnost 10 %, očekávaný úhrn 0.4 mm", page)
        self.assertIn("Horoměřice", page)
        self.assertIn("Zdravý a chutný jídelníček", page)
        self.assertIn("Tip pro zdravé stárnutí", page)
        self.assertLess(page.index("Myšlenka dne"), page.index("Dnešní počasí"))
        self.assertLess(page.index("Dnešní počasí"), page.index("Zdravý a chutný jídelníček"))
        self.assertLess(page.index("Zdravý a chutný jídelníček"), page.index("Tip pro zdravé stárnutí"))
        self.assertLess(page.index("Tip pro zdravé stárnutí"), page.index("Market component"))
        self.assertTrue(page.index("Přeji hezký") > page.index("Tip pro zdravé stárnutí"))

    def test_summer_flight_dates_stay_in_summer_and_last_one_month(self):
        pairs = merger.summer_2027_flight_dates()
        self.assertEqual(len(pairs), 10)
        self.assertEqual(pairs[0], ("2027-06-01", "2027-07-01"))
        self.assertEqual(pairs[-1], ("2027-08-01", "2027-08-31"))
        for outbound, returning in pairs:
            self.assertEqual(date.fromisoformat(returning) - date.fromisoformat(outbound), timedelta(days=30))

    @patch.object(merger.urllib.request, "urlopen")
    def test_flight_search_uses_business_one_stop_and_real_result(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = json.dumps({
            "search_metadata": {"google_flights_url": "https://google.test/flights"},
            "best_flights": [{"price": 54321, "total_duration": 1080, "flights": [
                {"airline": "Qatar Airways"}, {"airline": "Qatar Airways"},
            ]}],
        }).encode()
        result = merger.fetch_flight_candidate("secret", "2027-06-01", "2027-07-01")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(urlopen.call_args.args[0].full_url).query)
        self.assertEqual(query["travel_class"], ["3"])
        self.assertEqual(query["stops"], ["2"])
        self.assertEqual(query["sort_by"], ["2"])
        self.assertEqual(result["price_czk"], 54321)
        self.assertEqual(result["outbound_stops"], 1)

    def test_flight_section_is_before_news_and_never_invented(self):
        flight = {"price_czk": 54321, "outbound_date": "2027-06-01", "return_date": "2027-07-01", "airlines": ["Qatar Airways"], "outbound_stops": 1, "duration_minutes": 1080, "url": "https://google.test/flights", "checked_at": "2026-08-07T08:00:00+00:00", "sampled_date_pairs": 10}
        page = merger.merge_pages("<article>Market</article>", "<article><h2>Ekonomické zprávy</h2>News</article>", "2026-08-07", [], {}, flight=flight)
        self.assertIn("54 321 Kč", page)
        self.assertLess(page.index("Dnešní cena zpáteční letenky"), page.index("Ekonomické zprávy"))
        self.assertEqual(merger.flight_price_section(None), "")

    def test_major_sections_start_on_new_ereader_page(self):
        page = merger.merge_pages(
            "<article><h2>Situace na trzích</h2><p>Market</p></article>",
            "<article><h2>Ekonomické zprávy</h2><p>News</p></article>",
            "2026-08-05", [], {},
        )
        self.assertIn("article > h2 { break-before: page; page-break-before: always; }", page)
        self.assertNotIn("article > h3 { break-before: page", page)

    def test_merged_heading_hierarchy_demotes_component_subsections(self):
        page = merger.merge_pages(
            "<article><h2>Situace na trzích</h2><p>Úvod</p><h2>Souhrnné riziko</h2></article>",
            "<article><p><strong>Podstatné denní zprávy — 2026-08-05.</strong></p><h2>Dnes stručně</h2><h2>Svět</h2><ol><li><h3>Příběh</h3></li></ol></article>",
            "2026-08-05", [], {},
        )
        self.assertEqual(page.count("<h1>"), 1)
        self.assertIn("<h2>Ekonomické zprávy</h2>", page)
        self.assertIn("<h3>Dnes stručně</h3>", page)
        self.assertIn("<h3>Svět</h3>", page)
        self.assertIn("<h4>Příběh</h4>", page)
        self.assertIn("<h2>Situace na trzích</h2>", page)
        self.assertIn("<h3>Souhrnné riziko</h3>", page)

    def test_rejects_page_without_article(self):
        with self.assertRaisesRegex(ValueError, "no <article>"):
            merger.article_body("<html></html>")

    def test_reflection_is_omitted_without_sourced_content(self):
        self.assertEqual(merger.daily_reflection({}), "")

    def test_indonesian_islamic_profile_uses_verified_teaching_and_localized_shell(self):
        profile = merger.load_profile("id-islamic")
        content = {"spiritual_teaching": {"text": "Ajaran terverifikasi", "author": "Al-Qur'an", "work": "Surah 2:286", "url": "https://quran.kemenag.go.id/"}}
        page = merger.merge_pages("<article><h2>Situasi pasar</h2></article>", "<article><p><strong>Berita harian penting — 2026-08-07.</strong></p><h2>Hari ini secara singkat</h2></article>", "2026-08-07", [], content, profile=profile)
        self.assertIn('lang="id"', page)
        self.assertIn("Renungan hari ini", page)
        self.assertIn("Berita ekonomi", page)
        self.assertIn("Semoga hari Anda", page)

    def test_islamic_profile_rejects_unapproved_teaching_source(self):
        profile = merger.load_profile("id-islamic")
        content = {"spiritual_teaching": {"text": "Tidak terverifikasi", "author": "Blog", "work": "Artikel", "url": "https://example.test/islam"}}
        self.assertNotIn("spiritual_teaching", merger.validate_daily_content(content, profile))

    def test_dynamic_content_is_validated_and_rendered(self):
        content = self.sourced_content()
        page = merger.merge_pages("<article>Market</article>", "<article>News</article>", "2026-08-05", [], content)
        self.assertNotIn("A fresh reflection generated for today.", page)
        self.assertIn("example.test/teaching", page)
        self.assertIn("Fresh Breakfast", page)
        self.assertIn("Ověřený praktický tip.", page)

    def test_omits_incomplete_ai_recipe_section(self):
        content = self.sourced_content()
        content["meals"][0]["recipe"] = "Too short"
        self.assertNotIn("meals", merger.validate_daily_content(content))

    def test_omits_all_optional_sections_without_results(self):
        page = merger.merge_pages("<article>Market</article>", "<article>News</article>", "2026-08-05", [], {})
        self.assertNotIn("Myšlenka dne", page)
        self.assertNotIn("Zdravý a chutný jídelníček", page)
        self.assertNotIn("Tip pro zdravé stárnutí", page)
        self.assertNotIn("Dnešní počasí", page)

    def test_renders_calendar_fx_air_and_sourced_daily_extras(self):
        content = self.sourced_content()
        content.update({
            "portfolio_events": [{"title": "ČNB", "text": "Dnes zasedá bankovní rada.", "url": "https://example.test/event"}],
            "market_explanations": [{"title": "Výrazný pohyb", "text": "Zdroj popisuje příčinu pohybu.", "url": "https://example.test/move"}],
            "cultural_note": {"text": "Událost se stala tohoto dne.", "author": "Muzeum", "work": "Kalendárium", "url": "https://example.test/culture"},
        })
        weather = [{"name": "Praha", "condition": "Jasno", "minimum_c": 18, "maximum_c": 32, "rain_probability": 0, "rain_mm": 0, "wind_kmh": 10, "uv_index": 7, "sunrise": "05:30", "sunset": "20:30"}]
        calendar = {"dayInWeek": "čtvrtek", "name": "Oldřiška", "isHoliday": False, "holidayName": None, "tomorrow": {"name": "Lada"}}
        fx = {"date": "06.08.2026", "rates": {"EUR": 24.5, "USD": 21.1}}
        air = [{"name": "Praha", "aqi": 38, "pm25": 5.6, "pollen": {"pelyněk": 42.1}}]
        page = merger.merge_pages("<article>Market</article>", "<article>News</article>", "2026-08-06", weather, content, False, calendar, fx, air)
        for text in ("Oldřiška", "Lada", "Česká koruna", "1 EUR = 24.500 Kč", "Ovzduší a pyl", "Dnes vyžaduje pozornost", "Kalendář portfolia", "Co vysvětluje neobvyklé pohyby", "Česká kulturní a historická stopa"):
            self.assertIn(text, page)

    def test_omits_economy_component_when_it_has_no_items(self):
        page = merger.merge_pages(
            "<article><h2>Market situation</h2></article>",
            "<article><p><strong>Daily Economy Briefing — 2026-08-05.</strong></p><h2>Global economy and portfolio</h2></article>",
            "2026-08-05", [], None, False,
        )
        self.assertNotIn("Economy news", page)
        self.assertNotIn("Global economy and portfolio", page)
        self.assertIn("Situace na trzích", page)

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_groq_json")
    def test_retries_failed_groq_request_and_reports_error(self, request, _sleep):
        request.side_effect = OSError("temporary outage")
        content, status = merger.generate_with_retries("reflection", "prompt", "key", "model", 1000)
        self.assertEqual(content, {})
        self.assertEqual(request.call_count, 3)
        self.assertEqual(status["status"], "error")
        self.assertIn("temporary outage", status["reason"])
        self.assertEqual([call.args[0] for call in _sleep.call_args_list], [5, 10])

    def test_rate_limit_retry_honors_retry_after_header(self):
        headers = Message()
        headers["Retry-After"] = "17"
        error = urllib.error.HTTPError("https://api.groq.test", 429, "Too Many Requests", headers, None)
        self.assertEqual(merger.retry_delay(error, 1), merger.GROQ_TPM_COOLDOWN)

    def test_rate_limit_retry_uses_decimal_delay_from_error_body(self):
        body = BytesIO(b'{"error":{"message":"Please try again in 9.516s."}}')
        error = urllib.error.HTTPError("https://api.groq.test", 429, "Too Many Requests", {}, body)
        merger.groq_error_reason(error)
        self.assertEqual(merger.retry_delay(error, 1), merger.GROQ_TPM_COOLDOWN)

    def test_rate_limit_retry_honors_longer_token_reset_header(self):
        headers = Message()
        headers["Retry-After"] = "2"
        headers["x-ratelimit-reset-tokens"] = "1m15.25s"
        error = urllib.error.HTTPError("https://api.groq.test", 429, "Too Many Requests", headers, None)
        self.assertEqual(merger.retry_delay(error, 1), 75.75)

    def test_parses_groq_reset_duration(self):
        self.assertEqual(merger.groq_duration_seconds("2m59.56s"), 179.56)
        self.assertEqual(merger.groq_duration_seconds("7.66s"), 7.66)

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_groq_json")
    def test_daily_token_limit_is_not_retried(self, request, sleep):
        body = BytesIO(b'{"error":{"message":"Rate limit reached on tokens per day (TPD). Please try again in 20m33.4464s."}}')
        request.side_effect = urllib.error.HTTPError("https://api.groq.test", 429, "Too Many Requests", {}, body)
        content, status = merger.generate_with_retries("extras", "prompt", "key", "model", 3200)
        self.assertEqual(content, {})
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(status["rate_limit"], "TPD")
        self.assertAlmostEqual(status["retry_after_seconds"], 1233.4464)

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_groq_json")
    def test_daily_token_limit_gets_one_bounded_retry_near_reset(self, request, sleep):
        body = BytesIO(b'{"error":{"message":"Rate limit reached on tokens per day (TPD). Please try again in 1m47.136s."}}')
        error = urllib.error.HTTPError("https://api.groq.test", 429, "Too Many Requests", {}, body)
        request.side_effect = [error, ({"meals": []}, {"remaining_tokens": 1000})]
        content, status = merger.generate_with_retries("extras", "prompt", "key", "model", 3200)
        self.assertEqual(content, {"meals": []})
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(merger.GROQ_TPD_RETRY_WINDOW)
        self.assertEqual(status["attempts"], 2)

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_groq_json")
    def test_payload_too_large_is_not_retried(self, request, sleep):
        body = BytesIO(b'{"error":{"message":"Request too large after tool use"}}')
        request.side_effect = urllib.error.HTTPError("https://api.groq.test", 413, "Payload Too Large", {}, body)
        content, status = merger.generate_with_retries("reflection", "prompt", "key", "model", 1000)
        self.assertEqual(content, {})
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(status["attempts"], 1)
        self.assertIn("Request too large after tool use", status["reason"])

    @patch.object(merger.urllib.request, "urlopen")
    def test_compound_request_uses_search_without_visiting_pages(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = b'{"choices":[{"message":{"content":"{}"}}]}'
        response.headers = {}
        value, rate_limit = merger.request_groq_json("prompt", "key", "groq/compound", 1234)
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(payload["compound_custom"]["tools"]["enabled_tools"], ["web_search"])
        self.assertEqual(payload["max_completion_tokens"], 1234)
        self.assertEqual(value, {})
        self.assertEqual(rate_limit["reset_tokens_seconds"], 0)

    @patch.object(merger, "request_groq_json")
    def test_success_records_server_token_window(self, request):
        request.return_value = ({"quote": {}}, {"limit_tokens": 30000, "remaining_tokens": 14000, "reset_tokens_seconds": 87.25})
        _, status = merger.generate_with_retries("reflection", "prompt", "key", "model", 1000)
        self.assertEqual(status["limit_tokens"], 30000)
        self.assertEqual(status["remaining_tokens"], 14000)
        self.assertEqual(status["reset_tokens_seconds"], 87.25)

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "generate_with_retries")
    def test_reflection_survives_failure_in_other_daily_content(self, generate, sleep):
        generate.side_effect = [
            ({"quote": self.sourced_content()["quote"], "buddhist_teaching": self.sourced_content()["buddhist_teaching"]}, {"status": "ok", "attempts": 1, "reset_tokens_seconds": 80}),
            ({}, {"status": "error", "attempts": 2, "reason": "timeout"}),
        ]
        content, status = merger.generate_daily_content("2026-08-06", "key", "groq/compound")
        self.assertEqual(content["buddhist_teaching"]["author"], "Lama")
        self.assertEqual(status["reflection"]["buddhist_teaching"], "present")
        self.assertEqual(status["extras"]["status"], "error")
        self.assertEqual(generate.call_args_list[0].args[3], "groq/compound-mini")
        self.assertEqual(generate.call_args_list[1].args[3], "groq/compound")
        self.assertEqual(status["models"], {"reflection": "groq/compound-mini", "extras": "groq/compound"})
        sleep.assert_called_once_with(80.5)

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "generate_with_retries")
    def test_reports_why_buddhist_teaching_was_rejected(self, generate, _sleep):
        generate.side_effect = [
            ({"buddhist_teaching": {"text": "Učení bez zdroje", "author": "Lama", "work": "Výklad"}}, {"status": "ok", "attempts": 1}),
            ({}, {"status": "ok", "attempts": 1}),
        ]
        content, status = merger.generate_daily_content("2026-08-06", "key", "groq/compound")
        self.assertNotIn("buddhist_teaching", content)
        self.assertIn("valid source URL", status["reflection"]["buddhist_teaching_reason"])


class MistralTests(unittest.TestCase):
    def test_extract_json_from_plain_message(self):
        payload = {"choices": [{"message": {"content": '{"quote": null}'}}]}
        self.assertEqual(merger.extract_mistral_json(payload), {"quote": None})

    def test_extract_json_from_messages_array_with_tool_entries_and_fence(self):
        payload = {"choices": [{"messages": [
            {"type": "function.call", "name": "web_search", "arguments": {"query": "q"}},
            {"role": "assistant", "content": "```json\n{\"quote\": {\"text\": \"x\"}}\n```"},
        ]}]}
        self.assertEqual(merger.extract_mistral_json(payload), {"quote": {"text": "x"}})

    def test_extract_json_from_content_chunks(self):
        payload = {"choices": [{"message": {"content": [{"type": "text", "text": '{"a"'}, {"type": "text", "text": ": 1}"}]}}]}
        self.assertEqual(merger.extract_mistral_json(payload), {"a": 1})

    def test_extract_json_requires_assistant_content(self):
        with self.assertRaisesRegex(ValueError, "no assistant content"):
            merger.extract_mistral_json({"choices": [{"messages": [{"type": "function.call"}]}]})

    @patch.object(merger.urllib.request, "urlopen")
    def test_mistral_request_uses_web_search_tool(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = b'{"choices":[{"message":{"content":"{}"}}]}'
        value = merger.request_mistral_json("prompt", "key", "mistral-medium-latest", 1234)
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["tools"], [{"type": "web_search"}])
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_tokens"], 1234)
        self.assertEqual(payload["model"], "mistral-medium-latest")
        self.assertIn("api.mistral.ai", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer key")
        self.assertEqual(value, {})

    @patch.object(merger.urllib.request, "urlopen")
    def test_mistral_json_mode_400_retries_without_response_format(self, urlopen):
        error = urllib.error.HTTPError("https://api.mistral.ai/v1/chat/completions", 400, "Bad Request", {}, BytesIO(b'{"message":"response_format not supported with tools"}'))
        ok = unittest.mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"choices":[{"message":{"content":"{\\"a\\":1}"}}]}'
        urlopen.side_effect = [error, ok]
        value = merger.request_mistral_json("prompt", "key", "mistral-medium-latest", 100)
        self.assertEqual(value, {"a": 1})
        self.assertEqual(urlopen.call_count, 2)
        second_payload = json.loads(urlopen.call_args_list[1].args[0].data)
        self.assertNotIn("response_format", second_payload)
        self.assertEqual(second_payload["tools"], [{"type": "web_search"}])

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_mistral_json")
    def test_mistral_retries_transient_errors(self, request, _sleep):
        request.side_effect = [OSError("temporary outage"), {"meals": []}]
        content, status = merger.generate_mistral_with_retries("extras", "prompt", "key", "m", 3200)
        self.assertEqual(content, {"meals": []})
        self.assertEqual(request.call_count, 2)
        self.assertEqual(status["status"], "ok")
        self.assertEqual(status["provider"], "Mistral")
        self.assertEqual(status["model"], "m")

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_mistral_json")
    def test_mistral_does_not_retry_401(self, request, sleep):
        request.side_effect = urllib.error.HTTPError("https://api.mistral.ai", 401, "Unauthorized", {}, BytesIO(b'{"message":"Invalid API key"}'))
        content, status = merger.generate_mistral_with_retries("reflection", "prompt", "key", "m", 1000)
        self.assertEqual(content, {})
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(status["status"], "error")
        self.assertIn("Invalid API key", status["reason"])

    @patch.object(merger.time, "sleep")
    def test_daily_content_with_mistral_records_provider_and_model(self, _sleep):
        def reflection_call(label, prompt, max_tokens):
            return {"buddhist_teaching": {"text": "Bez zdroje", "author": "Lama", "work": "Výklad"}}, {"status": "ok", "attempts": 1, "provider": "Mistral", "model": "mistral-medium-latest"}

        def extras_call(label, prompt, max_tokens):
            return {}, {"status": "ok", "attempts": 1, "provider": "Mistral", "model": "mistral-medium-latest"}

        content, status = merger.generate_daily_content_with("2026-08-06", reflection_call, extras_call)
        self.assertNotIn("buddhist_teaching", content)
        self.assertEqual(status["models"], {"reflection": "mistral-medium-latest", "extras": "mistral-medium-latest"})
        self.assertTrue(status["reflection"]["buddhist_teaching_reason"].startswith("Mistral returned no teaching"))
        self.assertIn("valid source URL", status["reflection"]["buddhist_teaching_reason"])


class SerpApiResearchTests(unittest.TestCase):
    @patch.object(merger.urllib.request, "urlopen")
    def test_serpapi_search_parses_organic_results(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = json.dumps({"organic_results": [
            {"title": "A", "link": "https://a.test/x", "snippet": "sa"},
            {"title": "B", "link": "ftp://b.test/x", "snippet": "sb"},
            {"title": "C", "link": "https://c.test/y", "snippet": "sc"},
        ]}).encode()
        results = merger.serpapi_search("query", "key", num=8)
        self.assertEqual([r["link"] for r in results], ["https://a.test/x", "https://c.test/y"])
        self.assertEqual(results[0]["title"], "A")
        request = urlopen.call_args.args[0]
        self.assertIn("engine=google", request.full_url)
        self.assertIn("q=query", request.full_url)

    @patch.object(merger.urllib.request, "urlopen")
    def test_serpapi_search_raises_on_error_and_empty(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = b'{"error": "Invalid API key"}'
        with self.assertRaisesRegex(ValueError, "Invalid API key"):
            merger.serpapi_search("q", "key")
        response.read.return_value = b'{"organic_results": [{"title": "A", "link": "ftp://x", "snippet": ""}]}'
        with self.assertRaisesRegex(ValueError, "no usable organic results"):
            merger.serpapi_search("q", "key")

    def test_research_queries_cover_parts_and_traditions(self):
        cs = merger.load_profile("cs-buddhist")
        queries = merger.research_queries("2026-12-19", cs)
        self.assertEqual(set(queries), {"quote", "teaching", "meals", "longevity_tip", "markets", "cultural_note"})
        self.assertIn("December 19", queries["quote"])
        self.assertIn("plumvillage.org", queries["teaching"])
        id_queries = merger.research_queries("2026-12-19", merger.load_profile("id-islamic"))
        self.assertIn("quran.com", id_queries["teaching"])
        self.assertIn("sunnah.com", id_queries["teaching"])

    def test_filter_to_supplied_sources_normalizes_and_drops(self):
        links = {"quote": {"https://example.test/quote"}}
        content = {
            "quote": {"text": "t", "author": "a", "work": "w", "url": "http://example.test/quote/"},
            "spiritual_teaching": {"text": "t", "author": "a", "work": "w", "url": "https://fabricated.test/x"},
        }
        out, dropped = merger.filter_to_supplied_sources(content, links, merger.load_profile("cs-buddhist"))
        self.assertIn("quote", out)
        self.assertNotIn("spiritual_teaching", out)
        self.assertEqual(len(dropped), 1)

    @patch.object(merger.time, "sleep")
    def test_researched_flow_searches_then_filters_unsourced(self, _sleep):
        profile = merger.load_profile("cs-buddhist")
        queries = merger.research_queries("2026-12-19", profile)
        supplied = {
            queries["quote"]: [{"title": "Q", "link": "https://example.test/quote", "snippet": "s"}],
            queries["teaching"]: [{"title": "T", "link": "https://plumvillage.org/teaching", "snippet": "s"}],
            queries["meals"]: [{"title": f"M{i}", "link": f"https://example.test/meal{i}", "snippet": "s"} for i in range(4)],
            queries["longevity_tip"]: [{"title": "L", "link": "https://nih.gov/tip", "snippet": "s"}],
            queries["markets"]: [{"title": "M", "link": "https://example.test/market", "snippet": "s"}],
            queries["cultural_note"]: [{"title": "C", "link": "https://example.test/culture", "snippet": "s"}],
        }
        captured = {}

        def fake_search(query):
            return supplied[query]

        def reflection_call(label, prompt, max_tokens):
            captured["reflection_prompt"] = prompt
            return {
                "quote": {"text": "Citát", "author": "A", "work": "W", "url": "https://example.test/quote"},
                "spiritual_teaching": {"text": "Učení", "author": "B", "work": "W2", "url": "https://fabricated.test/x"},
            }, {"status": "ok", "attempts": 1, "provider": "Mistral", "model": "m"}

        recipe = "Smíchejte suroviny, vařte dvacet minut, dochuťte solí a pepřem a podávejte teplé se zeleninou dle chuti."

        def extras_call(label, prompt, max_tokens):
            captured["extras_prompt"] = prompt
            return {
                "meals": [{"meal": m, "name": f"Jídlo {m}", "recipe": recipe, "source_title": "R", "source_url": f"https://example.test/meal{i}"} for i, m in enumerate(("Breakfast", "Lunch", "Snack", "Dinner"))],
                "longevity_tip": {"text": "Tip", "author": "NIH", "work": "W", "url": "https://fabricated.test/tip"},
                "portfolio_events": [{"title": "E", "text": "T", "url": "https://example.test/market"}, {"title": "F", "text": "T2", "url": "https://fabricated.test/event"}],
            }, {"status": "ok", "attempts": 1, "provider": "Mistral", "model": "m"}

        content, status = merger.generate_researched_daily_content("2026-12-19", profile, fake_search, reflection_call, extras_call)
        self.assertIn("https://example.test/quote", captured["reflection_prompt"])
        self.assertIn("https://plumvillage.org/teaching", captured["reflection_prompt"])
        self.assertIn("https://example.test/meal0", captured["extras_prompt"])
        self.assertEqual(content["quote"]["url"], "https://example.test/quote")
        self.assertNotIn("spiritual_teaching", content)
        self.assertEqual(len(content["meals"]), 4)
        self.assertNotIn("longevity_tip", content)
        self.assertEqual([e["title"] for e in content["portfolio_events"]], ["E"])
        self.assertIn("dropped_unsourced", status["reflection"])
        self.assertIn("dropped_unsourced", status["extras"])
        self.assertEqual(status["reflection"]["search_results"]["quote"], 1)
        self.assertIn("search_queries", status["extras"])


class ConversationsTests(unittest.TestCase):
    def test_extract_json_from_message_output_entries(self):
        payload = {"object": "conversation.response", "conversation_id": "conv_x", "outputs": [
            {"object": "entry", "type": "tool.execution", "name": "web_search"},
            {"object": "entry", "type": "message.output", "role": "assistant", "model": "mistral-medium-latest", "content": "{\"quote\": null}"},
        ], "usage": {"prompt_tokens": 780, "completion_tokens": 2, "total_tokens": 782}}
        self.assertEqual(merger.extract_conversation_json(payload), {"quote": None})

    def test_extract_json_from_chunks_and_fence(self):
        payload = {"outputs": [
            {"type": "message.output", "role": "assistant", "content": [{"type": "text", "text": "```json\n{\"a\""}, {"type": "text", "text": ": 1}\n```"}]},
        ]}
        self.assertEqual(merger.extract_conversation_json(payload), {"a": 1})

    def test_extract_json_requires_assistant_message(self):
        with self.assertRaisesRegex(ValueError, "no assistant message"):
            merger.extract_conversation_json({"outputs": [{"type": "tool.execution", "name": "web_search"}]})

    @patch.object(merger.urllib.request, "urlopen")
    def test_conversation_request_shape(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.read.return_value = json.dumps({"outputs": [{"type": "message.output", "role": "assistant", "content": "{}"}]}).encode()
        value = merger.request_mistral_conversation_json("prompt", "key", "mistral-medium-latest", 3200)
        request = urlopen.call_args.args[0]
        body = json.loads(request.data)
        self.assertIn("/v1/conversations", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer key")
        self.assertEqual(body["model"], "mistral-medium-latest")
        self.assertEqual(body["tools"], [{"type": "web_search"}])
        self.assertEqual(body["inputs"], [{"role": "user", "content": "prompt"}])
        self.assertFalse(body["stream"])
        self.assertFalse(body["store"])
        self.assertIn("instructions", body)
        self.assertEqual(body["completion_args"]["max_tokens"], 3200)
        self.assertEqual(body["completion_args"]["response_format"], {"type": "json_object"})
        self.assertEqual(value, {})

    @patch.object(merger.urllib.request, "urlopen")
    def test_conversation_json_mode_400_retries_without_response_format(self, urlopen):
        error = urllib.error.HTTPError("https://api.mistral.ai/v1/conversations", 400, "Bad Request", {}, BytesIO(b'{"message":"response_format not supported"}'))
        ok = unittest.mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"outputs":[{"type":"message.output","role":"assistant","content":"{\\"a\\":1}"}]}'
        urlopen.side_effect = [error, ok]
        value = merger.request_mistral_conversation_json("prompt", "key", "mistral-medium-latest", 100)
        self.assertEqual(value, {"a": 1})
        second_body = json.loads(urlopen.call_args_list[1].args[0].data)
        self.assertNotIn("response_format", second_body["completion_args"])
        self.assertEqual(second_body["tools"], [{"type": "web_search"}])

    @patch.object(merger.time, "sleep")
    @patch.object(merger, "request_mistral_conversation_json")
    def test_conversations_generator_records_provider_and_retries(self, request, _sleep):
        request.side_effect = [OSError("temporary outage"), {"quote": None}]
        call = merger.conversations_generator("key", "mistral-medium-latest")
        value, status = call("reflection", "prompt", 1000)
        self.assertEqual(value, {"quote": None})
        self.assertEqual(request.call_count, 2)
        self.assertEqual(status["status"], "ok")
        self.assertEqual(status["provider"], "Mistral conversations")
        self.assertEqual(status["model"], "mistral-medium-latest")


if __name__ == "__main__":
    unittest.main()
