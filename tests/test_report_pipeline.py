import copy
import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

import envfile
import kb_evidence
import llm_client
import report_store
from io_utils import WriteConflictError, write_lock
from report_store import generate_and_store_report
from test_constitution_report import _assessment, _corpus

DATE = "2026-12-21"


def _payload():
    return json.dumps({"structured": {
        "three_views": {}, "four_patterns": {}, "six_diseases": "太阴病",
        "core_pathomechanism": "", "lifestyle": {},
        "diet_candidate_ids": ["0" * 64],
        "diet_advice": {"daily_foods": [{"name": "模型伪造饮食"}],
                        "med_foods": [], "avoid": []},
        "diet_mode": "controlled-v2",
    }, "markdown": "# 合成流水线报告"}, ensure_ascii=False)


def _case(tmp_path, *, shared=False, date=DATE, raw=None):
    roots = _corpus(tmp_path)
    if shared:
        roots = {category: str(tmp_path / "composite") for category in roots}
    daily = tmp_path / "records" / "daily"
    daily.mkdir(parents=True)
    if raw is None:
        raw = {"date": date, "observations": {}, "inquiry": {},
               "danger_flags": {"triggered": [], "not_triggered": []},
               "constitution_assessment": _assessment(("气虚质", "阳虚质"))}
    else:
        raw = copy.deepcopy(raw)
        raw["date"] = date
    path = daily / f"{date}_analysis.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    config = {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
              "api_key": "synthetic", "kb_roots": roots,
              "kb_cache_root": str(tmp_path / "cache")}
    return daily, tmp_path / "records" / "_backup", path, config


def _generate(daily, backup, config, chat, date=DATE, **kwargs):
    return generate_and_store_report(
        str(daily), str(backup), date, config, llm_chat=chat, **kwargs)


def test_llm_chat_injection_calls_mock_once_without_touching_default(tmp_path, monkeypatch):
    daily, backup, path, config = _case(tmp_path)
    chat = Mock(return_value=_payload())
    monkeypatch.setattr(llm_client, "chat",
                        Mock(side_effect=AssertionError("不得调用默认模型")))

    result = _generate(daily, backup, lambda: config, chat)

    assert result["ok"] is True
    chat.assert_called_once()
    llm_client.chat.assert_not_called()
    report = json.loads(path.read_text(encoding="utf-8"))["diagnosis"]["report"]
    assert report["diet_external"] is True
    assert "diet_advice" not in report and "diet_mode" not in report


