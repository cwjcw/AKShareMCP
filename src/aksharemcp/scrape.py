from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse, urlunparse


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _coerce_type(type_text: str) -> dict[str, Any]:
    t = (type_text or "").strip().lower()
    if not t:
        return {"type": "string"}
    if t in {"str", "string", "text", "varchar"}:
        return {"type": "string"}
    if t in {"int", "integer", "long"}:
        return {"type": "integer"}
    if t in {"float", "double", "number", "decimal"}:
        return {"type": "number"}
    if t in {"bool", "boolean"}:
        return {"type": "boolean"}
    if "date" in t or "datetime" in t or "time" in t:
        return {"type": "string", "format": "date-time" if "time" in t else "date"}
    return {"type": "string", "ts_type": t}


def _is_required(v: str) -> bool:
    x = (v or "").strip().lower()
    return x in {"y", "yes", "是", "必填", "required", "true", "1"}


def _strip_prefix(text: str, prefix: str) -> str:
    if text.startswith(prefix):
        return text[len(prefix) :].strip()
    if text.startswith(prefix.replace(":", "：")):
        return text[len(prefix.replace(":", "：")) :].strip()
    return text.strip()


@dataclass(frozen=True)
class ParsedApiDoc:
    api_name: str
    title: str
    description: str
    url: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    target_url: str | None
    limit_text: str | None

    def to_spec(self) -> dict[str, Any]:
        spec: dict[str, Any] = {
            "name": self.api_name,
            "title": self.title,
            "description": self.description,
            "url": self.url,
            "input": self.input_schema,
            "output": self.output_schema,
            "target": self.target_url,
            "limit": self.limit_text,
        }
        return spec


def _parse_table(table) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    header_cells = table.find_all("tr")[0].find_all(["th", "td"])
    headers = [c.get_text(" ", strip=True) for c in header_cells]
    for tr in table.find_all("tr")[1:]:
        cells = tr.find_all(["td", "th"])
        if not cells:
            continue
        values = [c.get_text(" ", strip=True) for c in cells]
        row = {headers[i]: values[i] if i < len(values) else "" for i in range(len(headers))}
        rows.append(row)
    return rows


