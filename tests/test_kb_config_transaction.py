import io
import json
import os
from pathlib import Path
import zipfile

import pytest

import envfile
import kb_import
import kb_reset


def _zip_bytes(category="composite", name="a.md", text="# 合成知识\n太阴虚寒与下利\n"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text)
        archive.writestr("synonym_map.yaml", "便软:\n  - 下利\n")
        if category != "composite":
            archive.writestr("kb.yaml", f"schema_version: 1\ncategory: {category}\n")
    return output.getvalue()


def _import(root, category="composite", **kwargs):
    return kb_import.import_kb(
        io.BytesIO(_zip_bytes(category)), str(root), str(root / ".env"),
        write_env=envfile.write_env, category=category, **kwargs)


def _snapshot(root):
    if not root.exists():
        return {}
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file() and path.name != ".write.lock"}


def test_composite_response_count_includes_preserved_categories(tmp_path):
    _import(tmp_path, "constitution")
    result = _import(tmp_path, "composite")
    assert result["ok"] is True
    assert result["markdown_count"] == 2


def test_category_import_and_reset_invalidate_final_and_parent(tmp_path, monkeypatch):
    from src.retrieval import invalidate_kb_caches
    import_calls = []
    reset_calls = []
    monkeypatch.setattr(kb_import, "invalidate_kb_caches",
                        lambda root: import_calls.append(root) or invalidate_kb_caches(root))
    monkeypatch.setattr(kb_reset, "invalidate_kb_caches",
                        lambda root: reset_calls.append(root) or invalidate_kb_caches(root))
    result = _import(tmp_path, "diet")
    assert result["ok"] is True
    final = str(tmp_path / "private_kb" / "diet")
    parent = str(tmp_path / "private_kb")
    assert import_calls == [final, parent]

    result = kb_reset.reset_kb(str(tmp_path), str(tmp_path / ".env"), "diet",
                               write_env=envfile.write_env)
    assert result["ok"] is True
    assert reset_calls == [final, parent]


def test_rollback_also_invalidates_final_and_parent(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(kb_import, "invalidate_kb_caches", lambda root: calls.append(root))
    _import(tmp_path, "diet")
    calls.clear()

    def fail_after_write(path, updates):
        envfile.write_env(path, updates)
        raise RuntimeError("合成写后失败")

    result = kb_import.import_kb(
        io.BytesIO(_zip_bytes("diet", "new.md", "替换内容")), str(tmp_path),
        str(tmp_path / ".env"), write_env=fail_after_write, category="diet")
    assert result["ok"] is False
    assert calls == [str(tmp_path / "private_kb" / "diet"),
                     str(tmp_path / "private_kb")]


def test_post_commit_cleanup_failure_is_success_with_diagnostic(
        tmp_path, monkeypatch, capsys):
    _import(tmp_path, "diet")
    real_rmtree = kb_import.shutil.rmtree

    def fail_backup_cleanup(path, *args, **kwargs):
        if ".kb-backup-" in os.fspath(path):
            raise OSError("提交后清理失败")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(kb_import.shutil, "rmtree", fail_backup_cleanup)
    result = kb_import.import_kb(
        io.BytesIO(_zip_bytes("diet", "new.md", "替换内容")), str(tmp_path),
        str(tmp_path / ".env"), write_env=envfile.write_env, category="diet")
    assert result["ok"] is True
    assert (tmp_path / "private_kb" / "diet" / "new.md").is_file()
    backups = list(tmp_path.glob(".kb-backup-*"))
    assert len(backups) == 1
    warning = capsys.readouterr().err
    assert "清理" in warning and str(backups[0]) in warning


def test_config_prewrite_failure_leaves_directory_and_config_untouched(tmp_path):
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    before = _snapshot(managed)
    env = tmp_path / ".env"
    env.write_bytes(b'BROKEN="unterminated\n')
    env_before = env.read_bytes()
    with pytest.raises(envfile.EnvDecodeError):
        _import(tmp_path, "diet")
    assert _snapshot(managed) == before
    assert env.read_bytes() == env_before
    assert not list(tmp_path.glob(".kb-staging/*"))
    assert not list(tmp_path.glob(".kb-backup-*"))
    assert not list(tmp_path.glob(".kb-failed-*"))
    assert not list(tmp_path.glob(".kb-preserve-*"))


def test_non_cooperative_config_change_is_preserved_with_recovery_materials(tmp_path):
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("# original\nKEEP=original\n", encoding="utf-8")

    def competing_writer(path, updates):
        envfile.write_env(path, updates)
        envfile.write_env(path, {"OTHER_PROCESS": "keep"})
        raise RuntimeError("原写后失败")

    with pytest.raises(OSError) as caught:
        kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                            str(tmp_path), str(env), write_env=competing_writer,
                            category="diet")
    message = str(caught.value)
    assert "配置" in message and "原写后失败" in message
    assert ".kb-failed-" in message or ".kb-backup-" in message
    config = envfile.read_env(str(env))
    assert config["OTHER_PROCESS"] == "keep"
    assert (managed / "a.md").read_text(encoding="utf-8") == "旧副本"
    assert len(list(tmp_path.glob(".kb-failed-*"))) == 1


