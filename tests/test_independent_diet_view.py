import copy
import json
from pathlib import Path

import pytest

import llm_client
import records_store
from diet_control import (
    assemble_automatic_diet, build_candidate_inventory)
from diet_view import build_diet_view
from report_store import generate_and_store_report, report_state
from src.retrieval import inspect_kb_categories
from test_constitution_report import _assessment, _corpus
from test_controlled_diet import (
    _generated_diet_report, _render_controlled_diet_page, ref)


def test_automatic_assembly_uses_all_eligible_candidates_without_llm_cap():
    refs = []
    for index in range(4):
        text = ref()["excerpt"].replace("气虚质：合成食养", f"气虚质：合成食养{index}")
        refs.append(ref(text, line=7 + index))
    result = assemble_automatic_diet(build_candidate_inventory(refs), {"气虚质"})
    assert len(result["selected_ids"]) == 4
    assert [item["name"] for item in result["diet_advice"]["daily_foods"]] == [
        f"气虚质：合成食养{index}" for index in range(4)]
    assert result["candidates"] == []


def test_automatic_assembly_separates_incomplete_candidates():
    complete = ref()
    incomplete_text = ref()["excerpt"].replace("｜制作方法：合成制法", "")
    incomplete = ref(incomplete_text, line=8)
    result = assemble_automatic_diet(
        build_candidate_inventory([complete, incomplete]), {"气虚质"})
    assert len(result["selected_ids"]) == 1
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["selectable"] is False


def _categories(diet_status="ready"):
    return {
        "constitution": {"status": "ready", "root": "synthetic-root"},
        "diet": {"status": diet_status,
                 "root": "synthetic-root" if diet_status == "ready" else ""},
        "formula": {"status": "ready", "root": "synthetic-root"},
    }


def test_diet_view_uses_current_assessment_without_llm():
    rec = records_store.DailyRecord({
        "date": "2026-11-30", "observations": {},
        "constitution_assessment": _assessment("气虚质")})
    calls = []

    def fake_refs(record, roots, **kwargs):
        calls.append((record, roots, kwargs))
        return [ref()]

    result = build_diet_view(rec, _categories(), "synthetic-cache", fake_refs)
    assert result["status"] == "ready"
    assert result["groups"][0]["constitution"] == "气虚质"
    assert result["groups"][0]["daily_foods"][0]["name"] == "气虚质：合成食养"
    assert len(calls) == 1
    assert calls[0][2]["domain"] == "diet"
    assert calls[0][2]["max_hits"] == 2


def test_completed_assessment_without_eligible_constitution_is_distinct():
    rec = records_store.DailyRecord({
        "date": "2026-11-30", "observations": {},
        "constitution_assessment": _assessment("气虚质", unknown=True)})
    result = build_diet_view(rec, _categories(), "synthetic-cache",
                             lambda *args, **kwargs: (_ for _ in ()).throw(
                                 AssertionError("无体质入口不得检索")))
    assert result["status"] == "no_eligible"
    assert result["groups"] == []


def test_missing_diet_library_does_not_retrieve():
    rec = records_store.DailyRecord({
        "date": "2026-11-30", "observations": {},
        "constitution_assessment": _assessment("气虚质")})
    result = build_diet_view(rec, _categories("unconfigured"), "synthetic-cache",
                             lambda *args, **kwargs: (_ for _ in ()).throw(
                                 AssertionError("缺食疗库不得检索")))
    assert result["status"] == "missing_diet"


@pytest.mark.parametrize("state", ["unassessed", "skipped", "draft", "invalid", "hidden"])
def test_assessment_gates_do_not_retrieve(state):
    raw = {"date": "2026-11-30", "observations": {}}
    if state != "unassessed":
        raw["constitution_assessment"] = _assessment(
            skipped=state == "skipped", constitution=None if state == "skipped" else "气虚质")
    if state == "draft":
        raw["constitution_assessment"]["status"] = "draft"
    if state == "invalid":
        raw["constitution_assessment"]["input_hash"] = "0" * 64
    categories = _categories()
    if state == "hidden":
        categories["constitution"] = {"status": "unconfigured", "root": ""}
    expected = "invalid" if state == "draft" else state
    result = build_diet_view(
        records_store.DailyRecord(raw), categories, "synthetic-cache",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("当前状态不得检索")))
    assert result["status"] == expected
    assert result["groups"] == []


def test_diet_card_appears_without_llm_report_and_get_does_not_write(tmp_path):
    before = []
    html, path = _render_controlled_diet_page(
        tmp_path, None, assessment=_assessment("气虚质"), before=before)
    assert 'id="constitution-assessment"' in html
    assert 'id="constitution-diet"' in html
    assert html.index('id="constitution-assessment"') < html.index(
        'id="constitution-diet"')
    assert "随国标体质评估生成" in html
    assert "气虚质：气虚质合成食养" in html
    assert before == [path.read_bytes()]


