"""由当前有效国标体质评估实时构造只读饮食视图。"""
import sys

import kb_evidence
from constitution_store import assessment_view
from diet_control import assemble_automatic_diet, build_candidate_inventory
from report_store import _eligible_constitutions
from src.retrieval import KB_CATEGORY_DEFS

DIET_RESULT_LABELS = {
    "是": "符合该体质特征", "基本是": "大体符合", "倾向是": "有该体质倾向",
    "否": "暂不符合", "unknown": "信息不足，暂不判断",
}


def diet_result_label(value):
    return DIET_RESULT_LABELS.get(value, "判定状态需复核")


def _result(status, notice=""):
    return {"status": status, "notice": notice, "groups": [], "candidates": []}


def build_diet_view(rec, kb_categories, cache_root, retrieve_refs=None):
    constitution = kb_categories.get("constitution", {})
    if constitution.get("status") != "ready":
        return _result("hidden")
    assessment_view_data = assessment_view(rec.raw)
    assessment_status = assessment_view_data["status"]
    if assessment_status == "unassessed":
        return _result("unassessed", "完成国标体质评估后生成饮食建议")
    if assessment_status == "skipped":
        return _result("skipped", "用户选择整体跳过，本次不生成饮食建议")
    if assessment_status != "completed":
        return _result("invalid", "评估已过期或不可用：" + "；".join(
            assessment_view_data["reasons"]))
    diet = kb_categories.get("diet", {})
    if diet.get("status") != "ready":
        return _result("missing_diet", "缺少食疗知识库，饮食建议不可显示")
    eligible = _eligible_constitutions(rec)
    if not eligible:
        return _result("no_eligible", "本次没有达到自动食养入口的体质结果")
    active_roots = {category: info.get("root")
                    for category, info in kb_categories.items()
                    if category in KB_CATEGORY_DEFS and info.get("status") == "ready"}
    try:
        if retrieve_refs is None:
            refs = kb_evidence.retrieve_record_evidence(
                rec, active_roots, purpose="diet", cache_root=cache_root,
                eligible_constitutions=eligible)
        else:
            refs = retrieve_refs(
                rec, active_roots,
                anchor_terms=[f"食疗资料｜{name}：" for name in eligible],
                cache_root=cache_root, domain="diet", max_hits=2 * len(eligible))
        inventory = build_candidate_inventory(refs)
        assembled = assemble_automatic_diet(inventory, set(eligible))
    except Exception as error:
        print(f"[web][diet-view][warn] 食疗视图生成失败（{error!r}）", file=sys.stderr)
        return _result("error", "食疗资料检索或组装失败，本次不显示具体饮食建议")
    results = assessment_view_data["assessment"]["evaluation"]["results"]
    daily = assembled["diet_advice"]["daily_foods"]
    med = assembled["diet_advice"]["med_foods"]
    groups = []
    for name in eligible:
        principles = [item for item in daily
                      if item["constitution"] == name and item["principle"]]
        recipes = [item for item in daily
                   if item["constitution"] == name and not item["principle"]]
        groups.append({
            "constitution": name,
            "display_score": results[name].get("display_score", "未提供"),
            "result": results[name].get("result", "未提供"),
            "result_raw": results[name].get("result", ""),
            "result_label": diet_result_label(results[name].get("result", "")),
            "principles": principles, "daily_foods": recipes,
            "med_foods": [item for item in med if item["constitution"] == name],
        })
    candidates = assembled["candidates"]
    if assembled["selected_ids"]:
        status, notice = "ready", "具体条目由系统按当前候选原文组装，不构成个体化处方"
    elif candidates:
        status, notice = "candidates_only", "本次未自动采用候选；以下资料仅供人工复核"
    else:
        status, notice = "no_candidates", "当前体质暂无合格食养方案"
    return {"status": status, "notice": notice, "groups": groups,
            "candidates": candidates}
