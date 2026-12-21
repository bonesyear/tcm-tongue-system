import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "web"))

import io_utils
import records_store
import wizard_store
from app import create_app
from src.derived import current_derived_meta
from src.record import DailyRecord
from wizard_submission import (
    DangerAckRequired, SubmissionCommitted, SubmissionRejected, submit_wizard,
)

DATE = "2026-12-21"


def _paths(root):
    return root / "records" / "daily", root / "records" / "photos", root / "records" / "_backup"


def _draft(parts=None, **extra):
    parts = {part["part"]: {"status": "skip_normal"} for part in wizard_store.PARTS} | (parts or {})
    return {"date": DATE, "parts": parts, "inquiry": {}, **extra}


def _save(root, draft):
    daily, _, _ = _paths(root)
    wizard_store.save_draft(str(daily), draft)
    return io_utils.file_version(wizard_store.draft_path(str(daily), DATE))


def _record(root, raw):
    daily, _, _ = _paths(root)
    path = daily / f"{DATE}_analysis.json"
    io_utils.atomic_write_json(str(path), raw, None)
    return path


def _stage_photo(root, draft=None, part="舌面"):
    from PIL import Image

    daily, photos, _ = _paths(root)
    staging = photos / DATE / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    output = io.BytesIO()
    Image.new("RGB", (3, 2), (20, 40, 60)).save(output, format="JPEG")
    name = f"{part}-synthetic.jpg"
    (staging / name).write_bytes(output.getvalue())
    state = {"status": "observed", "source": "vision", "method": "photo",
             "part": part, "evidence": {"part": part},
             "photo": f"{part}.jpg", "photo_staging": name,
             "observation": {"body": {"color": "淡红"}}}
    draft = draft or _draft()
    draft["parts"][part] = state
    _save(root, draft)
    return staging / name


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def test_default_new_preserves_manual_audit_declarations_and_inquiry(tmp_path):
    draft = _draft(parts={"舌面": {
        "status": "manual", "source": "manual", "method": "manual",
        "observation": {"body": {"color": "淡红"}},
    }}, inquiry={"手足温凉": "温"})
    _save(tmp_path, draft)
    result = submit_wizard(data_root=tmp_path, date=DATE)

    assert isinstance(result, SubmissionCommitted)
    assert result.date == DATE
    assert result.danger_acknowledged is None
    assert result.cleared == result.revived == []
    daily, _, _ = _paths(tmp_path)
    raw = _read(daily / f"{DATE}_analysis.json")
    assert raw["schema_version"] == 2
    assert raw["manual_entry"] == ["tongue"]
    assert raw["inquiry"]["手足温凉"] == {"asked": True, "answer": "温"}
    assert raw["observations"]["tongue"]["body"]["color"] == "淡红"
    assert raw["declarations"]
    assert raw["pristine_snapshot"]["purpose"] == "pristine"
    assert not wizard_store.load_draft(str(daily), DATE)["parts"]


def test_fixed_date_timezone_photo_binding_and_pristine(tmp_path):
    existing = {"date": DATE, "record_id": "old-id", "restore_state": {"active": True},
                "diagnosis": {"report": {"markdown": "合成旧报告"}}, "observations": {}}
    _record(tmp_path, existing)
    staging = _stage_photo(tmp_path)
    result = submit_wizard(data_root=tmp_path, date=DATE, timezone_name="Asia/Shanghai")

    assert isinstance(result, SubmissionCommitted)
    daily, photos, backup = _paths(tmp_path)
    raw = _read(daily / f"{DATE}_analysis.json")
    assert raw["date"] == DATE and raw["timestamp"].endswith("+08:00")
    assert raw["photos"] == {"舌面": "舌面.jpg"}
    assert raw["photo_coverage"] == ["tongue"]
    assert raw["diagnosis"]["report"]["markdown"] == "合成旧报告"
    assert "restore_state" not in raw
    assert (photos / DATE / "舌面.jpg").is_file()
    assert not staging.exists()
    assert raw["pristine_snapshot"]["id"] in {item["id"] for item in _read(backup / ".index.json")}
    assert any(item["purpose"] == "wizard" for item in _read(backup / ".index.json"))


