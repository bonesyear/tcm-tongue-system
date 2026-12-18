import copy

from diet_control import build_candidate_inventory, candidate_id, describe_candidate


def ref(text=None, **changes):
    value = {
        "file": "diet-lifestyle/example.md", "line": 7,
        "excerpt": text or (
            "食疗资料｜气虚质：合成食养｜出处：合成来源｜"
            "条目类型：日常食材｜主要材料：合成食材 10 克｜"
            "制作方法：合成制法｜用法：合成用法｜"
            "性味：合成性味｜来源所述功效：合成功效｜项目边界：合成边界"),
        "category": "diet", "domain": "diet", "term": "食疗"}
    value.update(changes)
    return value


def test_candidate_id_is_stable_and_content_sensitive():
    original = ref()
    assert candidate_id(original) == candidate_id(copy.deepcopy(original))
    assert len(candidate_id(original)) == 64
    for changes in ({"file": "diet-lifestyle/other.md"}, {"line": 8},
                    {"excerpt": original["excerpt"] + "｜增量"}):
        changed = ref(**changes)
        assert candidate_id(changed) != candidate_id(original)


def test_candidate_description_copies_only_same_excerpt_fields():
    item = describe_candidate(ref())
    assert item["full_name"] == "气虚质：合成食养"
    assert item["short_name"] == "合成食养"
    assert item["kind"] == "日常食材"
    assert item["selectable"] is True
    assert item["amount_text"] == "主要材料：合成食材 10 克"
    assert item["source"] == "diet-lifestyle/example.md:7"
    assert item["constitution"] == "气虚质"
    assert item["boundary"] == "合成边界"
    assert item["nature"] == "合成性味"
    assert item["purpose"] == "合成功效"


def test_missing_conflicting_or_unknown_kind_is_not_selectable():
    variants = [
        "食疗资料｜气虚质：合成食养｜出处：合成来源｜项目边界：合成边界",
        "食疗资料｜气虚质：合成食养｜出处：合成来源｜条目类型：日常食材｜条目类型：食养原则｜项目边界：合成边界",
        "食疗资料｜气虚质：合成食养｜出处：合成来源｜条目类型：未知｜项目边界：合成边界",
    ]
    for text in variants:
        item = describe_candidate(ref(text))
        assert item is not None
        assert item["kind"] is None and item["selectable"] is False


def test_candidate_requires_domain_constitution_and_boundary_for_selection():
    base = ref()
    for changes in ({"domain": "disease_guideline"},
                    {"excerpt": base["excerpt"].replace("气虚质：", "未知体质：")},
                    {"excerpt": base["excerpt"].replace("｜项目边界：合成边界", "")}):
        item = describe_candidate(ref(**changes))
        assert item["selectable"] is False


def test_candidate_requires_name_source_file_and_line():
    variants = [
        {"excerpt": ref()["excerpt"].replace("｜出处：合成来源", "")},
        {"file": ""},
        {"line": None},
        {"line": 0},
    ]
    for changes in variants:
        assert describe_candidate(ref(**changes)) is None


def test_inventory_ignores_non_diet_and_non_schema_refs():
    refs = [ref(), ref(category="formula", domain="formula_pattern"),
            ref(excerpt="普通文本")]
    inventory = build_candidate_inventory(refs)
    assert len(inventory) == 1
    assert inventory[0]["id"] == candidate_id(refs[0])


import pytest
from diet_control import assemble_controlled_diet


def assembled(selection, inventory=None, eligible=None, available=True):
    return assemble_controlled_diet(
        selection, build_candidate_inventory(inventory or [ref()]),
        {"气虚质"} if eligible is None else eligible, available)


def test_valid_selection_copies_exact_fields_and_passes_existing_gates():
    import records_store
    from report_store import _constitution_diet_output_error, _diet_output_error
    from test_constitution_report import _assessment
    source = ref()
    candidate = describe_candidate(source)
    result = assembled([candidate["id"]])
    item = result["diet_advice"]["daily_foods"][0]
    assert result["status"] == "generated"
    assert item == {"name": "气虚质：合成食养", "nature": "合成性味",
                    "purpose": "合成功效", "amount": "主要材料：合成食材 10 克",
                    "method": "合成制法", "usage": "合成用法", "principle": "",
                    "note": "合成边界", "constitution": "气虚质",
                    "source": "diet-lifestyle/example.md:7",
                    "full_name": "气虚质：合成食养", "short_name": "合成食养",
                    "kind": "日常食材", "boundary": "合成边界", "safety_note": ""}
    assert _diet_output_error({"diet_advice": result["diet_advice"]}, [source]) is None
    rec = records_store.DailyRecord({
        "date": "2026-11-26", "observations": {},
        "constitution_assessment": _assessment("气虚质")})
    assert _constitution_diet_output_error(
        {"diet_advice": result["diet_advice"]}, [source], rec) is None


