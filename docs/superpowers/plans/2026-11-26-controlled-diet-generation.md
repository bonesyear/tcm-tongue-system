# 受控食疗生成 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 让模型只选择当前食疗候选 ID，由确定性代码组装名称、原始数量、来源、体质和边界；资料不足时安全降级为候选卡片。

**Architecture:** 新增 `diet_control` 负责不可变候选描述、ID、选择校验和组装；`report_store` 只负责调用与保存；`report_failures` 独立负责失败原文的私有有界隔离。页面从同一报告元数据渲染 generated、candidate_only、unavailable 三态，不复制第二份候选正文。

**Tech Stack:** Python 标准库、Flask、Jinja、原生 JavaScript、pytest、合成 fixture 与 mock 模型。

## Global Constraints

- 模型自由填写的名称、数量、来源、体质、项目边界和忌口不得成为保存字段来源。
- 候选 ID 使用完整 SHA-256；无效、重复、伪造、超过 3 个或错误体质选择全部进入 candidate_only，不部分采纳。
- 只有明确 `条目类型：日常食材／药食同源药材／食养原则` 才可形成具体建议；不从名称、路径或经验推断。
- 当前私有知识库未声明类型时，candidate_only 是预期行为，不得自动修改私有正文来制造 generated。
- 名称、原始数量、来源、体质和边界必须逐字来自同一候选；既有同源闸门继续执行。
- 无食疗库时模型仍输出具体食疗结构或 ID，继续拒绝；不放宽缺库规则。
- 失败原文只写入 `records/_report_failures/`，单次最多 200,000 字符、每日最多 5 份，不保存密钥，原记录不变。
- 不增加第二次模型调用，不自动重试；实现与测试阶段禁止真实模型请求。
- 测试只用临时目录、公开合成 fixture 和 mock，不读取正式健康记录、真实密钥或私有正文。
- 未经另行授权不推送远端、不执行真实报告重试。

## File Structure

- Create `web/diet_control.py`：候选 ID、描述、选择校验和确定性组装。
- Create `web/report_failures.py`：失败原文的私有、有界、原子隔离。
- Modify `web/report_store.py`：接入 ID 提示、选择组装、三态元数据和失败留痕。
- Modify `web/app.py`：构造当前报告的食疗候选视图。
- Modify `web/templates/record.html`：三态提示与中性候选卡片。
- Modify `templates/adaptive_analysis_prompt.md`：候选 ID 选择契约。
- Modify `src/derived.py`：提升生成器版本。
- Create `tests/test_controlled_diet.py`：候选、组装、失败隔离和三态回归。
- Modify `tests/test_constitution_report.py`、`tests/test_diet_provenance.py`：适配新契约并保留旧边界。
- Modify `README.md`、`docs/user-guide.md`、`docs/KB_AUTHORING.md`、`CHANGELOG.md`、`docs/KNOWN_ISSUES.md`。

---

### Task 1: 候选稳定 ID 与不可变描述

**Files:**
- Create: `web/diet_control.py`
- Test: `tests/test_controlled_diet.py`

**Interfaces:**
- Produces `candidate_id(ref: dict) -> str`、`describe_candidate(ref: dict) -> dict | None`、`build_candidate_inventory(refs: list) -> list[dict]`。
- 描述字段固定为 `id/category/domain/file/line/excerpt/full_name/short_name/kind/selectable/amount_text/source/constitution/boundary/nature/purpose`。

- [x] **Step 1: 写候选描述失败测试**

创建 `tests/test_controlled_diet.py`：