@pytest.mark.parametrize("shape", ["A", "C"])
def test_legacy_shapes_can_rebuild_but_merge_rejects_without_overwrite(tmp_path, shape):
    old = ({"date": DATE, "vision_analysis": {"舌诊": {"舌质": "淡红"}}} if shape == "A"
           else {"date": DATE, "tongue": {"body_color": "淡红"}})
    old["diagnosis"] = {"report": {"markdown": f"合成{shape}旧报告"}}
    path = _record(tmp_path, old)
    before = path.read_bytes()
    _save(tmp_path, _draft())

    rejected = submit_wizard(data_root=tmp_path, date=DATE, mode="merge")
    assert isinstance(rejected, SubmissionRejected)
    assert "重新分析" in rejected.error
    assert path.read_bytes() == before

    committed = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(committed, SubmissionCommitted)
    raw = _read(path)
    assert raw["schema_version"] == 2
    assert raw["diagnosis"]["report"]["markdown"] == f"合成{shape}旧报告"


def test_merge_preserves_old_fields_and_covered_dimensions(tmp_path):
    old = {"date": DATE, "custom_note": "旧注记", "tags": ["合成标签"],
           "observations": {"tongue": {"body": {"color": "红绛"}}}}
    path = _record(tmp_path, old)
    _save(tmp_path, _draft(parts={"皮肤": {
        "status": "manual", "source": "manual", "method": "manual",
        "observation": {"color": "正常"},
    }}))
    result = submit_wizard(data_root=tmp_path, date=DATE, mode="merge")

    assert isinstance(result, SubmissionCommitted)
    raw = _read(path)
    assert raw["custom_note"] == "旧注记" and raw["tags"] == ["合成标签"]
    assert raw["observations"]["tongue"]["body"]["color"] == "红绛"
    assert raw["observations"]["skin"]["color"] == "正常"


@pytest.mark.parametrize("acknowledge,expected", [
    ({"daiyang": "keep"}, "keep"),
    ("fix", "dismiss"),
])
def test_danger_requires_current_acknowledgement_and_recomputes_hash(
        tmp_path, acknowledge, expected):
    _save(tmp_path, _draft(danger_flags={"triggered": ["daiyang"], "not_triggered": []}))
    daily, _, backup = _paths(tmp_path)
    first = submit_wizard(data_root=tmp_path, date=DATE)

    assert isinstance(first, DangerAckRequired) and first.stale is False
    assert first.token and first.error is None
    assert first.danger[0]["key"] == "daiyang" and first.danger[0]["can_dismiss"] is True
    assert not (daily / f"{DATE}_analysis.json").exists()
    assert not (backup / ".index.json").exists()

    committed = submit_wizard(data_root=tmp_path, date=DATE,
                              acknowledge=acknowledge, danger_token=first.token)
    assert isinstance(committed, SubmissionCommitted)
    assert committed.danger_acknowledged == acknowledge
    raw = _read(daily / f"{DATE}_analysis.json")
    assert raw["danger_review"][-1]["decision"] == expected
    assert raw["derived_meta"] == current_derived_meta(DailyRecord(raw))


def test_missing_stale_and_changed_danger_token_never_write_record(tmp_path):
    _save(tmp_path, _draft(parts={"舌面": {
        "status": "manual", "source": "manual", "method": "manual",
        "observation": {"coating": {"peeling": "镜面"}},
    }}))
    daily, _, _ = _paths(tmp_path)
    missing = submit_wizard(data_root=tmp_path, date=DATE, acknowledge="keep")
    assert isinstance(missing, DangerAckRequired) and missing.stale is True

    first = submit_wizard(data_root=tmp_path, date=DATE)
    draft = wizard_store.load_draft(str(daily), DATE)
    draft["parts"]["舌面"]["observation"]["coating"]["thickness"] = "焦黑"
    _save(tmp_path, draft)
    changed = submit_wizard(data_root=tmp_path, date=DATE)
    assert changed.token != first.token
    stale = submit_wizard(data_root=tmp_path, date=DATE, acknowledge="keep",
                          danger_token=first.token)
    assert isinstance(stale, DangerAckRequired) and stale.stale is True
    assert stale.token == changed.token and "重新确认" in stale.error
    assert not (daily / f"{DATE}_analysis.json").exists()


def test_pending_and_mixed_danger_rejections_keep_error_shape(tmp_path):
    daily, _, _ = _paths(tmp_path)
    _save(tmp_path, _draft(parts={"舌面": {"status": "pending"}}))
    pending = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(pending, SubmissionRejected)
    assert "未处理" in pending.error and pending.errors is None

    _save(tmp_path, _draft(danger_flags={
        "triggered": [], "daiyang": {"triggered": True, "finding": "合成红旗"}}))
    mixed = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(mixed, SubmissionRejected)
    assert mixed.error is None and any("混合" in error for error in mixed.errors)


