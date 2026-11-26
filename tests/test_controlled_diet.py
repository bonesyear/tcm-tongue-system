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