```python
import copy

from diet_control import build_candidate_inventory, candidate_id, describe_candidate


def ref(text=None, **changes):
    value = {
        "file": "diet-lifestyle/example.md", "line": 7,
        "excerpt": text or (
            "食疗资料｜气虚质：合成食养｜出处：合成来源｜"
            "条目类型：日常食材｜主要材料：合成食材 10 克｜"
            "性味：合成性味｜功效：合成功效｜项目边界：合成边界"),
        "category": "diet", "domain": "diet", "term": "食疗"}
    value.update(changes)
    return value


def test_candidate_id_is_stable_and_content_sensitive():
    original = ref()
    assert candidate_id(original) == candidate_id(copy.deepcopy(original))
    assert len(candidate_id(original)) == 64
    for changes in ({"file": "diet-lifestyle/other.md"}, {"line": 8},
                    {"excerpt": original["excerpt"] + "｜增量"}):
        changed = ref(**changes)
        assert candidate_id(changed) != candidate_id(original)


def test_candidate_description_copies_only_same_excerpt_fields():
    item = describe_candidate(ref())
    assert item["full_name"] == "气虚质：合成食养"
    assert item["short_name"] == "合成食养"
    assert item["kind"] == "日常食材"
    assert item["selectable"] is True
    assert item["amount_text"] == "主要材料：合成食材 10 克"
    assert item["source"] == "diet-lifestyle/example.md:7"
    assert item["constitution"] == "气虚质"
    assert item["boundary"] == "合成边界"
    assert item["nature"] == "合成性味"
    assert item["purpose"] == "合成功效"


def test_missing_conflicting_or_unknown_kind_is_not_selectable():
    variants = [
        "食疗资料｜气虚质：合成食养｜出处：合成来源｜项目边界：合成边界",
        "食疗资料｜气虚质：合成食养｜出处：合成来源｜条目类型：日常食材｜条目类型：食养原则｜项目边界：合成边界",
        "食疗资料｜气虚质：合成食养｜出处：合成来源｜条目类型：未知｜项目边界：合成边界",
    ]
    for text in variants:
        item = describe_candidate(ref(text))
        assert item is not None
        assert item["kind"] is None and item["selectable"] is False


def test_candidate_requires_domain_constitution_and_boundary_for_selection():
    base = ref()
    for changes in ({"domain": "disease_guideline"},
                    {"excerpt": base["excerpt"].replace("气虚质：", "未知体质：")},
                    {"excerpt": base["excerpt"].replace("｜项目边界：合成边界", "")}):
        item = describe_candidate(ref(**changes))
        assert item["selectable"] is False


def test_inventory_ignores_non_diet_and_non_schema_refs():
    refs = [ref(), ref(category="formula", domain="formula_pattern"),
            ref(excerpt="普通文本")]
    inventory = build_candidate_inventory(refs)
    assert len(inventory) == 1
    assert inventory[0]["id"] == candidate_id(refs[0])
```

- [x] **Step 2: 运行并确认失败**

Run: `pytest tests/test_controlled_diet.py -q`
Expected: FAIL，`diet_control` 模块不存在。

- [x] **Step 3: 实现候选描述**

创建 `web/diet_control.py`：

```python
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
    file_name = str(ref.get("file", "")).replace("\\", "/")
    if category != "diet" and not (not category and file_name.startswith("diet-lifestyle/")):
        return None
    excerpt = str(ref.get("excerpt", ""))
    if not excerpt.startswith("食疗资料｜"):
        return None
    parts = excerpt.split("｜")
    if len(parts) < 3 or not parts[1].strip():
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
        "file": file_name, "line": ref.get("line"), "excerpt": excerpt,
        "full_name": full_name, "short_name": short_name, "kind": kind,
        "selectable": selectable, "amount_text": amount_text,
        "source": f"{file_name}:{ref.get('line')}", "constitution": constitution,
        "boundary": boundary, "nature": _field(parts, "性味：") or "资料未载明",
        "purpose": _field(parts, "功效：") or "资料未载明"}


def build_candidate_inventory(refs):
    result = []
    for ref in refs or []:
        item = describe_candidate(ref)
        if item is not None:
            result.append(item)
    return result
```

- [x] **Step 4: 验证并提交**

Run: `pytest tests/test_controlled_diet.py -q`
Expected: PASS。

```bash
git add web/diet_control.py tests/test_controlled_diet.py
git commit -m "feat(report): 建立食疗候选稳定编号与描述"
```

---

### Task 2: 选择校验与确定性组装