def test_draft_conflict_preserves_external_change_then_retry(tmp_path, monkeypatch):
    old_path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _save(tmp_path, _draft())
    daily, _, _ = _paths(tmp_path)
    draft_file = wizard_store.draft_path(str(daily), DATE)
    original = records_store.validate_candidate

    def competing_validate(raw, workdir, **kwargs):
        draft = wizard_store.load_draft(str(daily), DATE)
        draft["external_marker"] = "other-draft"
        wizard_store.save_draft(str(daily), draft)
        return original(raw, workdir, **kwargs)

    monkeypatch.setattr(records_store, "validate_candidate", competing_validate)
    with pytest.raises(io_utils.WriteConflictError):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _read(draft_file)["external_marker"] == "other-draft"
    assert _read(old_path)["marker"] == "original"

    monkeypatch.setattr(records_store, "validate_candidate", original)
    assert isinstance(submit_wizard(data_root=tmp_path, date=DATE), SubmissionCommitted)
    assert not os.path.exists(draft_file)


def test_record_conflict_preserves_external_change_then_retry(tmp_path, monkeypatch):
    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _save(tmp_path, _draft())
    original = records_store.validate_candidate

    def competing_validate(raw, workdir, **kwargs):
        external = _read(path)
        external["marker"] = "other-record"
        io_utils.atomic_write_json(str(path), external)
        return original(raw, workdir, **kwargs)

    monkeypatch.setattr(records_store, "validate_candidate", competing_validate)
    with pytest.raises(io_utils.WriteConflictError):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _read(path)["marker"] == "other-record"
    assert wizard_store.load_draft(str(_paths(tmp_path)[0]), DATE)["parts"]

    monkeypatch.setattr(records_store, "validate_candidate", original)
    assert isinstance(submit_wizard(data_root=tmp_path, date=DATE), SubmissionCommitted)


def test_skipped_constitution_assessment_is_finalized_without_results(tmp_path):
    import constitution_store

    assessment = constitution_store.build_assessment(
        {}, None, skipped=True, final=False, timezone_name="Asia/Shanghai")
    _save(tmp_path, _draft(constitution_assessment=assessment))
    result = submit_wizard(data_root=tmp_path, date=DATE, timezone_name="Asia/Shanghai")

    assert isinstance(result, SubmissionCommitted)
    raw = _read(_paths(tmp_path)[0] / f"{DATE}_analysis.json")
    assert raw["constitution_assessment"]["status"] == "skipped"
    assert raw["constitution_assessment"]["evaluation"]["results"] == {}
    assert raw["constitution_assessment"]["updated_at"].endswith("+08:00")


def test_merge_rejects_dismissal_of_untouched_old_danger(tmp_path):
    path = _record(tmp_path, {
        "date": DATE,
        "observations": {"tongue": {"coating": {"peeling": "镜面"}}},
        "danger_flags": {"triggered": ["old_external"], "not_triggered": []},
    })
    before = path.read_bytes()
    _save(tmp_path, _draft())
    first = submit_wizard(data_root=tmp_path, date=DATE, mode="merge")
    assert isinstance(first, DangerAckRequired)
    assert all(item["can_dismiss"] is False for item in first.danger)

    rejected = submit_wizard(
        data_root=tmp_path, date=DATE, mode="merge",
        acknowledge={"mirror_tongue": "dismiss", "old_external": "keep"},
        danger_token=first.token)
    assert isinstance(rejected, SubmissionRejected)
    assert "merge 不能判未触及" in rejected.error
    assert path.read_bytes() == before


def test_real_route_preserves_success_and_pending_json(tmp_path, monkeypatch):
    env = tmp_path / "synthetic.env"
    env.write_text("VISION_DISABLED=1\nLLM_DISABLED=1\n", encoding="utf-8")
    application = create_app(env_file=str(env), data_root=str(tmp_path))
    application.config["TESTING"] = True
    client = application.test_client()
    client.post("/welcome", headers={"Origin": "http://localhost"})
    _save(tmp_path, _draft())

    response = client.post("/wizard/submit", json={"mode": "new", "date": DATE})
    assert response.status_code == 200
    payload = response.get_json()
    assert set(payload) == {"ok", "date", "warnings", "danger_acknowledged",
                            "cleared", "revived"}
    assert payload["ok"] is True and payload["date"] == DATE
    assert payload["danger_acknowledged"] is None
    assert payload["cleared"] == payload["revived"] == []
    assert isinstance(payload["warnings"], list) and payload["warnings"]

    _save(tmp_path, _draft(parts={"舌面": {"status": "pending"}}))
    response = client.post("/wizard/submit", json={"date": DATE})
    assert response.status_code == 400
    assert response.get_json()["ok"] is False
    assert "未处理" in response.get_json()["error"]
