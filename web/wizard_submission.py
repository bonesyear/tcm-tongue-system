"""向导提交的应用事务入口；不依赖 Flask 或远程模型。"""
from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Literal, Mapping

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
        decisions = acknowledge if isinstance(acknowledge, dict) else {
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
    raw["pristine_snapshot"] = lifecycle_store.create_pristine_snapshot(raw, backup_dir)
    raw.pop("restore_state", None)
    os.makedirs(daily_dir, exist_ok=True)
    target = records_store.select_daily_file(daily_dir, date) or \
        os.path.join(daily_dir, f"{date}_analysis.json")
    draft_file = wizard_store.draft_path(daily_dir, date)
    transaction = {"moves": []}
    try:
        transaction = photo_store.commit_photos(
            draft, photos_dir, date, allowed_parts, backup_dir)
        if os.path.exists(target):
            records_store.backup_file(target, backup_dir, purpose="wizard")
        with io_utils.write_lock(daily_dir):
            if io_utils.file_version(draft_file) != draft_version:
                raise io_utils.WriteConflictError(draft_file)
            if io_utils.file_version(target) != record_version:
                raise io_utils.WriteConflictError(target)
            io_utils.atomic_write_json(target, raw, record_version)
            wizard_store.discard_draft(daily_dir, date, draft_version)
    except ValueError as error:
        return SubmissionRejected(error=str(error))
    except Exception:
        photo_store.rollback_photos(transaction)
        raise
    return SubmissionCommitted(
        date=date, warnings=warnings, danger_acknowledged=acknowledge or None,
        cleared=events["cleared"], revived=events["revived"])
