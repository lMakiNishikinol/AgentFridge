from datetime import UTC, datetime
import hashlib
import json

from bs4 import BeautifulSoup
import httpx
from pydantic import SecretStr
import pytest

from recipe_rag.batch import RegionalCollector, listing_candidates, listing_url
from recipe_rag.config import Settings
from recipe_rag.crawler import extract_recipe
from recipe_rag.models import RawRecipe, Recipe, Source, RagError, digest
from recipe_rag.files import atomic_json, write_jsonl
from recipe_rag.curation import curate, identity_key
from recipe_rag.providers import Summarizer
from recipe_rag.regional import CUISINES, dish_key, household_recipe, split_materials


AI_HTML = '''<div class="card"><h1>回锅肉怎么做</h1><p>分类：川菜</p>
<div class="gsw-content">主料：肉400克...这是不完整摘要</div>
<div class="gsw-content"><p>菜系：川菜<br>口味：微辣</p>
<p>主料：五花肉400克<br>辅料：青椒100克<br>调料：油20克，盐3克</p>
<p>回锅肉的做法步骤：</p><ul><li>将五花肉煮约10分钟后切成薄片，青椒切块备用。</li><li>锅内加油，将肉片与青椒炒至熟透，加入盐调味后装盘。</li></ul>
<p>健康提示：</p><p>不应出现在步骤内的食疗宣传。</p></div></div>'''


def make_raw(name="回锅肉", url="https://caipu.aichaxun.com/huiguorou.html", cuisine="川菜"):
    recipe = Recipe(cuisine=cuisine, name=name, materials=[{"name": "肉", "amount": "200克"}, {"name": "盐", "amount": "适量"}],
                    step=["将肉切片，准备好食材，先把肉彻底清洗干净。", "锅内加油将肉炒至完全熟透，最后加入盐调味，出锅装盘。"], preference=[])
    source = Source(site="aichaxun", url=url, fetched_at=datetime.now(UTC), content_hash=digest({"recipe": recipe.model_dump(mode="json"), "taste_hints": []}))
    return RawRecipe(recipe_id=hashlib.sha256(str(source.url).encode()).hexdigest(), recipe=recipe, source=source)


def test_aichaxun_uses_full_body_and_excludes_health_text():
    raw = extract_recipe("aichaxun", "https://caipu.aichaxun.com/hgr.html", BeautifulSoup(AI_HTML, "html.parser"), cuisine_hint="川菜")
    assert raw.recipe.name == "回锅肉" and raw.recipe.cuisine == "川菜"
    assert len(raw.recipe.materials) == 4 and len(raw.recipe.step) == 2
    assert raw.recipe.materials[0].amount == "400克"
    assert "10分钟" in raw.recipe.step[0]
    assert "食疗" not in "".join(raw.recipe.step)
    assert raw.taste_hints == ["口味：微辣"]
    with pytest.raises(RagError, match="disagree"):
        extract_recipe("aichaxun", "https://caipu.aichaxun.com/hgr.html", BeautifulSoup(AI_HTML, "html.parser"), cuisine_hint="粤菜")


def test_zuocaicai_reconstructs_scrambled_step_order():
    html = '''<h1 id="foodname">蒸鱼</h1><div class="food-allin"><table>
    <tr><td><i>口味：</i><u>咸鲜</u></td><td><i>鱼：</i><u>1条</u></td><td><i>盐：</i><u>适量</u></td></tr></table></div>
    <div id="cook-content"><div class="cook-step" data-id="2"><div class="step-content"><p><span class="step-num">第二步：</span>蒸10分钟。</p></div></div>
    <div class="cook-step" data-id="1"><div class="step-content"><p><span class="step-num">第一步：</span>先清洗鱼。</p></div></div></div>
    <div class="tag_class"><a>粤菜</a><a>家常菜</a></div>'''
    raw = extract_recipe("zuocaicai", "https://www.zuocaicai.com/caipu/1.html", BeautifulSoup(html, "html.parser"), cuisine_hint="粤菜")
    assert raw.recipe.step == ["先清洗鱼。", "蒸10分钟。"]
    assert len(raw.recipe.materials) == 2
    with pytest.raises(RagError, match="incomplete"):
        extract_recipe("zuocaicai", "https://www.zuocaicai.com/caipu/1.html", BeautifulSoup(html.replace('data-id="2"', 'data-id="3"'), "html.parser"))


