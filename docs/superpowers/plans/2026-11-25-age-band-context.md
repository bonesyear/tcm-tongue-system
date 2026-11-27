# 年龄段记录闭环 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 在详情页显示并安全修正任意既有记录的年龄段，同时把该字段以最小隐私范围纳入真实报告输入。

**Architecture:** 在 `records_store` 增加只负责 `context.age_band` 的条件写入函数；Flask 只增加一个专用路由并复用现有门禁和 `WriteConflictError` 处理。详情头部复用现有标签与按钮；报告输入从既有 `CONTEXT_SPEC` 读取封闭选项，其他上下文不发送。

**Tech Stack:** Python 3、Flask、Jinja、原生 JavaScript、pytest、既有 Waitress 服务。

## Global Constraints

- 只允许 `未成年`、`成年`、`老年`、`不便提供` 和空字符串清空；缺少 `value` 必须返回 400。
- 不自动写回历史“成年”；不把其他 `context` 字段新增到模型输入。
- 不修改观察、评分、危险信号、体质评估、知识库、方药或剂量规则。
- 记录写回必须携带同次读取的文件版本；并发冲突使用既有 HTTP 409 契约。
- 不嵌套不同目录写锁；pristine 和普通备份先于目标原子写入完成。
- A 中文键、B `observations`、C 顶层英文键均只修改顶层 `context`。
- 测试只用临时目录、公开合成 fixture 和 mock；不读取正式记录、真实密钥或调用真实模型。
- 页面沿用浅色暖纸主题、现有标签与按钮，不新增依赖、模态框或前端构建链。
- 未经另行授权不推送远端。

## File Structure

- Modify `web/records_store.py`：年龄段专用校验、审计、备份与条件写入。
- Modify `web/report_store.py`：把年龄段的四种状态加入实际模型输入。
- Modify `src/derived.py`：只提升报告输入语义对应的生成器版本。
- Modify `web/app.py`：详情视图年龄元数据和专用 POST 路由。
- Modify `web/templates/record.html`：详情顶部紧凑显示、内联表单及失败处理。
- Create `tests/test_record_age_context.py`：存储、报告、路由和恢复回归。
- Modify `README.md`、`docs/user-guide.md`、`docs/web-quickstart.md`：同步用户可见行为。
- Modify `CHANGELOG.md`、`docs/KNOWN_ISSUES.md`：记录修复与实际验收证据。
- Create `docs/superpowers/plans/2026-11-25-age-band-context.md`：本实施计划。

---

### Task 1: 年龄段安全写入与记录恢复

**Files:**
- Modify: `web/records_store.py`，在 `update_observation()` 之后新增函数。
- Test: `tests/test_record_age_context.py`

**Interfaces:**
- Consumes: `select_daily_file()`、`read_versioned_json()`、`create_pristine_snapshot()`、`backup_file()`、`validate_candidate()`、`atomic_write_json()`、`time_utils.iso_now()`、`wizard_store.CONTEXT_SPEC`。
- Produces: `update_age_band(daily_dir: str, backup_dir: str, date_str: str, value: str, client: str = "", timezone_name=None) -> dict`；成功返回 `ok/value/unchanged/errors/warnings/backup`，失败返回 `ok/errors/warnings`。并发冲突抛出既有 `WriteConflictError`，由应用层转换。

- [x] **Step 1: 写存储、no-op、三种形状和恢复失败测试**

创建 `tests/test_record_age_context.py`：

