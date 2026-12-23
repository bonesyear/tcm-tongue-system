import datetime
import io
import json
import os
import subprocess
import sys
from types import MappingProxyType, SimpleNamespace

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
        tmp_path, monkeypatch, acknowledge, expected):
    class FixedDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime(2026, 12, 21, 12, 0, 0)

    monkeypatch.setattr("src.derived.datetime", SimpleNamespace(datetime=FixedDateTime))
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
    import time_utils
    monkeypatch.setattr(time_utils, "today",
                        lambda name=None: datetime.date(2026, 12, 21))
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


def test_normal_commit_has_no_new_diagnostic_output(tmp_path, capsys):
    _save(tmp_path, _draft())
    result = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(result, SubmissionCommitted)
    assert capsys.readouterr().err == ""


def _tree_bytes(root):
    return {str(path.relative_to(root)): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file() and path.name != ".write.lock"}


@pytest.mark.parametrize("has_existing", [False, True])
def test_draft_delete_failure_after_record_write_restores_all(
        tmp_path, monkeypatch, has_existing):
    if has_existing:
        _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original-record"})
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    (photos / DATE / "舌面.jpg").write_bytes(b"original-photo")
    before = _tree_bytes(tmp_path)
    original_discard = wizard_store.discard_draft

    def delete_then_fail(daily_dir, date, expected_version):
        original_discard(daily_dir, date, expected_version)
        raise OSError("synthetic-draft-delete-failure")

    monkeypatch.setattr(wizard_store, "discard_draft", delete_then_fail)
    with pytest.raises(OSError, match="synthetic-draft-delete-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _tree_bytes(tmp_path) == before


def test_expected_value_error_after_photo_commit_compensates_before_rejection(
        tmp_path, monkeypatch):
    _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original-record"})
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    (photos / DATE / "舌面.jpg").write_bytes(b"original-photo")
    before = _tree_bytes(tmp_path)
    original_backup = records_store.backup_file

    def expected_failure(path, backup_dir, purpose="correction"):
        if purpose == "wizard":
            raise ValueError("expected-domain-error")
        return original_backup(path, backup_dir, purpose)

    monkeypatch.setattr(records_store, "backup_file", expected_failure)
    result = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(result, SubmissionRejected)
    assert result.error == "expected-domain-error"
    assert _tree_bytes(tmp_path) == before


def _two_staged_photos(root):
    first = _stage_photo(root)
    draft = wizard_store.load_draft(str(_paths(root)[0]), DATE)
    second = _stage_photo(root, draft, part="舌底")
    _, photos, _ = _paths(root)
    (photos / DATE / "舌面.jpg").write_bytes(b"old-first-photo")
    (photos / DATE / "舌底.jpg").write_bytes(b"old-second-photo")
    return first, second


def test_pristine_failure_leaves_record_draft_photos_and_index_unchanged(
        tmp_path, monkeypatch):
    _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    (photos / DATE / "舌面.jpg").write_bytes(b"original-photo")
    before = _tree_bytes(tmp_path)
    import lifecycle_store

    monkeypatch.setattr(lifecycle_store, "create_pristine_snapshot",
                        lambda *args: (_ for _ in ()).throw(OSError("pristine-failure")))
    with pytest.raises(OSError, match="pristine-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _tree_bytes(tmp_path) == before


def test_unregistered_pristine_partial_side_effect_is_retained_and_diagnosed(
        tmp_path, monkeypatch, capsys):
    import lifecycle_store

    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    original_record = path.read_bytes()
    _stage_photo(tmp_path)
    daily, _, backup = _paths(tmp_path)
    original_create = lifecycle_store.create_pristine_snapshot
    created = []

    def create_then_fail(raw, backup_dir):
        snapshot = original_create(raw, backup_dir)
        created.append(snapshot)
        raise OSError("pristine-after-write-failure")

    monkeypatch.setattr(lifecycle_store, "create_pristine_snapshot", create_then_fail)
    with pytest.raises(OSError, match="pristine-after-write-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert path.read_bytes() == original_record
    assert wizard_store.load_draft(str(daily), DATE)["parts"]
    assert (backup / created[0]["id"]).is_file()
    assert created[0]["id"] in {item["id"] for item in _read(backup / ".index.json")}
    assert "未返回登记信息" in capsys.readouterr().err


def test_photo_old_backup_failure_restores_everything(tmp_path, monkeypatch):
    import photo_store

    _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    old_photo = photos / DATE / "舌面.jpg"
    old_photo.write_bytes(b"original-photo")
    before = _tree_bytes(tmp_path)
    original_replace = photo_store.os.replace

    def fail_old_backup(source, destination):
        if os.path.abspath(source) == os.path.abspath(old_photo):
            raise OSError("photo-backup-failure")
        return original_replace(source, destination)

    monkeypatch.setattr(photo_store.os, "replace", fail_old_backup)
    with pytest.raises(OSError, match="photo-backup-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _tree_bytes(tmp_path) == before


def test_second_photo_promotion_failure_rolls_back_both_photos(tmp_path, monkeypatch):
    import photo_store

    _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _, second = _two_staged_photos(tmp_path)
    _, photos, _ = _paths(tmp_path)
    target = photos / DATE / "舌底.jpg"
    before = _tree_bytes(tmp_path)
    original_replace = photo_store.os.replace

    def fail_second_promotion(source, destination):
        if os.path.abspath(source) == os.path.abspath(second) \
                and os.path.abspath(destination) == os.path.abspath(target):
            raise OSError("second-photo-promotion-failure")
        return original_replace(source, destination)

    monkeypatch.setattr(photo_store.os, "replace", fail_second_promotion)
    with pytest.raises(OSError, match="second-photo-promotion-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _tree_bytes(tmp_path) == before


def test_old_record_backup_failure_rolls_back_photos_and_registered_snapshots(
        tmp_path, monkeypatch):
    _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    (photos / DATE / "舌面.jpg").write_bytes(b"original-photo")
    before = _tree_bytes(tmp_path)
    original_backup = records_store.backup_file

    def fail_backup(path, backup_dir, purpose="correction"):
        if purpose == "wizard":
            raise OSError("old-record-backup-failure")
        return original_backup(path, backup_dir, purpose)

    monkeypatch.setattr(records_store, "backup_file", fail_backup)
    with pytest.raises(OSError, match="old-record-backup-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _tree_bytes(tmp_path) == before


def test_record_replace_failure_restores_photos_and_keeps_draft(tmp_path, monkeypatch):
    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    (photos / DATE / "舌面.jpg").write_bytes(b"original-photo")
    before = _tree_bytes(tmp_path)
    original_write = io_utils.atomic_write_json

    def fail_record_replace(target, raw, expected_version=io_utils.VERSION_NOT_PROVIDED):
        if os.path.abspath(target) == os.path.abspath(path):
            raise OSError("record-replace-failure")
        return original_write(target, raw, expected_version)

    monkeypatch.setattr(io_utils, "atomic_write_json", fail_record_replace)
    with pytest.raises(OSError, match="record-replace-failure"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _tree_bytes(tmp_path) == before


def _assert_all_transaction_snapshots_retained(root, original_record):
    _, _, backup = _paths(root)
    index = _read(backup / ".index.json")
    assert {item["purpose"] for item in index} == {"pristine", "wizard"}
    for item in index:
        assert (backup / item["id"]).is_file(), item["id"]
    wizard = next(item for item in index if item["purpose"] == "wizard")
    assert (backup / wizard["id"]).read_bytes() == original_record


def test_rollback_failure_is_diagnostic_and_never_reports_success(tmp_path, monkeypatch, capsys):
    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    original_record = path.read_bytes()
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    old_photo = photos / DATE / "舌面.jpg"
    old_photo.write_bytes(b"original-photo")
    daily, _, _ = _paths(tmp_path)
    draft_file = wizard_store.draft_path(str(daily), DATE)
    original_draft = io_utils.file_version(draft_file)
    original_discard = wizard_store.discard_draft
    original_bytes_write = io_utils.atomic_write_bytes

    def delete_then_fail(daily_dir, date, expected_version):
        original_discard(daily_dir, date, expected_version)
        raise OSError("draft-delete-trigger")

    def fail_record_restore(target, data, expected_version=io_utils.VERSION_NOT_PROVIDED):
        if os.path.abspath(target) == os.path.abspath(path) and data == original_record:
            raise OSError("record-compensation-failure")
        return original_bytes_write(target, data, expected_version)

    monkeypatch.setattr(wizard_store, "discard_draft", delete_then_fail)
    monkeypatch.setattr(io_utils, "atomic_write_bytes", fail_record_restore)
    with pytest.raises(RuntimeError, match="补偿未完成.*记录") as caught:
        submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(caught.value.__cause__, OSError)
    assert "draft-delete-trigger" in str(caught.value.__cause__)
    assert _read(path).get("marker") is None
    assert _read(draft_file)["parts"]
    assert io_utils.file_version(draft_file) == original_draft
    assert old_photo.read_bytes() == b"original-photo"
    assert list((photos / DATE / ".staging").glob("*.jpg"))
    _assert_all_transaction_snapshots_retained(tmp_path, original_record)
    diagnostic = str(caught.value) + capsys.readouterr().err
    assert "补偿未完成" in diagnostic
    assert "本事务快照全部保留" in diagnostic


def test_compensation_does_not_overwrite_competing_new_draft(tmp_path, monkeypatch):
    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    original_record = path.read_bytes()
    _stage_photo(tmp_path)
    _, photos, _ = _paths(tmp_path)
    old_photo = photos / DATE / "舌面.jpg"
    old_photo.write_bytes(b"original-photo")
    daily, _, _ = _paths(tmp_path)
    original_discard = wizard_store.discard_draft

    def replace_draft_then_fail(daily_dir, date, expected_version):
        original_discard(daily_dir, date, expected_version)
        wizard_store.save_draft(daily_dir, {"date": date, "parts": {},
                                            "external_marker": "other-draft"})
        raise OSError("draft-delete-after-competing-write")

    monkeypatch.setattr(wizard_store, "discard_draft", replace_draft_then_fail)
    with pytest.raises(RuntimeError, match="补偿未完成.*草稿") as caught:
        submit_wizard(data_root=tmp_path, date=DATE)
    assert path.read_bytes() == original_record
    assert _read(wizard_store.draft_path(str(daily), DATE))["external_marker"] == "other-draft"
    assert old_photo.read_bytes() == b"original-photo"
    assert list((photos / DATE / ".staging").glob("*.jpg"))
    _assert_all_transaction_snapshots_retained(tmp_path, original_record)
    assert "本事务快照全部保留" in str(caught.value)


def test_compensation_preserves_other_process_backup_index_entries(tmp_path, monkeypatch):
    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    original_record = path.read_bytes()
    _stage_photo(tmp_path)
    daily, _, backup = _paths(tmp_path)
    original_discard = wizard_store.discard_draft

    def append_other_snapshot_then_fail(daily_dir, date, expected_version):
        original_discard(daily_dir, date, expected_version)

        script = '''
import os
import sys
sys.path.insert(0, sys.argv[1])
import io_utils
backup = sys.argv[2]
with io_utils.write_lock(backup):
    index, version = io_utils.read_versioned_json(os.path.join(backup, ".index.json"))
    item = {"id": "other-process.bak", "purpose": "wizard", "sequence": 99}
    io_utils.atomic_write_bytes(os.path.join(backup, item["id"]), b"other-process-snapshot")
    index.append(item)
    io_utils.atomic_write_json(os.path.join(backup, ".index.json"), index, version)
'''
        subprocess.run([sys.executable, "-c", script,
                        os.path.dirname(wizard_store.__file__), str(backup)], check=True)
        raise OSError("draft-delete-with-other-backup")

    monkeypatch.setattr(wizard_store, "discard_draft", append_other_snapshot_then_fail)
    with pytest.raises(OSError, match="draft-delete-with-other-backup"):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert path.read_bytes() == original_record
    assert (backup / "other-process.bak").read_bytes() == b"other-process-snapshot"
    assert [item["id"] for item in _read(backup / ".index.json")] == ["other-process.bak"]


def test_photo_conflict_retry_does_not_consume_photo_twice(tmp_path, monkeypatch):
    path = _record(tmp_path, {"date": DATE, "observations": {}, "marker": "original"})
    staging = _stage_photo(tmp_path)
    _, photos, backup = _paths(tmp_path)
    old_photo = photos / DATE / "舌面.jpg"
    old_photo.write_bytes(b"original-photo")
    original_validate = records_store.validate_candidate

    def competing_validate(raw, workdir, **kwargs):
        raw = _read(path)
        raw["marker"] = "other-record"
        io_utils.atomic_write_json(str(path), raw)
        return original_validate(raw, workdir, **kwargs)

    monkeypatch.setattr(records_store, "validate_candidate", competing_validate)
    with pytest.raises(io_utils.WriteConflictError):
        submit_wizard(data_root=tmp_path, date=DATE)
    assert _read(path)["marker"] == "other-record"
    assert old_photo.read_bytes() == b"original-photo"
    assert staging.is_file()

    monkeypatch.setattr(records_store, "validate_candidate", original_validate)
    result = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(result, SubmissionCommitted)
    assert not staging.exists()
    assert old_photo.read_bytes() != b"original-photo"
    assert len(list((backup / "photos" / DATE).rglob("舌面.jpg"))) == 1


def test_mapping_proxy_dismiss_is_saved_as_dismiss(tmp_path):
    _save(tmp_path, _draft(danger_flags={"triggered": ["daiyang"], "not_triggered": []}))
    first = submit_wizard(data_root=tmp_path, date=DATE)
    assert isinstance(first, DangerAckRequired)

    result = submit_wizard(
        data_root=tmp_path, date=DATE,
        acknowledge=MappingProxyType({"daiyang": "dismiss"}),
        danger_token=first.token)
    assert isinstance(result, SubmissionCommitted)
    raw = _read(_paths(tmp_path)[0] / f"{DATE}_analysis.json")
    assert raw["danger_review"][-1]["key"] == "daiyang"
    assert raw["danger_review"][-1]["decision"] == "dismiss"
    assert "daiyang" in raw["danger_flags"]["dismissed"]