def test_old_report_diet_is_not_rendered_twice(tmp_path):
    html, _ = _render_controlled_diet_page(
        tmp_path, _generated_diet_report(), assessment=_assessment("气虚质"))
    assert html.count('id="constitution-diet"') == 1
    assert "具体食疗条目由系统按所选候选原文组装" not in html
    assert 'class="controlled-diet-notice"' not in html


def _category_config(roots):
    return {
        "TCM_KB_ALLOW_EXTERNAL_KB": "1", "TCM_KB_STRICT_CATEGORIES": "1",
        **{f"TCM_KB_{category.upper()}_ROOT": root
           for category, root in roots.items()},
    }


def _run_external_report(tmp_path, shared=False, diet_advice=None):
    roots = _corpus(tmp_path)
    if shared:
        roots = {category: str(tmp_path / "composite") for category in roots}
        composite = tmp_path / "composite"
        (composite / "diagnostics" / "diagnostic-framework.md").write_text(
            "通用辨证资料\n", encoding="utf-8")
        (composite / "synonym_map.yaml").write_text(
            "占位:\n  - 无对应词\n", encoding="utf-8")
    daily = tmp_path / "records" / "daily"
    daily.mkdir(parents=True)
    path = daily / "2026-11-18_analysis.json"
    path.write_text(json.dumps({
        "date": "2026-11-18", "observations": {}, "inquiry": {},
        "danger_flags": {"triggered": [], "not_triggered": []},
        "constitution_assessment": _assessment("气虚质"),
    }, ensure_ascii=False), encoding="utf-8")
    prompts, system_prompts = [], []

    def fake_chat(user_input, system_prompt, *args, **kwargs):
        prompts.append(user_input)
        system_prompts.append(system_prompt)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "太阴病",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": ["0" * 64],
            "diet_advice": ({"daily_foods": [], "med_foods": [], "avoid": []}
                            if diet_advice is None else diet_advice),
        }, "markdown": "# 合成报告"}, ensure_ascii=False)

    original_chat = llm_client.chat
    llm_client.chat = fake_chat
    try:
        result = generate_and_store_report(
            str(daily), str(tmp_path / "records" / "_backup"), "2026-11-18",
            lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                     "api_key": "synthetic", "kb_roots": roots,
                     "kb_cache_root": str(tmp_path / "cache")})
    finally:
        llm_client.chat = original_chat
    saved = json.loads(path.read_text(encoding="utf-8"))
    return result, saved, prompts, system_prompts, roots


def test_new_report_externalizes_diet_and_discards_model_diet_fields(tmp_path):
    result, saved, prompts, system_prompts, roots = _run_external_report(
        tmp_path, diet_advice={"daily_foods": [{"name": "模型捏造"}],
                               "med_foods": [], "avoid": []})
    assert result["ok"], result
    report = saved["diagnosis"]["report"]
    assert report["diet_external"] is True
    for key in ("diet_advice", "diet_status", "diet_notice"):
        assert key not in report
    assert "候选ID：" not in prompts[0]
    assert "diet_candidate_ids" not in system_prompts[0]


@pytest.mark.parametrize("shared", [False, True])
def test_external_report_ignores_only_diet_changes(tmp_path, shared):
    result, saved, prompts, system_prompts, roots = _run_external_report(
        tmp_path, shared=shared)
    assert result["ok"], result
    rec = records_store.DailyRecord(saved)
    config = _category_config(roots)
    assert report_state(rec, kb_categories=inspect_kb_categories(config))["stale"] is False
    diet_path = Path(roots["diet"]) / "diet-lifestyle" / "constitution-diet.md"
    original = diet_path.read_bytes()
    diet_path.write_text("食疗变化\n", encoding="utf-8")
    assert report_state(rec, kb_categories=inspect_kb_categories(config))["stale"] is False
    diet_path.write_bytes(original)
    assert report_state(rec, kb_categories=inspect_kb_categories(config))["stale"] is False
    formula_path = Path(roots["formula"]) / "formulas" / "formula-system.md"
    formula_path.write_text("方证变化\n", encoding="utf-8")
    assert "知识库目录或内容已变化" in report_state(
        rec, kb_categories=inspect_kb_categories(config))["reasons"]


@pytest.mark.parametrize("relative", ["diagnostics/diagnostic-framework.md", "synonym_map.yaml"])
def test_external_shared_report_still_tracks_general_and_map_changes(tmp_path, relative):
    result, saved, prompts, system_prompts, roots = _run_external_report(tmp_path, shared=True)
    assert result["ok"], result
    rec = records_store.DailyRecord(saved)
    config = _category_config(roots)
    path = Path(roots["constitution"]) / relative
    original = path.read_bytes()
    path.write_bytes(original + b"change\n")
    assert report_state(rec, kb_categories=inspect_kb_categories(config))["stale"] is True
    path.write_bytes(original)
    assert report_state(rec, kb_categories=inspect_kb_categories(config))["stale"] is False