def test_expected_config_restore_preserves_exact_original_bytes(tmp_path):
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    original = (b"\xef\xbb\xbf# comment\nDUP=first\nDUP=second\n"
                b"TCM_KB_DIET_ROOT=old\n")
    env.write_bytes(original)

    def fail_after_write(path, updates):
        envfile.write_env(path, updates)
        raise RuntimeError("写后失败")

    result = kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                                 str(tmp_path), str(env), write_env=fail_after_write,
                                 category="diet")
    assert result["ok"] is False
    assert env.read_bytes() == original
    assert (managed / "a.md").read_text(encoding="utf-8") == "旧副本"


def test_noop_writer_is_rejected_and_directory_is_restored(tmp_path):
    _import(tmp_path, "diet")
    before = _snapshot(tmp_path / "private_kb")
    envfile.write_env(str(tmp_path / ".env"),
                      {"TCM_KB_DIET_ROOT": str(tmp_path / "old")})
    result = kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                                 str(tmp_path), str(tmp_path / ".env"),
                                 write_env=lambda path, updates: None, category="diet")
    assert result["ok"] is False
    assert _snapshot(tmp_path / "private_kb") == before


def test_double_compensation_failure_is_aggregated_and_preserves_materials(
        tmp_path, monkeypatch):
    import kb_config_tx
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("KEEP=original\n", encoding="utf-8")

    def fail_after_write(path, updates):
        envfile.write_env(path, updates)
        raise RuntimeError("原写后失败")

    monkeypatch.setattr(kb_config_tx, "atomic_write_bytes",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            OSError("配置回滚失败")))
    real_replace = kb_import.os.replace

    def fail_directory_restore(source, target):
        if ".kb-backup-" in source and target == str(managed):
            raise OSError("目录恢复失败")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", fail_directory_restore)
    with pytest.raises(OSError) as caught:
        kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                            str(tmp_path), str(env), write_env=fail_after_write,
                            category="diet")
    message = str(caught.value)
    assert "配置回滚失败" in message and "目录恢复失败" in message
    assert "原写后失败" in message
    assert ".kb-backup-" in message and ".kb-failed-" in message
    assert len(list(tmp_path.glob(".kb-backup-*"))) == 1
    assert len(list(tmp_path.glob(".kb-failed-*"))) == 1


def test_reset_rollback_does_not_overwrite_competing_directory(tmp_path):
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    original = b"KEEP=original\n"
    env.write_bytes(original)

    def fail_with_competing_directory(path, updates):
        envfile.write_env(path, updates)
        managed.mkdir()
        (managed / "competitor.md").write_text("竞争目录", encoding="utf-8")
        raise RuntimeError("重置写后失败")

    with pytest.raises(OSError) as caught:
        kb_reset.reset_kb(str(tmp_path), str(env), "diet",
                          write_env=fail_with_competing_directory)
    assert "竞争" in str(caught.value) or "冲突" in str(caught.value)
    assert (managed / "competitor.md").read_text(encoding="utf-8") == "竞争目录"
    assert len(list(tmp_path.glob(".kb-reset-backup-*"))) == 1
    assert env.read_bytes() == original


def test_activation_recheck_rejects_staging_change(tmp_path, monkeypatch):
    _import(tmp_path, "diet")
    before = _snapshot(tmp_path / "private_kb")
    final = str(tmp_path / "private_kb" / "diet")
    real_replace = kb_import.os.replace
    attempts = []

    def mutate_staging(source, target):
        if ".kb-staging" in source and target == final:
            attempts.append(source)
            if len(attempts) == 1:
                (Path(source) / "new.md").write_text("暂存已变化", encoding="utf-8")
                raise PermissionError(13, "首次激活失败")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", mutate_staging)
    with pytest.raises(OSError, match="暂存"):
        kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                            str(tmp_path), str(tmp_path / ".env"),
                            write_env=envfile.write_env, category="diet")
    assert _snapshot(tmp_path / "private_kb") == before


