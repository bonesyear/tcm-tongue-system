import os
import shutil

import pytest

import kb_evidence
from diet_control import assemble_automatic_diet, build_candidate_inventory
from diet_view import build_diet_view
from kb_evidence import _kb_references, retrieve_record_evidence
from report_store import build_report_input
from src.record import DailyRecord
from test_constitution_report import _assessment, _corpus as _diet_corpus
from test_controlled_diet import ref
from test_independent_diet_view import _categories
from test_kb_unified import _REPORT_ANCHORS, _corpus, _generate_report, _record


def test_report_evidence_exact_golden_and_input_order(tmp_path):
    composite, roots = _corpus(tmp_path)
    rec = _record()
    shared_roots = {category: str(composite) for category in roots}
    expected = [
        {"file": "formulas/formula-system.md", "line": 6,
         "excerpt": "煎服法与温覆的合成提示行。", "term": "煎服",
         "domain": "formula_pattern", "category": "formula"},
        {"file": "formulas/formula-system.md", "line": 1,
         "excerpt": "# 合成方剂索引", "term": "方剂",
         "domain": "formula_pattern", "category": "formula"},
    ]
    assert retrieve_record_evidence(rec, roots, cache_root=tmp_path / "cache") == expected
    assert retrieve_record_evidence(
        rec, shared_roots, cache_root=tmp_path / "shared-cache") == expected
    assert [len(ref["excerpt"]) for ref in expected] == [13, 8]
    assert sum(len(ref["excerpt"]) for ref in expected) == 21
    prompt = build_report_input(rec, expected)
    assert [prompt.index(ref["excerpt"]) for ref in expected] == sorted(
        prompt.index(ref["excerpt"]) for ref in expected)
    assert "diet-lifestyle/" not in prompt


def test_default_report_uses_public_facade_without_changing_anchor_order(
        tmp_path, monkeypatch):
    _, roots = _corpus(tmp_path)
    seen = {}

    def capture(rec, kb_roots, *, purpose="report", cache_root=None,
                eligible_constitutions=None):
        seen.update(rec=rec, roots=kb_roots, purpose=purpose, cache_root=cache_root,
                    eligible=eligible_constitutions)
        return []

    monkeypatch.setattr(kb_evidence, "retrieve_record_evidence", capture)
    monkeypatch.setattr(kb_evidence, "_kb_references_unified",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("默认报告不得绕过公开门面")))
    report = _generate_report(tmp_path, monkeypatch, roots)
    assert report["diet_external"] is True
    assert "diet_advice" not in report
    assert seen["rec"].date == "2026-06-25"
    assert seen["roots"] == roots
    assert seen["purpose"] == "report"
    assert seen["cache_root"] is None
    assert seen["eligible"] is None


def test_report_filters_diet_only_after_global_budget(tmp_path, monkeypatch):
    _, roots = _corpus(tmp_path)
    seen = {}

    def capture(rec, kb_roots, anchor_terms=None, cache_root=None):
        seen.update(roots=kb_roots, anchors=anchor_terms, cache_root=cache_root)
        return [
            {"file": "diet-lifestyle/diet-therapy.md", "line": 4,
             "excerpt": "食疗与下利的合成测试行。", "term": "下利",
             "category": "diet", "domain": "diet"},
            {"file": "formulas/formula-system.md", "line": 6,
             "excerpt": "煎服法与温覆的合成提示行。", "term": "煎服",
             "category": "formula", "domain": "formula_pattern"},
        ]

    monkeypatch.setattr(kb_evidence, "_kb_references_unified", capture)
    refs = retrieve_record_evidence(_record(), roots, cache_root="synthetic-cache")
    assert seen == {
        "roots": roots,
        "anchors": ["GB/T 46939—2025", "煎服", "温覆", "方证", "方剂"],
        "cache_root": "synthetic-cache",
    }
    assert [(ref["file"], ref["line"]) for ref in refs] == [
        ("formulas/formula-system.md", 6)]