```python
import json
from pathlib import Path

import pytest

import io_utils
import records_store
from report_store import report_state
from src.derived import DERIVED_GENERATOR_VERSION, observation_input_hash

DATE = "2026-06-25"


def _record(tmp_path, shape="B", context=None):
    daily = tmp_path / "records" / "daily"
    backup = tmp_path / "records" / "_backup"
    daily.mkdir(parents=True)
    raw = {"date": DATE, "context": dict(context or {}), "inquiry": {}}
    if shape == "A":
        raw["vision_analysis"] = {}
    elif shape == "B":
        raw["observations"] = {}
        raw["schema_version"] = 2
    elif shape == "C":
        raw["tongue"] = {}
    else:
        raise ValueError(shape)
    path = daily / f"{DATE}_analysis.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return daily, backup, path


def _update(tmp_path, value):
    daily, backup, _ = _paths(tmp_path)
    return records_store.update_age_band(
        str(daily), str(backup), DATE, value,
        client="pytest", timezone_name="Asia/Shanghai")


def _paths(tmp_path):
    return (tmp_path / "records" / "daily", tmp_path / "records" / "_backup",
            tmp_path / "records" / "daily" / f"{DATE}_analysis.json")


@pytest.mark.parametrize("shape", ["A", "B", "C"])
def test_age_band_set_and_same_value_noop(tmp_path, shape):
    daily, backup, path = _record(tmp_path, shape=shape, context={"chief_complaint": "保留"})
    result = records_store.update_age_band(
        str(daily), str(backup), DATE, "成年", timezone_name="Asia/Shanghai")
    assert result["ok"] is True and result["unchanged"] is False
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["context"] == {"chief_complaint": "保留", "age_band": "成年"}
    assert raw["correction_audit"][-1]["dimension"] == "context"
    assert raw["correction_audit"][-1]["indicator"] == "age_band"
    assert raw["correction_audit"][-1]["action"] == "set"
    assert raw["pristine_snapshot"]["id"]
    before = path.read_bytes()
    audit_count = len(raw["correction_audit"])
    pristine = raw["pristine_snapshot"]
    again = records_store.update_age_band(str(daily), str(backup), DATE, "成年")
    after = json.loads(path.read_text(encoding="utf-8"))
    assert again["unchanged"] is True
    assert path.read_bytes() == before
    assert len(after["correction_audit"]) == audit_count
    assert after["pristine_snapshot"] == pristine


def test_age_band_clear_preserves_other_context(tmp_path):
    daily, backup, path = _record(tmp_path, context={"age_band": "老年", "sleep": "保留"})
    result = records_store.update_age_band(str(daily), str(backup), DATE, "")
    assert result["ok"] is True and result["unchanged"] is False
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["context"] == {"sleep": "保留"}
    assert raw["correction_audit"][-1]["action"] == "clear"


@pytest.mark.parametrize("value", ["幼儿", None, 18])
def test_age_band_rejects_invalid_value(tmp_path, value):
    daily, backup, path = _record(tmp_path, context={"age_band": "成年"})
    before = path.read_bytes()
    result = records_store.update_age_band(str(daily), str(backup), DATE, value)
    assert result["ok"] is False and result["errors"]
    assert path.read_bytes() == before


def test_age_band_missing_record_and_bad_containers(tmp_path):
    daily, backup, path = _record(tmp_path)
    missing = records_store.update_age_band(str(daily), str(backup), "2026-06-24", "成年")
    assert missing["ok"] is False
    for key, invalid in (("context", []), ("correction_audit", {})):
        _record(tmp_path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw[key] = invalid
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        before = path.read_bytes()
        result = records_store.update_age_band(str(daily), str(backup), DATE, "成年")
        assert result["ok"] is False and path.read_bytes() == before


def test_age_band_conflict_does_not_overwrite_newer_record(tmp_path, monkeypatch):
    daily, backup, path = _record(tmp_path, context={"age_band": "成年"})

    def competing_backup(filepath, backup_dir):
        raw, _ = io_utils.read_versioned_json(filepath)
        raw["external_marker"] = "other-window"
        io_utils.atomic_write_json(filepath, raw)
        return records_store.create_pristine_snapshot(raw, backup_dir)["id"]

    monkeypatch.setattr(records_store, "backup_file", competing_backup)
    with pytest.raises(io_utils.WriteConflictError):
        records_store.update_age_band(str(daily), str(backup), DATE, "老年")
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["external_marker"] == "other-window"
    assert raw["context"]["age_band"] == "成年"


def test_age_band_restore_preserves_report_and_restores_fingerprint(tmp_path):
    daily, backup, path = _record(tmp_path, context={"age_band": "成年"})
    original = json.loads(path.read_text(encoding="utf-8"))
    rec = records_store.DailyRecord(original)
    original["diagnosis"] = {"report": {
        "input_hash": observation_input_hash(rec),
        "generator_version": DERIVED_GENERATOR_VERSION,
        "generated_at": "2026-11-25T12:00:00+08:00",
        "markdown": "合成报告"}}
    path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    changed = records_store.update_age_band(str(daily), str(backup), DATE, "老年")
    assert changed["ok"] is True
    assert report_state(records_store.load_record(str(daily), DATE))["stale"] is True
    restored = records_store.restore_original(str(daily), str(backup), DATE)
    assert restored["ok"] is True
    current = records_store.load_record(str(daily), DATE)
    assert current.raw["context"]["age_band"] == "成年"
    assert current.raw["diagnosis"]["report"]["markdown"] == "合成报告"
    assert report_state(current)["stale"] is False
```

