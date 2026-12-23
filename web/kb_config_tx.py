"""知识库配置事务的精确快照、目录状态与恢复工具。"""
from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from dataclasses import dataclass, field

from io_utils import (
    atomic_write_bytes, file_version, remove_file)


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


def _tree_signature(root):
    entries = []

    def walk(directory, relative=""):
        with os.scandir(directory) as iterator:
            children = sorted(iterator, key=lambda item: item.name)
        for child in children:
            path = os.path.join(directory, child.name)
            name = f"{relative}/{child.name}" if relative else child.name
            if child.is_symlink():
                raise OSError(f"暂存包含链接: {name}")
            if child.is_dir(follow_symlinks=False):
                walk(path, name)
            elif child.is_file(follow_symlinks=False):
                digest = hashlib.sha256()
                with open(path, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                entries.append((name, digest.hexdigest()))
            else:
                raise OSError(f"暂存包含特殊文件: {name}")

    if not os.path.isdir(root):
        raise OSError("导入暂存不存在或不是普通目录")
    walk(root)
    return entries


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

    def validate_managed_paths(self):
        parent = os.path.join(self.data_root, "private_kb")
        if os.path.lexists(parent) and (not os.path.isdir(parent) or os.path.islink(parent)):
            raise ValueError("知识库管理父目录必须是普通非链接目录")
        if self.final != parent and os.path.lexists(self.final) and (
                not os.path.isdir(self.final) or os.path.islink(self.final)):
            if self.operation == "reset":
                raise ValueError("重置目标不是普通的导入副本目录，已停止操作")
            raise ValueError("导入副本路径必须是普通目录")

    def snapshot_config(self):
        self.env_before = read_config_bytes(self.env_path)

    def prepare_config(self, updates):
        import envfile
        descriptor, temporary = tempfile.mkstemp(
            prefix=".kb-config-", dir=os.path.dirname(os.path.abspath(self.env_path)))
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(self.env_before or b"")
            envfile.write_env(temporary, updates)
            self.expected_after = read_config_bytes(temporary)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def backup_final(self):
        self.has_previous = os.path.exists(self.final)
        if self.has_previous:
            self.replace(self.final, self.backup)
            self.directory_state = "backed_up"
            self.cache_dirty = True

    def activate_staging(self, staging, signature):
        for attempt in range(4):
            if _tree_signature(staging) != signature:
                raise OSError("导入暂存在激活前发生变化，已停止")
            if os.path.lexists(self.final):
                raise OSError(f"激活目标在重试前意外出现: {self.final}")
            try:
                self.replace(staging, self.final)
            except PermissionError as error:
                import sys
                print(f"[kb-import] 目录激活第 {attempt + 1}/4 次失败: {error}",
                      file=sys.stderr)
                if attempt == 3:
                    raise
                import time
                time.sleep(0.05 * (2 ** attempt))
            else:
                self.directory_state = "active"
                self.cache_dirty = True
                return

    def restore_directory(self):
        if self.operation == "import":
            if self.directory_state == "active":
                if os.path.lexists(self.final):
                    self.replace(self.final, self.failed)
                if self.has_previous:
                    self.replace(self.backup, self.final)
            elif self.has_previous:
                if os.path.lexists(self.final):
                    raise OSError(f"目录补偿冲突，意外目标保留: {self.final}；"
                                  f"旧副本保留在 {self.backup}")
                self.replace(self.backup, self.final)
        elif self.has_previous:
            if os.path.lexists(self.final):
                raise OSError(f"目录补偿冲突，竞争目录保留: {self.final}；"
                              f"旧副本保留在 {self.backup}")
            self.replace(self.backup, self.final)
        self.directory_state = "rolled_back"
        self.cache_dirty = True

    def restore_config(self):
        if not self.config_attempted:
            return
        current = read_config_bytes(self.env_path)
        if current == self.env_before:
            return
        if current != self.expected_after:
            raise OSError(f"配置补偿冲突，保留当前文件: {self.env_path}")
        version = file_version(self.env_path)
        if self.env_before is None:
            remove_file(self.env_path, version)
        else:
            atomic_write_bytes(self.env_path, self.env_before, version)

    def rollback(self, error):
        if self.committed:
            raise RuntimeError("提交后不得自动回滚")
        messages = [str(error)]
        try:
            self.restore_config()
        except Exception as rollback_error:
            messages.append(f"配置补偿失败: {rollback_error}")
        try:
            self.restore_directory()
        except Exception as rollback_error:
            messages.append(f"目录补偿失败: {rollback_error}")
        try:
            self.invalidate_caches()
        except Exception as cache_error:
            messages.append(str(cache_error))
        if len(messages) > 1:
            self.directory_state = "preserve"
            raise OSError("；".join(messages) +
                          f"；恢复材料保留: backup={self.backup}；failed={self.failed}；"
                          f"preserve={self.preserve}") from error
        if self.config_attempted:
            from src.retrieval import kb_env_key
            env_key = kb_env_key(self.category)
            if self.operation == "reset":
                message = f"重置配置失败，已恢复原状态: {error}"
            else:
                message = f"{env_key} 写回失败，已恢复原导入状态: {error}"
            return {"ok": False, "root": self.final, "category": self.category,
                    "error": message}
        raise error

    def write_config(self, writer, updates):
        import envfile
        self.config_attempted = True
        writer(self.env_path, updates)
        actual = envfile.read_env(self.env_path)
        for key, value in updates.items():
            if actual.get(key) != value:
                raise RuntimeError(f".env {key} 写入后回读不一致")

    def invalidate_caches(self):
        roots = [self.final]
        if self.category != "composite":
            roots.append(os.path.join(self.data_root, "private_kb"))
        errors = []
        for root in roots:
            try:
                self.invalidate(root)
            except Exception as error:
                errors.append(f"{root}: {error}")
        if errors:
            raise OSError("缓存失效失败: " + "；".join(errors))

    def finish_success(self):
        self.invalidate_caches()
        self.committed = True
        self.directory_state = "committed"
        for path in (self.backup, self.preserve):
            if not os.path.exists(path):
                continue
            try:
                self.rmtree(path)
            except OSError as error:
                import sys
                print(f"[kb-config][warn] 提交后清理失败: {error}；保留路径: {path}",
                      file=sys.stderr)
