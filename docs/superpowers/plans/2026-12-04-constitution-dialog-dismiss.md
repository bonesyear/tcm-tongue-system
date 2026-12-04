# 国标体质评估弹窗关闭交互 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Do not dispatch subagents; one Agent works in the workspace at a time.

**Goal:** 为体质评估原生弹窗增加可见、可访问且保留草稿的关闭入口，使按钮和 Esc 在有无记录返回日期时行为一致。

**Architecture:** 只修改现有 `wizard.html` 与 `constitution_wizard.js`。新增 `dismissConstitution()` 统一处理关闭；合法 `returnDate` 直接导航到来源记录，其他情况仅关闭原生 dialog，不调用完成接口。

**Tech Stack:** 原生 HTML dialog、vanilla JavaScript、现有 CSS、pytest、隔离浏览器；不新增依赖。

## Global Constraints

- 先读 `AGENTS.md` 与 `docs/superpowers/specs/2026-12-04-constitution-dialog-dismiss-design.md`。
- 保留当前工作区全部未提交修改；禁止 reset、clean、stash、强切分支或覆盖。
- 不修改题目、五档选项、计分方向、阈值、性别适用、判定规则或标准来源。
- 关闭不调用 `action="complete"`，不写正式记录，不清除已保存草稿。
- “完成并返回”继续独立调用既有完成接口，并返回 `#constitution-diet`。
- 不新增 backdrop 点击关闭、冗余 ARIA 角色、手工焦点陷阱、外部资源或构建链。
- 测试只用合成记录、临时数据与 mock；不读取真实健康记录，不调用真实模型。
- 不提交、不合并、不推送、不重启正式 8600；完成后停止等待 Kimi Work 复验。

## File Map

- Modify `web/templates/wizard.html`：标题区关闭按钮与响应式样式。
- Modify `web/static/js/constitution_wizard.js`：统一关闭函数、日期边界、busy 与 Esc。
- Modify `tests/test_constitution_wizard.py`：结构和行为契约回归。
- Modify `AGENTS.md`、`CHANGELOG.md`、`docs/user-guide.md`、`docs/user-guide.html`：同步关闭语义。
- Modify `docs/KNOWN_ISSUES.md`：登记“弹窗缺少保留草稿的可见关闭入口”及修复证据。
- Create only under ignored private work directory: 合成浏览器验收脚本、日志与截图；不得进入 Git。

---

### Task 1: 可见关闭入口与统一关闭函数

**Files:**
- Modify: `web/templates/wizard.html`
- Modify: `web/static/js/constitution_wizard.js`
- Test: `tests/test_constitution_wizard.py`

**Interfaces:**
- Consumes: 现有 `dialog`、`busy`、`returnDate`、`#constitution-open` 和现有 `close` 事件。
- Produces: `dismissConstitution() -> void`、DOM `#constitution-dismiss`；合法返回目标为 `/record/<date>#constitution-assessment`。

- [ ] **Step 1: 写结构与关闭契约失败测试**

在 `tests/test_constitution_wizard.py` 增加：

```python
from pathlib import Path


def test_constitution_dialog_has_independent_dismiss_control():
    html = Path("web/templates/wizard.html").read_text(encoding="utf-8")
    assert html.count('id="constitution-dismiss"') == 1
    assert 'id="constitution-dismiss" type="button"' in html
    assert 'aria-label="关闭体质评估并保留草稿"' in html
    js = Path("web/static/js/constitution_wizard.js").read_text(encoding="utf-8")
    for fragment in (
        "function dismissConstitution()",
        'window.location.href = "/record/" + returnDate + "#constitution-assessment"',
        'dialog.addEventListener("cancel"',
        'document.getElementById("constitution-dismiss").addEventListener("click"',
        "dismissButton.disabled = busy",
    ):
        assert fragment in js


def test_constitution_dismiss_preserves_complete_contract():
    js = Path("web/static/js/constitution_wizard.js").read_text(encoding="utf-8")
    assert 'save({action: "complete", return_date: returnDate})' in js
    assert 'window.location.href = "/record/" + returnDate + "#constitution-diet"' in js
    dismiss = js.split("function dismissConstitution()", 1)[1].split(
        'document.getElementById("constitution-clear")', 1)[0]
    assert 'action: "complete"' not in dismiss
    assert 'action: "clear"' not in dismiss
```

- [ ] **Step 2: 运行并确认旧代码失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_constitution_wizard.py -q`
Expected: 新结构测试 FAIL，缺少 `#constitution-dismiss` 或统一函数；既有测试 PASS。

- [ ] **Step 3: 实现标题区按钮与响应式样式**

把弹窗现有 `<h2 id="constitution-title">国标体质评估</h2>` 替换为：

```html
<div class="constitution-dialog-head">
  <h2 id="constitution-title">国标体质评估</h2>
  <button class="btn btn-ghost btn-sm" id="constitution-dismiss" type="button"
          aria-label="关闭体质评估并保留草稿">关闭</button>
</div>
```

在弹窗 CSS 区加入：

```css
.constitution-dialog-head {
  display: flex; align-items: center; justify-content: space-between;
  flex-wrap: wrap; gap: 10px 16px;
}
.constitution-dialog-head h2 { margin: 0; min-width: 0; }
.constitution-dialog-head .btn { flex: none; }
@media (max-width: 390px) {
  .constitution-dialog-head { align-items: flex-start; }
}
```

不移动或重命名完成表单中的 `#constitution-close`。

