"""Bounded, resumable collection across two independently throttled sources."""
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import re
import threading
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .crawler import PublicPages, canonical_url, extract_recipe
from .files import atomic_json, atomic_text, read_jsonl, write_jsonl
from .models import RawRecipe, RagError
from .regional import CUISINES, ZUO_TAGS, RARE, dish_key, household_recipe


class CachedPages:
    def __init__(self, directory):
        self.directory = directory
        self.pages = PublicPages()

    def get(self, url):
        path = self.directory / (hashlib.sha256(url.encode()).hexdigest() + ".html")
        if path.exists():
            return BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
        last = None
        for _ in range(3):
            try:
                soup = self.pages.get(url)
                atomic_text(path, str(soup))
                return soup
            except RagError as exc:
                last = exc
                if exc.code not in {"SOURCE_NETWORK_ERROR", "SOURCE_HTTP_ERROR"}:
                    raise
        raise last

    def close(self):
        self.pages.close()


def listing_url(site, cuisine, page=1):
    if site == "aichaxun":
        return canonical_url("https://caipu.aichaxun.com/" + cuisine + "/")
    suffix = f"-{page}" if page > 1 else ""
    return f"https://www.zuocaicai.com/tag/{ZUO_TAGS[cuisine]}{suffix}.html"


def listing_candidates(site, url, soup):
    selector = ".card ul.list > li > a" if site == "aichaxun" else ".list-content > a[title]"
    result = []
    for anchor in soup.select(selector):
        link = canonical_url(urljoin(url, anchor.get("href", "")))
        if urlsplit(link).netloc != urlsplit(url).netloc:
            continue
        if site == "aichaxun" and not re.fullmatch(r"/[a-z0-9_-]+\.html", urlsplit(link).path):
            continue
        if site == "zuocaicai" and not re.fullmatch(r"/[a-z0-9_-]+/\d+\.html", urlsplit(link).path):
            continue
        title = anchor.get("title") or anchor.get_text(" ", strip=True)
        title = re.sub(r"(?:的做法|做法)$", "", title)
        result.append((link, title))
    if site == "aichaxun":
        # Prefer recipes the publisher explicitly labels as household dishes.
        snippets = {canonical_url(urljoin(url, li.select_one("a")["href"])): li.get_text() for li in soup.select(".card ul.list > li") if li.select_one("a")}
        result.sort(key=lambda pair: "家常" not in snippets.get(pair[0], ""))
    return result


