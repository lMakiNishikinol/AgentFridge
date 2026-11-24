from datetime import UTC, datetime
import hashlib
import json
import re
import time
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
import httpx
from markdown_it import MarkdownIt

from .files import read_jsonl, write_jsonl
from .models import Material, RawRecipe, Recipe, Source, RagError, digest

USER_AGENT = "AgentFridgeRecipeBot/0.1 (+https://github.com/lMakiNishikinol/AgentFridge)"
SITES = {
    "meishichina": ("https://home.meishichina.com/recipe.html", r"/recipe-\d+\.html"),
    "douguo": ("https://www.douguo.com/jingxuan", r"/cookbook/\d+\.html"),
    "xiachufang": ("https://www.xiachufang.com/category/40076/", r"/recipe/\d+/?"),
    "howtocook": ("https://raw.githubusercontent.com/Anduin2017/HowToCook/master/README.md", r"/Anduin2017/HowToCook/master/dishes/.+\.md"),
    "aichaxun": ("https://caipu.aichaxun.com/", r"/[a-z0-9_-]+\.html"),
    "zuocaicai": ("https://www.zuocaicai.com/caipu/", r"/(?:caipu|[a-z][a-z0-9_-]*)/\d+\.html"),
}


def clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def canonical_url(url):
    value = urlsplit(url)
    return urlunsplit(("https", value.netloc.lower(), quote(unquote(value.path), safe="/"), "", ""))


class PublicPages:
    def __init__(self, client=None):
        self.client = client or httpx.Client(timeout=25, follow_redirects=False, headers={"User-Agent": USER_AGENT})
        self.robots = {}
        self.last_request = {}

    def close(self):
        self.client.close()

    def _download(self, url, delay=2):
        origin = urlsplit(url).netloc
        wait = delay - (time.monotonic() - self.last_request.get(origin, 0))
        if wait > 0:
            time.sleep(wait)
        self.last_request[origin] = time.monotonic()
        try:
            with self.client.stream("GET", url) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    raise RagError("SOURCE_REDIRECT", "Source redirected; use its canonical HTTPS URL", 422)
                if response.status_code != 200:
                    if response.status_code == 404 and urlsplit(url).path == "/robots.txt":
                        return b"User-agent: *\nAllow: /\n", "text/plain"
                    code = "SOURCE_ACCESS_BLOCKED" if response.status_code in {403, 418, 429} else "SOURCE_HTTP_ERROR"
                    raise RagError(code, f"Source returned HTTP {response.status_code}", 502)
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > 2_000_000:
                        raise RagError("SOURCE_TOO_LARGE", "Source exceeds the two-megabyte limit", 422)
                return bytes(body), response.headers.get("content-type", "")
        except httpx.HTTPError as exc:
            raise RagError("SOURCE_NETWORK_ERROR", "Source request failed", 502) from exc

    def get(self, url):
        parsed = urlsplit(url)
        allowed = {urlsplit(value[0]).netloc for value in SITES.values()}
        if parsed.scheme != "https" or parsed.netloc not in allowed or parsed.username or parsed.password:
            raise RagError("SOURCE_NOT_ALLOWED", "Source URL is outside supported public recipe sites", 422)
        origin = parsed.netloc
        if origin not in self.robots:
            robot_url = f"https://{origin}/robots.txt"
            try:
                body, _ = self._download(robot_url)
            except RagError as exc:
                raise RagError("ROBOTS_UNAVAILABLE", "Could not verify source crawling rules", 502) from exc
            parser = RobotFileParser(robot_url)
            if b"<html" in body.lower() or b"<script" in body.lower():
                raise RagError("ROBOTS_UNAVAILABLE", "Source returned HTML instead of crawling rules", 502)
            parser.parse(body.decode("utf-8-sig", errors="replace").splitlines())
            self.robots[origin] = parser
        rules = self.robots[origin]
        if not rules.can_fetch(USER_AGENT, url):
            raise RagError("ROBOTS_DISALLOWED", "Source crawling rules exclude this URL", 403)
        delay = max(2, rules.crawl_delay(USER_AGENT) or 0)
        body, content_type = self._download(url, delay)
        if origin == "raw.githubusercontent.com":
            return BeautifulSoup(MarkdownIt().render(body.decode("utf-8-sig")), "html.parser")
        charset = re.search(r"charset=([\w-]+)", content_type, re.I)
        return BeautifulSoup(body, "html.parser", from_encoding=charset.group(1) if charset else None)


