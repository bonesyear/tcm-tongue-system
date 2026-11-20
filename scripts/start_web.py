#!/usr/bin/env python3
"""从任意工作目录使用仓库数据根启动 Web 服务。"""
from pathlib import Path
import os
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent


def main():
    os.environ.setdefault("TCM_DATA_ROOT", str(REPO_ROOT))
    sys.path.insert(0, str(REPO_ROOT / "web"))
    from app import main as app_main
    app_main()


if __name__ == "__main__":
    main()