def test_complete_recipe_fields_are_copied_from_same_candidate():
    source = ref()
    result = assembled([candidate_id(source)], [source])
    item = result["diet_advice"]["daily_foods"][0]
    assert result["status"] == "generated"
    assert item["method"] == "合成制法"
    assert item["usage"] == "合成用法"
    assert item["purpose"] == "合成功效"


def test_recipe_missing_method_or_usage_is_candidate_only():
    for field in ("制作方法：合成制法", "用法：合成用法"):
        source = ref(ref()["excerpt"].replace("｜" + field, ""))
        result = assembled([candidate_id(source)], [source])
        assert result["status"] == "candidate_only"
        assert result["diet_advice"] == {"daily_foods": [], "med_foods": [], "avoid": []}


def test_v2_method_usage_and_purpose_cannot_be_altered():
    import records_store
    from report_store import _constitution_diet_output_error
    from test_constitution_report import _assessment
    source = ref()
    result = assembled([candidate_id(source)], [source])
    rec = records_store.DailyRecord({
        "date": "2026-11-26", "observations": {},
        "constitution_assessment": _assessment("气虚质")})
    for field, forged in (("method", "模型制法"), ("usage", "模型用法"),
                          ("purpose", "模型功效")):
        changed = copy.deepcopy(result)
        changed["diet_advice"]["daily_foods"][0][field] = forged
        assert _constitution_diet_output_error(
            {"diet_advice": changed["diet_advice"]}, [source], rec)
    changed = copy.deepcopy(result)
    item = changed["diet_advice"]["daily_foods"][0]
    del item["method"]
    del item["usage"]
    assert _constitution_diet_output_error(
        {"diet_mode": "controlled-v2", "diet_advice": changed["diet_advice"]},
        [source], rec)


def test_ordinary_food_never_requires_food_medicine_catalog_membership():
    text = ref()["excerpt"].replace(
        "主要材料：合成食材 10 克", "主要材料：粳米 50 克、鸡蛋 1 枚")
    source = ref(text)
    result = assembled([candidate_id(source)], [source])
    assert result["status"] == "generated"
    item = result["diet_advice"]["daily_foods"][0]
    assert "粳米" in item["amount"] and "鸡蛋" in item["amount"]
    assert item["method"] == "合成制法" and item["usage"] == "合成用法"


def test_principle_does_not_require_method_or_usage():
    text = ref()["excerpt"].replace("条目类型：日常食材", "条目类型：食养原则")
    for field in ("｜制作方法：合成制法", "｜用法：合成用法"):
        text = text.replace(field, "")
    text = text.replace("｜性味：", "｜原则：合成原则｜性味：")
    source = ref(text)
    result = assembled([candidate_id(source)], [source])
    assert result["status"] == "generated"
    item = result["diet_advice"]["daily_foods"][0]
    assert item["method"] == "" and item["usage"] == ""
    assert item["principle"] == "合成原则" and item["amount"] == "不适用"


def test_empty_invalid_duplicate_forged_or_excess_selection_degrades():
    source = ref()
    valid = candidate_id(source)
    cases = [None, [], [valid, valid], ["0" * 64], [valid] * 4,
             "not-a-list", [valid, "0" * 64], [valid, 42]]
    for selection in cases:
        result = assembled(selection)
        assert result["status"] == "candidate_only"
        assert result["diet_advice"] == {"daily_foods": [], "med_foods": [], "avoid": []}
        assert result["selected_ids"] == []


def test_untyped_wrong_constitution_or_unavailable_never_generates():
    untyped_text = ref()["excerpt"].replace("｜条目类型：日常食材", "")
    untyped = describe_candidate(ref(untyped_text))
    assert assembled([untyped["id"]], [ref(untyped_text)])["status"] == "candidate_only"
    source = ref()
    assert assembled([candidate_id(source)], eligible={"阳虚质"})["status"] == "candidate_only"
    assert assembled([candidate_id(source)], available=False)["status"] == "unavailable"


