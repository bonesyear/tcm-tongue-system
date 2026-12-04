# 国标体质评估与饮食建议拆流程 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Do not dispatch subagents; one Agent works in the workspace at a time.

**Goal:** 让饮食建议由当前有效国标体质评估和当前食疗知识库实时、确定性地生成，无需辨证 LLM，并在详情页以独立卡片展示。

**Architecture:** 新增 `web/diet_view.py` 作为只读视图层，复用现有统一检索和 `diet_control.py` 的同源组装。新辨证报告以 `diet_external=True` 标记食疗外置，并用按报告用途过滤的文件指纹避免综合库中的食疗变化误报整份报告过期。

**Tech Stack:** Python 3、Flask、Jinja、vanilla JavaScript、既有本地 CSS、pytest、Waitress；不新增依赖。

## Global Constraints

- 先读 `AGENTS.md`、设计规格 `docs/superpowers/specs/2026-11-30-independent-constitution-diet-design.md` 和当前 `git diff`。
- 当前工作区有前序未提交修复；禁止 `git reset --hard`、`git clean`、`git stash`、覆盖他人修改或重建工作区。
- 只有正式、校验通过的 `completed` 评估可生成饮食建议；平和质接受“是／基本是”，偏颇体质接受“是／倾向是”。
- 饮食视图不调用 LLM，不写健康记录、不创建备份、不写失败隔离；既有评估保存流程不变。
- 所有当前检索到且 `selectable` 的合格候选按体质全部展示，不让 LLM 选择，不新增医学排序。
- 体质不直接推导六病、方药、剂量、疾病或疗效；既有医学安全和知识库开关不得放宽。
- 新报告保存 `diet_external=True`，不保存旧食疗字段；旧报告 JSON 和 Markdown 不重写。
- 新报告的综合根指纹必须排除食疗及疾病指南文件，同时保留体质、方证和通用候选文件的变化检测。
- 测试只用临时数据、合成库和 mock；不读取或修改真实健康记录，不调用外部模型。
- 页面保持浅色暖纸风格，全部资源本地化；390px 窄屏无页面横向溢出。
- 本任务不提交、不合并、不推送、不重启正式 8600；完成后停止，等待 Kimi Work 复验。

## File Map

- Create `web/diet_view.py`：评估状态、检索、独立饮食视图模型；无写入。
- Modify `web/diet_control.py`：抽出单候选同源展示，新增全合格候选自动组装。
- Modify `web/app.py`：同一配置快照下构造饮食视图，移除报告内旧食疗展示数据。
- Modify `web/templates/record.html`：独立卡片、响应式字段卡片、报告食疗去重。
- Modify `web/static/js/constitution_wizard.js`：完成评估后返回 `#constitution-diet`。
- Modify `web/report_store.py`：新报告食疗外置、模型食疗字段丢弃、类别用途指纹和旧报告兼容。
- Modify `templates/adaptive_analysis_prompt.md`：删除模型食疗选择契约，声明饮食由独立视图负责。
- Create `tests/test_independent_diet_view.py`：自动组装、独立视图、报告外置和页面契约。
- Modify `tests/test_controlled_diet.py`：把旧报告页面场景迁移到独立卡片，保留旧 JSON 兼容和组装器纵深测试。
- Modify `tests/test_constitution_report.py`：合成模型改为新报告契约，保留旧报告函数级回归。
- Modify `tests/test_constitution_wizard.py`：评估完成返回锚点及保存边界。
- Modify `AGENTS.md`、`CHANGELOG.md`、`README.md`、`docs/user-guide.md`、`docs/user-guide.html`：同步独立流程。
- Update `docs/KNOWN_ISSUES.md`：仅当本轮发现实际缺陷时新增条目，不把正常功能变更伪装成缺陷。

---

### Task 1: 复用同源字段并自动组装全部合格候选

**Files:**
- Modify: `web/diet_control.py`
- Create: `tests/test_independent_diet_view.py`