def test_legacy_report_without_scope_revision_keeps_old_stale_behavior(tmp_path):
    result, saved, prompts, system_prompts, roots = _run_external_report(tmp_path)
    assert result["ok"], result
    report = saved["diagnosis"]["report"]
    report.pop("diet_external", None)
    for info in report["kb_categories"].values():
        info.pop("report_revision", None)
    rec = records_store.DailyRecord(saved)
    path = Path(roots["diet"]) / "diet-lifestyle" / "constitution-diet.md"
    path.write_text("旧报告食疗变化\n", encoding="utf-8")
    assert report_state(rec, kb_categories=inspect_kb_categories(
        _category_config(roots)))["stale"] is True


def test_automatic_assembly_requires_principle_body_even_with_recipe_fields():
    text = ref()["excerpt"].replace("条目类型：日常食材", "条目类型：食养原则")
    result = assemble_automatic_diet(build_candidate_inventory([ref(text)]), {"气虚质"})
    assert result["selected_ids"] == []
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["selectable"] is False


def _valid_external_report_and_categories(tmp_path):
    result, saved, prompts, system_prompts, roots = _run_external_report(tmp_path)
    assert result["ok"], result
    current = inspect_kb_categories(_category_config(roots))
    rec = records_store.DailyRecord(saved)
    assert report_state(rec, kb_categories=current)["stale"] is False
    return saved, current


def _assert_invalid_external_fingerprint(saved, current):
    state = report_state(records_store.DailyRecord(saved), kb_categories=current)
    assert state["stale"] is True
    assert "报告知识库指纹无效" in state["reasons"]


@pytest.mark.parametrize("mode", ["missing", "none", "empty", "string", "list"])
def test_external_fingerprint_requires_saved_category_mapping(tmp_path, mode):
    saved, current = _valid_external_report_and_categories(tmp_path)
    report = saved["diagnosis"]["report"]
    if mode == "missing":
        report.pop("kb_categories")
    elif mode == "none":
        report["kb_categories"] = None
    elif mode == "empty":
        report["kb_categories"] = {}
    elif mode == "string":
        report["kb_categories"] = "invalid"
    else:
        report["kb_categories"] = []
    _assert_invalid_external_fingerprint(saved, current)


def test_external_fingerprint_requires_current_category_mapping(tmp_path):
    saved, current = _valid_external_report_and_categories(tmp_path)
    for replacement in ({}, None, "invalid"):
        _assert_invalid_external_fingerprint(saved, replacement)


@pytest.mark.parametrize("category", ["constitution", "formula"])
def test_external_fingerprint_requires_both_saved_and_current_categories(tmp_path, category):
    saved, current = _valid_external_report_and_categories(tmp_path)
    report = saved["diagnosis"]["report"]
    baseline = copy.deepcopy(report["kb_categories"][category])
    report["kb_categories"].pop(category)
    _assert_invalid_external_fingerprint(saved, current)
    report["kb_categories"][category] = baseline
    current.pop(category)
    _assert_invalid_external_fingerprint(saved, current)


@pytest.mark.parametrize("category", ["constitution", "formula"])
def test_external_fingerprint_requires_dict_category_info(tmp_path, category):
    saved, current = _valid_external_report_and_categories(tmp_path)
    report = saved["diagnosis"]["report"]
    baseline = copy.deepcopy(report["kb_categories"][category])
    report["kb_categories"][category] = None
    _assert_invalid_external_fingerprint(saved, current)
    report["kb_categories"][category] = baseline
    current[category] = None
    _assert_invalid_external_fingerprint(saved, current)


@pytest.mark.parametrize("category", ["constitution", "formula"])
def test_external_fingerprint_requires_revision(tmp_path, category):
    saved, current = _valid_external_report_and_categories(tmp_path)
    saved["diagnosis"]["report"]["kb_categories"][category].pop("report_revision")
    _assert_invalid_external_fingerprint(saved, current)


@pytest.mark.parametrize("category", ["constitution", "formula"])
@pytest.mark.parametrize("invalid", [42, "A" * 64, "abc"])
def test_external_fingerprint_rejects_invalid_revision(tmp_path, category, invalid):
    saved, current = _valid_external_report_and_categories(tmp_path)
    saved["diagnosis"]["report"]["kb_categories"][category]["report_revision"] = invalid
    _assert_invalid_external_fingerprint(saved, current)


def test_legacy_empty_categories_keeps_legacy_behavior(tmp_path):
    saved, current = _valid_external_report_and_categories(tmp_path)
    report = saved["diagnosis"]["report"]
    report.pop("diet_external")
    report["kb_categories"] = {}
    assert report_state(records_store.DailyRecord(saved), kb_categories=current) == {
        "stale": False, "reasons": []}
