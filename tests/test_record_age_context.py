import json
from pathlib import Path

import pytest

import io_utils
import records_store
from report_store import report_state
from src.derived import DERIVED_GENERATOR_VERSION, observation_input_hash

DATE = "2026-06-25"
OPTIONS = ("未成年", "成年", "老年", "不便提供")


def _paths(tmp_path):
    return (tmp_path / "records" / "daily", tmp_path / "records" / "_backup",
            tmp_path / "records" / "daily" / f"{DATE}_analysis.json")


def _record(tmp_path, shape="B", context=None):
    daily, backup, path = _paths(tmp_path)
    daily.mkdir(parents=True, exist_ok=True)
    raw = {"date": DATE, "context": dict(context or {}), "inquiry": {}}
    if shape == "A":
        raw["vision_analysis"] = {"舌诊": {"舌质颜色": "淡红"}}
    elif shape == "B":
        raw["observations"] = {}
        raw["schema_version"] = 2
    elif shape == "C":
        raw["tongue"] = {}
    else:
        raise ValueError(shape)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return daily, backup, path


def _update(tmp_path, value):
    daily, backup, _ = _paths(tmp_path)
    return records_store.update_age_band(
        str(daily), str(backup), DATE, value,
        client="pytest", timezone_name="Asia/Shanghai")


@pytest.mark.parametrize("shape", ["A", "B", "C"])
def test_age_band_set_and_same_value_noop(tmp_path, shape):
    daily, backup, path = _record(tmp_path, shape=shape, context={"chief_complaint": "保留"})
    result = records_store.update_age_band(
        str(daily), str(backup), DATE, "成年", timezone_name="Asia/Shanghai")
    assert result["ok"] is True and result["unchanged"] is False
    assert result["backup"]
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["context"] == {"chief_complaint": "保留", "age_band": "成年"}
    assert raw["correction_audit"][-1]["dimension"] == "context"
    assert raw["correction_audit"][-1]["indicator"] == "age_band"
    assert raw["correction_audit"][-1]["action"] == "set"
    assert raw["correction_audit"][-1]["method"] == "manual"
    assert raw["correction_audit"][-1]["at"].endswith("+08:00")
    assert raw["manually_corrected"] is True
    assert raw["corrected_at"].endswith("+08:00")
    assert raw["pristine_snapshot"]["id"]
    before = path.read_bytes()
    audit_count = len(raw["correction_audit"])
    pristine = raw["pristine_snapshot"]
    again = records_store.update_age_band(str(daily), str(backup), DATE, "成年")
    after = json.loads(path.read_text(encoding="utf-8"))
    assert again["ok"] is True and again["unchanged"] is True
    assert path.read_bytes() == before
    assert len(after["correction_audit"]) == audit_count
    assert after["pristine_snapshot"] == pristine


@pytest.mark.parametrize("shape", ["A", "B", "C"])
def test_age_band_all_options_overwrite_clear_and_noop(tmp_path, shape):
    for option in OPTIONS:
        initial = "成年" if option == "老年" else "老年"
        daily, backup, path = _record(tmp_path, shape=shape,
                                      context={"sleep": "保留", "age_band": initial})
        changed = records_store.update_age_band(
            str(daily), str(backup), DATE, option, timezone_name="Asia/Shanghai")
        assert changed["ok"] is True and changed["unchanged"] is False
        before = path.read_bytes()
        pristine = json.loads(before)["pristine_snapshot"]
        unchanged = records_store.update_age_band(str(daily), str(backup), DATE, option)
        assert unchanged["ok"] is True and unchanged["unchanged"] is True
        assert path.read_bytes() == before
        cleared = records_store.update_age_band(str(daily), str(backup), DATE, "")
        assert cleared["ok"] is True and cleared["unchanged"] is False
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["context"] == {"sleep": "保留"}
        assert raw["correction_audit"][-1]["action"] == "clear"
        assert raw["correction_audit"][-1]["value"] == ""
        assert raw["pristine_snapshot"] == pristine
        audit_count = len(raw["correction_audit"])
        before = path.read_bytes()
        unchanged_clear = records_store.update_age_band(str(daily), str(backup), DATE, "")
        assert unchanged_clear["ok"] is True and unchanged_clear["unchanged"] is True
        assert path.read_bytes() == before
        assert len(json.loads(before)["correction_audit"]) == audit_count