**Interfaces:**
- Consumes: 既有 `describe_candidate(ref) -> dict|None`、`build_candidate_inventory(refs) -> list[dict]`。
- Produces: `candidate_to_advice(item: dict) -> tuple[str, dict]`；`assemble_automatic_diet(inventory: list[dict], eligible: set[str]) -> dict`。

- [ ] **Step 1: 写自动组装失败测试**

在 `tests/test_independent_diet_view.py` 写入：

```python
from diet_control import (
    assemble_automatic_diet, build_candidate_inventory)
from test_controlled_diet import ref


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
```

- [ ] **Step 2: 运行并确认因接口尚不存在而失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py -q`
Expected: collection FAIL，`ImportError: cannot import name assemble_automatic_diet`。

- [ ] **Step 3: 实现单候选展示和自动组装**

在 `web/diet_control.py` 增加：

```python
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
        "source": item["source"],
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
```

把既有 `assemble_controlled_diet()` 中逐条构造 `output` 的重复代码替换为 `group, output = candidate_to_advice(item)` 和 `result[group].append(output)`。既有选择列表最多 3 个的约束保留，仅新自动视图不受该 LLM 选择预算限制。

- [ ] **Step 4: 运行新旧组装回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py tests/test_controlled_diet.py -q`
Expected: 新测试 PASS；旧页面测试若因尚未拆页面而失败，只允许记录为后续 Task 3 的已知 RED，不得改断言行掩盖。

---

### Task 2: 新增只读饮食视图及完整状态机

**Files:**
- Create: `web/diet_view.py`
- Modify: `tests/test_independent_diet_view.py`

**Interfaces:**
- Consumes: Task 1 的 `assemble_automatic_diet()`；`assessment_view()`；`_eligible_constitutions()`；`_kb_references_unified()`。
- Produces: `build_diet_view(rec, kb_categories: dict, cache_root: str, retrieve_refs=None) -> dict`，返回 `status`、`notice`、`groups`、`candidates`。

- [ ] **Step 1: 写有效体质、无入口、缺库和零调用测试**

追加：

```python
import records_store
from diet_view import build_diet_view
from test_constitution_report import _assessment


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
```

另用参数化覆盖：无 `constitution_assessment` 得 `unassessed`；`_assessment(skipped=True)` 得 `skipped`；篡改已完成评估的 `input_hash` 得 `invalid`；体质库非 ready 得 `hidden`。以上路径均不得调用检索替身。

- [ ] **Step 2: 验证失败原因**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py -q`
Expected: FAIL，提示 `No module named diet_view` 或新增断言失败；不得出现真实文件或网络访问。

- [ ] **Step 3: 实现 `web/diet_view.py`**

实现下列完整接口和固定状态优先级；`notice` 使用设计规格中的页面文案：

```python
"""由当前有效国标体质评估实时构造只读饮食视图。"""
import sys

import kb_evidence
from constitution_store import assessment_view
from diet_control import assemble_automatic_diet, build_candidate_inventory
from report_store import _eligible_constitutions
from src.retrieval import KB_CATEGORY_DEFS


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
    anchors = [f"食疗资料｜{name}：" for name in eligible]
    try:
        if retrieve_refs is None:
            retrieve_refs = kb_evidence._kb_references_unified
        refs = retrieve_refs(rec, active_roots, anchor_terms=anchors,
                             cache_root=cache_root, domain="diet",
                             max_hits=2 * len(eligible))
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
```

- [ ] **Step 4: 运行视图和同源回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py tests/test_controlled_diet.py -q`
Expected: 独立视图、组装和未受页面拆改影响的测试 PASS。

---

### Task 3: 详情页独立饮食卡片与 GET 零写入

**Files:**
- Modify: `web/app.py`
- Modify: `web/templates/record.html`
- Modify: `tests/test_independent_diet_view.py`
- Modify: `tests/test_controlled_diet.py`

**Interfaces:**
- Consumes: `build_diet_view(rec, current_categories, kb_cache_root)`。
- Produces: 模板变量 `diet_view`；DOM `#constitution-diet`、`.diet-group`、`.diet-entry-grid`。

