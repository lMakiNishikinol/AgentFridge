"""Regional recipe adapters. Classification comes from publisher categories."""
import json
import re
import unicodedata

from .models import Material, Recipe, RagError

CUISINES = ("川菜", "鲁菜", "粤菜", "苏菜", "浙菜", "闽菜", "湘菜", "徽菜", "东北菜")
INTERNATIONAL = ("西餐", "日式", "东南亚", "印度菜")
ALL_CUISINES = CUISINES + INTERNATIONAL
CUISINE_ALIASES = {**{c: c for c in ALL_CUISINES}, "日本料理": "日式", "日本菜": "日式", "意大利菜": "西餐", "法国菜": "西餐", "泰国菜": "东南亚", "越南菜": "东南亚", "印度料理": "印度菜"}
ZUO_TAGS = dict(zip(CUISINES, (26, 9, 15, 102, 71, 62, 46, 96, 67)))


def text(node):
    return re.sub(r"\s+", " ", node.get_text(" ") if hasattr(node, "get_text") else str(node)).strip()


def cuisine_from(labels, hint):
    found = list(dict.fromkeys(CUISINE_ALIASES[label] for label in labels if label in CUISINE_ALIASES))
    if hint and found and hint not in found:
        raise RagError("CUISINE_CONFLICT", "Recipe page and listing cuisine disagree", 422)
    return hint if hint in ALL_CUISINES else (found[0] if found else None)


def split_materials(value):
    value = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]\s*)?(?:主料|辅料|配料|调料|原料|调味料|材料|食材)[：:]\s*", "", value)
    pieces, current, depth = [], [], 0
    for char in value:
        if char in "（(":
            depth += 1
        elif char in "）)":
            depth = max(0, depth - 1)
        if not depth and char in "、，,；;":
            pieces.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    pieces.append("".join(current).strip())
    results = []
    for piece in pieces:
        piece = piece.strip("。 .；;")
        if not piece:
            continue
        match = re.fullmatch(r"(.+?)\s*((?:\d+(?:\.\d+)?(?:[～~-]\d+(?:\.\d+)?)?\s*(?:千克|毫升|公斤|kg|ml|克|g|斤|两|个|只|条|根|片|瓣|勺|汤匙|茶匙|杯|碗|枚|粒)|适量|少许|若干).*)", piece, re.I)
        if match:
            results.append(Material(name=match[1].strip(" ：:"), amount=match[2].strip()))
        else:
            results.append(Material(name=piece, amount=None))
    return results


def parse_aichaxun(soup, hint=None):
    heading = soup.select_one("h1")
    blocks = soup.select(".gsw-content")
    if heading is None or not blocks:
        raise RagError("INVALID_RECIPE_PAGE", "Missing recipe heading or full text", 422)
    content = max(blocks, key=lambda node: len(node.get_text()))
    name = re.sub(r"(?:怎么做|的做法)$", "", text(heading))
    category = heading.find_next_sibling("p")
    labels = re.findall("|".join(sorted(CUISINE_ALIASES, key=len, reverse=True)), text(category) if category else "")
    if not labels:
        labels = re.findall("|".join(sorted(CUISINE_ALIASES, key=len, reverse=True)), content.get_text()[:160])
    cuisine = cuisine_from(labels, hint)
    materials = []
    material_prefix = re.compile(r"^(?:[一二三四五六七八九十\d]+[、.．]\s*)?(?:主料|辅料|配料|调料|原料|调味料|材料|食材)[：:]")
    for node in content.select("p, li"):
        # Leaf blocks only: avoid extracting nested paragraphs twice.
        if node.name == "li" and node.find("p"):
            continue
        for line in node.get_text("\n", strip=True).splitlines():
            if material_prefix.match(line.strip()):
                materials.extend(split_materials(line.strip()))
    if not materials:
        raise RagError("MATERIALS_UNPARSED", "No explicit ingredient list was extracted", 422)
    seen = set()
    materials = [item for item in materials if not ((item.name, item.amount) in seen or seen.add((item.name, item.amount)))]
    steps = []
    in_steps = False
    stop = re.compile(r"(?:制作要诀|健康提示|营养价值|食物相克|功效|适宜人群|禁忌|温馨提示|小贴士|小窍门|烹饪技巧)")
    start = re.compile(r"(?:做法|步骤|操作|制作方法|制作过程)")
    for node in content.find_all(recursive=False):
        value = text(node)
        if node.name in {"p", "h2", "h3", "h4", "h5"} and len(value) < 100:
            if stop.search(value):
                in_steps = False
            elif start.search(value):
                in_steps = True
                continue
        if in_steps and node.name in {"ol", "ul"}:
            for li in node.find_all("li", recursive=False):
                value = text(li)
                if not material_prefix.match(value) and len(value) > 5:
                    steps.append(value)
        elif in_steps and node.name == "p" and len(value) > 10 and not material_prefix.match(value):
            steps.append(value)
    if not steps:
        # Some pages contain numbered directions as paragraphs without a heading.
        for node in content.select("p"):
            value = text(node)
            if re.match(r"^(?:\d+[.、．]|[①②③④⑤⑥⑦⑧⑨⑩]|第[一二三四五六七八九十\d]+步)", value):
                steps.append(value)
    hints = []
    for node in content.select("p"):
        for line in node.get_text("\n", strip=True).splitlines():
            if re.match(r"^口味", line):
                hints.append(line[:500])
    return Recipe(cuisine=cuisine, name=name, materials=materials, step=steps, preference=[]), hints[:30]


