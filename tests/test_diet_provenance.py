"""食疗出处、数量与本地速览边界的回归测试。"""
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "web"))

import report_store  # noqa: E402


def _ref(excerpt, category="diet"):
    return {"file": "diet-lifestyle/example.md", "line": 1,
            "excerpt": excerpt, "category": category}


ORANGE = _ref(
    "食疗资料｜痰湿内阻证：橘皮饭｜出处：附录 4，正文第 51 页｜"
    "主要材料：橘皮 10g，粳米 100g。｜"
    "制作方法：橘皮洗干净表面的灰尘，剪成小条，同粳米煮饭，佐餐食用。")
PORRIDGE = _ref(
    "食疗资料｜气滞血瘀型：山楂粥｜出处：附录 4，正文第 51 页｜"
    "主要材料：山楂 20g，粳米 100g。｜"
    "制作方法：山楂冲洗干净，煮水取汁与粳米一起熬制成粥，佐餐食用。")


def _diet(name, amount):
    return {"diet_advice": {"daily_foods": [{
        "name": name, "nature": "资料未载明", "purpose": "资料未载明",
        "amount": amount, "note": "合成测试"}], "med_foods": [], "avoid": []}}


@pytest.mark.parametrize("name,amount", [
    ("橘皮饭", "橘皮 10g，粳米 100g"),
    ("痰湿内阻证：橘皮饭", "橘皮10g、粳米100g"),
    ("橘皮饭", "橘皮 １０ｇ，粳米 １００ｇ"),
])
def test_diet_amount_accepts_same_complete_candidate(name, amount):
    assert report_store._diet_output_error(_diet(name, amount), [ORANGE]) is None


@pytest.mark.parametrize("name,amount,refs", [
    ("橘皮饭", "橘皮 15g，粳米 100g", [ORANGE]),
    ("橘皮饭", "山楂 20g，粳米 100g", [ORANGE, PORRIDGE]),
    ("粳米", "粳米 100g", [ORANGE]),
    ("橘皮饭", "橘皮 10g，粳米 100g", []),
])
def test_diet_amount_rejects_unsourced_or_mixed_values(name, amount, refs):
    error = report_store._diet_output_error(_diet(name, amount), refs)
    assert error and "报告未保存" in error


def test_diet_amount_allows_explicit_unknown_without_inventing_number():
    assert report_store._diet_output_error(_diet("一般饮食原则", "未提供"), []) is None


def test_diet_amount_rejects_empty_amount_and_malformed_list():
    assert "缺少数量" in report_store._diet_output_error(_diet("橘皮饭", ""), [ORANGE])
    structured = {"diet_advice": {"daily_foods": "橘皮饭"}}
    assert "不是列表" in report_store._diet_output_error(structured, [ORANGE])


def test_prompt_requires_source_bound_amount_and_condition():
    path = os.path.join(_ROOT, "templates", "adaptive_analysis_prompt.md")
    with open(path, encoding="utf-8") as handle:
        prompt = handle.read()
    assert "系统组装后仍执行既有同源、数量、体质与边界校验" in prompt
    assert "制作方法、用法、功效" in prompt
    assert "不得自行创造 ID" in prompt
    assert "diet_candidate_ids" in prompt
    assert "不得仅凭照片、四证或九种体质推定疾病或指南证型" in prompt
    assert "库内推荐方有具体分量" not in prompt
    assert "山药 50–100g/日" not in prompt


def test_principle_example_cannot_become_standalone_item():
    principle = _ref(
        "食疗资料｜气虚质：食养原则｜出处：合成原则来源｜"
        "原则：宜食用具有益气健脾功效的食物，如黄豆、鸡肉等｜"
        "项目边界：合成特殊人群、过敏及用药提示。")
    assert report_store._diet_output_error(
        _diet("气虚质：食养原则", "未提供"), [principle]) is None
    error = report_store._diet_output_error(_diet("黄豆", "未提供"), [principle])
    assert error and "只豁免数量" in error and "具体条目仍须对应当前候选" in error


def test_prompt_forbids_splitting_principle_examples():
    path = os.path.join(_ROOT, "templates", "adaptive_analysis_prompt.md")
    with open(path, encoding="utf-8") as handle:
        prompt = handle.read()
    assert "食物举例只能随所属原则条目保留" in prompt
    assert "完整名称、来源和项目边界" in prompt
    assert "不得拆成独立食材条目" in prompt