- [ ] **Step 1: 写无辨证报告也可显示、位置及零写入测试**

给 `_render_controlled_diet_page()` 增加可选 `before=None`，在 GET 前执行 `before.append(path.read_bytes())`。新增：

```python
from test_controlled_diet import _generated_diet_report, _render_controlled_diet_page


def test_diet_card_appears_without_llm_report_and_get_does_not_write(tmp_path):
    before = []
    html, path = _render_controlled_diet_page(
        tmp_path, None, assessment=_assessment("气虚质"), before=before)
    assert 'id="constitution-assessment"' in html
    assert 'id="constitution-diet"' in html
    assert html.index('id="constitution-assessment"') < html.index(
        'id="constitution-diet"')
    assert "随国标体质评估生成" in html
    assert "气虚质：合成食养" in html
    assert before == [path.read_bytes()]


def test_old_report_diet_is_not_rendered_twice(tmp_path):
    html, _ = _render_controlled_diet_page(
        tmp_path, _generated_diet_report(), assessment=_assessment("气虚质"))
    assert html.count('id="constitution-diet"') == 1
    assert "具体食疗条目由系统按所选候选原文组装" not in html
    assert 'class="controlled-diet-notice"' not in html
```

保留旧报告 JSON 兼容测试：直接读取保存后的旧报告仍含原 `diet_advice`；页面不显示不代表删除记录字段。

- [ ] **Step 2: 运行并确认旧页面失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py -q`
Expected: 新页面测试 FAIL，缺少 `#constitution-diet` 或出现旧报告重复内容。

- [ ] **Step 3: 接入同次配置快照**

在 `app.py` 的 `record_detail()` 中，`current_categories = inspect_kb_categories(kb_cfg)` 之后构造：

```python
from diet_view import build_diet_view
diet_view = build_diet_view(rec, current_categories, kb_cache_root)
```

把 `diet_view=diet_view` 传给 `render_template()`。删除 `diet_score_items` 和 `controlled_diet_candidates` 的计算及模板参数。对用于历史报告展示的 `kb_refs`，过滤 `category == "diet"` 或 `domain == "diet"` 的条目；只改展示副本，不改 `rec.raw`。

- [ ] **Step 4: 实现独立卡片和响应式样式**

在 `#constitution-assessment` 之后、本地速览／辨证报告之前插入：