def parse_zuocaicai(soup, hint=None):
    heading = soup.select_one("h1#foodname")
    if heading is None:
        raise RagError("INVALID_RECIPE_PAGE", "This is not an individual recipe page", 422)
    labels = [text(a) for a in soup.select(".tag_class a")]
    cuisine = cuisine_from(labels, hint)
    materials = []
    for cell in soup.select(".food-allin td"):
        key, amount = cell.select_one("i"), cell.select_one("u")
        if key is not None and amount is not None and not re.match(r"^(?:口味|工艺|耗时|难度)", text(key)):
            materials.append(Material(name=text(key).rstrip("：:"), amount=text(amount) or None))
    nodes = soup.select("#cook-content .cook-step, #cook-content .cook-step-li")
    ids = [int(node["data-id"]) for node in nodes if str(node.get("data-id", "")).isdigit()]
    if len(ids) != len(nodes) or sorted(ids) != list(range(1, len(nodes) + 1)):
        raise RagError("STEP_ORDER_INVALID", "Source step indices are incomplete or duplicated", 422)
    steps = []
    for node in sorted(nodes, key=lambda node: int(node["data-id"])):
        paragraph = node.select_one(".step-content p, li")
        if paragraph is None:
            raise RagError("STEP_CONTENT_MISSING", "Source step text is missing", 422)
        number = paragraph.select_one(".step-num")
        if number:
            number.decompose()
        steps.append(re.sub(r"^第[零〇一二三四五六七八九十百\d]+步[：:]\s*", "", text(paragraph)))
    flavor = soup.select_one(".food-allin td i")
    hints = [text(flavor.parent)] if flavor is not None and text(flavor).startswith("口味") else []
    return Recipe(cuisine=cuisine, name=text(heading), materials=materials, step=steps, preference=[]), hints


def dish_key(name):
    value = unicodedata.normalize("NFKC", name).lower()
    # Remove publishing decorations, retaining meaningful ingredients and flavors.
    bracketed = re.match(r"^[【\[「](.+?)[】\]」]", value)
    if bracketed and len(bracketed[1]) >= 3:
        value = bracketed[1]
    value = re.sub(r"^[^：:]{1,16}[：:]", "", value)
    value = re.sub(r"^(?:(?:家常|私房|简易版|简单版|简易|正宗|经典|自制|懒人版|快手|零失败|红红火火|年年有余|新手版|家庭版|改良版|农家|川味|东北|四川|湖南|湘味|粤式|徽州|徽式|福建|山东|浙江|江苏|清爽版|无油版)[的]?)+", "", value)
    value = re.sub(r"[（(][^）)]*[）)]", "", value)
    value = re.sub(r"(?:的做法|家常做法|做法|做法大全)$", "", value)
    return re.sub(r"[^\w\u4e00-\u9fff]", "", value)


RARE = re.compile(r"(?:熊掌|鱼翅|燕窝|果子狸|穿山甲|海狗|海马|鹿|猴|猩|黄雀|云雀|斑鸠|雪蛤|蛤士蟆|哈士蟆|蛇|竹鼠|鹰龟|乌龟|鳖|甲鱼|鲍鱼|海参|鱼肚|鱼唇|鱼骨|驼|野鸡|野鸭|鲨鱼|鲴鱼肚|网子肉)")


def household_recipe(recipe):
    if RARE.search(recipe.name + " " + " ".join(item.name for item in recipe.materials)):
        return False, "RARE_OR_NON_HOUSEHOLD_INGREDIENT"
    if len(recipe.materials) < 2 or len(recipe.step) < 2 or sum(len(s) for s in recipe.step) < 35:
        return False, "RECIPE_TOO_SHORT"
    # Guards the stored recipe body, not the vector text: the retrieval card is
    # short by construction, while the full JSON is what the agent receives.
    if len(json.dumps(recipe.model_dump(mode="json"), ensure_ascii=False).encode()) > 5700:
        return False, "RECIPE_TOO_LONG"
    return True, None