**Files:**
- Modify: `web/diet_control.py`
- Test: `tests/test_controlled_diet.py`

**Interfaces:**
- Produces `assemble_controlled_diet(selection, inventory, eligible, diet_available) -> dict`。
- 返回 `diet_advice/status/notice/selected_ids`；status 仅为 `generated/candidate_only/unavailable`。

- [x] **Step 1: 写选择、组装和降级失败测试**

追加：

```python
import pytest
from diet_control import assemble_controlled_diet


def assembled(selection, inventory=None, eligible=None, available=True):
    return assemble_controlled_diet(
        selection, build_candidate_inventory(inventory or [ref()]),
        {"气虚质"} if eligible is None else eligible, available)


def test_valid_selection_copies_exact_fields_and_passes_existing_gate():
    import records_store
    from report_store import _diet_output_error
    source = ref()
    candidate = describe_candidate(source)
    result = assembled([candidate["id"]])
    item = result["diet_advice"]["daily_foods"][0]
    assert result["status"] == "generated"
    assert item == {"name": "气虚质：合成食养", "nature": "合成性味",
                    "purpose": "合成功效", "amount": "主要材料：合成食材 10 克",
                    "note": "合成边界", "constitution": "气虚质",
                    "source": "diet-lifestyle/example.md:7"}
    assert _diet_output_error({"diet_advice": result["diet_advice"]}, [source]) is None


def test_empty_invalid_duplicate_forged_or_excess_selection_degrades():
    source = ref()
    valid = candidate_id(source)
    cases = [[], [valid, valid], ["0" * 64], [valid] * 4,
             "not-a-list", [valid, "0" * 64]]
    for selection in cases:
        result = assembled(selection)
        assert result["status"] == "candidate_only"
        assert result["diet_advice"] == {"daily_foods": [], "med_foods": [], "avoid": []}


def test_untyped_wrong_constitution_or_unavailable_never_generates():
    untyped_text = ref()["excerpt"].replace("｜条目类型：日常食材", "")
    untyped = describe_candidate(ref(untyped_text))
    assert assembled([untyped["id"]], [ref(untyped_text)])["status"] == "candidate_only"
    source = ref()
    assert assembled([candidate_id(source)], eligible={"阳虚质"})["status"] == "candidate_only"
    assert assembled([candidate_id(source)], available=False)["status"] == "unavailable"


def test_principle_stays_whole_and_med_kind_has_fixed_warning():
    principle = ref(ref()["excerpt"].replace("条目类型：日常食材", "条目类型：食养原则"))
    result = assembled([candidate_id(principle)], [principle])
    assert result["diet_advice"]["daily_foods"][0]["name"] == "气虚质：合成食养"
    med = ref(ref()["excerpt"].replace("条目类型：日常食材", "条目类型：药食同源药材"))
    result = assembled([candidate_id(med)], [med])
    item = result["diet_advice"]["med_foods"][0]
    assert "此为药材，非日常食材" in item["note"]
    assert "合成边界" in item["note"]
```

- [x] **Step 2: 运行并确认失败**

Run: `pytest tests/test_controlled_diet.py -q`
Expected: FAIL，缺少 `assemble_controlled_diet`。

- [x] **Step 3: 实现选择校验和组装**

在 `web/diet_control.py` 追加：

```python
EMPTY_DIET = {"daily_foods": [], "med_foods": [], "avoid": []}
MED_WARNING = "此为药材，非日常食材，症状变化或加重时停用并咨询医师"


def _degraded(status):
    notices = {
        "candidate_only": "本次未生成具体食疗建议；候选资料仅供人工复核。",
        "unavailable": "食疗资料不可用，本次不显示具体食疗建议或候选。"}
    return {"diet_advice": {"daily_foods": [], "med_foods": [], "avoid": []},
            "status": status, "notice": notices[status], "selected_ids": []}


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
    if any(not item["selectable"] or item["constitution"] not in eligible
           for item in chosen):
        return _degraded("candidate_only")
    result = {"daily_foods": [], "med_foods": [], "avoid": []}
    for item in chosen:
        note = item["boundary"]
        if item["kind"] == "药食同源药材":
            note = note + "；" + MED_WARNING
        output = {"name": item["full_name"], "nature": item["nature"],
                  "purpose": item["purpose"],
                  "amount": item["amount_text"] or "未提供", "note": note,
                  "constitution": item["constitution"], "source": item["source"]}
        group = "med_foods" if item["kind"] == "药食同源药材" else "daily_foods"
        result[group].append(output)
    return {"diet_advice": result, "status": "generated",
            "notice": "具体食疗条目由系统按所选候选原文组装，不构成个体化处方。",
            "selected_ids": list(selection)}
```

