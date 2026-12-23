"""分类知识库重置；只处理程序管理的导入副本，不触碰外部原库。"""
from __future__ import annotations

import os
import shutil

from io_utils import write_lock
from src.retrieval import (
    KB_CATEGORY_DEFS, invalidate_kb_caches, kb_disabled_key, kb_env_key)


def reset_kb(data_root, env_path, category, write_env=None):
    """停用指定子库并删除其导入副本，失败时恢复配置和目录。"""
    if category not in KB_CATEGORY_DEFS:
        raise ValueError("未知知识库类别")
    import envfile
    from kb_config_tx import _KbTransaction
    env_key = kb_env_key(category)
    disabled_key = kb_disabled_key(category)
    if write_env is None:
        write_env = envfile.write_env
    data_root = os.path.abspath(data_root)
    with write_lock(os.path.dirname(os.path.abspath(env_path))):
        tx = _KbTransaction(data_root, os.path.abspath(env_path), category, "reset",
                            os.replace, shutil.rmtree, invalidate_kb_caches)
        tx.snapshot_config()
        final = tx.final
        if os.path.lexists(final) and (not os.path.isdir(final) or os.path.islink(final)):
            raise ValueError("重置目标不是普通的导入副本目录，已停止操作")
        tx.backup_final()
        try:
            tx.write_config(write_env, {env_key: final, disabled_key: "1"})
        except Exception as error:
            return tx.rollback(error)
        tx.finish_success()
        return {"ok": True, "root": final, "category": category, "configured": True}