def test_principle_stays_whole_and_med_kind_has_fixed_warning():
    principle_text = ref()["excerpt"].replace("条目类型：日常食材", "条目类型：食养原则")
    principle_text = principle_text.replace("｜性味：", "｜原则：合成原则｜性味：")
    principle = ref(principle_text)
    result = assembled([candidate_id(principle)], [principle])
    assert result["diet_advice"]["daily_foods"][0]["name"] == "气虚质：合成食养"
    med = ref(ref()["excerpt"].replace("条目类型：日常食材", "条目类型：药食同源药材"))
    result = assembled([candidate_id(med)], [med])
    item = result["diet_advice"]["med_foods"][0]
    assert "含药材，请结合体质和用药情况适量食用" in item["note"]
    assert "此为药材，非日常食材" not in item["note"]
    assert "合成边界" in item["note"]
    assert result["diet_advice"]["avoid"] == []


def _controlled_corpus(tmp_path, typed=True):
    from test_constitution_report import _corpus
    roots = _corpus(tmp_path)
    path = tmp_path / "diet/diet-lifestyle/constitution-diet.md"
    text = path.read_text(encoding="utf-8")
    if "｜用法：" not in text:
        text = text.replace("｜制作方法：合成制法", "｜制作方法：合成制法｜用法：合成用法")
    if typed and "条目类型：" not in text:
        text = text.replace("｜主要材料：", "｜条目类型：日常食材｜主要材料：")
    elif not typed:
        text = text.replace("｜条目类型：日常食材", "")
    path.write_text(text, encoding="utf-8")
    return roots


def _controlled_record(tmp_path):
    import json
    from test_constitution_report import _assessment
    daily = tmp_path / "records/daily"
    daily.mkdir(parents=True)
    raw = {"date": "2026-11-18", "observations": {}, "inquiry": {},
           "constitution_assessment": _assessment("气虚质")}
    path = daily / "2026-11-18_analysis.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return daily, path


def test_external_report_ignores_model_diet_fields(tmp_path):
    import json
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": ["0" * 64],
            "diet_advice": {"daily_foods": [{
                "name": "模型虚构食材", "amount": "999克", "source": "伪造:1",
                "nature": "伪造", "purpose": "伪造", "note": "伪造"}],
                "med_foods": [], "avoid": [{"item": "模型忌口", "reason": "伪造"}]}},
            "markdown": "# 合成报告"}, ensure_ascii=False)

    original = llm_client.chat
    llm_client.chat = fake_chat
    try:
        result = generate_and_store_report(
            str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
            lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                     "api_key": "synthetic", "kb_roots": roots,
                     "kb_cache_root": str(tmp_path / "cache")})
    finally:
        llm_client.chat = original
    assert result["ok"], result
    saved = json.loads(path.read_text(encoding="utf-8"))
    report = saved["diagnosis"]["report"]
    assert len(prompts) == 1
    assert "候选ID：" not in prompts[0]
    assert report["diet_external"] is True
    for key in ("diet_advice", "diet_status", "diet_notice", "diet_mode"):
        assert key not in report
    assert "模型虚构食材" not in json.dumps(saved, ensure_ascii=False)
    assert "模型忌口" not in json.dumps(saved, ensure_ascii=False)


def test_duplicate_model_ids_are_ignored_without_second_call(tmp_path):
    import json
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": ["0" * 64, "0" * 64],
            "diet_advice": {"daily_foods": [{"name": "模型虚构食材", "amount": "999克"}],
                            "med_foods": [], "avoid": []}},
            "markdown": "# 合成报告"}, ensure_ascii=False)

    original = llm_client.chat
    llm_client.chat = fake_chat
    try:
        result = generate_and_store_report(
            str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
            lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                     "api_key": "synthetic", "kb_roots": roots,
                     "kb_cache_root": str(tmp_path / "cache")})
    finally:
        llm_client.chat = original
    assert result["ok"], result
    report = json.loads(path.read_text(encoding="utf-8"))["diagnosis"]["report"]
    assert report["diet_external"] is True
    assert "diet_advice" not in report
    assert len(prompts) == 1


