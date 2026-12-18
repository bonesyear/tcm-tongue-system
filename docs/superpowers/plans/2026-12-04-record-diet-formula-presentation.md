# 记录页方药完整性与饮食卡片展示 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Do not dispatch subagents; one Agent works in the workspace at a time.

**Goal:** 修复方药块混合节点移位导致的选方依据空白，并统一优化饮食卡片的短标题、判定文案、药材提示、底部折叠来源和原著功效展示。

**Architecture:** 方药区只改 `record.html` 的 DOM 搬移边界，按原顺序移动直到下一个主章节。饮食卡片复用 `diet_control.py` 的同条候选字段，在视图层增加展示字段，不修改记录、知识库或报告内容。

**Tech Stack:** Flask、Jinja、原生 HTML/CSS/JavaScript、pytest、隔离浏览器；不新增依赖。

## Global Constraints

- 先读 `AGENTS.md` 和 `docs/superpowers/specs/2026-12-04-record-diet-formula-presentation-design.md`。
- 当前 main 已有独立食养、指纹返修和弹窗关闭功能；全部视为基线。
- 方药区只改展示，不修改 Markdown、方药、药味、剂量、疗效、评估或知识库内容。
- 不修改报告提示词来规避混合节点问题；已有分段报告与同行写法都要兼容。
- 不让模型补写疗效，不修改私有知识库，不调用真实模型。
- 所有自动测试使用合成内容；不得把真实报告或健康记录复制进测试。
- 不新增外部资源、前端框架、node 构建链或 Python 依赖。
- 不提交、不合并、不推送、不重启正式 8600；完成后停止等待 Kimi Work 复验。

## File Map

- Modify `web/templates/record.html`：完整方药块移位、饮食卡片结构、提示与来源样式。
- Modify `web/diet_control.py`：同条候选的展示短名、类型、原边界和提示字段。
- Modify `web/diet_view.py`：体质判定友好文案映射，保留原值。
- Create `tests/test_record_presentation.py`：方药混合结构、展示字段、文案和模板契约。
- Modify `tests/test_controlled_diet.py`、`tests/test_independent_diet_view.py`：补充展示字段，保留同源及医学安全断言。
- Modify `AGENTS.md`、`CHANGELOG.md`、`docs/user-guide.md`、`docs/user-guide.html`、`docs/KNOWN_ISSUES.md`：同步契约和验收证据。
- Create only under ignored private work directory: 合成验收脚本、截图和日志；不得进入 Git。

---

### Task 1: 修复混合节点方药块移位

**Files:**
- Modify: `web/templates/record.html`
- Test: `tests/test_record_presentation.py`

**Interfaces:**
- Consumes: `mdmini.render()` 的 `H3/H4` 主章节、混合 `P/UL/OL/BLOCKQUOTE/TABLE/HR` 节点、现有 `#formula-slot`。
- Produces: 原始顺序不变的完整 `.md-key` 方药块，选方依据正文不再留在原报告中部。

- [ ] **Step 1: 写能复现旧结构的失败测试**

创建 `tests/test_record_presentation.py`：

```python
from pathlib import Path
import re
import mdmini


SYNTHETIC_REPORT = """## 五、辨证结论

**方剂建议**

- **主方**：合成主方。
- **合方**：合成合方。
- **选方依据**：
  ① 合成依据一。
  ② 合成依据二。
  ③ 合成依据三。
- **核心药组**：甲药、乙药、丙药。
- **剂量建议（常规成人一日量，单值）**：甲药 10g、乙药 9g、丙药 8g。⚠️ 合成警示。
- **煎服法**：冷水浸泡。常规同煎。温服。
- **加减建议**：合成加减。
**禁忌反向核对（出方前逐项回应）**
- 合成核对。

## 六、后续事项

不得进入方药区。"""


def test_formula_fixture_exercises_mixed_paragraphs_and_lists():
    html = mdmini.render(SYNTHETIC_REPORT)
    assert "<strong>选方依据</strong>" in html
    rationale = re.search(r"<p>\s*① 合成依据一。</p>", html)
    assert rationale is not None
    assert html.index("<strong>选方依据</strong>") < rationale.start()
    assert "<strong>核心药组</strong>" in html
    assert "<strong>加减建议</strong>" in html


def test_formula_movement_does_not_stop_at_first_non_list():
    source = Path("web/templates/record.html").read_text(encoding="utf-8")
    assert 'while (wrap.nextElementSibling && wrap.nextElementSibling.tagName === "UL")' not in source
    assert 'current.tagName !== "H3" && current.tagName !== "H4"' in source
    assert "wrap.appendChild(current)" in source
```