- [x] **Step 2: 运行测试并确认先失败**

Run: `pytest tests/test_record_age_context.py -q`
Expected: FAIL，核心原因是 `records_store` 尚无 `update_age_band`。

- [x] **Step 3: 实现专用写入函数**

在 `web/records_store.py` 的 `update_observation()` 之后加入：

```python
def update_age_band(daily_dir: str, backup_dir: str, date_str: str,
                    value: str, client="", timezone_name=None) -> dict:
    """只修正顶层 context.age_band；相同值 no-op，写回携带文件版本。"""
    if not isinstance(value, str):
        return {"ok": False, "errors": ["年龄段必须为字符串"], "warnings": []}
    value = value.strip()
    from wizard_store import CONTEXT_SPEC
    options = next(field["options"] for field in CONTEXT_SPEC
                   if field["key"] == "age_band")
    if value not in ["", *options]:
        return {"ok": False, "errors": ["年龄段不在允许选项内"], "warnings": []}
    filepath = _select_daily_file(daily_dir, date_str)
    if not filepath:
        return {"ok": False, "errors": [f"{date_str} 无记录"], "warnings": []}
    try:
        from io_utils import read_versioned_json
        raw, current_version = read_versioned_json(filepath)
    except (OSError, ValueError, TypeError) as error:
        return {"ok": False, "errors": [f"记录读取失败: {error}"], "warnings": []}
    if not isinstance(raw, dict) or raw.get("date") != date_str:
        return {"ok": False, "errors": ["记录根节点或内部日期异常"], "warnings": []}
    context = raw.get("context", {})
    audit = raw.get("correction_audit", [])
    if not isinstance(context, dict):
        return {"ok": False, "errors": ["记录 context 格式错误"], "warnings": []}
    if not isinstance(audit, list):
        return {"ok": False, "errors": ["记录 correction_audit 格式错误"], "warnings": []}
    if context.get("age_band", "") == value:
        return {"ok": True, "value": value, "unchanged": True,
                "errors": [], "warnings": [], "backup": ""}

    previous_raw = json.loads(json.dumps(raw, ensure_ascii=False))
    raw = json.loads(json.dumps(raw, ensure_ascii=False))
    if not isinstance(raw.get("pristine_snapshot"), dict):
        raw["pristine_snapshot"] = create_pristine_snapshot(previous_raw, backup_dir)
    context = dict(context)
    if value:
        context["age_band"] = value
        action = "set"
    else:
        context.pop("age_band", None)
        action = "clear"
    raw["context"] = context
    audit = list(audit)
    now = time_utils.iso_now(timezone_name)
    audit.append({"action": action, "indicator": "age_band", "dimension": "context",
                  "value": value, "method": "manual", "at": now})
    raw["correction_audit"] = audit
    raw["manually_corrected"] = True
    raw["corrected_at"] = now
    from src.derived import current_derived_meta
    raw["derived_meta"] = current_derived_meta(DailyRecord(raw))
    errors, warnings = validate_candidate(raw, daily_dir, previous_raw=previous_raw)
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}
    from io_utils import atomic_write_json
    backup = backup_file(filepath, backup_dir)
    # atomic_write_json 内部在目标目录写锁中复核 current_version 后原子替换。
    atomic_write_json(filepath, raw, current_version)
    return {"ok": True, "value": value, "unchanged": False,
            "errors": [], "warnings": warnings, "backup": os.path.basename(backup)}
```

- [x] **Step 4: 运行存储测试并确认通过**