def test_diet_evidence_exact_golden_preserves_eligible_order(tmp_path):
    roots = _diet_corpus(tmp_path)
    composite = tmp_path / "composite"
    rec = DailyRecord({"date": "2026-12-21", "observations": {},
                       "constitution_assessment": _assessment(("气虚质", "阳虚质"))})
    expected = [
        {"file": "diet-lifestyle/constitution-diet.md", "line": line,
         "excerpt": (
             f"食疗资料｜{name}：{name}合成食养｜出处：合成资料｜条目类型：日常食材｜"
             f"主要材料：{name}食材10克｜制作方法：合成制法｜用法：合成用法｜"
             "项目边界：合成特殊人群、过敏及用药提示。"),
         "term": f"食疗资料｜{name}：", "domain": "diet", "category": "diet"}
        for line, name in enumerate(("气虚质", "阳虚质"), 2)
    ]
    for kb_roots in (roots, {category: str(composite) for category in roots}):
        assert retrieve_record_evidence(
            rec, kb_roots, purpose="diet", cache_root=tmp_path / "cache",
            eligible_constitutions=["气虚质", "阳虚质"]) == expected


@pytest.mark.parametrize("eligible", [None, [], (), "气虚质", {"气虚质"}, [""], [42]])
def test_diet_evidence_requires_nonempty_ordered_string_constitutions(eligible):
    with pytest.raises(ValueError, match="eligible_constitutions"):
        retrieve_record_evidence(_record(), {}, purpose="diet",
                                 eligible_constitutions=eligible)


def test_default_diet_view_uses_public_facade_with_ordered_constitutions(monkeypatch):
    rec = DailyRecord({"date": "2026-12-21", "observations": {},
                       "constitution_assessment": _assessment("气虚质")})
    seen = {}

    def capture(record, kb_roots, *, purpose="report", cache_root=None,
                eligible_constitutions=None):
        seen.update(rec=record, roots=kb_roots, purpose=purpose, cache_root=cache_root,
                    eligible=eligible_constitutions)
        return [ref()]

    monkeypatch.setattr(kb_evidence, "retrieve_record_evidence", capture)
    monkeypatch.setattr(kb_evidence, "_kb_references_unified",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("默认饮食视图不得绕过公开门面")))
    result = build_diet_view(rec, _categories(), "synthetic-cache")
    assert result["status"] == "ready"
    assert [item["name"] for item in result["groups"][0]["daily_foods"]] == [
        "气虚质：合成食养"]
    assert seen == {"rec": rec, "roots": {category: "synthetic-root"
                                         for category in ("constitution", "diet", "formula")},
                    "purpose": "diet", "cache_root": "synthetic-cache",
                    "eligible": ["气虚质"]}


def _categorize_legacy_refs(refs):
    from src.retrieval.kb_status import kb_domain_for_path
    directories = {"diagnostics/": "constitution", "diet-lifestyle/": "diet",
                   "formulas/": "formula"}
    result = []
    for original in refs:
        ref = dict(original)
        category = next((owner for prefix, owner in directories.items()
                         if ref["file"].startswith(prefix)), "composite")
        domain = kb_domain_for_path(ref["file"], category)
        if category == "diet" or domain == "diet":
            continue
        ref["category"] = category
        if domain:
            ref["domain"] = domain
        result.append(ref)
    return result


def _legacy_report(rec, root, active):
    anchors = [term for category in active
               for term in kb_evidence.REPORT_ANCHOR_TERMS.get(category, [])]
    return _categorize_legacy_refs(_kb_references(
        rec, kb_root=str(root), anchor_terms=anchors))


@pytest.mark.parametrize("active", [
    (), ("constitution",), ("diet",), ("formula",),
    ("constitution", "diet"), ("constitution", "formula"), ("diet", "formula"),
])
def test_report_split_shared_and_scoped_composite_matrix(tmp_path, active):
    composite, roots = _corpus(tmp_path)
    scoped = tmp_path / "scoped"
    shutil.copytree(composite, scoped)
    for category, directory in (("constitution", "diagnostics"),
                                ("diet", "diet-lifestyle"), ("formula", "formulas")):
        if category not in active:
            shutil.rmtree(scoped / directory)
    rec = _record()
    expected = _legacy_report(rec, scoped, active)
    split = {category: roots[category] for category in active}
    shared = {category: str(composite) for category in active}
    statuses = {category: "retrieved" if category in active else "unconfigured"
                for category in roots}
    for kb_roots in (split, shared):
        actual = retrieve_record_evidence(rec, kb_roots, cache_root=tmp_path / "cache")
        assert actual == expected
        assert build_report_input(rec, actual, kb_status=statuses) == build_report_input(
            rec, expected, kb_status=statuses)
        assert all(ref["category"] in (*active, "composite") for ref in actual)
        assert all(len(ref["excerpt"]) <= 1200 for ref in actual)
        assert sum(len(ref["excerpt"]) for ref in actual) <= 12000


