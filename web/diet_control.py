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
    domain = str(ref.get("domain", ""))
    selectable = bool(kind and boundary and constitution and domain == "diet")
    return {
        "id": candidate_id(ref), "category": category or "diet", "domain": domain,
        "file": file_name, "line": line, "excerpt": excerpt,
        "full_name": full_name, "short_name": short_name, "kind": kind,
        "selectable": selectable, "amount_text": amount_text,
        "source": f"{file_name}:{line}", "constitution": constitution,
        "boundary": boundary, "nature": _field(parts, "性味：") or "资料未载明",
        "purpose": _field(parts, "功效：") or "资料未载明"}


def build_candidate_inventory(refs):
    result = []
    for ref in refs or []:
        item = describe_candidate(ref)
        if item is not None:
            result.append(item)
    return result