Run: `pytest tests/test_record_age_context.py -q`
Expected: PASS；如有校验失败，先检查测试记录与真实校验输出，不绕过 `validate_candidate()`。

- [x] **Step 5: 提交存储任务**

```bash
git add web/records_store.py tests/test_record_age_context.py
git commit -m "fix(records): 增加年龄段安全修正写入口"
```

---

### Task 2: 年龄段进入真实报告输入

**Files:**
- Modify: `web/report_store.py` 的 `build_report_input()`，位于问诊输出之后、独立体质评估之前。
- Modify: `src/derived.py` 的 `DERIVED_GENERATOR_VERSION`。
- Test: `tests/test_record_age_context.py`

**Interfaces:**
- Consumes: Task 1 的记录结构、`DailyRecord`、`build_report_input()`、`report_state()`。
- Produces: 报告输入固定行 `年龄段：...`；新生成器版本字符串 `2026-11-25.age-band.1`。

- [x] **Step 1: 添加报告语义失败测试**

把以下测试追加到 `tests/test_record_age_context.py`：

```python
from report_store import build_report_input


@pytest.mark.parametrize("value,expected", [
    ("未成年", "年龄段：未成年（仅为用户提供的上下文"),
    ("成年", "年龄段：成年（仅为用户提供的上下文"),
    ("老年", "年龄段：老年（仅为用户提供的上下文"),
    ("不便提供", "年龄段：用户选择不便提供，不得推测"),
    ("", "年龄段：未提供，不得推测"),
    ("自定义年龄", "年龄段：记录值无效，不得推测"),
])
def test_report_input_age_band_states(value, expected):
    rec = records_store.DailyRecord({
        "date": DATE, "observations": {}, "inquiry": {},
        "context": {"age_band": value, "chief_complaint": "合成主诉不发送",
                    "medications": "合成用药不发送"}})
    text = build_report_input(rec, kb_refs=[])
    assert expected in text
    assert "合成主诉不发送" not in text
    assert "合成用药不发送" not in text


def test_old_generator_report_is_stale():
    raw = {"date": DATE, "observations": {}, "inquiry": {},
           "context": {"age_band": "成年"}}
    raw["diagnosis"] = {"report": {
        "input_hash": observation_input_hash(records_store.DailyRecord(raw)),
        "generator_version": "2026-10-27.b07.1"}}
    assert "生成器版本已变化" in report_state(records_store.DailyRecord(raw))["reasons"]
    raw["diagnosis"]["report"]["generator_version"] = DERIVED_GENERATOR_VERSION
    assert report_state(records_store.DailyRecord(raw))["stale"] is False
```

- [x] **Step 2: 运行报告测试并确认先失败**

Run: `pytest tests/test_record_age_context.py -q -k "report_input_age_band_states or old_generator_report_is_stale"`
Expected: 六种输入状态失败；旧生成器用例因常量尚未提升而失败。

- [x] **Step 3: 加入最小报告输入并提升生成器版本**

在 `build_report_input()` 的问诊输出之后加入：

```python
    from wizard_store import CONTEXT_SPEC
    age_options = next(field["options"] for field in CONTEXT_SPEC
                       if field["key"] == "age_band")
    context = rec.raw.get("context", {})
    age_band = context.get("age_band", "") if isinstance(context, dict) else ""
    lines.append("")
    if age_band in ("未成年", "成年", "老年"):
        lines.append(f"年龄段：{display_text(age_band, 32)}（仅为用户提供的上下文，"
                     "不单独推导疾病、体质、方药或剂量）")
    elif age_band == "不便提供":
        lines.append("年龄段：用户选择不便提供，不得推测")
    elif not age_band:
        lines.append("年龄段：未提供，不得推测")
    elif age_band not in age_options:
        lines.append("年龄段：记录值无效，不得推测")
    else:
        lines.append("年龄段：记录值无效，不得推测")
```

将 `src/derived.py` 中常量改为：

```python
DERIVED_GENERATOR_VERSION = "2026-11-25.age-band.1"
```

最后 `else` 是防御未知未来选项，禁止未经复核的新选项静默进入模型输入；新增选项时必须同步报告文案和测试。

- [x] **Step 4: 运行报告与存储测试**

