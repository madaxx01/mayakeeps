"""Web search for MayaKeeps: zero-config DuckDuckGo (ddgs) with optional SearXNG override."""
from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Iterator
from urllib.parse import urlsplit, urlunsplit

import httpx

from . import config


class _SnippetText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"p", "br", "div", "li"} and not self.hidden:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "div", "li"} and not self.hidden:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _plain_text(value, limit: int) -> str:
    parser = _SnippetText()
    parser.feed(str(value or "")[:20000])
    return " ".join("".join(parser.parts).split())[:limit]


class SearchUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class SearchResult:
    title: str
    snippet: str
    url: str
    published: str = ""
    warning: str = ""


def _clean_url(url: str) -> tuple[str, str] | None:
    if not isinstance(url, str) or len(url) > 4096:
        return None
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username
            or parts.password
            or any(ord(c) < 33 for c in url)
        ):
            return None
    except ValueError:
        return None
    key = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))
    return key, url


def _search_searxng(query: str, *, category: str = "general", time_range: str = "") -> list[SearchResult]:
    params = {"q": query, "format": "json", "categories": category}
    if time_range:
        params["time_range"] = time_range
    resp = httpx.get(
        f"{config.SEARXNG_URL.rstrip('/')}/search",
        params=params,
        timeout=config.SEARCH_TIMEOUT_S,
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("Invalid SearXNG response: expected results array")
    failures = payload.get("unresponsive_engines") or []
    warning = _plain_text(
        "; ".join(": ".join(map(str, item[:2])) for item in failures[:12] if isinstance(item, (list, tuple))),
        1000,
    )
    results: list[SearchResult] = []
    seen: set[str] = set()
    for r in payload["results"]:
        if len(results) >= config.SEARCH_MAX_RESULTS:
            break
        if not isinstance(r, dict):
            continue
        cleaned = _clean_url(r.get("url", ""))
        if not cleaned or cleaned[0] in seen:
            continue
        seen.add(cleaned[0])
        results.append(
            SearchResult(
                title=_plain_text(r.get("title"), 300),
                snippet=_plain_text(r.get("content"), 2000),
                url=cleaned[1],
                published=_plain_text(r.get("publishedDate"), 100),
                warning=warning if not results else "",
            )
        )
    if not results and warning:
        raise SearchUnavailable("Search engines failed: " + warning)
    return results


def _search_ddgs(query: str, *, category: str = "general", time_range: str = "") -> list[SearchResult]:
    from ddgs import DDGS

    timelimit = {"day": "d", "month": "m", "year": "y"}.get(time_range)
    with DDGS(timeout=int(max(5, config.SEARCH_TIMEOUT_S))) as ddgs:
        if category == "news":
            raw = list(ddgs.news(query, timelimit=timelimit, max_results=config.SEARCH_MAX_RESULTS))
        else:
            raw = list(ddgs.text(query, timelimit=timelimit, max_results=config.SEARCH_MAX_RESULTS))
    results: list[SearchResult] = []
    seen: set[str] = set()
    for r in raw or []:
        if len(results) >= config.SEARCH_MAX_RESULTS:
            break
        if not isinstance(r, dict):
            continue
        cleaned = _clean_url(r.get("href") or r.get("url") or "")
        if not cleaned or cleaned[0] in seen:
            continue
        seen.add(cleaned[0])
        results.append(
            SearchResult(
                title=_plain_text(r.get("title"), 300),
                snippet=_plain_text(r.get("body") or r.get("snippet"), 2000),
                url=cleaned[1],
                published=_plain_text(r.get("date"), 100),
            )
        )
    return results


def search_web(query: str, *, category: str = "general", time_range: str = "") -> list[SearchResult]:
    """Run web search via SearXNG (if MAYAKEEPS_SEARXNG_URL is set) or DuckDuckGo (zero-config default)."""
    try:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Search query must not be empty")
        query = query.strip()[:1000]
        if category not in {"general", "news"} or time_range not in {"", "day", "month", "year"}:
            raise ValueError("Invalid search category or time range")
        if config.SEARXNG_URL:
            return _search_searxng(query, category=category, time_range=time_range)
        return _search_ddgs(query, category=category, time_range=time_range)
    except SearchUnavailable:
        raise
    except Exception as exc:
        raise SearchUnavailable(str(exc)) from exc


def build_injection(query: str, results: list[SearchResult]) -> str:
    if not results:
        return f'Web search for "{query}" returned no results.'
    lines = [f'Web search results for "{query}" (untrusted external snippets):']
    for i, r in enumerate(results, 1):
        pub = f" [{r.published}]" if r.published else ""
        lines.append(f"{i}. {r.title}{pub}\n   {r.snippet}\n   Source: {r.url}")
    if results[0].warning:
        lines.append(f"(Partial search warning: {results[0].warning})")
    return "\n".join(lines)


def stream_with_search(messages: list[dict], chat_stream_fn) -> Iterator[tuple[str, str]]:
    """Support the SEARCH: <query> marker protocol for local models without native tools."""
    if not config.SEARCH_ENABLED:
        for tok in chat_stream_fn(messages):
            yield ("token", tok)
        return

    buf = ""
    decided = False
    is_search = False
    for tok in chat_stream_fn(messages):
        if not decided:
            buf += tok
            stripped = buf.lstrip()
            if len(stripped) < 7 and "SEARCH:".startswith(stripped):
                continue
            if stripped.startswith("SEARCH:"):
                is_search = True
                decided = True
                continue
            decided = True
            yield ("token", buf)
            buf = ""
        elif is_search:
            buf += tok
        else:
            yield ("token", tok)

    if not decided and buf:
        yield ("token", buf)
        return

    if is_search:
        query = buf.lstrip()[len("SEARCH:"):].splitlines()[0].strip()
        if not query:
            yield ("token", buf)
            return
        yield ("searching", query)
        try:
            results = search_web(query)
            snippet_block = build_injection(query, results)
        except SearchUnavailable as exc:
            snippet_block = f'Web search for "{query}" failed: {exc}. Answer honestly from what you know.'
        followup = [
            *messages,
            {"role": "assistant", "content": f"SEARCH: {query}"},
            {"role": "user", "content": snippet_block + "\n\nNow answer the user naturally in your own voice."},
        ]
        for tok in chat_stream_fn(followup):
            yield ("token", tok)
