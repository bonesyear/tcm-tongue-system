"""记录报告与独立饮食视图的候选证据检索；不写健康记录。"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
from typing import Literal, NotRequired, TypedDict

from src.dimensions import DIMENSIONS
from src.retrieval.kb_status import kb_domain_for_path
import records_store

MAX_KB_EXCERPT_CHARS = 1200
MAX_KB_TOTAL_CHARS = 12000
REPORT_ANCHOR_TERMS = {
    "constitution": ["GB/T 46939—2025"],
    "formula": ["煎服", "温覆", "方证", "方剂"],
}


class EvidenceRef(TypedDict):
    file: str
    line: int
    excerpt: str
    term: str
    category: Literal["constitution", "diet", "formula", "composite"]
    domain: NotRequired[str]


def _add_domain(ref, category=None):
    domain = kb_domain_for_path(ref["file"], category)
    if domain:
        ref["domain"] = domain


def _kb_references(rec, kb_root=None, max_hits: int = 10,
                   anchor_terms=None, category=None, syn_map=None, domain=None,
                   owner_by_file=None) -> list:
    """按当日证候和类别锚词检索候选条文；可显式限定资料领域。"""
    from src.scoring import score_indicators
    from src.textnorm import display_text
    if anchor_terms is None:
        anchor_terms = ["忌口", "适宜", "食疗", "煎服", "温覆"]
    evidence_terms = []
    for dim in DIMENSIONS:
        obs = rec.get_observation(dim)
        if not dim.is_covered(obs) or records_store._is_declared_normal(obs):
            continue
        for ind, v in score_indicators(dim, obs).items():
            if v >= 4 and obs.get(ind):
                evidence_terms.append(obs[ind])
    for k in rec.get_triggered_danger_flags():
        evidence_terms.append(records_store.DANGER_FLAGS.get(k, {}).get("name", k))

    from src.retrieval import retrieve
    hits = {}
    total_chars = 0

    def collect(terms, limit):
        nonlocal total_chars
        for term in terms:
            if len(hits) >= limit or total_chars >= MAX_KB_TOTAL_CHARS:
                return
            r = retrieve(term, context_lines=1, kb_root=kb_root, syn_map=syn_map)
            added = 0
            for h in r.get("results", []):
                relative = h["file"].replace("\\", "/")
                owner = owner_by_file.get(relative) if owner_by_file is not None else category
                if domain is not None and kb_domain_for_path(relative, owner) != domain:
                    continue
                if len(hits) >= limit or added >= 2 \
                        or total_chars >= MAX_KB_TOTAL_CHARS:
                    break
                fkey = (relative, h["line"])
                if fkey in hits:
                    continue
                excerpt = display_text(h["content"], MAX_KB_EXCERPT_CHARS)
                if not excerpt:
                    continue
                excerpt = excerpt[:MAX_KB_TOTAL_CHARS - total_chars]
                hits[fkey] = {"file": display_text(fkey[0], 240), "line": h["line"],
                              "excerpt": excerpt, "term": display_text(term, 128)}
                if category:
                    hits[fkey]["category"] = category
                _add_domain(hits[fkey], owner)
                total_chars += len(excerpt)
                added += 1

    collect(evidence_terms, max_hits // 2)
    collect(anchor_terms, max_hits)
    return list(hits.values())[:max_hits]


def _kb_references_unified(rec, kb_roots: dict, anchor_terms=None,
                           cache_root=None, domain=None, max_hits=None) -> list:
    """按当前可用类别形成统一检索视图，保留全局候选预算与类别溯源。"""
    from src.retrieval import KB_CATEGORY_DEFS
    from src.retrieval.kb_paths import resolve_kb_root
    from kb_view import category_for_shared_file, unified_view

    active = {category: resolve_kb_root(kb_roots.get(category))
              for category in KB_CATEGORY_DEFS if kb_roots.get(category)}
    if not active:
        return []
    options = {} if domain is None else {"domain": domain}
    if max_hits is not None:
        options["max_hits"] = max_hits
    distinct_roots = list(dict.fromkeys(active.values()))
    if len(active) == len(KB_CATEGORY_DEFS) and len(distinct_roots) == 1:
        root = distinct_roots[0]
        refs = _kb_references(rec, kb_root=root, anchor_terms=anchor_terms, **options)
        for ref in refs:
            ref["category"] = category_for_shared_file(ref["file"], active)
            _add_domain(ref, ref["category"])
        return refs

    with unified_view(active, cache_root=cache_root) as (view, owners, merged_map):
        if domain is not None:
            options["owner_by_file"] = owners
        refs = _kb_references(rec, kb_root=view, anchor_terms=anchor_terms,
                              syn_map=merged_map, **options)
        for ref in refs:
            category = owners.get(ref["file"])
            if category is None:
                raise ValueError(f"统一知识库候选缺少类别溯源: {ref['file']}")
            ref["category"] = category
            _add_domain(ref, category)
        return refs


def retrieve_record_evidence(
        rec: records_store.DailyRecord,
        kb_roots: Mapping[str, str | os.PathLike[str] | None], *,
        purpose: Literal["report", "diet"] = "report",
        cache_root: str | os.PathLike[str] | None = None,
        eligible_constitutions: Sequence[str] | None = None) -> list[EvidenceRef]:
    """为记录报告或独立饮食视图装配检索参数，候选仍是普通字典。"""
    from src.retrieval import KB_CATEGORY_DEFS
    if purpose == "diet":
        if (not isinstance(eligible_constitutions, Sequence)
                or isinstance(eligible_constitutions, (str, bytes))
                or not eligible_constitutions
                or not all(isinstance(name, str) and name
                           for name in eligible_constitutions)):
            raise ValueError("purpose=diet 需要非空、有序的 eligible_constitutions 字符串序列")
        return _kb_references_unified(
            rec, kb_roots,
            anchor_terms=[f"食疗资料｜{name}：" for name in eligible_constitutions],
            cache_root=cache_root, domain="diet",
            max_hits=2 * len(eligible_constitutions))
    if purpose != "report":
        raise ValueError("purpose 必须是 report 或 diet")
    anchors = [term for category in KB_CATEGORY_DEFS
               for term in REPORT_ANCHOR_TERMS.get(category, [])
               if kb_roots.get(category)]
    refs = _kb_references_unified(rec, kb_roots, anchor_terms=anchors,
                                  cache_root=cache_root)
    return [ref for ref in refs
            if ref.get("category") != "diet" and ref.get("domain") != "diet"]