def _principle_ref():
    ref = _ref(
        "食疗资料｜平和质：食养原则｜出处：合成原则来源｜"
        "原则：宜食用具有益气健脾功效的食物，如黄豆、鸡肉等｜"
        "项目边界：合成边界")
    ref["domain"] = "diet"
    return ref


def _principle_item(name):
    return {"diet_advice": {"daily_foods": [{
        "name": name, "nature": "资料未载明", "purpose": "资料未载明",
        "amount": "未提供", "note": "合成边界", "constitution": "平和质",
        "source": "diet-lifestyle/example.md:1"}], "med_foods": [], "avoid": []}}


@pytest.mark.parametrize("name", [
    "平和质：食养原则", "平和质: 食养原则", "平和质食养原则", " 平和质 ： 食养原则 ",
])
def test_diet_name_ignores_only_colon_and_whitespace(name):
    from test_constitution_report import _assessment
    import records_store
    ref = _principle_ref()
    structured = _principle_item(name)
    assert report_store._diet_output_error(structured, [ref]) is None
    rec = records_store.DailyRecord({
        "date": "2026-11-26", "observations": {},
        "constitution_assessment": _assessment("平和质")})
    assert report_store._constitution_diet_output_error(structured, [ref], rec) is None


@pytest.mark.parametrize("name", ["阳虚质：食养原则", "平和质：食养原则加味", "黄豆"])
def test_diet_name_normalization_rejects_different_identity(name):
    error = report_store._diet_output_error(_principle_item(name), [_principle_ref()])
    assert error and "报告未保存" in error


def test_diet_name_normalization_keeps_source_and_constitution_strict():
    from test_constitution_report import _assessment
    import records_store
    rec = records_store.DailyRecord({
        "date": "2026-11-26", "observations": {},
        "constitution_assessment": _assessment("平和质")})
    ref = _principle_ref()
    wrong_source = _principle_item("平和质食养原则")
    wrong_source["diet_advice"]["daily_foods"][0]["source"] = "diet-lifestyle/example.md:99"
    error = report_store._constitution_diet_output_error(wrong_source, [ref], rec)
    assert error and "来源未对应" in error
    wrong_constitution = _principle_item("平和质食养原则")
    wrong_constitution["diet_advice"]["daily_foods"][0]["constitution"] = "阳虚质"
    error = report_store._constitution_diet_output_error(wrong_constitution, [ref], rec)
    assert error and "体质" in error


def _report_client(tmp_path, monkeypatch, amount, selection="valid"):
    pytest.importorskip("flask")
    import json
    import re
    import shutil
    import llm_client
    from app import create_app
    from test_constitution_report import _assessment

    data = tmp_path / "data"
    daily = data / "records" / "daily"
    daily.mkdir(parents=True)
    record_path = daily / "2026-06-25_analysis.json"
    shutil.copyfile(os.path.join(_ROOT, "tests", "fixtures",
                                 "2026-06-25_analysis.json"), record_path)
    raw = json.loads(record_path.read_text(encoding="utf-8"))
    raw["constitution_assessment"] = _assessment("气虚质")
    record_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    kb = tmp_path / "kb"
    for category in ("constitution", "formula"):
        root = kb / category
        root.mkdir(parents=True)
        (root / "content.md").write_text("合成非食疗资料", encoding="utf-8")
    diet = kb / "diet" / "diet-lifestyle"
    diet.mkdir(parents=True)
    (diet / "example.md").write_text(
        "# 合成资料\n\n食疗资料｜气虚质：橘皮饭｜出处：合成资料第 1 页｜"
        "条目类型：日常食材｜主要材料：橘皮 10g，粳米 100g。｜"
        "制作方法：同粳米煮饭，佐餐食用。｜用法：合成用法｜项目边界：合成边界\n",
        encoding="utf-8")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv("TCM_KB_ALLOW_EXTERNAL_KB", "1")
    monkeypatch.setenv("TCM_KB_STRICT_CATEGORIES", "1")
    monkeypatch.setenv("TCM_KB_CONSTITUTION_ROOT", str(kb / "constitution"))
    monkeypatch.setenv("TCM_KB_FORMULA_ROOT", str(kb / "formula"))
    monkeypatch.setenv("TCM_KB_DIET_ROOT", str(kb / "diet"))
    structured = {
        "three_views": {}, "four_patterns": {}, "six_diseases": "",
        "core_pathomechanism": "", "lifestyle": {},
        "diet_advice": {"daily_foods": [{
            "name": "橘皮饭", "nature": "资料未载明", "purpose": "资料未载明",
            "amount": amount, "note": "仅合成路由测试"}], "med_foods": [], "avoid": []},
    }

    def controlled_chat(prompt, *args, **kwargs):
        ids = re.findall(r"候选ID：([0-9a-f]{64})", prompt)
        structured["diet_candidate_ids"] = ["0" * 64] if selection == "forged" else ids[:1]
        return json.dumps({"structured": structured, "markdown": "# 合成报告\n\n饮食资料。"})

    monkeypatch.setattr(llm_client, "chat", controlled_chat)
    app = create_app(env_file=str(tmp_path / ".env"), data_root=str(data))
    app.config["TESTING"] = True
    client = app.test_client()
    client.post("/welcome", headers={"Origin": "http://localhost"})
    return client, record_path