def test_composite_and_split_have_identical_pipeline_golden(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(report_store.time_utils, "iso_now",
                        lambda timezone_name: "2026-12-23T00:00:00+08:00")
    raw = {"date": DATE, "observations": {}, "inquiry": {},
           "danger_flags": {"triggered": [], "not_triggered": []},
           "constitution_assessment": _assessment(("气虚质", "阳虚质"))}
    saved_layouts = {}
    for layout in ("split", "shared"):
        daily, backup, path, config = _case(
            tmp_path / layout, shared=layout == "shared", raw=raw)
        chat = Mock(return_value=_payload())
        result = _generate(daily, backup, lambda: config, chat)
        assert result == {"ok": True, "date": DATE, "warnings": [
            "⚠️ 维度未覆盖: 舌诊（tongue）", "⚠️ 维度未覆盖: 头面诊（head_face）",
            "⚠️ 维度未覆盖: 目诊（eye）", "⚠️ 维度未覆盖: 耳诊（ear）",
            "⚠️ 维度未覆盖: 手诊（hand）", "⚠️ 维度未覆盖: 皮肤诊（skin）",
            "ℹ️ 记录未自报 confidence；按覆盖 0/6 维推断为 LOW",
        ]}
        user_input = chat.call_args.args[0]
        assert len(user_input) == 1159
        assert hashlib.sha256(user_input.encode("utf-8")).hexdigest() == \
            "a99b82fe107616d2cec611cf53519f828e608d3bef53138ba608f03e7d98cd0a"
        assert chat.call_args.kwargs == {"timeout": 150, "max_tokens": 16000}
        saved = json.loads(path.read_text(encoding="utf-8"))
        report = saved["diagnosis"]["report"]
        assert report["kb_refs"] == [
            {"file": "diagnostics/gbt46939-2025.md", "line": 1,
             "excerpt": "# GB/T46939—2025合成标准", "term": "GB/T46939—2025",
             "domain": "constitution_standard", "category": "constitution"},
            {"file": "diagnostics/gbt46939-2025.md", "line": 2,
             "excerpt": "标准ID：GB/T46939—2025", "term": "GB/T46939—2025",
             "domain": "constitution_standard", "category": "constitution"},
            {"file": "formulas/formula-system.md", "line": 1,
             "excerpt": "方证合成资料", "term": "方证",
             "domain": "formula_pattern", "category": "formula"},
        ]
        assert {category: info["status"] for category, info in
                report["kb_categories"].items()} == {
                    "constitution": "retrieved", "diet": "external",
                    "formula": "retrieved"}
        assert report["diet_external"] is True
        assert report["generator_version"] == "2026-11-28.controlled-diet.2"
        assert "diet_advice" not in report and "diet_mode" not in report
        revisions = {"constitution":
                         "c948712f0064202e25b84672bdc6737595648e782427d2ef51b5acc121fbab92",
                     "diet": "1ca29c57edf1c8093f9e98d1b1e945ddd15cf39677e9ed7c7d0388d000d855fb",
                     "formula": "d0aa893ef00957f57cd6df0b064cf983075fd9afc3d83192cba4d7cdc8450752"}
        shared_revision = "07a9511585dacb3367959e9c55b21b6aea81260f3adcf1e64ca99c28691ed9df"
        domains = {"constitution": "constitution_standard", "diet": "diet",
                   "formula": "formula_pattern"}
        for category, info in report["kb_categories"].items():
            if layout == "split":
                assert info["file_count"] == 1
                assert info["revision"] == revisions[category]
                assert info["domain_revisions"] == {domains[category]: revisions[category]}
            else:
                assert info["file_count"] == 3
                assert info["revision"] == shared_revision
                assert info["domain_revisions"] == {
                    domains[name]: revision for name, revision in revisions.items()}
            if category != "diet":
                assert len(info["report_revision"]) == 64
        assert report["kb_revision"] == ("" if layout == "split" else shared_revision)
        saved["derived_meta"]["updated_at"] = "<fixed>"
        report["kb_root"] = "<legacy-root>"
        report["kb_revision"] = "<legacy-revision>"
        for info in report["kb_categories"].values():
            info["root"] = "<root>"
            info["revision"] = "<revision>"
            info["file_count"] = "<count>"
            info["domain_revisions"] = "<domains>"
        saved_layouts[layout] = saved
    assert saved_layouts["split"] == saved_layouts["shared"]
    assert capsys.readouterr().err == ""


def test_materialized_config_dict_is_accepted(tmp_path):
    daily, backup, path, config = _case(tmp_path)
    chat = Mock(return_value=_payload())
    result = _generate(daily, backup, config, chat)
    assert result["ok"] is True
    chat.assert_called_once()


@pytest.mark.parametrize("outcome", ["success", "retrieval", "model", "validation", "conflict"])
def test_llm_cfg_is_materialized_at_most_once_for_every_outcome(
        tmp_path, monkeypatch, outcome):
    daily, backup, path, config = _case(tmp_path)
    config_source = Mock(return_value=config)
    if outcome == "retrieval":
        monkeypatch.setattr(kb_evidence, "retrieve_record_evidence",
                            Mock(side_effect=RuntimeError("合成检索失败")))
    if outcome == "model":
        chat = Mock(side_effect=RuntimeError("合成网络失败"))
    elif outcome == "validation":
        chat = Mock(return_value="非空且不符合双件契约的原文")
    elif outcome == "conflict":
        competing = json.dumps({"date": DATE, "observations": {},
                                "external_marker": "模型期间竞争写入"}, ensure_ascii=False)
        chat = Mock(side_effect=lambda *args, **kwargs: (
            path.write_text(competing, encoding="utf-8"), _payload())[1])
    else:
        chat = Mock(return_value=_payload())
    if outcome == "conflict":
        with pytest.raises(WriteConflictError):
            _generate(daily, backup, config_source, chat)
    else:
        result = _generate(daily, backup, config_source, chat)
        assert result["ok"] is (outcome == "success")
        if outcome == "retrieval":
            assert "缺少" in result["error"]
    config_source.assert_called_once_with()
    chat.assert_called_once()
    if outcome == "conflict":
        assert json.loads(path.read_text(encoding="utf-8"))["external_marker"] == \
            "模型期间竞争写入"
        assert not (tmp_path / "records" / "_report_failures").exists()


def test_same_day_second_request_returns_immediately_and_calls_model_once(tmp_path):
    daily, backup, path, config = _case(tmp_path)
    started = threading.Event()
    release = threading.Event()

    def blocked_chat(*args, **kwargs):
        started.set()
        assert release.wait(timeout=10)
        return _payload()

    chat = Mock(side_effect=blocked_chat)
    second_chat = Mock(return_value=_payload())
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(_generate, daily, backup, config, chat)
        assert started.wait(timeout=5)
        second = _generate(daily, backup, config, second_chat)
        assert second == {"ok": False, "in_progress": True,
                          "error": "该日期报告正在生成，请稍后重试"}
        second_chat.assert_not_called()
        release.set()
        assert first.result(timeout=10)["ok"] is True
    chat.assert_called_once()


def test_different_dates_can_generate_in_parallel(tmp_path):
    daily_a, backup_a, path_a, config_a = _case(tmp_path / "a", date="2026-12-21")
    daily_b, backup_b, path_b, config_b = _case(tmp_path / "b", date="2026-12-22")
    barrier = threading.Barrier(2)

    def synchronized_chat(*args, **kwargs):
        barrier.wait(timeout=10)
        return _payload()

    chat = Mock(side_effect=synchronized_chat)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_generate, daily_a, backup_a, config_a, chat, "2026-12-21")
        second = pool.submit(_generate, daily_b, backup_b, config_b, chat, "2026-12-22")
        assert first.result(timeout=15)["ok"] is True
        assert second.result(timeout=15)["ok"] is True
    assert chat.call_count == 2