def test_activation_recheck_preserves_unexpected_target(tmp_path, monkeypatch):
    _import(tmp_path, "diet")
    final = str(tmp_path / "private_kb" / "diet")
    real_replace = kb_import.os.replace
    attempts = []

    def create_target(source, target):
        if ".kb-staging" in source and target == final:
            attempts.append(source)
            if len(attempts) == 1:
                Path(target).mkdir()
                (Path(target) / "competitor.md").write_text("意外目标", encoding="utf-8")
                raise PermissionError(13, "首次激活失败")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", create_target)
    with pytest.raises(OSError, match="意外出现"):
        kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                            str(tmp_path), str(tmp_path / ".env"),
                            write_env=envfile.write_env, category="diet")
    assert (Path(final) / "competitor.md").read_text(encoding="utf-8") == "意外目标"
    assert len(list(tmp_path.glob(".kb-backup-*"))) == 1


def test_composite_partial_category_restore_failure_restores_everything(
        tmp_path, monkeypatch):
    for category in ("constitution", "diet", "formula"):
        _import(tmp_path, category)
    _import(tmp_path, "composite")
    before = _snapshot(tmp_path / "private_kb")
    config_before = (tmp_path / ".env").read_bytes()
    real_replace = kb_import.os.replace
    final = str(tmp_path / "private_kb")

    def fail_category_restore(source, target):
        if ".kb-preserve-" in source and os.path.basename(source) == "diet" \
                and target == os.path.join(final, "diet"):
            raise OSError("综合类别移回失败")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", fail_category_restore)
    with pytest.raises(OSError, match="综合类别移回失败"):
        kb_import.import_kb(io.BytesIO(_zip_bytes("composite", "new.md", "新内容")),
                            str(tmp_path), str(tmp_path / ".env"),
                            write_env=envfile.write_env, category="composite")
    assert _snapshot(tmp_path / "private_kb") == before
    assert (tmp_path / ".env").read_bytes() == config_before
    assert len(list(tmp_path.glob(".kb-failed-*"))) == 1


def test_cache_invalidation_failure_is_diagnostic_and_rolls_back(
        tmp_path, monkeypatch):
    _import(tmp_path, "diet")
    before = _snapshot(tmp_path / "private_kb")
    config_before = (tmp_path / ".env").read_bytes()
    monkeypatch.setattr(kb_import, "invalidate_kb_caches",
                        lambda root: (_ for _ in ()).throw(OSError("缓存失效失败")))
    with pytest.raises(OSError) as caught:
        kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                            str(tmp_path), str(tmp_path / ".env"),
                            write_env=envfile.write_env, category="diet")
    assert "缓存失效" in str(caught.value)
    assert _snapshot(tmp_path / "private_kb") == before
    assert (tmp_path / ".env").read_bytes() == config_before


def test_import_backup_before_move_failure_preserves_original(tmp_path, monkeypatch):
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    original = b"KEEP=original\n"
    env.write_bytes(original)
    real_replace = kb_import.os.replace

    def fail_before_move(source, target):
        if ".kb-backup-" in target:
            raise OSError("backup-before-move")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", fail_before_move)
    with pytest.raises(OSError, match="backup-before-move"):
        _import(tmp_path, "diet")
    assert (managed / "a.md").read_text(encoding="utf-8") == "旧副本"
    assert env.read_bytes() == original
    assert not list(tmp_path.glob(".kb-backup-*"))
    assert not list(tmp_path.glob(".kb-failed-*"))
    assert not list(tmp_path.glob(".kb-staging/*"))
    assert not list(tmp_path.glob(".kb-preserve-*"))