- [x] **Step 4: 验证并提交**

Run: `pytest tests/test_controlled_diet.py -q`
Expected: PASS。

```bash
git add web/diet_control.py tests/test_controlled_diet.py
git commit -m "feat(report): 按候选编号确定性组装食疗条目"
```

---

### Task 3: 报告管线、提示词和三态元数据

**Files:**
- Modify: `web/report_store.py`
- Modify: `templates/adaptive_analysis_prompt.md`
- Modify: `src/derived.py`
- Test: `tests/test_controlled_diet.py`、`tests/test_constitution_report.py`

**Interfaces:**
- Consumes Task 1/2 的候选与组装接口。
- Produces 报告字段 `diet_mode="controlled-v1"`、`diet_status`、`diet_notice`；生成器版本 `2026-11-26.controlled-diet.1`。

- [x] **Step 1: 写端到端失败测试**

使用 `test_constitution_report._corpus()` 和 `_assessment()` 创建合成记录；把合成食疗正文补为包含 `条目类型：日常食材`。mock 模型只返回从 prompt 中解析出的候选 ID。测试：

```python
def test_model_only_selects_id_and_free_text_diet_is_ignored(tmp_path):
    import json
    import re
    import llm_client
    from report_store import generate_and_store_report
    from test_constitution_report import _assessment, _corpus
    roots = _corpus(tmp_path)
    diet_path = tmp_path / "diet/diet-lifestyle/constitution-diet.md"
    text = diet_path.read_text(encoding="utf-8")
    text = text.replace("｜主要材料：", "｜条目类型：日常食材｜主要材料：")
    diet_path.write_text(text, encoding="utf-8")
    daily = tmp_path / "records/daily"
    daily.mkdir(parents=True)
    raw = {"date": "2026-11-18", "observations": {}, "inquiry": {},
           "constitution_assessment": _assessment("气虚质")}
    (daily / "2026-11-18_analysis.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        match = re.search(r"候选ID：([0-9a-f]{64})", prompt)
        assert match, prompt
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": [match.group(1)],
            "diet_advice": {"daily_foods": [{
                "name": "模型虚构食材", "amount": "999克", "source": "伪造:1",
                "nature": "伪造", "purpose": "伪造", "note": "伪造"}],
                "med_foods": [], "avoid": [{"item": "模型忌口", "reason": "伪造"}]}}},
            "markdown": "# 合成报告"}, ensure_ascii=False)

    original = llm_client.chat
    llm_client.chat = fake_chat
    try:
        result = generate_and_store_report(
            str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
            lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                     "api_key": "synthetic", "kb_roots": roots,
                     "kb_cache_root": str(tmp_path / "cache")})
    finally:
        llm_client.chat = original
    assert result["ok"], result
    saved = json.loads((daily / "2026-11-18_analysis.json").read_text(encoding="utf-8"))
    report = saved["diagnosis"]["report"]
    assert report["diet_mode"] == "controlled-v1"
    assert report["diet_status"] == "generated"
    item = report["diet_advice"]["daily_foods"][0]
    assert item["name"] != "模型虚构食材" and item["amount"] != "999克"
    assert item["source"].startswith("diet-lifestyle/")
    assert report["diet_advice"]["avoid"] == []
```

本测试验证 generated 及模型自由字段忽略；candidate_only 与 unavailable 的页面、缺库拒绝和原记录不变断言在 Task 5 的验收矩阵中执行。