def test_model_call_does_not_hold_any_directory_write_lock(tmp_path):
    daily, backup, path, config = _case(tmp_path / "case")
    acquired = []

    def chat_with_unrelated_lock(*args, **kwargs):
        with write_lock(tmp_path / "unrelated"):
            acquired.append(True)
        return _payload()

    result = _generate(daily, backup, config, Mock(side_effect=chat_with_unrelated_lock))
    assert result["ok"] is True
    assert acquired == [True]


def test_edit_during_model_call_conflicts_without_quarantine(tmp_path):
    daily, backup, path, config = _case(tmp_path)
    competing = json.dumps({"date": DATE, "observations": {},
                            "external_marker": "保留竞争记录"}, ensure_ascii=False)

    def competing_chat(*args, **kwargs):
        path.write_text(competing, encoding="utf-8")
        return _payload()

    with pytest.raises(WriteConflictError):
        _generate(daily, backup, config, Mock(side_effect=competing_chat))
    assert path.read_bytes() == competing.encode("utf-8")
    saved = json.loads(competing)
    assert "合成流水线报告" not in json.dumps(saved, ensure_ascii=False)
    assert not (tmp_path / "records" / "_report_failures").exists()


def test_model_failure_releases_same_date_lock_for_retry(tmp_path):
    daily, backup, path, config = _case(tmp_path)
    failure = _generate(daily, backup, config,
                        Mock(side_effect=RuntimeError("首次合成失败")))
    assert failure == {"ok": False, "error": "首次合成失败"}
    success = _generate(daily, backup, config, Mock(return_value=_payload()))
    assert success["ok"] is True