def test_report_mixed_shared_and_dedicated_roots_match_merged_source(tmp_path):
    composite, roots = _corpus(tmp_path)
    (composite / "formulas" / "formula-system.md").write_text(
        "共享根中已停用的方剂候选 煎服 方剂\n", encoding="utf-8")
    (composite / "notes").mkdir()
    (composite / "notes" / "generic.md").write_text(
        "综合通用方剂候选\n", encoding="utf-8")
    merged = tmp_path / "merged"
    shutil.copytree(composite, merged)
    shutil.rmtree(merged / "formulas")
    shutil.copytree(tmp_path / "formula" / "formulas", merged / "formulas")
    active = {"constitution": str(composite), "diet": str(composite),
              "formula": roots["formula"]}
    expected = _legacy_report(_record(), merged, active)
    actual = retrieve_record_evidence(_record(), active, cache_root=tmp_path / "cache")
    assert actual == expected
    assert "已停用" not in build_report_input(_record(), actual)
    generic = [ref for ref in actual if ref["file"] == "notes/generic.md"]
    assert [(ref["category"], ref.get("domain")) for ref in generic] == [
        ("composite", None)]


def test_public_evidence_follows_category_disable_and_restore(tmp_path):
    from src.retrieval import inspect_kb_categories, kb_category_root
    composite, roots = _corpus(tmp_path)
    rec = _record()
    config = {"TCM_KB_ALLOW_EXTERNAL_KB": "1", "TCM_KB_ROOT": str(composite),
              "TCM_KB_DIET_ROOT": roots["diet"]}

    def current():
        states = inspect_kb_categories(config)
        active = {category: info["root"] for category, info in states.items()
                  if info["status"] == "ready"}
        assert active == {category: kb_category_root(category, config)
                          for category in roots if kb_category_root(category, config)}
        return retrieve_record_evidence(rec, active, cache_root=tmp_path / "cache")

    baseline = current()
    assert baseline and {ref["category"] for ref in baseline} == {"formula"}
    config["TCM_KB_FORMULA_DISABLED"] = "1"
    assert current() == []
    config["TCM_KB_FORMULA_DISABLED"] = ""
    assert current() == baseline
    config["TCM_KB_COMPOSITE_DISABLED"] = "1"
    assert current() == []
    config["TCM_KB_CATEGORIES_DISABLED"] = "1"
    assert current() == []
    config["TCM_KB_COMPOSITE_DISABLED"] = ""
    config["TCM_KB_CATEGORIES_DISABLED"] = ""
    assert current() == baseline


def test_public_generic_custom_and_lowercase_files_keep_provenance(tmp_path):
    composite, roots = _corpus(tmp_path)
    (composite / "notes").mkdir()
    (composite / "notes" / "generic.md").write_text(
        "综合通用方剂候选", encoding="utf-8")
    shared = {category: str(composite) for category in roots}
    generic = retrieve_record_evidence(_record(), shared)
    match = next(ref for ref in generic if ref["file"] == "notes/generic.md")
    assert match == {"file": "notes/generic.md", "line": 1,
                     "excerpt": "综合通用方剂候选", "term": "方剂",
                     "category": "composite"}
    assert "综合知识库通用候选参考" in build_report_input(
        _record(), [match], kb_status={category: "retrieved" for category in roots})

    custom = tmp_path / "custom-formula"
    (custom / "other").mkdir(parents=True)
    (custom / "other" / "custom.md").write_text("专用目录方剂候选", encoding="utf-8")
    assert retrieve_record_evidence(_record(), {"formula": str(custom)}) == [{
        "file": "other/custom.md", "line": 1, "excerpt": "专用目录方剂候选",
        "term": "方剂", "category": "formula", "domain": "formula_pattern"}]

    lower_composite, lower_roots = _corpus(tmp_path / "lowercase")
    for root in (lower_composite, tmp_path / "lowercase" / "formula"):
        (root / "readme.md").write_text("小写方剂说明", encoding="utf-8")
    split_refs = retrieve_record_evidence(_record(), lower_roots)
    shared_refs = retrieve_record_evidence(_record(), {
        category: str(lower_composite) for category in lower_roots})
    assert [(ref["file"], ref["line"], ref["excerpt"], ref["term"])
            for ref in split_refs] == [
        (ref["file"], ref["line"], ref["excerpt"], ref["term"])
        for ref in shared_refs]
    assert next(ref for ref in split_refs if ref["file"] == "readme.md")["category"] == \
        "formula"
    assert next(ref for ref in shared_refs if ref["file"] == "readme.md")["category"] == \
        "composite"