Run: `pytest tests/test_record_age_context.py -q`
Expected: PASS。

- [x] **Step 5: 提交报告任务**

```bash
git add web/report_store.py src/derived.py tests/test_record_age_context.py
git commit -m "fix(report): 将年龄段纳入实际模型输入"
```

---

### Task 3: 详情页显示、内联修正与真实路由

**Files:**
- Modify: `web/app.py` 的 `record_detail()` 及记录路由区域。
- Modify: `web/templates/record.html` 顶部信息卡片和既有脚本区域。
- Test: `tests/test_record_age_context.py`

**Interfaces:**
- Consumes: Task 1 的 `update_age_band()`、现有 `WriteConflictError` errorhandler、Task 2 的报告状态。
- Produces: `POST /record/<date>/age-band`；JSON 输入 `{"value": "成年"}`；DOM ID `record-head`、`age-band-summary`、`age-band-edit`、`age-band-form`、`age-band-value`、`age-band-save`、`age-band-cancel`、`age-band-error`。

- [x] **Step 1: 添加 Flask 路由和页面失败测试**

追加到 `tests/test_record_age_context.py`：

```python
import shutil
from app import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "2026-06-25_analysis.json"


def _client(tmp_path, monkeypatch, context):
    daily, backup, path = _paths(tmp_path)
    daily.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["context"] = context
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    for key in ("VISION_API_KEY", "VISION_DISABLED", "LLM_API_KEY", "LLM_MODEL",
                "LLM_BASE_URL", "LLM_DISABLED", "WEB_ADMIN_TOKEN", "WEB_HOST"):
        monkeypatch.delenv(key, raising=False)
    app = create_app(env_file=str(tmp_path / ".env"), data_root=str(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    client.post("/welcome", headers={"Origin": "http://localhost"})
    return client, path


def test_detail_displays_age_band_and_form(tmp_path, monkeypatch):
    client, path = _client(tmp_path, monkeypatch, {"age_band": "成年"})
    html = client.get(f"/record/{DATE}").get_data(as_text=True)
    assert 'id="record-head"' in html
    assert 'id="age-band-summary"' in html
    assert "年龄段：成年" in html
    assert 'id="age-band-edit"' in html
    assert 'id="age-band-form"' in html
    assert 'id="age-band-cancel"' in html


def test_detail_marks_invalid_age_band(tmp_path, monkeypatch):
    client, path = _client(tmp_path, monkeypatch, {"age_band": "自定义年龄"})
    html = client.get(f"/record/{DATE}").get_data(as_text=True)
    assert "记录值无效，请修正" in html
    assert "自定义年龄" not in html


def test_age_band_route_set_clear_and_missing_value(tmp_path, monkeypatch):
    client, path = _client(tmp_path, monkeypatch, {})
    response = client.post(f"/record/{DATE}/age-band", json={"value": "成年"})
    assert response.status_code == 200 and response.get_json()["ok"] is True
    assert json.loads(path.read_text(encoding="utf-8"))["context"]["age_band"] == "成年"
    assert client.post(f"/record/{DATE}/age-band", json={}).status_code == 400
    assert client.post(f"/record/{DATE}/age-band", json={"value": "幼儿"}).status_code == 400
    assert client.post(f"/record/{DATE}/age-band", data={}).status_code == 400
    response = client.post(f"/record/{DATE}/age-band", data={"value": ""})
    assert response.status_code == 302
    assert "age_band" not in json.loads(path.read_text(encoding="utf-8"))["context"]


def test_age_band_route_conflict_uses_existing_409(tmp_path, monkeypatch):
    client, path = _client(tmp_path, monkeypatch, {"age_band": "成年"})
    original_backup = records_store.backup_file

    def competing_backup(filepath, backup_dir):
        raw, _ = io_utils.read_versioned_json(filepath)
        raw["external_marker"] = "other-window"
        io_utils.atomic_write_json(filepath, raw)
        return original_backup(filepath, backup_dir)

    monkeypatch.setattr(records_store, "backup_file", competing_backup)
    response = client.post(f"/record/{DATE}/age-band", json={"value": "老年"})
    assert response.status_code == 409
    assert response.get_json()["conflict"] is True
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["external_marker"] == "other-window"
    assert raw["context"]["age_band"] == "成年"
```

