"""食疗候选 ID、同源描述、选择校验与确定性组装。"""
from __future__ import annotations

import hashlib

from src.constitution_assessment import CONSTITUTIONS

ALLOWED_KINDS = {"日常食材", "药食同源药材", "食养原则"}
AMOUNT_PREFIXES = ("主要材料：", "材料与制法：", "用法用量：", "用法用量与禁忌：")


def candidate_id(ref):
    parts = [str(ref.get("category", "")), str(ref.get("domain", "")),
             str(ref.get("file", "")), str(ref.get("line", "")),
             str(ref.get("excerpt", ""))]
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _field(parts, prefix):
    values = [part[len(prefix):].strip() for part in parts if part.startswith(prefix)]
    return values[0] if len(values) == 1 else ""


def describe_candidate(ref):
    if not isinstance(ref, dict):
        return None
    category = ref.get("category", "")
    file_name = str(ref.get("file", "")).replace("\\", "/").strip()
    line = ref.get("line")
    if category != "diet" and not (not category and file_name.startswith("diet-lifestyle/")):
        return None
    if not file_name or not isinstance(line, int) or isinstance(line, bool) or line < 1:
        return None
    excerpt = str(ref.get("excerpt", ""))
    if not excerpt.startswith("食疗资料｜"):
        return None
    parts = excerpt.split("｜")
    if len(parts) < 3 or not parts[1].strip():
        return None
    source_values = [part.split("：", 1)[1].strip() for part in parts
                     if part.startswith("出处：") and "：" in part]
    if len(source_values) != 1 or not source_values[0]:
        return None
    full_name = parts[1].strip()
    short_name = full_name.replace(":", "：").rsplit("：", 1)[-1].strip()
    kind_values = [part.split("：", 1)[1].strip() for part in parts
                   if part.startswith("条目类型：") and "：" in part]
    kind = kind_values[0] if len(kind_values) == 1 and kind_values[0] in ALLOWED_KINDS else None
    constitution = full_name.replace(":", "：").split("：", 1)[0].strip()
    if constitution not in CONSTITUTIONS:
        constitution = ""
    boundary = _field(parts, "项目边界：")
    amount_text = "｜".join(part for part in parts if part.startswith(AMOUNT_PREFIXES))
    method = _field(parts, "制作方法：")
    usage = _field(parts, "用法：")
    purpose = (_field(parts, "来源所述功效：") or _field(parts, "功效：")
               or "资料未载明")
    principle = _field(parts, "原则：") or _field(parts, "忠实摘要：")
    domain = str(ref.get("domain", ""))
    complete = bool(principle) if kind == "食养原则" else bool(method and usage)
    selectable = bool(kind and boundary and constitution and domain == "diet" and complete)
    return {
        "id": candidate_id(ref), "category": category or "diet", "domain": domain,
        "file": file_name, "line": line, "excerpt": excerpt,
        "full_name": full_name, "short_name": short_name, "kind": kind,
        "selectable": selectable, "amount_text": amount_text,
        "source": f"{file_name}:{line}", "constitution": constitution,
        "boundary": boundary, "nature": _field(parts, "性味：") or "资料未载明",
        "method": method, "usage": usage, "purpose": purpose,
        "principle": principle}


def build_candidate_inventory(refs):
    result = []
    for ref in refs or []:
        item = describe_candidate(ref)
        if item is not None:
            result.append(item)
    return result


MED_WARNING = "含药材，请结合体质和用药情况适量食用；如有不适，请停止食用并咨询医师"


def _degraded(status):
    notices = {
        "candidate_only": "本次未生成具体食疗建议；候选资料仅供人工复核。",
        "unavailable": "食疗资料不可用，本次不显示具体食疗建议或候选。"}
    return {"diet_advice": {"daily_foods": [], "med_foods": [], "avoid": []},
            "status": status, "notice": notices[status], "selected_ids": []}


def candidate_to_advice(item):
    if not isinstance(item, dict) or not item.get("selectable"):
        raise ValueError("不完整候选不能自动采用")
    note = item["boundary"]
    if item["kind"] == "药食同源药材":
        note = note + "；" + MED_WARNING
    output = {
        "name": item["full_name"], "nature": item["nature"],
        "purpose": item["purpose"], "method": item["method"],
        "usage": item["usage"], "principle": item["principle"],
        "amount": ("不适用" if item["kind"] == "食养原则"
                   else item["amount_text"] or "未提供"),
        "note": note, "constitution": item["constitution"],
        "source": item["source"], "full_name": item["full_name"],
        "short_name": item["short_name"], "kind": item["kind"],
        "boundary": item["boundary"],
        "safety_note": MED_WARNING if item["kind"] == "药食同源药材" else "",
    }
    group = "med_foods" if item["kind"] == "药食同源药材" else "daily_foods"
    return group, output


def assemble_automatic_diet(inventory, eligible):
    eligible = set(eligible or ())
    selected = [item for item in inventory
                if item["selectable"] and item["constitution"] in eligible]
    result = {"daily_foods": [], "med_foods": [], "avoid": []}
    selected_ids = []
    for item in selected:
        group, output = candidate_to_advice(item)
        result[group].append(output)
        selected_ids.append(item["id"])
    selected_keys = {item["id"] for item in selected}
    candidates = [item for item in inventory
                  if item["constitution"] in eligible and item["id"] not in selected_keys]
    return {"diet_advice": result, "selected_ids": selected_ids,
            "candidates": candidates}


def assemble_controlled_diet(selection, inventory, eligible, diet_available):
    if not diet_available:
        return _degraded("unavailable")
    if selection is None:
        selection = []
    if not isinstance(selection, list) or len(selection) > 3 \
            or any(not isinstance(value, str) for value in selection) \
            or len(set(selection)) != len(selection):
        return _degraded("candidate_only")
    if not selection:
        return _degraded("candidate_only")
    by_id = {item["id"]: item for item in inventory}
    if any(value not in by_id for value in selection):
        return _degraded("candidate_only")
    chosen = [by_id[value] for value in selection]
    eligible = set(eligible or ())
    if any(not item["selectable"] or item["constitution"] not in eligible
           for item in chosen):
        return _degraded("candidate_only")
    result = {"daily_foods": [], "med_foods": [], "avoid": []}
    for item in chosen:
        group, output = candidate_to_advice(item)
        result[group].append(output)
    return {"diet_advice": result, "status": "generated",
            "notice": "具体食疗条目由系统按所选候选原文组装，不构成个体化处方。",
            "selected_ids": list(selection)}