def recipe_jsonld(soup):
    def find(value):
        if isinstance(value, list):
            for child in value:
                result = find(child)
                if result is not None:
                    return result
        if isinstance(value, dict):
            kinds = value.get("@type", [])
            if "Recipe" in ([kinds] if isinstance(kinds, str) else kinds):
                return value
            return find(value.get("@graph", []))
        return None
    for element in soup.select('script[type="application/ld+json"]'):
        try:
            result = find(json.loads(element.get_text()))
        except (ValueError, TypeError):
            continue
        if result is not None:
            return result
    return {}


def instruction_text(value):
    if isinstance(value, str):
        return [clean(BeautifulSoup(value, "html.parser").get_text(" "))]
    if isinstance(value, dict):
        return instruction_text([value])
    result = []
    for item in value or []:
        if isinstance(item, dict):
            result.extend(instruction_text(item.get("itemListElement") or item.get("text") or item.get("name")))
        elif isinstance(item, str):
            result.extend(instruction_text(item))
    return [text for text in result if text]


def markdown_section(soup, title):
    heading = next((h for h in soup.select("h2") if title in h.get_text()), None)
    if heading is None:
        return []
    result = []
    for sibling in heading.next_siblings:
        if getattr(sibling, "name", None) in {"h1", "h2"}:
            break
        if getattr(sibling, "name", None):
            result.append(sibling)
    return result


def markdown_materials(lines):
    """Separate explicit pairs while retaining ambiguous source groups verbatim."""
    quantity = re.compile(r"^(.+?)\s*((?:[0-9０-９半一二三四五六七八九十两]+(?:\s*[.～~-]\s*[0-9０-９]+)?\s*)(?:ml|mL|g|kg|克|毫升|千克|个|颗|瓣|片|根|把|勺|碗|斤|两).*)$")
    result = []
    for original in lines:
        text = re.sub(r"^调[^0-9]{0,20}?料汁儿?\s*", "", original)
        # A whitespace-separated next ingredient follows a complete unit.
        text = re.sub(r"(?<=[gl克勺瓣根颗个])\s+(?=[^\W\d_][^\s]*\s+[0-9半一二三四五六七八九十两])", "；", text)
        def split_top(value, separators):
            segments, current, depth = [], [], 0
            for char in value:
                if char in "（(":
                    depth += 1
                elif char in "）)":
                    depth = max(0, depth - 1)
                if not depth and char in separators:
                    segments.append(clean("".join(current)))
                    current = []
                else:
                    current.append(char)
            segments.append(clean("".join(current)))
            return segments
        for group in split_top(text, "；;"):
            segments = split_top(group, "、，,")
            if len(segments) > 1 and not all(quantity.fullmatch(part) for part in segments):
                # Preserve groups such as 盐、糖 5g without inventing individual quantities.
                segments = [group]
            for part in segments:
                match = quantity.fullmatch(part)
                result.append(Material(name=clean(match[1]) if match else part, amount=clean(match[2]) if match else None))
    return result


def markdown_recipe(soup):
    required = [clean(li.get_text(" ")) for node in markdown_section(soup, "必备原料") for li in node.select(":scope > li")]
    calculated = [clean(li.get_text(" ")) for node in markdown_section(soup, "计算") for li in node.select(":scope > li")]
    ingredients = markdown_materials(calculated or required)
    steps = []
    portions = [clean(node.get_text(" ")) for node in markdown_section(soup, "计算") if node.name == "p"]
    if portions:
        steps.append("份量说明：" + " ".join(portions))
    for node in markdown_section(soup, "操作"):
        if node.name in {"ol", "ul"}:
            steps.extend(clean(li.get_text(" ")) for li in node.select(":scope > li"))
        elif node.name == "p":
            steps.append(clean(node.get_text(" ")))
    hints = [clean(node.get_text(" "))[:500] for node in markdown_section(soup, "附加内容")]
    intro = soup.select_one("h1 + p")
    if intro:
        hints.insert(0, clean(intro.get_text(" "))[:500])
    return ingredients, steps, hints


