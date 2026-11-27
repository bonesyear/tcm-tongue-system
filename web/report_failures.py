"""模型失败原文的私有、有界隔离。"""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import sys
import uuid

from io_utils import atomic_write_json, write_lock


SENSITIVE_MARKERS = (
    "api_key", "api-key", "authorization", "sk-", "bearer", "cookie",
    "web_admin_token", "admin_password", "管理口令")
FILENAME_RE = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{32}\.json")


def capture_report_failure(data_root, date_str, raw_output, error, input_hash,
                           record_version, generator_version,
                           prompt_template_version, kb_categories):
    if not raw_output:
        return None
    lowered = raw_output.lower()
    if any(marker in lowered for marker in SENSITIVE_MARKERS):
        print("[report-failure][warn] 原始模型输出含敏感标记，已拒绝落盘",
              file=sys.stderr)
        return None
    try:
        parsed_date = datetime.date.fromisoformat(date_str)
        if parsed_date.isoformat() != date_str:
            raise ValueError("日期必须使用零填充格式")
    except (TypeError, ValueError):
        print("[report-failure][warn] 隔离日期不是有效的 YYYY-MM-DD，已拒绝落盘",
              file=sys.stderr)
        return None
    try:
        now = datetime.datetime.now(datetime.timezone.utc)
        directory = os.path.join(os.fspath(data_root), "records",
                                 "_report_failures", date_str)
        path = os.path.join(
            directory, f"{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex}.json")
        payload = {
            "schema": 1,
            "date": date_str,
            "error": error,
            "input_hash": input_hash,
            "record_version": record_version,
            "generator_version": generator_version,
            "prompt_template_version": prompt_template_version,
            "kb_categories": {
                category: {key: info.get(key) for key in ("root", "revision", "status")}
                for category, info in (kb_categories or {}).items()},
            "raw_output_sha256": hashlib.sha256(raw_output.encode("utf-8")).hexdigest(),
            "raw_output": raw_output[:200000],
            "truncated": len(raw_output) > 200000,
            "created_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
        with write_lock(directory):
            atomic_write_json(path, payload, expected_version=None)
            entries = []
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    if entry.path != path and entry.is_file(follow_symlinks=False) \
                            and FILENAME_RE.fullmatch(entry.name):
                        entries.append(entry)
            entries.sort(key=lambda entry: (
                entry.stat(follow_symlinks=False).st_mtime_ns, entry.name), reverse=True)
            for entry in entries[4:]:
                os.unlink(entry.path)
        return path
    except Exception as exc:
        print(f"[report-failure][warn] 隔离失败（{type(exc).__name__}），保留原报告错误",
              file=sys.stderr)
        return None