def test_untyped_candidate_is_not_sent_to_report_model(tmp_path):
    import json
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path, typed=False)
    daily, path = _controlled_record(tmp_path)
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": ["0" * 64],
            "diet_advice": {"daily_foods": [], "med_foods": [], "avoid": []}},
            "markdown": "# 合成报告"}, ensure_ascii=False)

    original = llm_client.chat
    llm_client.chat = fake_chat
    try:
        result = generate_and_store_report(
            str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
            lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                     "api_key": "synthetic", "kb_roots": roots,
                     "kb_cache_root": str(tmp_path / "cache")})
    finally:
        llm_client.chat = original
    assert result["ok"], result
    report = json.loads(path.read_text(encoding="utf-8"))["diagnosis"]["report"]
    assert report["diet_external"] is True
    assert "diet_advice" not in report
    assert len(prompts) == 1
    assert "食疗资料｜" not in prompts[0]


def test_missing_diet_library_discards_model_diet_and_ids(tmp_path):
    import json
    import shutil
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path)
    shutil.rmtree(tmp_path / "diet")
    roots.pop("diet")
    daily, path = _controlled_record(tmp_path)
    before = path.read_bytes()
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": ["0" * 64],
            "diet_advice": {"daily_foods": [{"name": "模型虚构食材", "amount": "999克"}],
                            "med_foods": [], "avoid": []}},
            "markdown": "# 合成报告"}, ensure_ascii=False)

    original = llm_client.chat
    llm_client.chat = fake_chat
    try:
        result = generate_and_store_report(
            str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
            lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                     "api_key": "synthetic", "kb_roots": roots,
                     "kb_cache_root": str(tmp_path / "cache")})
    finally:
        llm_client.chat = original
    assert result["ok"], result
    report = json.loads(path.read_text(encoding="utf-8"))["diagnosis"]["report"]
    assert report["diet_external"] is True
    assert "diet_advice" not in report
    assert path.read_bytes() != before
    assert len(prompts) == 1
    assert "本辨证报告不提供食疗候选" in prompts[0]


def test_controlled_diet_generator_version():
    from src.derived import DERIVED_GENERATOR_VERSION
    assert DERIVED_GENERATOR_VERSION == "2026-11-28.controlled-diet.2"


@pytest.mark.parametrize("marker", [
    "api_key", "api-key", "Authorization", "sk-", "Bearer", "cookie",
    "WEB_ADMIN_TOKEN", "admin_password", "管理口令"])
def test_failure_capture_rejects_sensitive_output(tmp_path, capsys, marker):
    from report_failures import capture_report_failure

    raw = f"合成失败原文，敏感标记：{marker}，后续内容不得落盘"
    result = capture_report_failure(
        str(tmp_path), "2026-06-25", raw, "合成失败", "input-hash", "record-version",
        "generator", "template", {})

    assert result is None
    assert not (tmp_path / "records" / "_report_failures").exists()
    warning = capsys.readouterr().err
    assert "敏感" in warning
    assert raw not in warning


def test_failure_capture_truncates_and_saves_only_safe_metadata(tmp_path):
    import hashlib
    import json
    import re
    from pathlib import Path
    from report_failures import capture_report_failure

    raw = "合成失败" + ("X" * 200100)
    path = capture_report_failure(
        str(tmp_path), "2026-06-25", raw, "合成失败", "input-hash", "record-version",
        "generator", "template",
        {"diet": {"root": "synthetic-kb-root", "revision": "abc", "status": "ready",
                  "refs": [{"excerpt": "候选正文不得复制到隔离记录"}],
                  "api_key": "不得保存此配置字段"}})

    assert path is not None
    target = tmp_path / "records" / "_report_failures" / "2026-06-25"
    assert Path(path).parent == target
    assert re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{32}\.json", Path(path).name)
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    assert set(saved) == {
        "schema", "date", "error", "input_hash", "record_version",
        "generator_version", "prompt_template_version", "kb_categories",
        "raw_output_sha256", "raw_output", "truncated", "created_at"}
    assert saved["raw_output"] == raw[:200000]
    assert saved["truncated"] is True
    assert saved["raw_output_sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert saved["kb_categories"] == {
        "diet": {"root": "synthetic-kb-root", "revision": "abc", "status": "ready"}}
    serialized = json.dumps(saved, ensure_ascii=False)
    assert "候选正文不得复制" not in serialized
    assert "不得保存此配置字段" not in serialized