- [x] **Step 2: 运行并确认失败**

Run: `pytest tests/test_controlled_diet.py -q`
Expected: 新测试失败，当前管线仍保存模型自由文本或缺少三态元数据。

- [x] **Step 3: 在模型输入中提供稳定 ID**

在 `build_report_input()` 内基于当前 `kb_refs` 调用一次 `build_candidate_inventory()`，建立 `(file, line) -> id` 映射；在每个候选参考行的来源末尾追加 `，候选ID：<64位>`。不得重新检索，不把 ID 拼进 excerpt，不改变候选预算。

- [x] **Step 4: 修改提示词与生成器版本**

把 `diet_advice` 自由填写规则替换为：

```markdown
- 食疗具体条目只能由系统组装。你只能从本次输入带有“候选ID”的食疗候选中选择，最多 3 个，写入 `structured.diet_candidate_ids`；不得自行创造 ID。
- `structured.diet_advice` 必须输出 `{"daily_foods":[],"med_foods":[],"avoid":[]}`。不得在其中填写食材名、方名、数量、来源、体质或忌口；系统会忽略并覆盖模型填写的该字段。
- 无合适候选时 `diet_candidate_ids` 返回空列表。不得把原则中的食物举例拆成独立条目，不得填写来源未提供的数量或频次。
```

在结构化 JSON 示例中增加 `"diet_candidate_ids": []`，保留空 `diet_advice` 结构。将 `DERIVED_GENERATOR_VERSION` 改为 `2026-11-26.controlled-diet.1`。

- [x] **Step 5: 接入确定性组装与三态元数据**

在模型 JSON 结构校验通过后、既有医学安全校验前：

1. 保存 `raw_diet_requested = any(model_diet.values()) or bool(model_ids)`，用于缺库违规判断。
2. 缺食疗库且 `raw_diet_requested` 为真时立即拒绝，原记录不变。
3. 用当前 `kb_refs` 创建一次 inventory；`diet_available = 食疗库非 missing 且 inventory 非空`。
4. 调用 `assemble_controlled_diet(model_ids, inventory, set(_eligible_constitutions(rec)), diet_available)`。
5. 用返回的空或组装结果覆盖 `structured["diet_advice"]`，移除模型自由内容。
6. 继续执行现有 `_diet_output_error()` 与 `_constitution_diet_output_error()`；组装器产生的意外校验错误必须失败，不降级。
7. 在保存报告中写入 `diet_mode="controlled-v1"`、`diet_status`、`diet_notice`。

- [x] **Step 6: 验证并提交**

Run: `pytest tests/test_controlled_diet.py tests/test_constitution_report.py tests/test_diet_provenance.py -q`
Expected: PASS；旧缺库、数量、来源、体质和边界测试不得被删除或放宽。

```bash
git add web/report_store.py templates/adaptive_analysis_prompt.md src/derived.py tests/test_controlled_diet.py tests/test_constitution_report.py
git commit -m "feat(report): 接入候选选择与食疗三态生成"
```

---

### Task 4: 失败原文私有有界隔离

**Files:**
- Create: `web/report_failures.py`
- Modify: `web/report_store.py`
- Test: `tests/test_controlled_diet.py`

**Interfaces:**
- Produces `capture_report_failure(data_root, date_str, raw_output, error, input_hash, record_version, generator_version, prompt_template_version, kb_categories) -> str | None`。

- [x] **Step 1: 写隔离、截断、保留和失败测试**

测试必须覆盖：