- [ ] **Step 4: 实现统一关闭函数和 busy 状态**

在 `returnDate` 初始化附近声明：

```javascript
var dismissButton = document.getElementById("constitution-dismiss");

function hasValidReturnDate(value) {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function dismissConstitution() {
  if (busy) return;
  if (hasValidReturnDate(returnDate)) {
    window.location.href = "/record/" + returnDate + "#constitution-assessment";
    return;
  }
  dialog.close();
  document.getElementById("constitution-open").focus({preventScroll: true});
}
```

在 `render()` 开头加入：

```javascript
dismissButton.disabled = busy;
```

在既有按钮事件区加入：

```javascript
document.getElementById("constitution-dismiss").addEventListener("click", dismissConstitution);
dialog.addEventListener("cancel", function (event) {
  event.preventDefault();
  dismissConstitution();
});
```

保留现有 `close` 事件的 `constitution=open` 清理。合法返回日期路径不得先调用 `dialog.close()`，因此关闭事件不会抢先把目标改写为 `/wizard`；缺失或非法日期走本地关闭并沿用现有清理。

- [ ] **Step 5: 运行弹窗及报告导航回归**

Run: `.venv/Scripts/python.exe -m pytest tests/test_constitution_wizard.py tests/test_report_navigation.py -q`
Expected: PASS；无新增告警。

---

### Task 2: 实际浏览器行为、草稿保护与文档

**Files:**
- Modify: `AGENTS.md`、`CHANGELOG.md`、`docs/user-guide.md`、`docs/user-guide.html`、`docs/KNOWN_ISSUES.md`
- Create under ignored private work directory only: 合成验收脚本与证据。

**Interfaces:**
- Consumes: Task 1 的 `#constitution-dismiss`、`dismissConstitution()` 和现有向导 POST。
- Produces: 可复核的按钮／Esc／busy／草稿／布局验收结果及实际测试计数。

- [ ] **Step 1: 启动隔离合成环境**

使用临时数据根、合成知识库和合成记录，监听非 8600 回环端口。禁用所有未 mock 外部 HTTP；不复制真实记录。启动后记录正式合成记录 SHA-256，并开启浏览器网络记录。

- [ ] **Step 2: 实际验证关闭与草稿保存**

从 `/record/<合成日期>` 点击“进入评估”，选择女性并回答第一项，等待进度显示已处理 1 项。点击“关闭”后断言：

```javascript
JSON.stringify({
  hash: location.hash,
  dialogExists: !!document.querySelector("#constitution-modal"),
  reportGenerationButtons: document.querySelectorAll("#btn-report").length
})
```

预期 hash 为 `#constitution-assessment`。网络记录中只有已完成的性别／答案保存 POST，不得出现 `action="complete"`；正式记录哈希保持不变。再次进入评估，第一项应保持原选中状态。

- [ ] **Step 3: 实际验证 Esc、无返回日期和非法日期**

对另一条合成记录执行真实键盘 Escape，确认返回路径与按钮一致。随后打开 `/wizard?constitution=open`，点击关闭，断言：

```javascript
JSON.stringify({
  path: location.pathname,
  dialogOpen: document.querySelector("#constitution-modal").open,
  focus: document.activeElement.id
})
```

预期为 `/wizard`、`false`、`constitution-open`。使用 `return_date=bad` 重复，必须仍留在本机向导，不得进入 `/record/bad` 或外部地址。

- [ ] **Step 4: 验证保存中不可误关闭**

在隔离页面临时包装 `window.fetch`，使下一次答案请求延迟完成：

```javascript
window.__originalFetch = window.fetch;
window.fetch = async function (...args) {
  await new Promise(resolve => setTimeout(resolve, 500));
  return window.__originalFetch.apply(this, args);
};
```

实际点击一个答案后立即检查 `#constitution-dismiss.disabled === true`；此时按 Escape 不得关闭或导航。请求完成后按钮恢复。不要修改生产代码来实现这项测试。

- [ ] **Step 5: 验证完成流程与布局**

完整完成另一份合成评估，仍只发送一次 `action="complete"` 并返回 `#constitution-diet`。分别用 1280px 和 390px 检查标题、关闭按钮、长题干、选项和底部操作区：

```javascript
JSON.stringify({
  viewport: innerWidth,
  pageWidth: document.documentElement.scrollWidth,
  dismissVisible: document.querySelector("#constitution-dismiss").getBoundingClientRect().width > 0
})
```

要求 pageWidth 不超过视口，关闭按钮可见，无 JavaScript 错误和外部资源请求。

- [ ] **Step 6: 同步文档并运行全量测试**

在 `AGENTS.md` 写入关闭／Esc／草稿／返回锚点契约；在 `CHANGELOG.md` 写实际修复和测试数；在手册说明“关闭保留草稿，完成才形成正式评估”。在 `docs/KNOWN_ISSUES.md` 新增一个已关闭条目，记录原问题、测试和浏览器证据，不复制私有原文或真实记录。

Run: `.venv/Scripts/python.exe -m pytest tests/ -q`
Expected: 全绿；只允许既有 Windows 符号链接权限用例跳过。

Run: `git diff --check`
Expected: exit 0。

Run: `git status -sb`
Expected: 无真实记录、配置、私有知识库、备份或临时验收文件进入 Git 状态。

清理临时服务、浏览器页和合成运行目录。报告实际测试计数、浏览器证据和未解决项，然后停止等待 Kimi Work 复验；不提交、不合并、不推送。