- [x] **Step 2: 运行页面测试并确认先失败**

Run: `pytest tests/test_record_age_context.py -q -k "detail_displays or detail_marks or route_set or route_conflict"`
Expected: 路由返回 404，页面缺少约定 DOM。

- [x] **Step 3: 增加详情元数据与专用路由**

在 `record_detail()` 的 `view = records_store.record_detail(...)` 之后、`render_template()` 之前加入：

```python
        from wizard_store import CONTEXT_SPEC
        age_options = next(field["options"] for field in CONTEXT_SPEC
                           if field["key"] == "age_band")
        context = rec.raw.get("context", {})
        view["age_band"] = context.get("age_band", "") if isinstance(context, dict) else ""
        view["age_band_options"] = age_options
```

在记录路由区域加入：

```python
    @app.post("/record/<date>/age-band")
    def record_age_band():
        if not admin_allowed():
            return jsonify({"ok": False, "error": "无权限：需管理口令"}), 403
        if not _DATE_RE.match(date):
            abort(404)
        if request.is_json:
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or set(body) != {"value"} \
                    or not isinstance(body["value"], str):
                return jsonify({"ok": False, "error": "请求必须只包含字符串 value"}), 400
            value = body["value"]
        else:
            if "value" not in request.form:
                return jsonify({"ok": False, "error": "缺少 value，未执行清空或修改"}), 400
            value = request.form["value"]
        result = records_store.update_age_band(
            daily_dir, backup_dir, date, value,
            client=request.remote_addr or "", timezone_name=cfg("TCM_TIMEZONE") or None)
        if result["ok"] and not request.is_json:
            return redirect(f"/record/{date}#record-head")
        return jsonify(result), (200 if result["ok"] else 400)
```

版本冲突无需另写分支，复用应用现有 `WriteConflictError` errorhandler 返回 409。

- [x] **Step 4: 在详情顶部加入紧凑显示和内联表单**

给日期所在顶部 `<div class="card">` 增加 `id="record-head"`。在覆盖度、置信度等标签所在 `<div>` 之后加入：

```html
<div class="row wrap" style="margin-top:10px; gap:8px; max-width:100%;">
  <span class="tag{% if r.age_band and r.age_band not in r.age_band_options %} cinnabar{% endif %}"
        id="age-band-summary">
    年龄段：{% if not r.age_band %}未提供{% elif r.age_band in r.age_band_options %}{{ r.age_band }}{% else %}记录值无效，请修正{% endif %}
  </span>
  <button class="btn btn-ghost btn-sm" type="button" id="age-band-edit">修正年龄段</button>
</div>
<form id="age-band-form" method="post" action="/record/{{ r.date }}/age-band"
      style="display:none; margin-top:10px; gap:8px; align-items:center; flex-wrap:wrap; max-width:100%;">
  <label for="age-band-value">年龄段</label>
  <select id="age-band-value" name="value" style="max-width:100%;">
    <option value=""{% if not r.age_band %} selected{% endif %}>未提供</option>
    {% for option in r.age_band_options %}
    <option value="{{ option }}"{% if r.age_band == option %} selected{% endif %}>{{ option }}</option>
    {% endfor %}
  </select>
  <button class="btn btn-primary btn-sm" id="age-band-save" type="submit">保存</button>
  <button class="btn btn-ghost btn-sm" id="age-band-cancel" type="button">取消</button>
  <span id="age-band-error" role="alert"
        style="color:var(--cinnabar-deep); overflow-wrap:anywhere; max-width:100%;"></span>
</form>
<p class="faint" style="font-size:12px; margin:6px 0 0;">
  年龄段仅为可选背景，不是精确出生日期，不单独推导疾病、体质、方药或剂量。
</p>
```

在模板既有脚本末尾加入：