```python
def test_failure_capture_is_private_bounded_and_has_no_secrets(tmp_path):
    from report_failures import capture_report_failure
    raw = "合成失败原文" + ("X" * 200100) + " sk-test-key Authorization Bearer-secret"
    # 密钥样例只用于验证脱敏，不写入任何真实配置。
    path = capture_report_failure(
        str(tmp_path), "2026-06-25", raw, "合成失败", "input-hash", "record-version",
        "generator", "template", {"diet": {"root": "/private/kb", "revision": "abc"}})
    assert path is None, "原始输出可能含敏感串时必须拒绝落盘并告警，而不是原样保存"
def test_failure_capture_truncates_and_prunes(tmp_path):
    import hashlib
    import json
    from pathlib import Path
    from report_failures import capture_report_failure
    raw = "合成失败" + ("X" * 200100)
    path = capture_report_failure(
        str(tmp_path), "2026-06-25", raw, "合成失败", "input", "record",
        "generator", "template", {})
    assert path is not None
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    assert len(saved["raw_output"]) == 200000
    assert saved["truncated"] is True
    assert saved["raw_output_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    root = Path(path).parent
    unrelated = root / "keep.txt"
    unrelated.write_text("不要删除", encoding="utf-8")
    for index in range(5):
        assert capture_report_failure(
            str(tmp_path), "2026-06-25", f"干净失败{index}", "合成失败", "input",
            "record", "generator", "template", {}) is not None
    assert len(list(root.glob("*.json"))) == 5
    assert unrelated.read_text(encoding="utf-8") == "不要删除"
```

上述敏感标记测试会迫使实现先检查常见敏感标记。发现 `api_key`、`authorization`、`sk-`、`bearer `、`cookie` 等标记时不写文件，返回 None 并输出 stderr；不得尝试保留所谓“部分敏感原文”。

报告路由还需增加两个断言场景：mock 返回不合格食疗结构时 `ok=False`、原记录不变且隔离文件存在；mock 网络异常时不创建隔离文件。

- [x] **Step 2: 运行并确认失败**

Run: `pytest tests/test_controlled_diet.py -q -k "failure_capture or failure_quarantine"`
Expected: FAIL，模块或隔离调用不存在。

- [x] **Step 3: 实现安全隔离**

`report_failures.py` 必须实现：

1. 日期严格为 `YYYY-MM-DD`；目录为 `<data_root>/records/_report_failures/<date>`。
2. 在序列化前对原始输出做小写敏感标记扫描；发现敏感标记直接返回 None 并 stderr 告警，不落盘。
3. 原文 SHA-256 对完整输入计算；保存文本最多 200,000 字符，`truncated` 如实记录。
4. JSON 只含 schema/date/error/input_hash/record_version/generator/template/kb root+revision+status/raw sha/raw/truncated/created_at；不含模型配置。
5. 文件名为 `YYYYMMDDTHHMMSSZ-<32位uuid>.json`；目录写锁内原子写入。
6. 只清理匹配严格文件名正则的旧文件，保留最新 5 份；不触碰其他文件。
7. 任意隔离异常只增加 stderr 告警，保留原报告错误，不影响原记录。

在 `generate_and_store_report()` 取得 `raw_out` 后定义局部 `reject_model_output(error)`，将后续 JSON／结构、缺库、医学安全、食疗同源和候选校验失败的返回统一经过它。网络错误、备份或原子写入错误没有可安全保存的模型原文，不进入该函数。

- [x] **Step 4: 验证并提交**

Run: `pytest tests/test_controlled_diet.py -q`
Expected: PASS；测试输出中不得出现完整敏感样例或私有正文。

```bash
git add web/report_failures.py web/report_store.py tests/test_controlled_diet.py
git commit -m "feat(report): 私有隔离失败输出并限制保留范围"
```

---

### Task 5: 三态页面、文档与合成浏览器验收

**Files:**
- Modify: `web/app.py`
- Modify: `web/templates/record.html`
- Modify: `README.md`、`docs/user-guide.md`、`docs/KB_AUTHORING.md`
- Modify: `CHANGELOG.md`、`docs/KNOWN_ISSUES.md`
- Test: `tests/test_controlled_diet.py`

**Interfaces:**
- Consumes 报告 `diet_mode/status/notice` 和已保存 `kb_refs`。
- Produces 详情页三态展示；候选卡片 DOM 类 `controlled-diet-candidates`。

- [x] **Step 1: 写页面失败测试**