- [ ] **Step 2: 运行并确认旧移位逻辑失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_record_presentation.py -q`
Expected: 混合结构 fixture PASS，移位契约 FAIL，证明测试能识别旧的仅 UL 搬移。

- [ ] **Step 3: 实现完整混合节点搬移**

在 `record.html` 找到现有 `md.querySelectorAll("p > strong:first-child")` 方药移位段。保留起点识别、wrap 创建和挂载，把仅搬连续 UL 的循环替换为：

```javascript
p.parentNode.insertBefore(wrap, p);
wrap.appendChild(p);
var current = wrap.nextElementSibling;
while (current && current.tagName !== "H3" && current.tagName !== "H4") {
  var next = current.nextElementSibling;
  wrap.appendChild(current);
  current = next;
}
slot.appendChild(wrap);
```

这段代码从“方剂建议”起按原顺序搬移，遇到下一个主章节标题停止。不要再按标签白名单删减方药内容，不要克隆或重写文本。保留后续剂量和煎服升格代码。

- [ ] **Step 4: 运行结构回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_record_presentation.py -q`
Expected: PASS。

---

### Task 2: 饮食卡片短标题、友好判定、提示与底部来源

**Files:**
- Modify: `web/diet_control.py`
- Modify: `web/diet_view.py`
- Modify: `web/templates/record.html`
- Test: `tests/test_record_presentation.py`

**Interfaces:**
- Consumes: `describe_candidate()` 的 `full_name`、`short_name`、`kind`、`boundary` 和既有 `note`。
- Produces: 同源 `safety_note`、展示用 `kind/boundary/short_name`；`diet_view.diet_result_label(value) -> str`；原生 `details.diet-source`。

- [ ] **Step 1: 写展示字段和友好文案失败测试**

追加：

```python
from diet_control import candidate_to_advice, describe_candidate
from diet_view import diet_result_label
from test_controlled_diet import ref


def test_diet_card_fields_come_from_same_candidate():
    group, item = candidate_to_advice(describe_candidate(ref()))
    assert group == "daily_foods"
    assert item["name"] == "气虚质：合成食养"
    assert item["full_name"] == "气虚质：合成食养"
    assert item["short_name"] == "合成食养"
    assert item["kind"] == "日常食材"
    assert item["boundary"] == "合成边界"
    assert item["safety_note"] == ""


def test_diet_result_labels_preserve_meaning():
    assert diet_result_label("是") == "符合该体质特征"
    assert diet_result_label("基本是") == "大体符合"
    assert diet_result_label("倾向是") == "有该体质倾向"
    assert diet_result_label("否") == "暂不符合"
    assert diet_result_label("unknown") == "信息不足，暂不判断"
    assert diet_result_label("unexpected") == "判定状态需复核"


def test_diet_template_uses_bottom_closed_source_and_med_fields():
    source = Path("web/templates/record.html").read_text(encoding="utf-8")
    assert source.count('class="diet-source"') == 3
    assert '<summary>来源</summary>' in source
    assert 'class="diet-source" open' not in source
    assert "item.short_name" in source
    assert "item.full_name" in source
    assert "item.safety_note" in source
    assert "item.boundary" in source
    assert "含药材，请结合体质和用药情况适量食用" not in source
    med_block = source.split('class="diet-entry-card diet-med-card"', 1)[1].split(
        "</article>", 1)[0]
    assert "来源所述功效" in med_block
    assert "item.purpose" in med_block
```

- [ ] **Step 2: 运行并确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_record_presentation.py -q`
Expected: 缺展示字段或模板不符导致 FAIL。

- [ ] **Step 3: 增加同源展示字段并更新提示**

在 `diet_control.py` 将提示常量改为：

```python
MED_WARNING = "含药材，请结合体质和用药情况适量食用；如有不适，请停止食用并咨询医师"
```

保留既有 `note` 组合及校验用途；在 `candidate_to_advice()` 返回的 `output` 中新增：

```python
"full_name": item["full_name"],
"short_name": item["short_name"],
"kind": item["kind"],
"boundary": item["boundary"],
"safety_note": MED_WARNING if item["kind"] == "药食同源药材" else "",
```

`note` 仍用于既有校验；页面“项目边界”改用原条目的 `boundary`，避免同一句提示重复出现。不要改变 selectable、分组或同源校验。

- [ ] **Step 4: 实现友好判定映射**

在 `diet_view.py` 增加：

```python
DIET_RESULT_LABELS = {
    "是": "符合该体质特征", "基本是": "大体符合", "倾向是": "有该体质倾向",
    "否": "暂不符合", "unknown": "信息不足，暂不判断",
}


def diet_result_label(value):
    return DIET_RESULT_LABELS.get(value, "判定状态需复核")
```

每个 group 增加：

```python
"result_raw": results[name].get("result", ""),
"result_label": diet_result_label(results[name].get("result", "")),
```

原 `result` 字段保持原值，供兼容读取。

- [ ] **Step 5: 修改三类卡片模板**

分组标题改为：

```html
<h3>{{ group.constitution }}
  <span class="muted" title="国标原始判定：{{ group.result_raw }}">
    转化分 {{ group.display_score }}% · {{ group.result_label }}
  </span>