def test_failure_capture_prunes_only_strict_matching_files(tmp_path):
    import re
    from report_failures import capture_report_failure

    paths = []
    for index in range(6):
        path = capture_report_failure(
            str(tmp_path), "2026-06-25", f"干净失败{index}", "合成失败", "input",
            "record", "generator", "template", {})
        assert path is not None
        paths.append(path)
    root = tmp_path / "records" / "_report_failures" / "2026-06-25"
    unrelated = root / "keep.txt"
    unrelated.write_text("不要删除", encoding="utf-8")
    almost_matching = root / "20260101T000000Z-not-a-uuid.json"
    almost_matching.write_text("也不要删除", encoding="utf-8")

    assert capture_report_failure(
        str(tmp_path), "2026-06-25", "触发清理", "合成失败", "input",
        "record", "generator", "template", {}) is not None

    assert len(set(paths)) == 6
    strict = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{32}\.json")
    assert len([entry for entry in root.iterdir()
                if entry.is_file() and strict.fullmatch(entry.name)]) == 5
    assert unrelated.read_text(encoding="utf-8") == "不要删除"
    assert almost_matching.read_text(encoding="utf-8") == "也不要删除"


def test_failure_capture_io_error_warns_without_raising(tmp_path, capsys):
    from report_failures import capture_report_failure

    blocked = tmp_path / "blocked"
    blocked.write_text("保持原样", encoding="utf-8")
    raw = "干净但无法隔离的合成原文"
    result = capture_report_failure(
        str(blocked), "2026-06-25", raw, "原始报告错误", "input",
        "record", "generator", "template", {})

    assert result is None
    assert blocked.read_text(encoding="utf-8") == "保持原样"
    warning = capsys.readouterr().err
    assert "隔离失败" in warning
    assert raw not in warning


@pytest.mark.parametrize("date_str", ["2026-6-25", "2026-02-30", "../escape", "20261127"])
def test_failure_capture_rejects_invalid_dates(tmp_path, capsys, date_str):
    from report_failures import capture_report_failure

    result = capture_report_failure(
        str(tmp_path), date_str, "干净原文", "原始报告错误", "input",
        "record", "generator", "template", {})

    assert result is None
    assert not (tmp_path / "records" / "_report_failures").exists()
    assert "日期" in capsys.readouterr().err


def test_failure_quarantine_preserves_record_and_old_report(tmp_path, monkeypatch):
    import hashlib
    import json
    import llm_client
    from report_store import generate_and_store_report

    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    original = json.loads(path.read_text(encoding="utf-8"))
    original["diagnosis"] = {"report": {
        "markdown": "OLD-REPORT", "generated_at": "2026-01-01T00:00:00+00:00"}}
    path.write_text(json.dumps(original, ensure_ascii=False, indent=2), encoding="utf-8")
    before = path.read_bytes()
    raw_output = "这不是约定的 JSON 双件结构"
    monkeypatch.setattr(llm_client, "chat", lambda *args, **kwargs: raw_output)

    result = generate_and_store_report(
        str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
        lambda: {"model": "synthetic-model", "base_url": "http://127.0.0.1/unused",
                 "api_key": "DO-NOT-STORE-42", "kb_roots": roots,
                 "kb_cache_root": str(tmp_path / "cache")})

    assert result["ok"] is False
    assert "JSON" in result["error"]
    assert path.read_bytes() == before
    failure_root = tmp_path / "records" / "_report_failures" / "2026-11-18"
    failures = list(failure_root.glob("*.json"))
    assert len(failures) == 1
    saved = json.loads(failures[0].read_text(encoding="utf-8"))
    assert saved["raw_output"] == raw_output
    assert saved["raw_output_sha256"] == hashlib.sha256(
        raw_output.encode("utf-8")).hexdigest()
    assert saved["record_version"] == hashlib.sha256(before).hexdigest()
    assert saved["error"] == result["error"]
    assert len(saved["input_hash"]) == 64
    assert saved["generator_version"] == "2026-11-28.controlled-diet.2"
    serialized = json.dumps(saved, ensure_ascii=False)
    assert "DO-NOT-STORE-42" not in serialized
    assert "synthetic-model" not in serialized
    assert "OLD-REPORT" not in serialized
    assert not (tmp_path / "records" / "_backup").exists()


@pytest.mark.parametrize("mode", ["network", "empty"])
def test_failure_quarantine_skips_network_and_empty_output(tmp_path, monkeypatch, mode):
    import llm_client
    from report_store import generate_and_store_report

    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    before = path.read_bytes()

    def fake_chat(*args, **kwargs):
        if mode == "network":
            raise RuntimeError("合成网络失败")
        return ""

    monkeypatch.setattr(llm_client, "chat", fake_chat)
    result = generate_and_store_report(
        str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
        lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                 "api_key": "synthetic", "kb_roots": roots,
                 "kb_cache_root": str(tmp_path / "cache")})

    assert result["ok"] is False
    assert path.read_bytes() == before
    assert not (tmp_path / "records" / "_report_failures").exists()