class RegionalCollector:
    def __init__(self, settings, per_cuisine=60, max_pages=25):
        self.settings, self.target, self.max_pages = settings, per_cuisine, max_pages
        self.path = settings.data_dir / "raw.jsonl"
        self.report_path = settings.data_dir / "batch/collection-report.json"
        self.lock = threading.RLock()
        self.records = {r.recipe_id: r for r in read_jsonl(self.path, RawRecipe)}
        self.names = {dish_key(r.recipe.name) for r in self.records.values()}
        self.counts = Counter(r.recipe.cuisine for r in self.records.values() if r.recipe.cuisine in CUISINES)
        self.rejections = Counter()
        self.requests = Counter()
        self.events = []
        self.provenance_path = settings.data_dir / "batch/classification.json"
        self.provenance = json.loads(self.provenance_path.read_text(encoding="utf-8")) if self.provenance_path.exists() else {}

    def done(self, cuisine=None):
        with self.lock:
            return self.counts[cuisine] >= self.target if cuisine else all(self.counts[c] >= self.target for c in CUISINES)

    def report(self, finished=False):
        with self.lock:
            report = {
                "updated_at": datetime.now(UTC).isoformat(), "finished": finished,
                "target_per_cuisine": self.target, "regional_total": sum(self.counts.values()),
                "unique_dishes": len(self.names), "total_raw_records": len(self.records),
                "cuisines": {c: self.counts[c] for c in CUISINES},
                "sources": dict(Counter(r.source.site for r in self.records.values())),
                "requests": dict(self.requests), "rejections": dict(self.rejections),
                "recent_errors": self.events[-30:],
                "target_met": self.done(),
            }
            atomic_json(self.report_path, report)
            return report

    def reject(self, site, url, code):
        with self.lock:
            self.rejections[code] += 1
            if code not in {"DUPLICATE_DISH", "QUOTA_FULL", "RARE_OR_NON_HOUSEHOLD_INGREDIENT"}:
                self.events.append({"site": site, "url": url, "code": code})

    def skip_candidate(self, site, url, title, cuisine):
        with self.lock:
            if self.done(cuisine):
                return True
            if dish_key(title) in self.names:
                self.rejections["DUPLICATE_DISH"] += 1
                return True
            if RARE.search(title):
                self.rejections["RARE_OR_NON_HOUSEHOLD_INGREDIENT"] += 1
                return True
            return False

    def accept(self, record, category_url):
        with self.lock:
            cuisine = record.recipe.cuisine
            key = dish_key(record.recipe.name)
            if key in self.names:
                return "DUPLICATE_DISH"
            if self.done(cuisine):
                return "QUOTA_FULL"
            accepted, reason = household_recipe(record.recipe)
            if not accepted:
                return reason
            self.records[record.recipe_id] = record
            self.names.add(key)
            self.counts[cuisine] += 1
            self.provenance[record.recipe_id] = {"cuisine": cuisine, "category_url": category_url,
                                                "recipe_url": str(record.source.url), "dish_key": key,
                                                "basis": "publisher cuisine category and recipe-page tags"}
            # Atomic checkpoints permit normalization to run concurrently on completed records.
            write_jsonl(self.path, self.records.values())
            atomic_json(self.provenance_path, self.provenance)
            self.report()
            return None

    def worker(self, site):
        pages = CachedPages(self.settings.data_dir / "pages" / site)
        queues = {c: deque() for c in CUISINES}
        page_numbers = {c: 0 for c in CUISINES}
        exhausted = set()
        seen_urls = set()
        try:
            while not self.done() and len(exhausted) < len(CUISINES):
                progressed = False
                for cuisine in CUISINES:
                    if self.done(cuisine) or cuisine in exhausted:
                        continue
                    if not queues[cuisine]:
                        page_numbers[cuisine] += 1
                        maximum = 1 if site == "aichaxun" else self.max_pages
                        if page_numbers[cuisine] > maximum:
                            exhausted.add(cuisine)
                            continue
                        category_url = listing_url(site, cuisine, page_numbers[cuisine])
                        try:
                            listing = pages.get(category_url)
                            self.requests[site] += 1
                            candidates = listing_candidates(site, category_url, listing)
                            fresh = [(url, title, category_url) for url, title in candidates if url not in seen_urls]
                            seen_urls.update(url for url, _ in candidates)
                            queues[cuisine].extend(fresh)
                            if not fresh:
                                exhausted.add(cuisine)
                                continue
                        except RagError as exc:
                            self.reject(site, category_url, exc.code)
                            if exc.code in {"SOURCE_ACCESS_BLOCKED", "ROBOTS_DISALLOWED", "ROBOTS_UNAVAILABLE"}:
                                return
                            exhausted.add(cuisine)
                            continue
                    while queues[cuisine]:
                        url, title, category_url = queues[cuisine].popleft()
                        if self.skip_candidate(site, url, title, cuisine):
                            continue
                        try:
                            soup = pages.get(url)
                            self.requests[site] += 1
                            record = extract_recipe(site, url, soup, cuisine_hint=cuisine)
                            code = self.accept(record, category_url)
                            if code:
                                self.reject(site, url, code)
                        except (ValueError, RagError) as exc:
                            code = exc.code if isinstance(exc, RagError) else "INVALID_RECIPE_PAGE"
                            self.reject(site, url, code)
                            if code == "SOURCE_ACCESS_BLOCKED":
                                return
                        progressed = True
                        break
                self.report()
                if not progressed and all(self.done(c) or c in exhausted for c in CUISINES):
                    break
        finally:
            pages.close()

    def run(self):
        self.report()
        def guarded_worker(site):
            try:
                self.worker(site)
            except Exception as exc:
                self.reject(site, "worker", "WORKER_" + type(exc).__name__)
                self.report()
                raise
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(guarded_worker, site) for site in ("aichaxun", "zuocaicai")]
            for future in futures:
                future.result()
        return self.report(finished=True)