def test_import_backup_after_move_is_restored_with_original_error(tmp_path, monkeypatch):
    managed = tmp_path / "private_kb" / "diet"
    managed.mkdir(parents=True)
    (managed / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    original = b"KEEP=original\n"
    env.write_bytes(original)
    real_replace = kb_import.os.replace
    triggered = []

    def move_then_fail(source, target):
        if ".kb-backup-" in target:
            real_replace(source, target)
            triggered.append(target)
            raise OSError("backup-after-move")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", move_then_fail)
    with pytest.raises(OSError, match="backup-after-move"):
        kb_import.import_kb(io.BytesIO(_zip_bytes("diet", "new.md", "新内容")),
                            str(tmp_path), str(env), write_env=envfile.write_env,
                            category="diet")
    assert len(triggered) == 1
    assert (managed / "a.md").read_text(encoding="utf-8") == "旧副本"
    assert env.read_bytes() == original
    assert not list(tmp_path.glob(".kb-backup-*"))
    assert not list(tmp_path.glob(".kb-failed-*"))
    assert not list(tmp_path.glob(".kb-staging/*"))
    assert not list(tmp_path.glob(".kb-preserve-*"))


def test_import_backup_restore_failure_preserves_all_materials_and_chain(
        tmp_path, monkeypatch):
    managed = tmp_path / "private_kb"
    (managed / "diet").mkdir(parents=True)
    (managed / "diet" / "a.md").write_text("旧副本", encoding="utf-8")
    env = tmp_path / ".env"
    original = b"KEEP=original\n"
    env.write_bytes(original)
    real_replace = kb_import.os.replace

    def fail_backup_and_restore(source, target):
        if ".kb-backup-" in source and target == str(managed):
            raise OSError("restore-failed")
        if target.startswith(str(tmp_path / ".kb-backup-")):
            real_replace(source, target)
            raise OSError("backup-after-move")
        return real_replace(source, target)

    monkeypatch.setattr(kb_import.os, "replace", fail_backup_and_restore)
    with pytest.raises(OSError) as caught:
        kb_import.import_kb(io.BytesIO(_zip_bytes("composite", "new.md", "新内容")),
                            str(tmp_path), str(env), write_env=envfile.write_env,
                            category="composite")
    message = str(caught.value)
    assert "backup-after-move" in message and "restore-failed" in message
    assert "backup-after-move" in str(caught.value.__cause__)
    assert not managed.exists()
    backups = list(tmp_path.glob(".kb-backup-*"))
    assert len(backups) == 1 and (backups[0] / "diet" / "a.md").is_file()
    assert len(list(tmp_path.glob(".kb-staging/*"))) == 1
    assert len(list(tmp_path.glob(".kb-preserve-*"))) == 1
    assert env.read_bytes() == original


def _spawn_import_failure(code_root, data_root, env_path, package, queue):
    import sys
    import time
    sys.path[:0] = [code_root + "/web", code_root + "/tests"]
    import envfile
    import kb_import

    def fail_after_write(path, updates):
        envfile.write_env(path, updates)
        queue.put(("config-written", time.monotonic()))
        time.sleep(0.25)
        raise RuntimeError("spawn 写后失败")

    result = kb_import.import_kb(io.BytesIO(package), data_root, env_path,
                                 write_env=fail_after_write, category="diet")
    queue.put(("import-result", result["ok"]))


def _spawn_append(code_root, env_path, queue):
    import sys
    import time
    sys.path.insert(0, code_root + "/web")
    import envfile
    started = time.monotonic()
    queue.put(("append-started", started))
    envfile.write_env(env_path, {"OTHER_PROCESS": "kept"})
    queue.put(("append-duration", time.monotonic() - started))


@pytest.mark.parametrize("env_exists", [True, False])
def test_spawn_direct_import_failure_preserves_waiting_append(tmp_path, env_exists):
    import multiprocessing
    env = tmp_path / ".env"
    if env_exists:
        envfile.write_env(str(env), {"KEEP": "original"})
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    code_root = str(Path(__file__).resolve().parents[1])
    package = _zip_bytes("diet")
    importer = context.Process(target=_spawn_import_failure,
                               args=(code_root, str(tmp_path), str(env), package, queue))
    importer.start()
    assert queue.get(timeout=15)[0] == "config-written"
    appender = context.Process(target=_spawn_append, args=(code_root, str(env), queue))
    appender.start()
    importer.join(30)
    appender.join(30)
    assert not importer.is_alive() and not appender.is_alive()
    assert importer.exitcode == 0 and appender.exitcode == 0
    events = [queue.get(timeout=5), queue.get(timeout=5), queue.get(timeout=5)]
    kinds = {event[0]: event[1] for event in events}
    assert kinds["import-result"] is False
    assert kinds["append-duration"] >= 0.1
    config = envfile.read_env(str(env))
    assert config["OTHER_PROCESS"] == "kept"
    assert "TCM_KB_DIET_ROOT" not in config
    assert "TCM_KB_DIET_DISABLED" not in config
    assert config.get("KEEP") == ("original" if env_exists else None)
    assert not (tmp_path / "private_kb" / "diet").exists()
    assert len(list(tmp_path.glob(".kb-failed-*"))) == 1