```html
{% if diet_view.status != "hidden" %}
<div class="card" id="constitution-diet">
  <div class="card-head">
    <h2>饮食建议</h2>
    <span class="tag">随国标体质评估生成 · 本地确定性组装</span>
    {% if diet_view.status in ("unassessed", "invalid") %}
    <span class="spacer"></span>
    <a class="btn btn-subtle btn-sm" href="/wizard?constitution=open&return_date={{ r.date }}">进入评估</a>
    {% endif %}
  </div>
  {% if diet_view.notice %}<div class="alert-note">{{ diet_view.notice }}</div>{% endif %}
  {% for group in diet_view.groups %}
  <section class="diet-group">
    <h3>{{ group.constitution }} <span class="muted">转化分 {{ group.display_score }}% · {{ group.result }}</span></h3>
    {% for item in group.principles %}
    <article class="diet-principle-card">
      <b>{{ item.name }}</b>
      <div class="diet-provenance">{{ item.source }}</div>
      <div class="diet-principle-body"><strong>食养原则：</strong>{{ item.principle }}</div>
      <div class="diet-principle-note"><strong>项目边界：</strong>{{ item.note }}</div>
    </article>
    {% endfor %}
    {% if group.daily_foods %}
    <div class="diet-entry-grid">
      {% for item in group.daily_foods %}
      <article class="diet-entry-card">
        <h4>{{ item.name }}</h4>
        <div class="diet-provenance">{{ item.source }}</div>
        <dl>
          <dt>材料与原始分量</dt><dd>{{ item.amount }}</dd>
          <dt>制作方法</dt><dd>{{ item.method }}</dd>
          <dt>用法</dt><dd>{{ item.usage }}</dd>
          <dt>性味</dt><dd>{{ item.nature }}</dd>
          <dt>来源所述功效</dt><dd>{{ item.purpose }}</dd>
          <dt>项目边界</dt><dd>{{ item.note }}</dd>
        </dl>
      </article>
      {% endfor %}
    </div>
    {% endif %}
    {% for item in group.med_foods %}
    <article class="diet-entry-card diet-med-card">
      <h4>{{ item.name }}</h4>
      <div class="alert-note">此为药材，非日常食材；症状变化或加重时停用并咨询医师</div>
      <dl>
        <dt>材料与原始分量</dt><dd>{{ item.amount }}</dd>
        <dt>制作方法</dt><dd>{{ item.method }}</dd>
        <dt>用法</dt><dd>{{ item.usage }}</dd>
        <dt>来源</dt><dd>{{ item.source }}</dd>
        <dt>项目边界</dt><dd>{{ item.note }}</dd>
      </dl>
    </article>
    {% endfor %}
  </section>
  {% endfor %}
  {% if diet_view.candidates %}
  <details class="controlled-diet-candidates">
    <summary>候选资料（未自动采用）</summary>
    <ol class="kb-list">
      {% for item in diet_view.candidates %}
      <li class="kb-item"><b>{{ item.full_name }}</b><div class="kb-meta">{{ item.source }}</div><p>{{ item.excerpt }}</p></li>
      {% endfor %}
    </ol>
  </details>
  {% endif %}
</div>
{% endif %}
```

新增 CSS：

```css
.diet-group { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); }
.diet-entry-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.diet-entry-card { min-width: 0; padding: 14px; border: 1px solid var(--line-strong); border-radius: 8px; background: var(--card-sunken); }
.diet-entry-card dl { display: grid; grid-template-columns: minmax(7em, auto) minmax(0, 1fr); gap: 7px 12px; }
.diet-entry-card dd { margin: 0; overflow-wrap: anywhere; }
.diet-med-card { border-color: var(--cinnabar); }
@media (max-width: 640px) {
  .diet-entry-grid { grid-template-columns: minmax(0, 1fr); }
  .diet-entry-card dl { grid-template-columns: minmax(0, 1fr); }
}
```

删除报告提要中的旧 `饮食建议` 结构化区、旧 `candidate_only` 候选区、调护区药膳块，以及本地速览中的通用饮食边界块。不得删除报告 Markdown、起居情志、方剂或剂量区域。

- [ ] **Step 5: 运行页面回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py tests/test_controlled_diet.py tests/test_report_navigation.py -q`
Expected: PASS；所有页面场景按独立视图契约更新，旧记录字段兼容断言保留。

---

### Task 4: 完成评估后直接返回饮食建议

**Files:**
- Modify: `web/static/js/constitution_wizard.js`
- Modify: `tests/test_constitution_wizard.py`

**Interfaces:**
- Consumes: 既有 `/wizard/constitution` 的 `complete` 响应和 `returnDate`。
- Produces: 成功返回 `/record/<date>#constitution-diet`，POST 和保存结构不变。

- [ ] **Step 1: 写返回锚点失败测试**

新增静态契约及既有 POST 响应不变测试：

```python
from pathlib import Path


def test_completed_assessment_returns_to_independent_diet():
    source = Path("web/static/js/constitution_wizard.js").read_text(encoding="utf-8")
    assert 'window.location.href = "/record/" + returnDate + "#constitution-diet";' in source
```

同时保留 `complete_assessment_for_record()` 的现有测试，确认响应仍只新增既有 `assessment`、日期和 warnings，记录中没有 `diet_recommendation` 或新饮食快照。