def test_public_identical_duplicate_and_conflicts(tmp_path):
    composite, roots = _corpus(tmp_path)
    for root in (composite, tmp_path / "constitution", tmp_path / "formula"):
        target = root / "diagnostics" / "duplicate.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("同路径同内容方剂", encoding="utf-8")
    shared = {category: str(composite) for category in roots}
    assert retrieve_record_evidence(_record(), roots) == retrieve_record_evidence(
        _record(), shared)
    (tmp_path / "formula" / "diagnostics" / "duplicate.md").write_text(
        "同路径不同内容方剂", encoding="utf-8")
    with pytest.raises(ValueError, match="重复且内容冲突"):
        retrieve_record_evidence(_record(), roots)


@pytest.mark.parametrize("directory_first", [True, False])
def test_public_file_directory_conflicts_are_diagnostic(tmp_path, directory_first):
    _, roots = _corpus(tmp_path)
    first = tmp_path / "constitution" / "diagnostics" / "conflict.md"
    second = tmp_path / "formula" / "diagnostics" / "conflict.md"
    directory, file = (first, second) if directory_first else (second, first)
    directory.mkdir(parents=True)
    (directory / "nested.md").write_text("目录内容", encoding="utf-8")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("文件内容", encoding="utf-8")
    with pytest.raises(ValueError, match="路径类型冲突"):
        retrieve_record_evidence(_record(), roots)


def test_public_shared_unknown_layout_requires_all_categories(tmp_path):
    composite, _ = _corpus(tmp_path)
    (composite / "notes").mkdir()
    (composite / "notes" / "custom.md").write_text("未知布局方剂", encoding="utf-8")
    with pytest.raises(ValueError, match="无法确定类别"):
        retrieve_record_evidence(_record(), {
            "constitution": str(composite), "diet": str(composite)})


def test_public_aliases_special_terms_and_same_stat_content_change(tmp_path):
    composite, roots = _corpus(tmp_path)
    for root in (composite, tmp_path / "formula"):
        with (root / "synonym_map.yaml").open("a", encoding="utf-8") as handle:
            handle.write("\n煎服:\n  - (特殊词)\n")
        (root / "formulas" / "alias.md").write_text("(特殊词)", encoding="utf-8")
        (root / "formulas" / "version.md").write_text("温覆版本甲", encoding="utf-8")
    cache = tmp_path / "cache"
    split_first = retrieve_record_evidence(_record(), roots, cache_root=cache / "split")
    shared_first = retrieve_record_evidence(
        _record(), {category: str(composite) for category in roots},
        cache_root=cache / "shared")
    assert split_first == shared_first
    assert any(ref["excerpt"] == "(特殊词)" and ref["term"] == "煎服"
               for ref in split_first)

    for root in (composite, tmp_path / "formula"):
        source = root / "formulas" / "version.md"
        stat = source.stat()
        source.write_text("温覆版本乙", encoding="utf-8")
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    split_second = retrieve_record_evidence(_record(), roots, cache_root=cache / "split")
    assert next(ref for ref in split_first if ref["file"] == "formulas/version.md"
                )["excerpt"].endswith("甲")
    assert next(ref for ref in split_second if ref["file"] == "formulas/version.md"
                )["excerpt"].endswith("乙")