</h3>
```

原则卡使用 `item.short_name` 为标题，旁边显示“食养原则”；保留原则正文和项目边界。日常卡使用短名及“日常膳食”徽标，保留材料、制法、用法、性味、功效和 `item.boundary`。药膳卡使用短名及“药膳 · 含药材”徽标，并同时显示 `item.nature`、`item.purpose`、材料、制法、用法和 `item.boundary`。

药膳提示使用：

```html
<div class="diet-med-note">{{ item.safety_note }}</div>
```

三类卡片底部都加入：

```html
<details class="diet-source">
  <summary>来源</summary>
  <div class="diet-provenance">{{ item.full_name }} · {{ item.source }}</div>
</details>
```

不得添加 `open`。新增样式：

```css
.diet-entry-title { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.diet-kind { flex: none; font-size: 12px; color: var(--cinnabar-deep); }
.diet-med-note { margin-top: 10px; padding: 8px 10px; font-size: 12.5px; line-height: 1.7; color: var(--ink-2); background: var(--card-sunken); border-left: 3px solid var(--cinnabar); }
.diet-source { margin-top: 12px; padding-top: 8px; border-top: 1px dashed var(--line); }
.diet-source summary { cursor: pointer; color: var(--ink-2); }
.diet-source .diet-provenance { margin-top: 7px; overflow-wrap: anywhere; }
```

- [ ] **Step 6: 运行展示与既有安全回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_record_presentation.py tests/test_controlled_diet.py tests/test_independent_diet_view.py -q`
Expected: PASS；既有精确字段断言可补充新增展示字段，但不得删除同源、安全、边界或体质校验。

---

### Task 3: 组合浏览器验收、文档与全量回归

**Files:**
- Modify: `AGENTS.md`、`CHANGELOG.md`、`docs/user-guide.md`、`docs/user-guide.html`、`docs/KNOWN_ISSUES.md`
- Create only under ignored private work directory: 合成验收脚本、截图与日志。

**Interfaces:**
- Consumes: Task 1–2 的完整功能。
- Produces: 方药完整性、饮食展示、零写入、窄屏和全量回归证据。

- [ ] **Step 1: 建立合成报告与饮食场景**

用临时数据根和合成知识库启动非 8600 回环服务。报告使用 Task 1 的混合结构，饮食区包含原则、日常方案和药膳各一项。禁止真实模型和外部 HTTP，记录合成记录与知识库聚合哈希。

- [ ] **Step 2: 验证方药区完整性和停止边界**

实际打开报告页后检查：

```javascript
(() => {
  const slot = document.querySelector("#formula-slot");
  const md = document.querySelector(".mdreport");
  return {
    rationale: slot.textContent.includes("① 合成依据一。") &&
      slot.textContent.includes("③ 合成依据三。"),
    core: slot.textContent.includes("核心药组"),
    dose: slot.textContent.includes("剂量建议"),
    decoction: slot.textContent.includes("煎服法"),
    changes: slot.textContent.includes("加减建议"),
    safety: slot.textContent.includes("禁忌反向核对"),
    nextSectionOutside: md.textContent.includes("后续事项"),
    nextSectionMoved: slot.textContent.includes("不得进入方药区")
  };
})()
```

除 `nextSectionMoved` 必须为 false 外，其余均须 true。核心药组、剂量、煎服和加减不得继续留在原报告中部；选方依据不得为空。

- [ ] **Step 3: 验证饮食卡片与来源折叠**

确认短标题不带体质前缀，类型徽标正确，判定使用友好文案且 title 中保留原值。药膳提示使用新文案且仅出现一次，项目边界保留。日常与药膳均有“来源所述功效”。

每张卡片的 `details.diet-source` 初始 `open === false`，且为卡片最后一个元素。逐个点击 summary 后 `open === true`，显示完整原名和来源；再次点击关闭。

- [ ] **Step 4: 验证布局与零写入**

分别在 1280px 和 390px 下检查长标题、长功效、长边界和来源路径，要求：

```javascript
document.documentElement.scrollWidth <= window.innerWidth
```

检查无 JavaScript 错误、无外部资源。重复读取和展开折叠后，合成记录与知识库哈希均不变。

- [ ] **Step 5: 同步文档与已知问题**

在 AGENTS 中写入混合节点方药块和来源折叠契约；CHANGELOG 写实际功能与测试数；手册说明短标题、友好判定、药材提示、来源折叠和功效只取原著。KNOWN_ISSUES 新增“方药移位遇非 UL 停止”的已关闭条目，并记录饮食展示优化，不写真实记录或私有著作信息。

- [ ] **Step 6: 全量验证并清理**

Run: `.venv/Scripts/python.exe -m pytest tests/ -q`
Expected: 全绿；只允许既有 Windows 符号链接权限用例跳过。

Run: `git diff --check`
Expected: exit 0。

Run: `git status -sb`
Expected: 不包含真实记录、配置、私有知识库、备份、截图或临时验收文件。

清理隔离服务、浏览器页和合成运行目录。报告实际测试计数、浏览器证据和未解决项，然后停止等待 Kimi Work 复验；不提交、不合并、不推送。
