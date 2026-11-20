import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from start_web import REPO_ROOT, main


def test_start_web_uses_repo_root_and_preserves_explicit_data_root(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "app", SimpleNamespace(main=lambda: calls.append(True)))
    monkeypatch.delenv("TCM_DATA_ROOT", raising=False)
    main()
    assert os.environ["TCM_DATA_ROOT"] == str(REPO_ROOT)
    monkeypatch.setenv("TCM_DATA_ROOT", os.path.join(ROOT, "custom-data"))
    main()
    assert os.environ["TCM_DATA_ROOT"] == os.path.join(ROOT, "custom-data")
    assert len(calls) == 2
    assert os.path.join(ROOT, "web") in sys.path