def test_age_band_preserves_unrelated_record_content(tmp_path):
    daily, backup, path = _record(tmp_path, context={"age_band": "成年", "sleep": "保留"})
    original = json.loads(path.read_text(encoding="utf-8"))
    original["observation_meta"] = {"tongue": {"source": "synthetic"}}
    original["declarations"] = [{"kind": "declared_normal", "part": "tongue"}]
    original["photos"] = {"tongue": "synthetic.jpg"}
    original["constitution_assessment"] = {"status": "skipped"}
    original["danger_review"] = {"history": [{"action": "keep"}]}
    original["diagnosis"] = {"report": {"markdown": "合成旧报告", "input_hash": "old"}}
    path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    assert _update(tmp_path, "老年")["ok"] is True
    current = json.loads(path.read_text(encoding="utf-8"))
    for key in ("observation_meta", "declarations", "photos", "constitution_assessment",
                "danger_review", "diagnosis", "inquiry"):
        assert current[key] == original[key]
    assert current["context"] == {"age_band": "老年", "sleep": "保留"}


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


@pytest.mark.parametrize("raw_value", [[], "not-an-object"])
def test_age_band_rejects_bad_root_and_internal_date(tmp_path, raw_value):
    daily, backup, path = _record(tmp_path)
    if isinstance(raw_value, str):
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["date"] = "2026-06-24"
        raw_value = raw
    path.write_text(json.dumps(raw_value, ensure_ascii=False), encoding="utf-8")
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
                    "medications": "合成用药不发送",
                    "history_allergies": "合成过敏史不发送"}})
    text = build_report_input(rec, kb_refs=[])
    assert expected in text
    assert "合成主诉不发送" not in text
    assert "合成用药不发送" not in text
    assert "合成过敏史不发送" not in text
    assert text.index("问诊覆盖") < text.index("年龄段：") < text.index("国标体质评估")
    if value == "自定义年龄":
        assert value not in text


def test_old_generator_report_is_stale():
    raw = {"date": DATE, "observations": {}, "inquiry": {},
           "context": {"age_band": "成年"}}
    raw["diagnosis"] = {"report": {
        "input_hash": observation_input_hash(records_store.DailyRecord(raw)),
        "generator_version": "2026-10-27.b07.1"}}
    assert "生成器版本已变化" in report_state(records_store.DailyRecord(raw))["reasons"]
    raw["diagnosis"]["report"]["generator_version"] = DERIVED_GENERATOR_VERSION
    assert report_state(records_store.DailyRecord(raw))["stale"] is False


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
    assert 'id="age-band-value"' in html
    assert 'id="age-band-save"' in html
    assert 'id="age-band-cancel"' in html
    assert 'id="age-band-error"' in html
    assert 'name="value"' in html
    assert 'role="alert"' in html
    assert f'action="/record/{DATE}/age-band"' in html


def test_detail_displays_missing_and_declined_age_band(tmp_path, monkeypatch):
    for context, expected in (({}, "年龄段：未提供"),
                              ({"age_band": "不便提供"}, "年龄段：不便提供")):
        client, path = _client(tmp_path, monkeypatch, context)
        html = client.get(f"/record/{DATE}").get_data(as_text=True)
        assert expected in html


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
    before = path.read_bytes()
    response = client.post(f"/record/{DATE}/age-band", json={"value": "成年"})
    assert response.status_code == 200 and response.get_json()["unchanged"] is True
    assert path.read_bytes() == before
    for body in ({}, {"value": "幼儿"}, {"value": 18}, {"value": "成年", "extra": True}, []):
        assert client.post(f"/record/{DATE}/age-band", json=body).status_code == 400
    assert client.post(f"/record/{DATE}/age-band", data={}).status_code == 400
    response = client.post(f"/record/{DATE}/age-band", data={"value": ""})
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/record/{DATE}#record-head")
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