@pytest.mark.parametrize("mode", ["bad", "network", "empty", "whitespace", "truncated"])
def test_model_output_failure_quarantine_matrix(tmp_path, mode):
    daily, backup, path, config = _case(tmp_path)
    before = path.read_bytes()
    raw_output = "坏" * 200001
    if mode == "bad":
        chat = Mock(return_value=raw_output)
    elif mode == "empty":
        chat = Mock(return_value="")
    elif mode == "whitespace":
        chat = Mock(return_value="  \n\t")
    elif mode == "network":
        chat = Mock(side_effect=RuntimeError("合成网络失败"))
    else:
        chat = Mock(side_effect=RuntimeError("LLM 输出被截断（finish_reason=length）"))
    result = _generate(daily, backup, config, chat)
    assert result["ok"] is False
    assert path.read_bytes() == before
    failure_root = tmp_path / "records" / "_report_failures" / DATE
    if mode != "bad":
        assert not failure_root.exists()
        return
    failures = list(failure_root.glob("*.json"))
    assert len(failures) == 1
    saved = json.loads(failures[0].read_text(encoding="utf-8"))
    assert saved["error"] == result["error"]
    assert len(saved["raw_output"]) == 200000
    assert saved["truncated"] is True
    assert saved["raw_output_sha256"] == hashlib.sha256(
        raw_output.encode("utf-8")).hexdigest()
    assert saved["record_version"] == hashlib.sha256(before).hexdigest()


def test_quarantine_exception_preserves_original_rejection(
        tmp_path, monkeypatch, capsys):
    import report_failures
    daily, backup, path, config = _case(tmp_path)
    before = path.read_bytes()
    monkeypatch.setattr(report_failures, "capture_report_failure",
                        Mock(side_effect=OSError("合成隔离写入失败")))
    result = _generate(daily, backup, config, Mock(return_value="非空坏原文"))
    assert result["ok"] is False and "JSON" in result["error"]
    assert path.read_bytes() == before
    warning = capsys.readouterr().err
    assert "隔离失败" in warning and "保留原报告错误" in warning
    assert "非空坏原文" not in warning


def test_default_chat_is_resolved_at_call_time(tmp_path, monkeypatch):
    daily, backup, path, config = _case(tmp_path)
    default_chat = Mock(return_value=_payload())
    monkeypatch.setattr(llm_client, "chat", default_chat)
    result = _generate(daily, backup, lambda: config, None)
    assert result["ok"] is True
    default_chat.assert_called_once()


def test_legacy_kb_injection_keeps_old_signature_and_skips_facade(
        tmp_path, monkeypatch):
    daily, backup, path, config = _case(tmp_path)
    facade = Mock(side_effect=AssertionError("旧注入不得调用统一门面"))
    monkeypatch.setattr(kb_evidence, "retrieve_record_evidence", facade)
    injection = Mock(return_value=[])
    result = _generate(daily, backup, config, Mock(return_value=_payload()),
                       kb_references=injection)
    assert result["ok"] is True
    facade.assert_not_called()
    assert [(call.kwargs["kb_root"], call.kwargs["category"])
            for call in injection.call_args_list] == [
                (config["kb_roots"]["constitution"], "constitution"),
                (config["kb_roots"]["formula"], "formula")]
    assert [call.kwargs["anchor_terms"] for call in injection.call_args_list] == [
        kb_evidence.REPORT_ANCHOR_TERMS["constitution"],
        kb_evidence.REPORT_ANCHOR_TERMS["formula"]]