def test_independent_diet_error_does_not_write_or_quarantine(
        tmp_path, monkeypatch, capsys):
    import kb_evidence
    import records_store
    from diet_view import build_diet_view
    from src.retrieval import inspect_kb_categories

    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    before = path.read_bytes()
    rec = records_store.load_record(str(daily), "2026-11-18")
    config = {"TCM_KB_ALLOW_EXTERNAL_KB": "1", "TCM_KB_STRICT_CATEGORIES": "1",
              **{f"TCM_KB_{category.upper()}_ROOT": root
                 for category, root in roots.items()}}

    def broken_retrieve(*args, **kwargs):
        raise RuntimeError("合成检索缺陷")

    monkeypatch.setattr(kb_evidence, "_kb_references_unified", broken_retrieve)
    result = build_diet_view(rec, inspect_kb_categories(config), str(tmp_path / "cache"))

    assert result["status"] == "error"
    assert path.read_bytes() == before
    assert not (tmp_path / "records" / "_report_failures").exists()
    assert "食疗视图生成失败" in capsys.readouterr().err


def test_failure_quarantine_io_error_preserves_original_report_error(
        tmp_path, monkeypatch, capsys):
    import llm_client
    from report_store import generate_and_store_report

    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    before = path.read_bytes()
    blocked = tmp_path / "records" / "_report_failures"
    blocked.write_text("隔离目录阻断标记", encoding="utf-8")
    raw_output = "不合格结构"
    monkeypatch.setattr(llm_client, "chat", lambda *args, **kwargs: raw_output)

    result = generate_and_store_report(
        str(daily), str(tmp_path / "records/_backup"), "2026-11-18",
        lambda: {"model": "synthetic", "base_url": "http://127.0.0.1/unused",
                 "api_key": "synthetic", "kb_roots": roots,
                 "kb_cache_root": str(tmp_path / "cache")})

    assert result["ok"] is False
    assert "JSON" in result["error"]
    assert path.read_bytes() == before
    assert blocked.read_text(encoding="utf-8") == "隔离目录阻断标记"
    warning = capsys.readouterr().err
    assert "隔离失败" in warning
    assert raw_output not in warning