def _map_input_rows(rows: list[dict[str, str]]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []

    def pick(row: dict[str, str], keys: Iterable[str]) -> str:
        for k in keys:
            if k in row:
                return row.get(k, "")
        return ""

    for row in rows:
        name = pick(row, ["参数名称", "参数", "字段", "名称", "字段名", "name", "名称(参数)"]).strip()
        if not name or name == "-":
            continue
        type_text = pick(row, ["类型", "数据类型", "type"]).strip()
        req_text = pick(row, ["必填", "是否必须", "是否必填", "required", "是否"]).strip()
        desc = pick(row, ["描述", "说明", "desc", "备注"]).strip()
        default = pick(row, ["默认", "default"]).strip()

        schema = {**_coerce_type(type_text), "description": desc}
        if default:
            schema["default"] = default
        properties[name] = schema
        if _is_required(req_text):
            required.append(name)

    return {"type": "object", "properties": properties, "required": sorted(set(required))}


def _map_output_rows(rows: list[dict[str, str]]) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []

    def pick(row: dict[str, str], keys: Iterable[str]) -> str:
        for k in keys:
            if k in row:
                return row.get(k, "")
        return ""

    for row in rows:
        name = pick(row, ["字段", "字段名", "名称", "参数名称", "name"]).strip()
        if not name or name == "-":
            continue
        type_text = pick(row, ["类型", "数据类型", "type"]).strip()
        desc = pick(row, ["描述", "说明", "desc", "备注"]).strip()
        fields.append({"name": name, "description": desc, **_coerce_type(type_text)})
    return {"type": "array", "fields": fields}


def _iter_elements(section):
    for tag in section.find_all(["p", "table", "h1", "h2", "h3", "h4"], recursive=True):
        yield tag


def _extract_api_name(text: str) -> str | None:
    if not text:
        return None
    if text.startswith("接口"):
        return _strip_prefix(text, "接口:")
    return None


def parse_api_docs_from_html(*, url: str, html: str) -> list[ParsedApiDoc]:
    try:
        from bs4 import BeautifulSoup
    except Exception as e:  # pragma: no cover
        raise SystemExit(f"Missing dependency for scraping: {e}. Install `pip install .[scrape]`.") from e

    soup = BeautifulSoup(html, "lxml")
    docs: list[ParsedApiDoc] = []

    for p in soup.find_all("p"):
        text = p.get_text(" ", strip=True)
        api_name = _extract_api_name(text)
        if not api_name:
            continue

        section = p.find_parent("section") or soup
        elements = list(_iter_elements(section))
        try:
            idx = next(i for i, el in enumerate(elements) if el is p)
        except StopIteration:
            idx = -1

        title = api_name
        heading = p.find_previous(["h1", "h2", "h3", "h4"])
        if heading:
            title = heading.get_text(" ", strip=True) or title

        description = ""
        target_url = None
        limit_text = None
        input_table = None
        output_table = None

        for j in range(idx + 1, len(elements)):
            el = elements[j]
            if el.name == "p":
                t = el.get_text(" ", strip=True)
                if _extract_api_name(t):
                    break
                if t.startswith("描述") and not description:
                    description = _strip_prefix(t, "描述:")
                elif t.startswith("目标地址") and target_url is None:
                    target_url = _strip_prefix(t, "目标地址:")
                elif t.startswith("限量") and limit_text is None:
                    limit_text = _strip_prefix(t, "限量:")
                elif "输入参数" in t and input_table is None:
                    for k in range(j + 1, len(elements)):
                        if elements[k].name == "table":
                            input_table = elements[k]
                            break
                elif "输出参数" in t and output_table is None:
                    for k in range(j + 1, len(elements)):
                        if elements[k].name == "table":
                            output_table = elements[k]
                            break

        input_schema: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
        output_schema: dict[str, Any] = {"type": "array", "fields": []}

        if input_table is not None:
            input_rows = _parse_table(input_table)
            input_schema = _map_input_rows(input_rows)
        if output_table is not None:
            output_rows = _parse_table(output_table)
            output_schema = _map_output_rows(output_rows)

        docs.append(
            ParsedApiDoc(
                api_name=api_name,
                title=title,
                description=description,
                url=url,
                input_schema=input_schema,
                output_schema=output_schema,
                target_url=target_url,
                limit_text=limit_text,
            )
        )

    return docs


def _normalize_url(url: str) -> str:
    parsed = urlparse(url)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def _collect_links(base_html: str, base_url: str) -> list[str]:
    try:
        from bs4 import BeautifulSoup
    except Exception as e:  # pragma: no cover
        raise SystemExit(f"Missing dependency for scraping: {e}. Install `pip install .[scrape]`.") from e

    soup = BeautifulSoup(base_html, "lxml")
    base_netloc = urlparse(base_url).netloc
    links: list[str] = []
    for a in soup.select("a[href]"):
        href = a.get("href") or ""
        if not href or href.startswith("#"):
            continue
        full = urljoin(base_url, href)
        full = _normalize_url(full)
        if not full.endswith(".html"):
            continue
        if urlparse(full).netloc != base_netloc:
            continue
        links.append(full)

    unique: list[str] = []
    seen = set()
    for u in links:
        if u in seen:
            continue
        seen.add(u)
        unique.append(u)
    return unique


def scrape_akshare_docs(
    *,
    base_url: str,
    output_path: str | Path,
    max_pages: int | None = None,
    delay_seconds: float = 0.2,
) -> dict[str, Any]:
    try:
        import requests
    except Exception as e:  # pragma: no cover
        raise SystemExit(f"Missing dependency for scraping: {e}. Install `pip install .[scrape]`.") from e

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    apis: dict[str, dict[str, Any]] = {}
    visited: set[str] = set()

    base_html = requests.get(base_url, timeout=30).text
    links = _collect_links(base_html, base_url)

    if max_pages is not None:
        links = links[:max_pages]

    session = requests.Session()
    for url in links:
        if url in visited:
            continue
        visited.add(url)
        try:
            html = session.get(url, timeout=30).text
        except Exception:
            continue
        parsed_docs = parse_api_docs_from_html(url=url, html=html)
        for doc in parsed_docs:
            apis[doc.api_name] = doc.to_spec()
        time.sleep(max(0.0, delay_seconds))

    spec_doc: dict[str, Any] = {
        "meta": {"version": 1, "generated_at": _now_iso(), "base_url": base_url, "count": len(apis)},
        "apis": apis,
    }
    output_path.write_text(json.dumps(spec_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return spec_doc


def cli_main() -> None:
    parser = argparse.ArgumentParser(description="Offline AKShare docs scraper -> akshare_api_specs.json")
    parser.add_argument(
        "--base-url",
        default="https://akshare.akfamily.xyz/data/index.html",
        help="AKShare docs base URL.",
    )
    parser.add_argument(
        "--output",
        default="data/akshare_api_specs.json",
        help="Output JSON spec path.",
    )
    parser.add_argument("--max-pages", type=int, default=None, help="Limit scraped pages for quick runs.")
    parser.add_argument("--delay-seconds", type=float, default=0.2, help="Delay between pages (polite crawling).")
    args = parser.parse_args()
    scrape_akshare_docs(
        base_url=args.base_url,
        output_path=args.output,
        max_pages=args.max_pages,
        delay_seconds=args.delay_seconds,
    )