def test_record_snapshot_uses_selected_path_for_content_and_version(
        tmp_path, monkeypatch):
    daily, backup, path, config = _case(tmp_path)
    alternate = daily / "alternate.json"
    alternate_raw = json.loads(path.read_text(encoding="utf-8"))
    alternate_raw["external_marker"] = "不得从第二次选档读取"
    alternate.write_text(json.dumps(alternate_raw, ensure_ascii=False), encoding="utf-8")
    selector = Mock(return_value=str(path))
    monkeypatch.setattr(report_store.records_store, "select_daily_file", selector)
    monkeypatch.setattr(report_store.records_store, "_select_daily_file",
                        Mock(return_value=str(alternate)))

    result = _generate(daily, backup, config, Mock(return_value=_payload()))

    assert result["ok"] is True
    selector.assert_called_once()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert "external_marker" not in saved
    assert saved["diagnosis"]["report"]["markdown"] == "# 合成流水线报告"


def test_invalid_date_is_rejected_before_selection_config_and_side_effects(
        tmp_path, monkeypatch):
    daily, backup, _, config = _case(tmp_path)
    date = "2026-99-99"
    path = daily / f"{date}_analysis.json"
    path.write_text(json.dumps({"date": date, "observations": {}},
                              ensure_ascii=False), encoding="utf-8")
    before = path.read_bytes()
    selector = Mock(wraps=report_store.records_store.select_daily_file)
    monkeypatch.setattr(report_store.records_store, "select_daily_file", selector)
    config_source = Mock(return_value=config)
    chat = Mock(return_value=_payload())

    result = _generate(daily, backup, config_source, chat, date=date)

    assert result == {"ok": False, "error": "记录解析失败"}
    selector.assert_not_called()
    config_source.assert_not_called()
    chat.assert_not_called()
    assert path.read_bytes() == before
    assert not backup.exists()
    assert not (tmp_path / "records" / "_report_failures").exists()


def test_valid_filename_with_mismatched_internal_date_keeps_existing_semantics(
        tmp_path, capsys):
    daily, backup, path, config = _case(tmp_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["date"] = "2020-01-01"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    chat = Mock(return_value=_payload())

    result = _generate(daily, backup, config, chat)

    assert result["ok"] is True
    assert json.loads(path.read_text(encoding="utf-8"))["date"] == DATE
    assert "按文件名 2026-12-21 读取" in capsys.readouterr().err
    chat.assert_called_once()


def test_production_route_calls_core_with_materialized_config(tmp_path, monkeypatch):
    from app import create_app
    import trends_store
    daily, backup, path, config = _case(tmp_path)
    env_path = tmp_path / "synthetic.env"
    envfile.write_env(str(env_path), {
        "LLM_MODEL": config["model"], "LLM_BASE_URL": config["base_url"],
        "LLM_API_KEY": config["api_key"], "TCM_TIMEZONE": "Asia/Shanghai",
        "TCM_KB_ALLOW_EXTERNAL_KB": "1", "TCM_KB_STRICT_CATEGORIES": "1",
        **{f"TCM_KB_{category.upper()}_ROOT": root
           for category, root in config["kb_roots"].items()}})
    app = create_app(env_file=str(env_path), data_root=str(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    client.post("/welcome", headers={"Origin": "http://localhost"})
    monkeypatch.setattr(trends_store, "generate_and_store_report",
                        Mock(side_effect=AssertionError("生产路由不得经过周报转发")))
    default_chat = Mock(return_value=_payload())
    monkeypatch.setattr(llm_client, "chat", default_chat)
    original = report_store.generate_and_store_report
    core = Mock(wraps=original)
    monkeypatch.setattr(report_store, "generate_and_store_report", core)

    response = client.post(f"/record/{DATE}/report")

    assert response.status_code == 200, response.get_json()
    core.assert_called_once()
    args, kwargs = core.call_args
    assert args[:3] == (str(daily), str(backup), DATE)
    assert isinstance(args[3], dict)
    assert args[3]["model"] == config["model"]
    assert args[3]["base_url"] == config["base_url"]
    assert args[3]["api_key"] == config["api_key"]
    assert args[3]["kb_roots"] == config["kb_roots"]
    assert args[3]["kb_cache_root"] == str(tmp_path / "cache" / "kb-unified")
    assert kwargs == {"timezone_name": "Asia/Shanghai"}
    default_chat.assert_called_once()