- [ ] **Step 2: 验证旧跳转失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_constitution_wizard.py -q`
Expected: 新增返回锚点测试 FAIL，其余既有测试 PASS。

- [ ] **Step 3: 修改唯一成功跳转**

```javascript
if (data && data.ok) window.location.href = "/record/" + returnDate + "#constitution-diet";
```

- [ ] **Step 4: 回归评估保存**

Run: `.venv/Scripts/python.exe -m pytest tests/test_constitution_wizard.py tests/test_constitution_store.py -q`
Expected: PASS。

---

### Task 5: 新辨证报告食疗外置及综合根用途指纹

**Files:**
- Modify: `web/report_store.py`
- Modify: `templates/adaptive_analysis_prompt.md`
- Modify: `tests/test_constitution_report.py`
- Modify: `tests/test_independent_diet_view.py`

**Interfaces:**
- Consumes: 既有模型双件 JSON、统一检索和 `inspect_kb_categories()`。
- Produces: 新报告 `diet_external=True`；类别元数据 `report_revision`；`build_report_input()` 接受 `kb_status["diet"] == "external"`。

- [ ] **Step 1: 写完整合成报告替身和新报告失败测试**

在 `tests/test_independent_diet_view.py` 加入以下完整替身。它同时支持专用根和共享根，并显式捕获 system prompt：

```python
import json
from pathlib import Path
import pytest
import llm_client
from report_store import generate_and_store_report, report_state
from src.retrieval import inspect_kb_categories
from test_constitution_report import _corpus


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
```

- [ ] **Step 2: 写专用根和共享根食疗变化不过期的失败测试**

使用实际激活根写入变化，避免专用根布局误改未使用的综合副本：

```python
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
```

共享根与专用根均实际写文件并恢复内容；仅时间戳变化不应导致过期。旧报告没有 `report_revision` 时不得获得新豁免。

- [ ] **Step 3: 验证失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_independent_diet_view.py tests/test_constitution_report.py -q`
Expected: 新报告缺少 `diet_external`、仍含旧字段或综合根食疗变化误报，测试 FAIL。

- [ ] **Step 4: 实现用途过滤指纹**

在 `report_store.py` 新增：

```python
def _report_scope_revision(root, category, shared):
    import hashlib
    import os
    from src.retrieval.grep_search import list_kb_files
    from src.retrieval.kb_paths import kb_map_path
    from src.retrieval.kb_status import kb_domain_for_path
    paths = list(list_kb_files(root))
    map_path = kb_map_path(root)
    if os.path.isfile(map_path):
        paths.append(map_path)
    digest = hashlib.sha256()
    for path in sorted(paths):
        relative = os.path.relpath(path, root).replace(os.sep, "/")
        domain = kb_domain_for_path(relative, None if shared else category)
        include = True
        if shared:
            include = domain is None or (
                category == "constitution" and domain == "constitution_standard") or (
                category == "formula" and domain == "formula_pattern")
        if not include:
            continue
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()
```

生成新报告时，仅对 `constitution` 和 `formula` 写入 `report_revision`。`shared` 以当前 ready 类别中是否存在另一相同规范根判断。`report_state()` 遇到 `diet_external is True` 时：

1. 跳过 `diet` 的旧根／总 revision 比较。
2. 对 `constitution`、`formula` 重算同类别用途指纹并比较 `report_revision`。
3. 缺 `report_revision` 或结构无效时明确报“报告知识库指纹无效”，不得回退整根总哈希。
4. 旧报告完全走原分支。

- [ ] **Step 5: 从报告检索和模型契约移除食疗**

新报告统一检索仅提供体质、方证及通用候选；删除 `assessment_refs`、按体质食疗排序和候选 ID 生成。设置 `kb_statuses["diet"] = "external"`。在 `build_report_input()` 中对该状态明确写入：

```python
if category == "diet" and status == "external":
    lines.append("饮食建议由国标体质评估与食疗知识库独立生成；本辨证报告不提供食疗候选，也不得输出具体食疗或药膳条目。")
    continue
```

模型返回并取得 `structured = payload["structured"]` 后、执行其余结构化字段校验前，先在确认其为字典时丢弃旧食疗字段，避免旧字段的类型或内容影响新报告：