def _render_controlled_diet_page(tmp_path, report, diet_disabled=False, assessment=None,
                                 before=None, configure_kb=None, typed=True):
    import json
    import envfile
    from app import create_app

    roots = _controlled_corpus(tmp_path, typed=typed)
    if configure_kb:
        configure_kb(roots)
    daily, path = _controlled_record(tmp_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if assessment is not None:
        raw["constitution_assessment"] = assessment
    raw["diagnosis"] = {"report": report}
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    env = tmp_path / "page.env"
    env.write_text("VISION_DISABLED=1\n", encoding="utf-8")
    config = {
        "TCM_KB_ALLOW_EXTERNAL_KB": "1",
        "TCM_KB_STRICT_CATEGORIES": "1",
        "LLM_API_KEY": "synthetic",
        "LLM_MODEL": "synthetic",
        "LLM_BASE_URL": "http://127.0.0.1/unused",
        **{f"TCM_KB_{category.upper()}_ROOT": roots[category]
           for category in ("constitution", "diet", "formula")},
    }
    if diet_disabled:
        config["TCM_KB_DIET_DISABLED"] = "1"
    envfile.write_env(str(env), config)
    app = create_app(env_file=str(env), data_root=str(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    client.post("/welcome", headers={"Origin": "http://localhost"})
    if before is not None:
        before.append(path.read_bytes())
    response = client.get("/record/2026-11-18")
    assert response.status_code == 200
    return response.get_data(as_text=True), path


def _generated_diet_report():
    return {
        "markdown": "# 合成报告",
        "diet_mode": "controlled-v1",
        "diet_status": "generated",
        "diet_notice": "具体食疗条目由系统按所选候选原文组装，不构成个体化处方。",
        "diet_advice": {"daily_foods": [{
            "name": "气虚质：合成食养", "nature": "合成性味", "purpose": "合成功效",
            "amount": "主要材料：合成食材 10 克", "note": "合成边界",
            "constitution": "气虚质", "source": "diet-lifestyle/example.md:7"}],
            "med_foods": [], "avoid": []},
        "kb_status": "retrieved",
        "kb_refs": [ref()],
    }


def test_controlled_diet_status_page_generated(tmp_path):
    html, _ = _render_controlled_diet_page(tmp_path, _generated_diet_report())

    assert "具体条目由系统按当前候选原文组装" in html
    assert "具体食疗条目由系统按所选候选原文组装" not in html
    assert 'class="diet-method-row"' not in html
    assert html.count("<dt>制作方法</dt><dd>合成制法</dd>") == 1
    assert html.count("<dt>用法</dt><dd>合成用法</dd>") == 1
    assert "气虚质：气虚质合成食养" in html
    assert "主要材料：气虚质食材10克" in html
    assert "diet-lifestyle/constitution-diet.md:2" in html
    assert "diet-lifestyle/example.md:7" not in html
    assert '<table class="diet-table"' not in html
    assert '<details class="controlled-diet-candidates"' not in html
    assert "本次未生成具体食疗建议" not in html


def test_controlled_v2_page_does_not_repeat_legacy_recipe_or_med(tmp_path):
    report = _generated_diet_report()
    report["diet_mode"] = "controlled-v2"
    daily = report["diet_advice"]["daily_foods"][0]
    daily["method"] = "合成制法"
    daily["usage"] = "合成用法"
    med = copy.deepcopy(daily)
    med["name"] = "气虚质：合成药膳"
    med["note"] = "合成药材边界"
    report["diet_advice"]["med_foods"] = [med]

    html, _ = _render_controlled_diet_page(tmp_path, report)

    assert html.count('class="diet-entry-card"') == 1
    assert html.count("<dt>制作方法</dt><dd>合成制法</dd>") == 1
    assert html.count("<dt>用法</dt><dd>合成用法</dd>") == 1
    assert "主要材料：气虚质食材10克" in html
    assert "气虚质：合成药膳" not in html
    assert "合成药材边界" not in html
    assert "diet-lifestyle/example.md" not in html
    assert '<table class="diet-table"' not in html
    assert "调理 · 日常膳食方案" not in html
    assert "调理 · 药膳方案（含药材）" not in html


@pytest.mark.parametrize("diet_mode", ["controlled-v1", "controlled-v2"])
def test_controlled_diet_status_page_candidate_only(tmp_path, diet_mode):
    report = _generated_diet_report()
    report["diet_mode"] = diet_mode
    report["diet_status"] = "candidate_only"
    report["diet_notice"] = "本次未生成具体食疗建议；候选资料仅供人工复核。"
    report["diet_advice"] = {"daily_foods": [], "med_foods": [], "avoid": []}

    html, _ = _render_controlled_diet_page(tmp_path, report, typed=False)

    assert "本次未生成具体食疗建议" not in html
    assert "本次未自动采用候选" in html
    assert "候选资料（未自动采用）" in html
    assert '<details class="controlled-diet-candidates"' in html
    assert ref()["excerpt"] not in html
    assert "项目边界：合成特殊人群、过敏及用药提示。" in html
    assert "diet-lifestyle/constitution-diet.md:2" in html
    assert '<table class="diet-table"' not in html


@pytest.mark.parametrize("diet_disabled", [False, True])
def test_controlled_diet_status_page_unavailable(tmp_path, diet_disabled):
    report = _generated_diet_report()
    report["diet_status"] = "unavailable"
    report["diet_notice"] = "食疗资料不可用，本次不显示具体食疗建议或候选。"
    report["diet_advice"] = {"daily_foods": [{
        "name": "模型虚构具体建议", "amount": "999克", "source": "伪造:1"}],
        "med_foods": [], "avoid": []}
    report["kb_status"] = "no_hits"
    report["kb_refs"] = [ref()] if diet_disabled else []

    html, _ = _render_controlled_diet_page(
        tmp_path, report, diet_disabled=diet_disabled)

    assert "食疗资料不可用，本次不显示具体食疗建议或候选" not in html
    assert "模型虚构具体建议" not in html
    assert '<table class="diet-table"' not in html
    assert '<details class="controlled-diet-candidates"' not in html
    assert ref()["excerpt"] not in html
    if diet_disabled:
        assert "缺少食疗知识库，饮食建议不可显示" in html
        assert "气虚质：气虚质合成食养" not in html
    else:
        assert "具体条目由系统按当前候选原文组装" in html
        assert "气虚质：气虚质合成食养" in html


def test_old_report_diet_json_preserved_while_page_uses_independent_view(tmp_path):
    import json

    report = _generated_diet_report()
    for key in ("diet_mode", "diet_status", "diet_notice"):
        report.pop(key)
    html, path = _render_controlled_diet_page(tmp_path, report)

    assert "气虚质：气虚质合成食养" in html
    assert "主要材料：气虚质食材10克" in html
    assert "diet-lifestyle/example.md:7" not in html
    assert '<table class="diet-table"' not in html
    assert '<details class="controlled-diet-candidates"' not in html
    assert 'class="diet-method-row"' not in html
    assert "具体食疗条目由系统按所选候选原文组装" not in html
    assert "本次未生成具体食疗建议" not in html
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["diagnosis"]["report"] == report
    assert "diet_mode" not in saved["diagnosis"]["report"]
    assert "controlled_diet_candidates" not in saved["diagnosis"]["report"]


def test_principle_shows_source_text_and_not_applicable_amount():
    text = ref()["excerpt"].replace("条目类型：日常食材", "条目类型：食养原则")
    text = text.replace("｜制作方法：合成制法｜用法：合成用法｜", "｜原则：合成原则｜")
    source = ref(text)
    result = assembled([candidate_id(source)], [source])
    item = result["diet_advice"]["daily_foods"][0]
    assert result["status"] == "generated"
    assert item["principle"] == "合成原则"
    assert item["amount"] == "不适用"
    assert item["method"] == "" and item["usage"] == ""

    changed = copy.deepcopy(result)
    changed["diet_advice"]["daily_foods"][0]["principle"] = "伪造原则"
    import records_store
    from report_store import _constitution_diet_output_error
    from test_constitution_report import _assessment
    rec = records_store.DailyRecord({
        "date": "2026-11-26", "observations": {},
        "constitution_assessment": _assessment("气虚质")})
    assert _constitution_diet_output_error(
        {"diet_mode": "controlled-v2", "diet_advice": changed["diet_advice"]},
        [source], rec)


def test_multiple_constitutions_show_scores_and_selected_schemes(tmp_path):
    from constitution_store import build_assessment
    from src.constitution_assessment import RULE_ENTRIES

    answers = {entry.entry_id: "1" for entry in RULE_ENTRIES}
    answers["GB46939-A1-01"] = "4"
    answers["GB46939-A1-02"] = "4"
    answers["GB46939-A2-01"] = "2"
    answers["GB46939-A2-02"] = "4"
    assessment = build_assessment(answers, "male", final=True)
    results = assessment["evaluation"]["results"]
    assert results["平和质"]["display_score"] == "75.00"
    assert results["平和质"]["result"] == "基本是"
    assert results["气虚质"]["display_score"] == "33.33"
    assert results["气虚质"]["result"] == "倾向是"

    html, _ = _render_controlled_diet_page(
        tmp_path, _generated_diet_report(), assessment=assessment)

    assert "体质评估与食养方案" not in html
    assert html.count('class="diet-group"') == 2
    assert "平和质：平和质合成食养" in html
    assert "75.00%" in html and "基本是" in html
    assert "气虚质：气虚质合成食养" in html
    assert "33.33%" in html and "倾向是" in html
    assert "气虚质：合成药膳" not in html


def _use_independent_principle(roots):
    from pathlib import Path
    path = Path(roots["diet"]) / "diet-lifestyle" / "constitution-diet.md"
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("食疗资料｜气虚质："):
            line = line.replace("条目类型：日常食材", "条目类型：食养原则")
            line = line.replace("｜制作方法：合成制法｜用法：合成用法｜",
                                "｜原则：合成原则｜")
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_independent_principle_uses_current_candidate(tmp_path):
    report = _generated_diet_report()
    report["diet_mode"] = "controlled-v2"
    report["kb_refs"] = [ref()]

    html, _ = _render_controlled_diet_page(
        tmp_path, report, configure_kb=_use_independent_principle)

    assert "<strong>食养原则：</strong>合成原则" in html
    assert "不适用" not in html
    assert "diet-lifestyle/example.md" not in html


def test_principle_appears_once_without_empty_table_columns(tmp_path):
    report = _generated_diet_report()
    report["diet_mode"] = "controlled-v2"

    html, _ = _render_controlled_diet_page(
        tmp_path, report, configure_kb=_use_independent_principle)

    assert html.count("<strong>食养原则：</strong>合成原则") == 1
    assert "资料未载明" not in html
    assert '<table class="diet-table"' not in html
    assert 'class="diet-entry-card"' not in html
