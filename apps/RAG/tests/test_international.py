import json
from datetime import UTC, datetime
import hashlib

from bs4 import BeautifulSoup
import httpx
from pydantic import SecretStr
import pytest

from recipe_rag.config import Settings
from recipe_rag.international import ordinary_kitchen, review_home
from recipe_rag.models import Recipe, RawRecipe, Source, digest, RagError
from recipe_rag.regional import cuisine_from
from recipe_rag.crawler import extract_recipe
from recipe_rag.curation import identity_key


def recipe(**changes):
    data = {"cuisine": "印度菜", "name": "咖喱土豆鸡", "materials": [{"name": "鸡肉", "amount": "200克"}, {"name": "土豆", "amount": "1个"}, {"name": "咖喱粉", "amount": "适量"}],
            "step": ["将鸡肉和土豆切块，准备普通炒锅和足量清水。", "先炒鸡肉和土豆，加入咖喱粉和水，煮至鸡肉与土豆完全熟透。"], "preference": []}
    return Recipe.model_validate({**data, **changes})


def test_home_equipment_filters_keep_simple_curry_and_reject_restaurant_steps():
    assert ordinary_kitchen(recipe())[0]
    assert not ordinary_kitchen(recipe(step=["将鸡肉放入专业馕坑烤制直至完全熟透。", "取出烤好的鸡肉，加入配菜装盘即可食用。致谢。 "]))[0]
    assert not ordinary_kitchen(recipe(name="惠灵顿牛排"))[0]
    assert not ordinary_kitchen(recipe(name="三文鱼寿司", materials=[{"name": "三文鱼", "amount": "200克"}, {"name": "米饭", "amount": "1碗"}]))[0]
    assert cuisine_from(["日本料理", "家常菜"], "日式") == "日式"
    assert cuisine_from(["意大利菜", "西餐"], "西餐") == "西餐"
    assert cuisine_from(["泰国菜"], "东南亚") == "东南亚"
    assert identity_key("海鲜意面") == identity_key("海鲜意大利面")
    assert identity_key("番茄肉酱意大利面") == identity_key("肉酱意大利面")


def test_unpictured_curry_steps_are_reordered_without_losing_quantities():
    html = '''<h1 id="foodname">素食咖喱饭</h1><div class="food-allin"><table><tr><td><i>米饭：</i><u>一碗</u></td><td><i>咖喱：</i><u>一块</u></td></tr></table></div>
    <div id="cook-content"><div class="cook-step-li" data-id="2"><li>第二步：煮10分钟后浇在米饭上。</li></div><div class="cook-step-li" data-id="1"><li>第一步：先把土豆切成2厘米小块。</li></div></div>
    <div class="tag_class"><a>印度菜</a></div>'''
    raw = extract_recipe("zuocaicai", "https://www.zuocaicai.com/caipu/1.html", BeautifulSoup(html, "html.parser"), cuisine_hint="印度菜")
    assert raw.recipe.step == ["先把土豆切成2厘米小块。", "煮10分钟后浇在米饭上。"]


def test_home_review_uses_exact_indices_and_keeps_source_facts(tmp_path, monkeypatch):
    value = recipe()
    source = Source(site="zuocaicai", url="https://www.zuocaicai.com/caipu/1.html", fetched_at=datetime.now(UTC), content_hash=digest({"recipe": value.model_dump(mode="json"), "taste_hints": []}))
    raw = RawRecipe(recipe_id=hashlib.sha256(str(source.url).encode()).hexdigest(), recipe=value, source=source)
    def fake(client, base, path, key, payload):
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"items": [{"index": 0, "suitable": True, "reason": "普通炒锅和常见食材可完成"}]})}}]}
    monkeypatch.setattr("recipe_rag.international.post_json", fake)
    before = raw.model_dump()
    decision = review_home(Settings(data_dir=tmp_path), [raw])
    assert decision[raw.recipe_id]["suitable"]
    assert decision[raw.recipe_id]["content_hash"] == raw.source.content_hash
    assert raw.model_dump() == before