```python
if isinstance(structured, dict):
    structured.pop("diet_candidate_ids", None)
    structured.pop("diet_advice", None)
    structured.pop("diet_mode", None)
```

删除新报告对 `assemble_controlled_diet()` 的调用及旧食疗元数据写入，保存 `diag["report"]["diet_external"] = True`。既有同源校验函数保留给旧报告和独立视图纵深测试，不删除。

提示词删除 `diet_candidate_ids`、`diet_advice` 示例和模型选择规则，改为“饮食建议由独立视图负责；structured 不输出食疗字段，Markdown 不输出调理建议段”。保留起居情志及所有方药、剂量和危险信号约束。

- [ ] **Step 6: 运行报告、指纹和医学安全回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_constitution_report.py tests/test_constitution_kb.py tests/test_kb_status.py tests/test_independent_diet_view.py tests/test_controlled_diet.py -q`
Expected: PASS；缺库、方药、剂量和旧报告兼容没有新增告警。

---

### Task 6: 隔离浏览器验收、文档与全量回归

**Files:**
- Modify: `AGENTS.md`、`CHANGELOG.md`、`README.md`、`docs/user-guide.md`、`docs/user-guide.html`
- Create only under ignored private work directory: 合成验收脚本、截图和调用日志；不得进入 Git。

**Interfaces:**
- Consumes: Task 1–5 的完整功能。
- Produces: 可复核的浏览器结果、测试计数、文档和待复验工作区。

- [ ] **Step 1: 启动完全隔离的合成环境**

使用临时数据根、合成三类知识库、合成模型配置及 mock；监听非 8600 回环端口。禁止复制真实健康记录。所有外部 HTTP 默认拒绝，辨证 LLM 调用计数必须为 0。

- [ ] **Step 2: 实际完成评估并检查独立卡片**

在浏览器中完成一份合成记录的正式评估，确认：

```text
/wizard 完成 POST
→ /record/<date>#constitution-diet
→ 页面显示“饮食建议”
→ 无辨证报告也能显示当前体质的方案
→ 辨证 LLM 调用次数为 0
```

记录评估保存后的文件哈希；随后连续 GET、打开折叠、修改窗口宽度，哈希不得变化。

- [ ] **Step 3: 验证状态和视觉**

实际覆盖：未评估、跳过、评估失效、无体质入口、缺食疗库、无候选、只有中性候选、单体质、多体质、原则、日常方案、药膳和长文本。桌面使用 1280px，窄屏使用 390px，断言 `document.documentElement.scrollWidth <= window.innerWidth`，无 JavaScript 错误和外部资源请求。

- [ ] **Step 4: 验证新报告和导航回归**

继续用 mock 生成新辨证报告，确认 `diet_external=True` 且无旧食疗字段；连续两次报告生成仍各自 POST + GET 并回到 `#record-report`。切换回饮食卡不重复出现旧食疗内容。

- [ ] **Step 5: 同步文档**

`AGENTS.md` 写入独立实时视图、`diet_external=True`、用途过滤指纹和零写入契约；`CHANGELOG.md` 写功能、兼容和实际测试数；README 与两份用户手册说明“完成国标体质评估即可看到饮食建议，无需生成辨证报告”。不得写入私有著作、真实记录、绝对本机路径或密钥。

- [ ] **Step 6: 全量验证并停止**

Run: `.venv/Scripts/python.exe -m pytest tests/ -q`
Expected: 全绿，仅既有 Windows 符号链接权限用例可跳过。

Run: `git diff --check`
Expected: exit 0。

Run: `git status -sb`
Expected: 仅列出本任务和前序保留修改；无记录、照片、私有知识库、缓存、备份、配置或临时验收文件。

清理隔离后台、浏览器临时页和临时服务进程，不重启正式 8600。回复实际测试计数、浏览器场景、修改文件和未解决项，然后停止等待 Kimi Work 复验；不提交、不合并、不推送。