def test_material_units_and_parenthesized_ingredients():
    rows = split_materials("主料：猪肋条肉（五花肉）400克，淀粉（玉米）2.5克、盐少许")
    assert [(r.name, r.amount) for r in rows] == [("猪肋条肉（五花肉）", "400克"), ("淀粉（玉米）", "2.5克"), ("盐", "少许")]


def test_cross_site_cuisine_dedup_and_resume(tmp_path):
    settings = Settings(data_dir=tmp_path)
    collector = RegionalCollector(settings, per_cuisine=2)
    assert collector.accept(make_raw(), "https://caipu.aichaxun.com/川菜/") is None
    assert collector.accept(make_raw("家常回锅肉", "https://caipu.aichaxun.com/other.html", cuisine="鲁菜"), "url") == "DUPLICATE_DISH"
    resumed = RegionalCollector(settings, per_cuisine=2)
    assert resumed.counts["川菜"] == 1
    assert resumed.counts["鲁菜"] == 0
    assert dish_key("年年有余：水煮鱼") == dish_key("家常水煮鱼")
    assert dish_key("红烧肉") != dish_key("糖醋肉")
    assert len(CUISINES) == 9


def test_listing_scope_and_household_filter():
    soup = BeautifulSoup('<div class="list-content"><a title="回锅肉的做法" href="/huiguorou/12.html">菜</a><a title="外站" href="https://example.com/x/1.html">外站</a></div>', "html.parser")
    assert listing_candidates("zuocaicai", listing_url("zuocaicai", "川菜"), soup) == [("https://www.zuocaicai.com/huiguorou/12.html", "回锅肉")]
    assert household_recipe(make_raw("清蒸鱼翅").recipe)[0] is False


def test_batch_summary_only_changes_taste_and_requires_exact_ids(tmp_path):
    records = [make_raw(), make_raw("清蒸鱼", "https://caipu.aichaxun.com/qzy.html", cuisine="粤菜")]
    settings = Settings(data_dir=tmp_path, deepseek_api_key=SecretStr("test"))
    def respond(request):
        content = {"items": [{"index": i, "preference": ["spicy"]} for i, r in enumerate(records)]}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}]})
    provider = Summarizer(settings, httpx.Client(transport=httpx.MockTransport(respond)))
    try:
        docs = provider.summarize_batch(records)
        for doc, raw in zip(docs, records, strict=True):
            assert doc.recipe.model_dump(exclude={"preference"}) == raw.recipe.model_dump(exclude={"preference"})
            assert doc.summary_version == "recipe-summary-v2-tags"
    finally:
        provider.close()
    def duplicate(request):
        content = {"items": [{"index": 0, "preference": []}] * 2}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}]})
    provider = Summarizer(settings, httpx.Client(transport=httpx.MockTransport(duplicate)))
    try:
        with pytest.raises(RagError, match="identity"):
            provider.summarize_batch(records)
    finally:
        provider.close()


def test_canonical_identity_preview_and_running_batch_guard(tmp_path):
    records = [make_raw("回锅肉"), make_raw("经典川菜，下饭好菜－回锅肉", "https://caipu.aichaxun.com/variant.html")]
    write_jsonl(tmp_path / "raw.jsonl", records)
    identities = {r.recipe_id: {"input_name": r.recipe.name, "canonical_name": r.recipe.name, "dish_key": r.recipe.name, "model": "deepseek-flash"} for r in records}
    atomic_json(tmp_path / "batch/dish-identities.json", identities)
    settings = Settings(data_dir=tmp_path)
    before = (tmp_path / "raw.jsonl").read_bytes()
    report = curate(settings)
    assert report["unique_regional_dishes"] == 1 and report["duplicate_count"] == 1
    assert (tmp_path / "raw.jsonl").read_bytes() == before
    atomic_json(tmp_path / "batch/collection-report.json", {"finished": False})
    with pytest.raises(RagError, match="Finish collection"):
        curate(settings, apply=True)
    assert identity_key("宫爆鸡丁") == identity_key("宫保鸡丁")
    assert identity_key("电压力锅版东坡肉") == identity_key("东坡肉")