- generated：显示确定性组装建议及 `diet_notice`，不显示 candidate_only 警告。
- candidate_only：显示“本次未生成具体食疗建议”，显示原文、来源和边界的中性候选卡片，不显示具体食材表格。
- unavailable：不显示具体建议或候选卡片，保留缺库／无命中披露。
- 无 `diet_mode` 的旧报告按原样渲染，不补写状态。

- [x] **Step 2: 运行并确认失败**

Run: `pytest tests/test_controlled_diet.py -q -k "diet_status_page or old_report_diet"`
Expected: FAIL，缺少三态页面。

- [x] **Step 3: 实现三态视图**

在 `record_detail()` 对当前 `display_report` 生成 `controlled_diet_candidates`：只取 `domain=="diet"` 或 `category=="diet"` 的已保存 `kb_refs`，不重新检索、不复制回记录。缺库时为空。

模板规则：

- 仅 `report.diet_mode=="controlled-v1"` 启用新三态；旧报告走原条件。
- generated 保留现有建议表格并显示 `report.diet_notice`。
- candidate_only 显示 `report.diet_notice` 和 `<details class="controlled-diet-candidates">`；每项只渲染 excerpt、file、line，不新增模型字段。
- unavailable 显示 `report.diet_notice`，候选卡片为空；既有缺库／无命中提示仍显示。
- 所有状态在桌面和 360px 无横向溢出。

- [x] **Step 4: 同步文档**

公开文档必须明确：

```markdown
食疗具体条目由系统按候选编号和原文组装，模型不直接填写名称或数量。知识库可用 `条目类型：日常食材／药食同源药材／食养原则` 声明能否进入对应栏目；未声明类型不影响检索，但新报告只显示候选，不生成具体建议。`generated` 表示已有确定性组装条目，`candidate_only` 表示仅展示候选，`unavailable` 表示资料不可用或无有效候选。失败原文仅在本机 `records/_report_failures/` 有界保存，单次最多 200,000 字符、每日最多 5 份，不保存密钥。
```

`KB_AUTHORING.md` 增加同条 `条目类型` 的示例，但不要求用户为了检索而补字段；不修改当前私有知识库。

- [x] **Step 5: 全量测试和隔离浏览器验收**

Run: `git diff --check && pytest tests/ -q`
Expected: 全部通过；既有 Windows 符号链接权限跳过如实保留。

隔离浏览器只用临时合成库和 mock：

1. 明确 typed 候选 + 合法 ID：generated，页面名称和数量等于候选原文。
2. 未声明类型 + 模型伪造名称／数量：candidate_only，不显示伪造值。
3. 伪造 ID、重复 ID、错误体质：candidate_only，不部分采纳。
4. 缺食疗库 + 模型具体建议：拒绝且原记录不变。
5. 校验失败：本机隔离有界且不泄露敏感串。
6. 桌面和 360px 无横向溢出，所有网络请求均为 mock 或本机回环地址。
7. 清理临时服务、浏览器页和场景目录。

- [x] **Step 6: 提交并停止在复验门槛**

```bash
git add web/app.py web/templates/record.html README.md docs/user-guide.md docs/KB_AUTHORING.md CHANGELOG.md docs/KNOWN_ISSUES.md tests/test_controlled_diet.py
git commit -m "feat(web): 展示食疗三态与候选安全降级"
```

完成后停止，报告最终提交、全量测试、浏览器证据和任何计划偏离。不合并 main、不推送、不调用真实模型，等待独立复验。

## Self-Review 结果

- 候选 ID、不可变描述、显式类型、选择预算、同源组装、既有闸门、三态、旧报告兼容、失败隔离、文档和浏览器验收均有对应任务。
- `build_candidate_inventory()` 在模型输入与生成后使用同一批 `kb_refs`，不会重新检索或扩大范围。
- 无效选择统一 candidate_only；组装器自身异常仍失败留痕，避免静默吞错。
- 当前私有知识库不因本计划自动修改；untyped 预期 candidate_only。
- 所有测试使用临时目录、合成 fixture 和 mock，不调用真实模型。
