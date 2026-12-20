from __future__ import annotations

import html
import re
import urllib.parse
from datetime import date, timedelta

from profiles import load_profile

LOOKAHEAD_DAYS = 7
MAX_OUTPUT_TOKENS = 3000
UNSUPPORTED_SCENARIO_PATTERN = re.compile(
    r"(\bbuy\b|\bsell\b|\bwait\b|\bprice\s+target\b|\btarget\s+price\b|"
    r"\bkup\w*\b|\bprodej\w*\b|\bprodat\w*\b|\bpočkej\w*\b|\bcílov\w*\s+cen\w*\b|"
    r"\bbeli\b|\bjual\b|\btunggu\b|\bharga\s+target\b)",
    re.IGNORECASE,
)
COMPANIES = (
    {"name": "ASML Holding", "ticker": "ASML", "aliases": ("ASML", "ASME"), "ir_domain": "asml.com"},
    {"name": "Novartis", "ticker": "NVS", "aliases": ("NVS", "NOVARTIS"), "ir_domain": "novartis.com"},
)


def build_prompt(report_date: str, profile=None) -> str:
    profile = profile or load_profile()
    last_day = (date.fromisoformat(report_date) + timedelta(days=LOOKAHEAD_DAYS)).isoformat()
    language = "Bahasa Indonesia" if profile["language"] == "id" else "Czech"
    companies = ", ".join(f'{company["name"]} ({company["ticker"]})' for company in COMPANIES)
    return f'''For {report_date}, use web search and return only valid JSON. Write narrative text in {language}; keep field names and enum values exactly as shown. Research only these companies: {companies}.
Find only earnings events explicitly scheduled from {report_date} through {last_day}, inclusive. The earnings date must be explicitly stated on the company's official investor-relations website (asml.com for ASML or novartis.com for Novartis). Never infer a date from historical patterns. If no qualifying event has enough sourced data, return {{"earnings_previews":[]}}.
For each event, provide at most two consensus items (Revenue and EPS) with their forecast period, three guidance items, five key metrics or segment trends, four recent quarterly history items, the options-implied move when available, and two analytical scenarios (Bull and Bear). Every item needs source_title and source_url. Use official results or guidance releases where possible and named reputable sources for consensus and options data. Do not calculate or estimate missing values; use null or an empty array.
Scenarios must be grounded in the cited evidence and presented as analysis, not facts, forecasts, price targets, or buy/sell/wait recommendations. Do not invent price targets.
Schema: {{"earnings_previews":[{{"ticker":"ASML|NVS","earnings_date":"YYYY-MM-DD","date_source_title":"...","date_source_url":"https://official-ir-url","consensus":[{{"metric":"Revenue|EPS","period":"Q3 2026","value":"...","source_title":"...","source_url":"https://..."}}],"guidance":[{{"text":"...","source_title":"...","source_url":"https://..."}}],"key_metrics":[{{"name":"...","value":"...","source_title":"...","source_url":"https://..."}}],"history":[{{"quarter":"...","actual":"...","estimate":"...","price_reaction":"...","source_title":"...","source_url":"https://..."}}],"implied_move":{{"value":"...","source_title":"...","source_url":"https://..."}}|null,"scenarios":[{{"outlook":"Bull|Bear","text":"...","source_title":"...","source_url":"https://..."}}]}}]}}'''


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _source_fields(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    title = _text(raw.get("source_title"))
    url = _text(raw.get("source_url"))
    parsed = urllib.parse.urlparse(url)
    if not title or parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return {"source_title": title, "source_url": url}


def _clean_items(value, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> list[dict]:
    if not isinstance(value, list):
        return []
    items = []
    for raw in value[:20]:
        if not isinstance(raw, dict):
            continue
        item = {key: _text(raw.get(key)) for key in (*required, *optional)}
        if any(not item[key] for key in required):
            continue
        source = _source_fields(raw)
        if source is None:
            continue
        item.update(source)
        items.append(item)
    return items


def _official_ir_url(url: str, domain: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    hostname = (parsed.hostname or "").casefold()
    return parsed.scheme == "https" and (hostname == domain or hostname.endswith(f".{domain}"))


def validate(value, report_date: str) -> list[dict]:
    items = value.get("earnings_previews") if isinstance(value, dict) else value
    if not isinstance(items, list):
        return []
    report_day = date.fromisoformat(report_date)
    previews = []
    seen_companies = set()
    for raw in items[:20]:
        if not isinstance(raw, dict):
            continue
        ticker = _text(raw.get("ticker")).upper()
        company = next((candidate for candidate in COMPANIES if ticker in candidate["aliases"]), None)
        if company is None or company["ticker"] in seen_companies:
            continue
        try:
            earnings_day = date.fromisoformat(_text(raw.get("earnings_date")))
        except ValueError:
            continue
        if not 0 <= (earnings_day - report_day).days <= LOOKAHEAD_DAYS:
            continue
        date_source = _source_fields({
            "source_title": raw.get("date_source_title"),
            "source_url": raw.get("date_source_url"),
        })
        if date_source is None or not _official_ir_url(date_source["source_url"], company["ir_domain"]):
            continue

        consensus = []
        seen_metrics = set()
        for item in _clean_items(raw.get("consensus"), ("metric", "period", "value")):
            metric = item["metric"].casefold()
            if metric not in ("revenue", "eps") or metric in seen_metrics:
                continue
            item["metric"] = "Revenue" if metric == "revenue" else "EPS"
            consensus.append(item)
            seen_metrics.add(metric)
            if len(consensus) == 2:
                break
        guidance = _clean_items(raw.get("guidance"), ("text",))[:3]
        key_metrics = _clean_items(raw.get("key_metrics"), ("name", "value"))[:5]
        history = _clean_items(
            raw.get("history"), ("quarter", "actual", "estimate"), ("price_reaction",),
        )[:4]

        implied_move = None
        raw_implied = raw.get("implied_move")
        if isinstance(raw_implied, dict):
            implied_value = _text(raw_implied.get("value"))
            implied_source = _source_fields(raw_implied)
            if implied_value and implied_source is not None:
                implied_move = {"value": implied_value, **implied_source}

        scenarios = []
        seen_outlooks = set()
        for item in _clean_items(raw.get("scenarios"), ("outlook", "text")):
            if UNSUPPORTED_SCENARIO_PATTERN.search(item["text"]):
                continue
            outlook = item["outlook"].casefold()
            if outlook not in ("bull", "bear") or outlook in seen_outlooks:
                continue
            item["outlook"] = outlook.capitalize()
            scenarios.append(item)
            seen_outlooks.add(outlook)
            if len(scenarios) == 2:
                break

        if not consensus or not any((guidance, key_metrics, history, implied_move, scenarios)):
            continue
        previews.append({
            "company": company["name"],
            "ticker": company["ticker"],
            "earnings_date": earnings_day.isoformat(),
            "date_source_title": date_source["source_title"],
            "date_source_url": date_source["source_url"],
            "consensus": consensus,
            "guidance": guidance,
            "key_metrics": key_metrics,
            "history": history,
            "implied_move": implied_move,
            "scenarios": scenarios,
        })
        seen_companies.add(company["ticker"])
    return previews


def generate(report_date: str, call, profile=None) -> tuple[list[dict], dict]:
    profile = profile or load_profile()
    raw, status = call("earnings", build_prompt(report_date, profile), MAX_OUTPUT_TOKENS)
    previews = validate(raw, report_date)
    status["preview_count"] = len(previews)
    status["window_days"] = LOOKAHEAD_DAYS
    if status.get("status") == "ok" and not previews:
        status["reason"] = "No earnings event passed company, date, official-source, and completeness validation"
    return previews, status


def _link(item: dict, prefix: str = "source") -> str:
    title = html.escape(item[f"{prefix}_title"])
    url = html.escape(item[f"{prefix}_url"], quote=True)
    return f'<a href="{url}">{title}</a>'


def render(value, report_date: str, profile=None) -> str:
    profile = profile or load_profile()
    previews = validate(value, report_date)
    if not previews:
        return ""
    if profile["language"] == "id":
        labels = {
            "title": "Pratinjau laba", "date": "Tanggal laporan", "consensus": "Konsensus",
            "revenue": "Pendapatan", "guidance": "Panduan perusahaan", "metrics": "Metrik utama",
            "history": "Kuartal sebelumnya", "actual": "Aktual", "estimate": "Estimasi",
            "reaction": "Reaksi harga", "implied": "Pergerakan tersirat opsi", "scenarios": "Skenario",
            "disclaimer": "Skenario merupakan analisis berdasarkan sumber yang ditautkan, bukan prakiraan atau rekomendasi investasi.",
        }
    else:
        labels = {
            "title": "Náhled výsledků", "date": "Datum výsledků", "consensus": "Odhad analytiků",
            "revenue": "Tržby", "guidance": "Výhled společnosti", "metrics": "Klíčové metriky",
            "history": "Předchozí kvartály", "actual": "Skutečnost", "estimate": "Odhad",
            "reaction": "Reakce ceny", "implied": "Opcemi implikovaný pohyb", "scenarios": "Scénáře",
            "disclaimer": "Scénáře jsou analytické úvahy podložené odkazovanými zdroji, nikoli prognózy nebo investiční doporučení.",
        }

    parts = [f'<h2>{labels["title"]}</h2>']
    for preview in previews:
        company = html.escape(preview["company"])
        ticker = html.escape(preview["ticker"])
        earnings_date = html.escape(preview["earnings_date"])
        parts.append(f'<h3>{company} ({ticker}) — {earnings_date}</h3>')
        parts.append(f'<p><strong>{labels["date"]}:</strong> {earnings_date} — {_link(preview, "date_source")}</p>')

        if preview["consensus"]:
            items = []
            for item in preview["consensus"]:
                metric = labels["revenue"] if item["metric"] == "Revenue" else "EPS"
                period = html.escape(item["period"])
                items.append(f'<li><strong>{metric} ({period}):</strong> {html.escape(item["value"])} — {_link(item)}</li>')
            parts.append(f'<h4>{labels["consensus"]}</h4><ul>{"".join(items)}</ul>')
        if preview["guidance"]:
            items = "".join(f'<li>{html.escape(item["text"])} — {_link(item)}</li>' for item in preview["guidance"])
            parts.append(f'<h4>{labels["guidance"]}</h4><ul>{items}</ul>')
        if preview["key_metrics"]:
            items = "".join(
                f'<li><strong>{html.escape(item["name"])}:</strong> {html.escape(item["value"])} — {_link(item)}</li>'
                for item in preview["key_metrics"]
            )
            parts.append(f'<h4>{labels["metrics"]}</h4><ul>{items}</ul>')
        if preview["history"]:
            items = []
            for item in preview["history"]:
                reaction = f' {labels["reaction"]}: {html.escape(item["price_reaction"])}.' if item["price_reaction"] else ""
                items.append(
                    f'<li><strong>{html.escape(item["quarter"])}</strong>: {labels["actual"]} {html.escape(item["actual"])}; '
                    f'{labels["estimate"]} {html.escape(item["estimate"])}.{reaction} — {_link(item)}</li>'
                )
            parts.append(f'<h4>{labels["history"]}</h4><ul>{"".join(items)}</ul>')
        if preview["implied_move"]:
            implied = preview["implied_move"]
            parts.append(f'<p><strong>{labels["implied"]}:</strong> {html.escape(implied["value"])} — {_link(implied)}</p>')
        if preview["scenarios"]:
            items = "".join(
                f'<li><strong>{html.escape(item["outlook"])}:</strong> {html.escape(item["text"])} — {_link(item)}</li>'
                for item in preview["scenarios"]
            )
            parts.append(f'<h4>{labels["scenarios"]}</h4><ul>{items}</ul>')
    parts.append(f'<p><small>{labels["disclaimer"]}</small></p>')
    return "\n".join(parts)
