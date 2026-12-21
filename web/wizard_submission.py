"""向导提交的应用事务入口；不依赖 Flask 或远程模型。"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
import sys
from typing import Literal

import io_utils
import lifecycle_store
import photo_store
import records_store
import wizard_store
from src import danger_review, paths
from src.derived import current_derived_meta
from src.dimensions import from_chinese
from src.record import DailyRecord


@dataclass(frozen=True)
class SubmissionCommitted:
    date: str
    warnings: list[str]
    danger_acknowledged: str | Mapping[str, str] | None
    cleared: list[str]
    revived: list[str]


@dataclass(frozen=True)
class DangerAckRequired:
    danger: list[dict]
    token: str
    error: str | None = None
    stale: bool = False


@dataclass(frozen=True)
class SubmissionRejected:
    error: str | None = None
    errors: list[str] | None = None


SubmissionResult = SubmissionCommitted | DangerAckRequired | SubmissionRejected


def _read_bytes(path):
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


class _SubmissionTransaction:
    def __init__(self, target, draft_file, photos_dir, backup_dir, record_version,
                 draft_version, date):
        self.target = target
        self.date = date
        self.draft_file = draft_file
        self.photos_dir = photos_dir
        self.backup_dir = backup_dir
        self.record_version = record_version
        self.draft_version = draft_version
        self.record_bytes = _read_bytes(target)
        self.draft_bytes = _read_bytes(draft_file)
        self.index_bytes = _read_bytes(os.path.join(backup_dir, ".index.json"))
        self.record_attempted = False
        self.draft_delete_attempted = False
        self.written_record_version = None
        self.photos = {"moves": []}
        self.snapshots = []
        self.pristine_pending = False
        self.backup_pending = False
        self.snapshot_cleanup_attempted = False

    def register_snapshot(self, snapshot):
        self.snapshots.append(dict(snapshot))

    def _restore_record(self):
        if not self.record_attempted:
            return
        current = io_utils.file_version(self.target)
        if self.written_record_version is None:
            if current != self.record_version:
                raise RuntimeError("无法确认本轮记录写入版本，保留当前记录")
            return
        if self.record_bytes is None:
            if current == self.written_record_version:
                io_utils.remove_file(self.target, self.written_record_version)
            elif current is not None:
                raise io_utils.WriteConflictError(self.target)
        elif current != self.record_version:
            io_utils.atomic_write_bytes(
                self.target, self.record_bytes, self.written_record_version)

    def _restore_draft(self):
        if not self.draft_delete_attempted or self.draft_bytes is None:
            return
        current = io_utils.file_version(self.draft_file)
        if current == self.draft_version:
            return
        if current is not None:
            raise io_utils.WriteConflictError(self.draft_file)
        io_utils.atomic_write_bytes(self.draft_file, self.draft_bytes, None)

    def _referenced_snapshots(self):
        try:
            with open(self.target, encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return set()
        if not isinstance(raw, dict):
            raise ValueError("无法确认当前记录的快照引用")
        referenced = set()
        for key in ("pristine_snapshot", "restore_state"):
            value = raw.get(key, {})
            if isinstance(value, dict):
                referenced.update(value[field] for field in ("id", "safety_id")
                                  if isinstance(value.get(field), str))
        return referenced

    def _discard_snapshots(self):
        if not self.snapshots:
            return
        index_path = os.path.join(self.backup_dir, ".index.json")
        with io_utils.write_lock(self.backup_dir):
            index, version = io_utils.read_versioned_json(index_path)
            if not isinstance(index, list):
                raise ValueError("备份索引不是列表，未清理本事务快照")
            referenced = self._referenced_snapshots()
            for snapshot in self.snapshots:
                snapshot_id = snapshot.get("id", "")
                if not isinstance(snapshot_id, str) \
                        or os.path.basename(snapshot_id) != snapshot_id or not snapshot_id:
                    raise ValueError("本事务快照 ID 无效，未清理")
                if snapshot_id in referenced:
                    print(f"[wizard-submit][warn] 快照仍被当前记录引用，保留: {snapshot_id}",
                          file=sys.stderr)
                    continue
                path = os.path.join(self.backup_dir, snapshot_id)
                if os.path.exists(path):
                    os.unlink(path)
                index = [item for item in index
                         if not isinstance(item, dict) or item.get("id") != snapshot_id]
            if self.index_bytes is None and not index:
                io_utils.remove_file(index_path, version)
            elif self.index_bytes is not None and index == json.loads(self.index_bytes):
                io_utils.atomic_write_bytes(index_path, self.index_bytes, version)
            else:
                io_utils.atomic_write_json(index_path, index, version)

    def rollback(self):
        failures = []
        try:
            with io_utils.write_lock(os.path.dirname(self.target)):
                try:
                    self._restore_record()
                except Exception as error:
                    failures.append(("记录", error))
                try:
                    self._restore_draft()
                except Exception as error:
                    failures.append(("草稿", error))
        except Exception as error:
            failures.append(("记录/草稿写锁", error))
        try:
            with io_utils.write_lock(os.path.join(self.photos_dir, self.date)):
                photo_store.rollback_photos(self.photos)
        except Exception as error:
            failures.append(("照片", error))
        if failures:
            retained = ", ".join(str(item.get("id", "")) for item in self.snapshots)
            print("[wizard-submit][warn] 补偿未完成，本事务快照全部保留"
                  + (f": {retained}" if retained else ""), file=sys.stderr)
            return failures
        self.snapshot_cleanup_attempted = True
        try:
            self._discard_snapshots()
        except Exception as error:
            failures.append(("快照/备份索引", error))
        return failures


def submit_wizard(
    *,
    data_root: str | os.PathLike[str],
    date: str,
    mode: Literal["new", "merge"] = "new",
    acknowledge: str | Mapping[str, str] = "",
    danger_token: str = "",
    timezone_name: str | None = None,
    client: str = "",
) -> SubmissionResult:
    root = os.fspath(data_root)
    daily_dir = os.path.join(root, "records", "daily")
    photos_dir = os.path.join(root, "records", "photos")
    backup_dir = os.path.join(root, "records", "_backup")
    draft, draft_version = wizard_store.load_draft_with_version(daily_dir, date)

    pending = [part["part"] for part in wizard_store.PARTS
               if draft["parts"].get(part["part"], {}).get("status") == "pending"
               or part["part"] not in draft["parts"]]
    if pending:
        return SubmissionRejected(error=f"还有未处理的部位：{'、'.join(pending)}")

    existing_rec, record_version = records_store.load_record_with_version(daily_dir, date)
    with open(os.path.join(paths.REPO_ROOT, "VERSION"), encoding="utf-8") as version_file:
        version = version_file.read().strip()
    try:
        raw = wizard_store.assemble_record(
            draft, version,
            existing_raw=existing_rec.raw if existing_rec else None,
            merge_only_uncovered=(mode == "merge"),
            timezone_name=timezone_name)
    except ValueError as error:
        return SubmissionRejected(error=str(error))

    try:
        events = danger_review.refresh_danger(
            raw, previous_raw=existing_rec.raw if mode == "merge" and existing_rec else None,
            source="wizard", client=client)
    except ValueError as error:
        return SubmissionRejected(errors=[str(error)])
    errors, warnings = records_store.validate_candidate(
        raw, daily_dir, previous_raw=existing_rec.raw if existing_rec else None)
    if errors:
        return SubmissionRejected(errors=errors)

    def scope_for(snapshot):
        if mode != "merge":
            return None
        dimensions = {from_chinese(part["dim"]).english_name for part in wizard_store.PARTS
                      if draft["parts"].get(part["part"], {}).get("status")
                      in ("observed", "manual")}
        return danger_review.merge_scope(snapshot, dimensions, draft.get("inquiry") or {})

    def review_result(snapshot, stale=False, error=None):
        scope = scope_for(snapshot)
        danger = [{"key": key,
                   **records_store.DANGER_FLAGS.get(
                       key, {"name": key, "sign": "", "note": ""}),
                   **snapshot["evaluations"].get(key, {}),
                   "evidence": snapshot["evidence"].get(key, []),
                   "can_dismiss": scope is None or key in scope}
                  for key in snapshot["pending"]]
        return DangerAckRequired(danger=danger, token=snapshot["token"],
                                 stale=stale, error=error)

    snapshot = danger_review.review_snapshot(raw)
    if snapshot["pending"] and not acknowledge:
        return review_result(snapshot)
    if acknowledge:
        decisions = dict(acknowledge) if isinstance(acknowledge, Mapping) else {
            key: "dismiss" if acknowledge == "fix" else "keep"
            for key in snapshot["pending"]}
        try:
            danger_review.apply_decision(raw, danger_token, decisions, scope_for(snapshot),
                                         source="wizard", client=client)
        except danger_review.DangerReviewConflict as error:
            return review_result(danger_review.review_snapshot(raw), True, str(error))
        except ValueError as error:
            return SubmissionRejected(error=str(error))

    raw["derived_meta"] = current_derived_meta(DailyRecord(raw))
    errors, warnings = records_store.validate_candidate(
        raw, daily_dir, previous_raw=existing_rec.raw if existing_rec else None)
    if errors:
        return SubmissionRejected(errors=errors)

    covered = existing_rec.get_dimension_coverage() if mode == "merge" and existing_rec else {}
    allowed_parts = [part["part"] for part in wizard_store.PARTS
                     if draft["parts"].get(part["part"], {}).get("status") == "observed"
                     and not covered.get(from_chinese(part["dim"]), False)]
    os.makedirs(daily_dir, exist_ok=True)
    target = records_store.select_daily_file(daily_dir, date) or \
        os.path.join(daily_dir, f"{date}_analysis.json")
    draft_file = wizard_store.draft_path(daily_dir, date)
    transaction = _SubmissionTransaction(
        target, draft_file, photos_dir, backup_dir, record_version, draft_version, date)
    try:
        transaction.pristine_pending = True
        pristine = lifecycle_store.create_pristine_snapshot(raw, backup_dir)
        raw["pristine_snapshot"] = pristine
        transaction.register_snapshot(pristine)
        transaction.pristine_pending = False
        raw.pop("restore_state", None)
        transaction.photos = photo_store.commit_photos(
            draft, photos_dir, date, allowed_parts, backup_dir)
        if os.path.exists(target):
            transaction.backup_pending = True
            backup = records_store.backup_file(target, backup_dir, purpose="wizard")
            transaction.register_snapshot({"id": os.path.basename(backup), "purpose": "wizard"})
            transaction.backup_pending = False
        with io_utils.write_lock(daily_dir):
            if io_utils.file_version(draft_file) != draft_version:
                raise io_utils.WriteConflictError(draft_file)
            if io_utils.file_version(target) != record_version:
                raise io_utils.WriteConflictError(target)
            transaction.record_attempted = True
            io_utils.atomic_write_json(target, raw, record_version)
            transaction.written_record_version = io_utils.file_version(target)
            if transaction.written_record_version is None:
                raise OSError("记录写入后无法确认版本")
            transaction.draft_delete_attempted = True
            wizard_store.discard_draft(daily_dir, date, draft_version)
    except Exception as error:
        for pending, label in ((transaction.pristine_pending, "pristine"),
                               (transaction.backup_pending, "wizard")):
            if pending:
                print(f"[wizard-submit][warn] {label} 快照未返回登记信息；"
                      "如有残留将保留，需人工核对", file=sys.stderr)
        failures = transaction.rollback()
        if failures:
            details = "；".join(f"{stage}: {failure}" for stage, failure in failures)
            if transaction.snapshots and not transaction.snapshot_cleanup_attempted:
                details += "；本事务快照全部保留"
            raise RuntimeError(f"向导提交失败，补偿未完成：{details}") from error
        if isinstance(error, ValueError):
            return SubmissionRejected(error=str(error))
        raise
    return SubmissionCommitted(
        date=date, warnings=warnings, danger_acknowledged=acknowledge or None,
        cleared=events["cleared"], revived=events["revived"])