```javascript
(function () {
  var edit = document.getElementById("age-band-edit");
  var form = document.getElementById("age-band-form");
  var select = document.getElementById("age-band-value");
  var save = document.getElementById("age-band-save");
  var cancel = document.getElementById("age-band-cancel");
  var error = document.getElementById("age-band-error");
  if (!edit || !form || !select || !save || !cancel || !error) return;
  edit.addEventListener("click", function () {
    form.style.display = "flex";
    error.textContent = "";
    select.focus();
  });
  cancel.addEventListener("click", function () {
    form.style.display = "none";
    error.textContent = "";
    edit.focus();
  });
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    save.disabled = true;
    error.textContent = "";
    try {
      var response = await fetch(form.action, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({value: select.value})
      });
      var contentType = response.headers.get("Content-Type") || "";
      if (!contentType.includes("application/json")) throw new Error("服务返回非 JSON 响应");
      var data = await response.json();
      if (!response.ok || !data.ok) {
        throw new Error(data.error || (data.errors || []).join("；") || "保存失败");
      }
      location.reload();
    } catch (exception) {
      error.textContent = exception.message || String(exception);
      save.disabled = false;
    }
  });
})();
```

- [x] **Step 5: 运行页面与全部新增测试**

Run: `pytest tests/test_record_age_context.py -q`
Expected: PASS。

- [x] **Step 6: 提交页面任务**

```bash
git add web/app.py web/templates/record.html tests/test_record_age_context.py
git commit -m "fix(web): 在详情页展示并修正年龄段"
```

---

### Task 4: 文档、全量回归和隔离浏览器验收

**Files:**
- Modify: `README.md`
- Modify: `docs/user-guide.md`
- Modify: `docs/web-quickstart.md`
- Modify: `CHANGELOG.md`
- Modify: `docs/KNOWN_ISSUES.md`

**Interfaces:**
- Consumes: Tasks 1–3 的最终路由、页面 ID、输入语义和版本。
- Produces: 用户可操作的年龄段说明、可复核修复记录及完整验收证据。

- [x] **Step 1: 同步用户文档**

在三份用户文档的实际记录修正／报告章节加入以下含义，保持各文件既有结构，不另建重复章节：

```markdown
记录详情页顶部显示可选的“年龄段”。通过“修正年龄段”可选择未成年、成年、老年、不便提供，或恢复为未提供；旧记录也可直接修正，不需要重走向导。未提供、不便提供或历史值无效时，报告输入均明确要求模型不得推测。报告只携带年龄段这一可选背景，不因该功能额外发送主诉、用药、过敏史等其他上下文。年龄段变化会使旧报告过期，改回原值且其他条件一致时可恢复有效。
```

在 `KNOWN_ISSUES.md` 新增已修复条目“年龄段上下文展示与报告输入断裂”，包含通用的现象、可复现证据、根因、影响和处置，不写真实记录内容。`CHANGELOG.md` 写入实际修改和最终测试／浏览器结果；测试数量只复制本次真实输出，不预先填数。

- [x] **Step 2: 运行文档检查和全量测试**

Run: `git diff --check && pytest tests/ -q`
Expected: 全部通过；既有 Windows 无符号链接权限用例如仍跳过，须与实际输出一致，不伪造权限结果。

- [x] **Step 3: 准备完全隔离的浏览器场景**

停止当前由本对话启动的正式服务，避免旧进程与新模板混用；不终止其他进程。创建 `private/.age-band-e2e/serve.py`：

```python
from pathlib import Path
import json
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "private" / ".age-band-e2e"
DATA = WORK / "data"
DAILY = DATA / "records" / "daily"
DAILY.mkdir(parents=True, exist_ok=True)
shutil.copyfile(ROOT / "tests/fixtures/2026-06-25_analysis.json",
                DAILY / "2026-06-25_analysis.json")
path = DAILY / "2026-06-25_analysis.json"
raw = json.loads(path.read_text(encoding="utf-8"))
raw["context"] = {"chief_complaint": "合成主诉不发送", "medications": "合成用药不发送"}
path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
import envfile
from app import create_app
from server import serve_http

envfile.write_env(str(WORK / ".env"), {
    "VISION_DISABLED": "1", "LLM_DISABLED": "1", "WEB_HOST": "127.0.0.1",
    "TCM_KB_ALLOW_EXTERNAL_KB": "1",
    "TCM_KB_ROOT": str(ROOT / "tests/fixtures/knowledge_base")})
app = create_app(env_file=str(WORK / ".env"), data_root=str(DATA))
app.config.update(BOUND_HOST="127.0.0.1", BOUND_PORT=8601)
serve_http(app, host="127.0.0.1", port=8601)
```