def test_report_route_accepts_amount_from_actual_candidate(tmp_path, monkeypatch):
    client, record_path = _report_client(tmp_path, monkeypatch, "橘皮10g、粳米100g")
    response = client.post("/record/2026-06-25/report")
    assert response.status_code == 200, response.get_json()
    import json
    report = json.loads(record_path.read_text(encoding="utf-8"))["diagnosis"]["report"]
    assert report["diet_status"] == "generated"
    item = report["diet_advice"]["daily_foods"][0]
    assert item["name"] == "气虚质：橘皮饭"
    assert item["source"] == "diet-lifestyle/example.md:3"
    assert item["note"] == "合成边界"
    assert item["amount"].startswith("主要材料：橘皮")
    assert "10g" in item["amount"] and "粳米" in item["amount"]


def test_report_route_ignores_changed_model_amount(tmp_path, monkeypatch):
    client, record_path = _report_client(tmp_path, monkeypatch, "橘皮15g、粳米100g")
    response = client.post("/record/2026-06-25/report")
    assert response.status_code == 200, response.get_json()
    import json
    saved = json.loads(record_path.read_text(encoding="utf-8"))
    report = saved["diagnosis"]["report"]
    assert report["diet_status"] == "generated"
    item = report["diet_advice"]["daily_foods"][0]
    assert "15g" not in item["amount"]
    assert "10g" in item["amount"]
    assert "橘皮15g" not in json.dumps(saved, ensure_ascii=False)


def test_report_route_invalid_id_is_candidate_only_without_partial_acceptance(tmp_path, monkeypatch):
    client, record_path = _report_client(
        tmp_path, monkeypatch, "橘皮15g、粳米100g", selection="forged")
    response = client.post("/record/2026-06-25/report")
    assert response.status_code == 200, response.get_json()
    import json
    report = json.loads(record_path.read_text(encoding="utf-8"))["diagnosis"]["report"]
    assert report["diet_status"] == "candidate_only"
    assert report["diet_advice"] == {"daily_foods": [], "med_foods": [], "avoid": []}
    assert "橘皮15g" not in json.dumps(report, ensure_ascii=False)


def test_constitution_recipe_name_and_amount_share_one_candidate():
    ref = _ref(
        "食疗资料｜气虚质：参芪鹌鹑汤｜出处：卫健委体质药膳示例｜"
        "主要材料：党参 15 克，黄芪 15 克，鹌鹑 1 只，食盐适量｜"
        "制作方法：隔水炖 2 小时，除去党参、黄芪，吃肉喝汤。")
    for name in ("气虚质：参芪鹌鹑汤", "参芪鹌鹑汤"):
        structured = _diet(name, "党参15克、黄芪15克、鹌鹑1只、食盐适量")
        assert report_store._diet_output_error(structured, [ref]) is None
    structured = _diet("参芪鹌鹑汤", "党参15克、黄芪15克、鹌鹑1只、食盐适量")
    other = _ref(
        "食疗资料｜特禀质：乌梅粥｜出处：卫健委体质药膳示例｜"
        "主要材料：乌梅 15 克，黄芪 20 克，当归 12 克，粳米 100 克｜"
        "制作方法：熬成粥即可食用。")
    assert report_store._diet_output_error(structured, [other])


def test_diet_amount_rejects_preparation_only_text():
    error = report_store._diet_output_error(
        _diet("橘皮饭", "同粳米煮饭，佐餐食用"), [ORANGE])
    assert error and "报告未保存" in error


def test_unknown_amount_does_not_exempt_recipe_candidate():
    assert report_store._diet_output_error(_diet("橘皮饭", "未提供"), [ORANGE]) is None
    error = report_store._diet_output_error(_diet("橘皮饭", "未提供"), [])
    assert error and "未提供" in error and "候选" in error
    assert report_store._diet_output_error(_diet("一般饮食原则", "未提供"), []) is None