def test_diet_global_budget_uneven_groups_and_assembly_match_across_roots(tmp_path):
    roots = _diet_corpus(tmp_path)
    composite = tmp_path / "composite"
    entries = []
    for name, count in (("气虚质", 1), ("阳虚质", 3)):
        for index in range(count):
            entries.append(ref()["excerpt"].replace(
                "气虚质：合成食养", f"{name}：合成食养{index}"))
    body = "\n".join(entries) + "\n"
    for root in (composite, tmp_path / "diet"):
        (root / "diet-lifestyle" / "constitution-diet.md").write_text(
            body, encoding="utf-8")
        (root / "diet-lifestyle" / "nhc-synthetic.md").write_text(
            ref()["excerpt"].replace("气虚质：合成食养", "气虚质：疾病指南排除"),
            encoding="utf-8")
    rec = DailyRecord({"date": "2026-12-21", "observations": {},
                       "constitution_assessment": _assessment(("气虚质", "阳虚质"))})
    layouts = [roots, {category: str(composite) for category in roots}]
    all_refs = [retrieve_record_evidence(
        rec, kb_roots, purpose="diet", cache_root=tmp_path / f"cache-{index}",
        eligible_constitutions=["气虚质", "阳虚质"])
        for index, kb_roots in enumerate(layouts)]
    assert all_refs[0] == all_refs[1]
    assert len(all_refs[0]) == 3
    assert [ref["term"] for ref in all_refs[0]] == [
        "食疗资料｜气虚质：", "食疗资料｜阳虚质：", "食疗资料｜阳虚质："]
    assert all(ref["domain"] == "diet" and not ref["file"].startswith(
        "diet-lifestyle/nhc-") for ref in all_refs[0])
    inventories = [build_candidate_inventory(refs) for refs in all_refs]
    assert inventories[0] == inventories[1]
    assert assemble_automatic_diet(inventories[0], {"气虚质", "阳虚质"}) == \
        assemble_automatic_diet(inventories[1], {"气虚质", "阳虚质"})

    views = []
    for index, kb_roots in enumerate(layouts):
        categories = {category: {"status": "ready", "root": root}
                      for category, root in kb_roots.items()}
        views.append(build_diet_view(rec, categories, tmp_path / f"view-cache-{index}"))
    assert views[0] == views[1]
    assert views[0]["status"] == "ready"
    assert [group["constitution"] for group in views[0]["groups"]] == ["气虚质", "阳虚质"]
    assert [[item["name"] for item in group["daily_foods"]]
            for group in views[0]["groups"]] == [
                ["气虚质：合成食养0"], ["阳虚质：合成食养0", "阳虚质：合成食养1"]]


def test_explicit_legacy_injections_keep_exact_old_parameters(tmp_path, monkeypatch):
    _, roots = _corpus(tmp_path)
    report_calls = []

    def report_injection(rec, kb_root=None, anchor_terms=None, category=None):
        report_calls.append((kb_root, anchor_terms, category))
        return []

    monkeypatch.setattr(kb_evidence, "retrieve_record_evidence",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("旧报告注入不得走新门面")))
    _generate_report(tmp_path, monkeypatch, roots, report_injection)
    assert report_calls == [
        (roots[category], kb_evidence.REPORT_ANCHOR_TERMS[category], category)
        for category in ("constitution", "formula")]

    rec = DailyRecord({"date": "2026-12-21", "observations": {},
                       "constitution_assessment": _assessment("气虚质")})
    diet_calls = []

    def diet_injection(record, active_roots, **kwargs):
        diet_calls.append((record, active_roots, kwargs))
        return [ref()]

    result = build_diet_view(rec, _categories(), "synthetic-cache", diet_injection)
    assert result["status"] == "ready"
    assert diet_calls == [(rec, {category: "synthetic-root"
                                for category in ("constitution", "diet", "formula")}, {
        "anchor_terms": ["食疗资料｜气虚质："], "cache_root": "synthetic-cache",
        "domain": "diet", "max_hits": 2})]


def test_public_empty_invalid_no_hits_and_errors_do_not_return_partial(
        tmp_path, monkeypatch, capsys):
    rec = DailyRecord({"date": "2026-12-21", "observations": {},
                       "constitution_assessment": _assessment("气虚质")})
    assert retrieve_record_evidence(rec, {}) == []
    assert retrieve_record_evidence(rec, {}, purpose="diet",
                                    eligible_constitutions=["气虚质"]) == []
    for purpose in (None, "", "REPORT", 42):
        with pytest.raises(ValueError, match="purpose"):
            retrieve_record_evidence(rec, {}, purpose=purpose)

    monkeypatch.setattr(kb_evidence, "_kb_references_unified",
                        lambda *args, **kwargs: [ref()])
    assert retrieve_record_evidence(rec, {"diet": "synthetic"}) == []

    def broken(*args, **kwargs):
        raise RuntimeError("合成检索错误")
    monkeypatch.setattr(kb_evidence, "_kb_references_unified", broken)
    with pytest.raises(RuntimeError, match="合成检索错误"):
        retrieve_record_evidence(rec, {"diet": "synthetic"}, purpose="diet",
                                 eligible_constitutions=["气虚质"])
    result = build_diet_view(rec, _categories(), tmp_path / "cache")
    assert result == {"status": "error",
                      "notice": "食疗资料检索或组装失败，本次不显示具体饮食建议",
                      "groups": [], "candidates": []}
    assert "食疗视图生成失败" in capsys.readouterr().err
