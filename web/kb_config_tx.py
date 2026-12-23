"""知识库配置事务的精确快照、目录状态与恢复工具。"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field

from io_utils import atomic_write_bytes


def read_config_bytes(path):
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def restore_config_bytes(path, expected):
    if read_config_bytes(path) == expected:
        return
    if expected is None:
        if os.path.exists(path):
            os.unlink(path)
        return
    atomic_write_bytes(path, expected)


@dataclass
class _KbTransaction:
    data_root: str
    env_path: str
    category: str
    operation: str
    replace: object
    rmtree: object
    invalidate: object
    identity: str = field(default_factory=lambda: uuid.uuid4().hex)
    env_before: bytes | None = None
    expected_after: bytes | None = None
    config_attempted: bool = False
    directory_state: str = "unchanged"
    has_previous: bool = False
    cache_dirty: bool = False
    committed: bool = False

    def __post_init__(self):
        self.final = os.path.join(self.data_root, "private_kb") \
            if self.category == "composite" else os.path.join(
                self.data_root, "private_kb", self.category)
        prefix = ".kb-reset-backup-" if self.operation == "reset" else ".kb-backup-"
        self.backup = os.path.join(self.data_root, prefix + self.identity)
        self.failed = os.path.join(self.data_root, f".kb-failed-{self.identity}")
        self.preserve = os.path.join(self.data_root, f".kb-preserve-{self.identity}")

    def snapshot_config(self):
        self.env_before = read_config_bytes(self.env_path)

    def backup_final(self):
        self.has_previous = os.path.exists(self.final)
        if self.has_previous:
            self.replace(self.final, self.backup)
            self.directory_state = "backed_up"
            self.cache_dirty = True

    def restore_directory(self):
        if self.operation == "import" and os.path.lexists(self.final):
            self.replace(self.final, self.failed)
        if self.has_previous:
            self.replace(self.backup, self.final)
        self.directory_state = "rolled_back"
        self.cache_dirty = True

    def rollback(self, error):
        config_rollback_error = None
        try:
            restore_config_bytes(self.env_path, self.env_before)
        except Exception as rollback_error:
            config_rollback_error = rollback_error
        try:
            self.restore_directory()
        except OSError as restore_error:
            if self.operation == "reset":
                raise OSError(f"重置配置及副本恢复均失败: {restore_error}；"
                              f"旧副本保留在 {self.backup}") from restore_error
            raise OSError(f"配置写回及导入副本恢复均失败: {restore_error}；"
                          f"旧副本: {self.backup}；新副本: {self.failed}") from restore_error
        self.invalidate(self.final)
        from src.retrieval import kb_env_key
        env_key = kb_env_key(self.category)
        if config_rollback_error is not None:
            if self.operation == "reset":
                raise OSError(f"重置配置失败，且配置回滚失败: {config_rollback_error}；"
                              "目录已恢复，请检查 .env 实际内容") from error
            raise OSError(f"{env_key} 写回失败，且配置回滚失败: {config_rollback_error}；"
                          "目录已恢复，请检查 .env 实际内容") from error
        if self.operation == "reset":
            message = f"重置配置失败，已恢复原状态: {error}"
        else:
            message = f"{env_key} 写回失败，已恢复原导入状态: {error}"
        return {"ok": False, "root": self.final, "category": self.category,
                "error": message}

    def write_config(self, writer, updates):
        self.config_attempted = True
        writer(self.env_path, updates)

    def finish_success(self):
        if self.has_previous:
            self.rmtree(self.backup)
        self.invalidate(self.final)
        self.committed = True
        self.directory_state = "committed"