Run: `.venv/Scripts/python.exe private/.age-band-e2e/serve.py`
Expected: 只在 `127.0.0.1:8601` 监听；该进程使用临时数据、公开检索 fixture 和关闭的模型开关。

- [x] **Step 4: 用实际浏览器验证设置、刷新、取消和清空**

用 InAppBrowser 打开 `http://127.0.0.1:8601/record/2026-06-25`，完成三项 welcome 后：

1. 断言 `age-band-summary` 为“年龄段：未提供”。
2. 点击 `age-band-edit`，再点击 `age-band-cancel`；断言无 POST 请求、记录哈希不变。
3. 再打开表单，用 `select_option` 将 `age-band-value` 设为 `成年`，点击 `age-band-save`。
4. 等待刷新，断言摘要为“年龄段：成年”；再次刷新仍为“成年”。**此时立即运行本步骤末尾的报告输入核对命令，再继续后续状态。**
5. 选择“不便提供”并保存，断言不与“未提供”混同。
6. 选择空值并保存，断言恢复“未提供”，旧报告若存在必须显示过期。
7. 在桌面和 360px 仿真视口检查 `document.documentElement.scrollWidth <= window.innerWidth`。
8. 网络捕获只允许本机回环地址；不得出现模型或其他外部请求。

设置“成年”后，用以下命令核对真实记录生成的报告输入：

```bash
.venv/Scripts/python.exe -c "import sys; from pathlib import Path; root=Path.cwd(); sys.path[:0]=[str(root),str(root/'web')]; import records_store; from report_store import build_report_input; rec=records_store.load_record(str(root/'private/.age-band-e2e/data/records/daily'),'2026-06-25'); text=build_report_input(rec,kb_refs=[]); assert '年龄段：成年' in text; assert '合成主诉不发送' not in text; assert '合成用药不发送' not in text; print('年龄段输入与其他上下文隔离通过')"
```

Expected: 输出“年龄段输入与其他上下文隔离通过”。

- [x] **Step 5: 清理隔离场景并提交文档**

停止 8601 临时服务，关闭其浏览器页，删除 `private/.age-band-e2e`。确认正式记录目录未被该场景引用或修改。

```bash
git add README.md docs/user-guide.md docs/web-quickstart.md CHANGELOG.md docs/KNOWN_ISSUES.md
git commit -m "docs(web): 更新年龄段联动说明与验收记录"
```

- [x] **Step 6: 合并本地 main 并恢复正式服务**

```bash
git status -sb
git switch main
git merge --no-ff fix/record-age-context
```

只合并已验收提交；不加入 `REVIEW_知识库_tcm-tongue-system_v1.21.0_2026-11-21.md`、`records/`、`private/`、`.env` 或其他未授权文件。用 `.venv/Scripts/python.exe scripts/start_web.py` 在后台重新启动正式 8600。

- [x] **Step 7: 重新生成既定正式报告**

确认 2026-11-19 当前年龄段仍为空时，页面必须显示“未提供”，不得自动恢复历史“成年”。先通过 `records_store.backup_file()` 建立独立安全备份，再走正式 `POST /record/2026-11-19/report` 重新生成一次，不自动重试。

成功后核验：新 `generated_at`、新 `generator_version`、当前 `input_hash`、当前三类知识库根与版本；`report_state()["stale"] is False`；详情页显示新报告和“年龄段：未提供”。失败则保留备份并报告实际错误，不伪造成功。

## Self-Review 结果

- 设计中的显示、四种状态、专用写入、并发冲突、恢复、报告输入、版本升级、A／B／C 形状、文档和浏览器验收均映射到具体任务。
- 所有跨任务函数名、路由、DOM ID 和返回字段一致。
- 版本冲突由 `atomic_write_json()` 抛出，经应用既有 errorhandler 转换为 409；存储测试使用 `pytest.raises`，路由测试检查真实 409。
- 计划不包含真实记录内容、私有知识库正文、真实密钥或额外模型调用。
- 不拆分子系统，不引入新模块或依赖；每个编码任务都有独立失败—通过—提交闭环。
