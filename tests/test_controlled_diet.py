import copy

from diet_control import build_candidate_inventory, candidate_id, describe_candidate


def ref(text=None, **changes):
    value = {
        "file": "diet-lifestyle/example.md", "line": 7,
        "excerpt": text or (
            "食疗资料｜气虚质：合成食养｜出处：合成来源｜"
            "条目类型：日常食材｜主要材料：合成食材 10 克｜"
            "性味：合成性味｜功效：合成功效｜项目边界：合成边界"),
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
                    "note": "合成边界", "constitution": "气虚质",
                    "source": "diet-lifestyle/example.md:7"}
    assert _diet_output_error({"diet_advice": result["diet_advice"]}, [source]) is None
    rec = records_store.DailyRecord({
        "date": "2026-11-26", "observations": {},
        "constitution_assessment": _assessment("气虚质")})
    assert _constitution_diet_output_error(
        {"diet_advice": result["diet_advice"]}, [source], rec) is None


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
    principle = ref(ref()["excerpt"].replace("条目类型：日常食材", "条目类型：食养原则"))
    result = assembled([candidate_id(principle)], [principle])
    assert result["diet_advice"]["daily_foods"][0]["name"] == "气虚质：合成食养"
    med = ref(ref()["excerpt"].replace("条目类型：日常食材", "条目类型：药食同源药材"))
    result = assembled([candidate_id(med)], [med])
    item = result["diet_advice"]["med_foods"][0]
    assert "此为药材，非日常食材" in item["note"]
    assert "合成边界" in item["note"]
    assert result["diet_advice"]["avoid"] == []


def _controlled_corpus(tmp_path, typed=True):
    from test_constitution_report import _corpus
    roots = _corpus(tmp_path)
    path = tmp_path / "diet/diet-lifestyle/constitution-diet.md"
    text = path.read_text(encoding="utf-8")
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


def test_model_only_selects_id_and_free_text_diet_is_ignored(tmp_path):
    import json
    import re
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        match = re.search(r"候选ID：([0-9a-f]{64})", prompt)
        assert match, prompt
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": [match.group(1)],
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
    assert report["diet_mode"] == "controlled-v1"
    assert report["diet_status"] == "generated"
    item = report["diet_advice"]["daily_foods"][0]
    assert item["name"] == "气虚质：气虚质合成食养"
    assert item["amount"] == "主要材料：气虚质食材10克"
    assert item["source"].startswith("diet-lifestyle/")
    assert "模型虚构食材" not in json.dumps(saved, ensure_ascii=False)
    assert report["diet_advice"]["avoid"] == []


def test_invalid_duplicate_selection_degrades_without_second_call(tmp_path):
    import json
    import re
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path)
    daily, path = _controlled_record(tmp_path)
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        selected = re.search(r"候选ID：([0-9a-f]{64})", prompt).group(1)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": [selected, selected],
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
    assert report["diet_status"] == "candidate_only"
    assert report["diet_advice"] == {"daily_foods": [], "med_foods": [], "avoid": []}
    assert len(prompts) == 1


def test_untyped_candidate_is_candidate_only_not_generated(tmp_path):
    import json
    import re
    import llm_client
    from report_store import generate_and_store_report
    roots = _controlled_corpus(tmp_path, typed=False)
    daily, path = _controlled_record(tmp_path)
    prompts = []

    def fake_chat(prompt, *args, **kwargs):
        prompts.append(prompt)
        selected = re.search(r"候选ID：([0-9a-f]{64})", prompt).group(1)
        return json.dumps({"structured": {
            "three_views": {}, "four_patterns": {}, "six_diseases": "",
            "core_pathomechanism": "", "lifestyle": {},
            "diet_candidate_ids": [selected],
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
    assert report["diet_status"] == "candidate_only"
    assert report["diet_advice"] == {"daily_foods": [], "med_foods": [], "avoid": []}
    assert len(prompts) == 1


def test_missing_diet_library_still_rejects_model_diet_and_ids(tmp_path):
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
    assert result["ok"] is False
    assert path.read_bytes() == before
    assert len(prompts) == 1


def test_controlled_diet_generator_version():
    from src.derived import DERIVED_GENERATOR_VERSION
    assert DERIVED_GENERATOR_VERSION == "2026-11-26.controlled-diet.1"