def extract_recipe(site, url, soup, cuisine_hint=None):
    structured = recipe_jsonld(soup)
    heading = soup.select_one("h1")
    name = clean(structured.get("name") or (heading.get_text(" ") if heading else ""))
    ingredients = []
    steps = []
    hints = []
    cuisine = structured.get("recipeCuisine")
    if site == "meishichina":
        for item in soup.select(".particulars .recipeCategory_sub_R li"):
            ingredient, amount = item.select_one(".category_s1"), item.select_one(".category_s2")
            if ingredient:
                ingredients.append(Material(name=clean(ingredient.get_text(" ")), amount=clean(amount.get_text(" ")) if amount else None))
        steps = [clean(item.get_text(" ")) for item in soup.select(".recipeStep_word")]
        hints = [clean(item.get_text(" ")) for item in soup.select(".recipeTag a")]
    elif site == "douguo":
        for cell in soup.select("td"):
            ingredient, amount = cell.select_one(".scname"), cell.select_one(".scnum")
            if ingredient:
                ingredients.append(Material(name=clean(ingredient.get_text(" ")), amount=clean(amount.get_text(" ")) if amount else None))
        steps = [clean(item.get_text(" ")) for item in soup.select(".steptext, .step .stepcont, .step .step-content")]
    elif site == "xiachufang":
        for row in soup.select(".ings tr"):
            ingredient, amount = row.select_one(".name"), row.select_one(".unit")
            if ingredient:
                ingredients.append(Material(name=clean(ingredient.get_text(" ")), amount=clean(amount.get_text(" ")) if amount else None))
        steps = [clean(item.get_text(" ")) for item in soup.select(".steps li p.text")]
    elif site == "howtocook":
        name = re.sub(r"的做法$", "", name)
        ingredients, steps, hints = markdown_recipe(soup)
    elif site in {"aichaxun", "zuocaicai"}:
        from .regional import parse_aichaxun, parse_zuocaicai
        parser = parse_aichaxun if site == "aichaxun" else parse_zuocaicai
        parsed, hints = parser(soup, cuisine_hint)
        name, cuisine, ingredients, steps = parsed.name, parsed.cuisine, parsed.materials, parsed.step
    if not ingredients:
        ingredients = [Material(name=clean(text), amount=None) for text in structured.get("recipeIngredient", []) if clean(text)]
    if not steps:
        steps = instruction_text(structured.get("recipeInstructions", []))
    steps = [step for step in steps if step]
    if isinstance(cuisine, list):
        cuisine = "、".join(str(value) for value in cuisine)
    recipe = Recipe(cuisine=clean(cuisine) or None, name=name, materials=ingredients, step=steps, preference=[])
    hints = list(dict.fromkeys(hint for hint in hints if hint))[:30]
    url = canonical_url(url)
    source = Source(site=site, url=url, fetched_at=datetime.now(UTC), content_hash=digest({"recipe": recipe.model_dump(mode="json"), "taste_hints": hints}))
    return RawRecipe(recipe_id=hashlib.sha256(str(source.url).encode()).hexdigest(), source=source, recipe=recipe, taste_hints=hints)


def crawl(sites, limit, destination, refresh=False, pages=None, urls=None):
    pages = pages or PublicPages()
    records = {row.recipe_id: row for row in read_jsonl(destination, RawRecipe)}
    report = {"collected": 0, "skipped": 0, "errors": []}
    try:
        for site in sites:
            seed, pattern = SITES[site]
            try:
                listing = pages.get(seed) if urls is None else None
                candidates = [urljoin(seed, anchor["href"]) for anchor in listing.select("a[href]")] if listing is not None else urls
                site_urls = list(dict.fromkeys(
                    canonical_url(url) for url in candidates
                    if re.fullmatch(pattern, unquote(urlsplit(url).path))
                    and urlsplit(url).netloc == urlsplit(seed).netloc
                    and urlsplit(url).scheme == "https"
                ))
                count, attempts = 0, 0
                for url in site_urls:
                    recipe_id = hashlib.sha256(url.encode()).hexdigest()
                    if not refresh and recipe_id in records:
                        report["skipped"] += 1
                        continue
                    attempts += 1
                    try:
                        record = extract_recipe(site, url, pages.get(url))
                        records[record.recipe_id] = record
                        write_jsonl(destination, records.values())
                        report["collected"] += 1
                        count += 1
                    except (RagError, ValueError) as exc:
                        report["errors"].append({"site": site, "url": url, "code": exc.code if isinstance(exc, RagError) else "INVALID_RECIPE_PAGE"})
                        if isinstance(exc, RagError) and exc.code == "SOURCE_ACCESS_BLOCKED":
                            break
                    if count >= limit or attempts >= max(limit * 3, 5):
                        break
                if not site_urls:
                    report["errors"].append({"site": site, "code": "NO_RECIPE_LINKS"})
            except RagError as exc:
                report["errors"].append({"site": site, "code": exc.code, "message": exc.message})
        return report
    finally:
        pages.close()
