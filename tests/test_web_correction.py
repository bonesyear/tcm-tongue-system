"""web 层切片 3 测试：修正流（校验拦截 / 形状感知写回 / 备份 / 打标 / 重评分）。"""
import json
import os
import sys

import pytest

pytest.importorskip("flask")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "web"))

from app import create_app  # noqa: E402

FIXTURE = os.path.join(_ROOT, "tests", "fixtures", "2026-06-25_analysis.json")


@pytest.fixture
def data_root(tmp_path):
    d = tmp_path / "data"
    (d / "records" / "daily").mkdir(parents=True)
    return str(d)


@pytest.fixture
def client(tmp_path, data_root, monkeypatch):
    for k in ("VISION_API_KEY", "WEB_ADMIN_TOKEN", "WEB_HOST"):
        monkeypatch.delenv(k, raising=False)
    app = create_app(env_file=str(tmp_path / ".env"), data_root=data_root)
    app.config["TESTING"] = True
    c = app.test_client()
    c.post("/welcome", headers={"Origin": "http://localhost"})
    c.post("/demo")  # 载入合成示例记录 2026-06-25
    return c


def _read_raw(data_root, date="2026-06-25"):
    with open(os.path.join(data_root, "records", "daily",
                           f"{date}_analysis.json"), encoding="utf-8") as f:
        return json.load(f)


def test_correction_full_flow(client, data_root):
    """改齿痕 轻度→重度：写回形状 B 正确路径、备份落盘、打标、重评分。"""
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "tooth_marks", "value": "重度"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["field_score"] == 10          # 重度=10（评分词表真实输出）
    # 总分 = 原总分 − 舌诊旧分 + 舌诊新分（sparse 均值口径，不手算硬编码）
    assert data["summary"]["total"] == pytest.approx(
        28.0 - 7.0 + data["dim_score"], abs=0.05)

    raw = _read_raw(data_root)
    # 形状感知：fixture 是形状 B → observations.tongue.body.tooth_marks
    assert raw["observations"]["tongue"]["body"]["tooth_marks"] == "重度"
    assert raw["manually_corrected"] is True
    assert raw.get("corrected_at")

    backup_dir = os.path.join(data_root, "records", "_backup")
    backups = [name for name in os.listdir(backup_dir) if name.endswith(".bak")]
    assert len(backups) == 2  # 当前代 pristine + 本次 correction
    # 修正用备份里是修正前的旧值
    correction = next(name for name in backups if ".correction." in name)
    with open(os.path.join(backup_dir, correction), encoding="utf-8") as f:
        assert json.load(f)["observations"]["tongue"]["body"]["tooth_marks"] == "轻度"

    # 详情页出现「含人工修正」与新分数
    html = client.get("/record/2026-06-25").get_data(as_text=True)
    assert "含人工修正" in html
    assert "重度" in html


def test_correction_unknown_indicator_rejected(client):
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "nonsense", "value": "x"})
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_correction_unknown_date(client):
    resp = client.post("/record/2026-01-01/field", json={
        "dim": "tongue", "indicator": "tooth_marks", "value": "重度"})
    assert resp.status_code == 400
    assert "无记录" in resp.get_json()["errors"][0]


def test_correction_lan_readonly(client):
    resp = client.post("/record/2026-06-25/field",
                       json={"dim": "tongue", "indicator": "tooth_marks",
                             "value": "重度"},
                       environ_overrides={"REMOTE_ADDR": "192.168.3.20"})
    assert resp.status_code == 403


def test_correction_warning_does_not_block(client, data_root):
    """封闭词表内的修正不被其他 ⚠️ 级问题拦截。"""
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "tooth_marks",
        "value": "轻度"})
    assert resp.status_code == 200
    raw = _read_raw(data_root)
    assert raw["observations"]["tongue"]["body"]["tooth_marks"] == "轻度"


# ---------------- 修正选项化（封闭词表按钮直选） ----------------

def test_detail_exposes_scored_options(client, data_root):
    """评分词表 key 直接作为修正选项下发（body_color 含 0 分基线，无兜底词）。"""
    import records_store
    html = client.get("/record/2026-06-25").get_data(as_text=True)
    assert "data-opts" in html  # tojson 转义非 ASCII，选项内容走视图模型断言
    rec = records_store.load_record(
        os.path.join(data_root, "records", "daily"), "2026-06-25")
    detail = records_store.record_detail(rec)
    tongue = next(d for d in detail["dims"] if d["key"] == "tongue")
    fields = {f["ind"]: f for g in tongue["groups"] for f in g["fields"]}
    # 舌色并五档（OPTION_OVERRIDES）：修正选项收敛，旧词不出现在选项里
    assert fields["body_color"]["opts"] == ["淡红", "淡白", "红", "红绛", "紫暗"]
    # 点刺：评分层退出，但留存词表复活为参考项选项
    assert fields["prickles"]["opts"] == ["无", "少量", "点刺", "芒刺"]


def test_detail_normal_option_when_map_has_no_zero(client, data_root):
    """词表无 0 分基线词的字段（如面色）补「未见异常」选项。"""
    import records_store
    rec = records_store.load_record(
        os.path.join(data_root, "records", "daily"), "2026-06-25")
    detail = records_store.record_detail(rec)
    face = next(d for d in detail["dims"] if d["key"] == "head_face")
    face_color = next(f for g in face["groups"] for f in g["fields"]
                      if f["ind"] == "face_color")
    assert face_color["opts"][0] == records_store.NORMAL_OPTION


def test_option_value_scores_directly(client):
    """词表 key 作为值提交：选中即得分，无静默归零。"""
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "body_color", "value": "紫暗"})
    assert resp.status_code == 200
    assert resp.get_json()["field_score"] == 9


def test_eye_jaundice_correction_uses_one_canonical_score(client):
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "eye", "indicator": "jaundice", "value": "黄染明显"})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["field_score"] == 8
    assert resp.get_json()["dim_score"] == 10  # 原红血丝 3 分仍保留，非舌维度封顶 10
    html = client.get("/record/2026-06-25").get_data(as_text=True)
    assert "黄染明显" in html and "巩膜黄染" in html


def test_normal_option_scores_zero_and_passes(client, data_root):
    """「未见异常」提交：validator 豁免区措辞，0 分且不触发 ❌ 拦截。"""
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "head_face", "indicator": "face_color", "value": "未见异常"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["field_score"] == 0


def test_glossary_shipped_with_options(client, data_root):
    """术语白话注解随选项下发：舌体动态的「强硬」「痿软」带悬浮注解。"""
    import records_store
    rec = records_store.load_record(
        os.path.join(data_root, "records", "daily"), "2026-06-25")
    detail = records_store.record_detail(rec)
    tongue = next(d for d in detail["dims"] if d["key"] == "tongue")
    fields = {f["ind"]: f for g in tongue["groups"] for f in g["fields"]}
    assert "中风" in fields["body_dynamics"]["gloss"]["强硬"]
    assert "痿软" in fields["body_dynamics"]["gloss"]
    # 全量覆盖：常用词也有简注（2026-10-16 统一注解口径）
    assert fields["prickles"]["gloss"]["无"] == "没有该项表现"
    html = client.get("/record/2026-06-25").get_data(as_text=True)
    assert "data-gloss" in html


def test_glossary_covers_every_option_term():
    """所有修正选项词（评分词表 + 人工词表 + 兜底正常项）都必须有注解。"""
    import records_store
    from src.scoring import DIMENSION_RULES
    terms = {records_store.NORMAL_OPTION}
    for inds in DIMENSION_RULES.values():
        for rules in inds.values():
            terms.update(rules.keys())
    for opts in records_store.FIELD_OPTIONS.values():
        terms.update(opts)
    missing = terms - set(records_store.GLOSSARY)
    assert not missing, f"未注解的选项词: {sorted(missing)}"


def test_coating_white_glossary_explains_score_baseline_and_limits():
    import records_store
    gloss = records_store.GLOSSARY["白"]
    assert "正常基线 0 分" in gloss
    assert "不单独证明正常" in gloss


def test_sublingual_varicosity_glossary_is_visual_and_bounded():
    import records_store
    gloss = records_store.GLOSSARY["迂曲"]
    for phrase in ("平直", "紫色珠子状", "瘀血结节", "血瘀征象", "结合其他症状"):
        assert phrase in gloss
    meta = records_store.correction_meta()["tongue"]["sublingual.vein_tortuosity"]
    for level in ("轻度", "中度", "重度"):
        assert "紫色珠子状" in meta["gloss"][level]
        assert "人工复核" in meta["gloss"][level]


def test_lower_lid_correction_requires_exposure(client, data_root):
    response = client.post('/record/2026-06-25/field', json={
        'dim': 'eye', 'indicator': 'lower_lid', 'value': '淡红'})
    assert response.status_code == 400
    assert '已暴露下睑结膜' in response.get_json()['errors'][0]


def test_lower_lid_correction_saves_exposed_metadata(client, data_root):
    response = client.post('/record/2026-06-25/field', json={
        'dim': 'eye', 'indicator': 'lower_lid', 'value': '淡红',
        'evidence': {'exposed': True}})
    assert response.status_code == 200, response.get_json()
    raw = _read_raw(data_root)
    assert raw['observations']['eye']['lower_lid_color'] == '淡红'
    meta = raw['observation_meta']['eye.lower_lid_color']
    assert meta['evidence']['exposed'] is True
    assert meta['certainty'] == 'user_confirmed'


def test_capture_method_labels_cover_registered_methods():
    import records_store
    from src.indicators import INDICATOR_REGISTRY
    allowed = {method for spec in INDICATOR_REGISTRY for method in spec.allowed_methods}
    assert allowed <= set(records_store.CAPTURE_METHOD_LABELS)


def test_legacy_lip_around_record_still_loads(client, data_root):
    """口周指标已废弃：含 lips.around 的遗留档案照常加载/渲染/校验，
    观测视图不再出现该字段（docs/architecture/drop-lip-around-2026-10-16.md）。"""
    import records_store
    raw = _read_raw(data_root)
    assert raw["observations"].get("head_face", {}).get("lips", {}).get(
        "around") == "口周轻度暗沉"  # 遗留键原样保留在档案里
    rec = records_store.load_record(
        os.path.join(data_root, "records", "daily"), "2026-06-25")
    detail = records_store.record_detail(rec)
    face = next(d for d in detail["dims"] if d["key"] == "head_face")
    inds = [f["ind"] for g in face["groups"] for f in g["fields"]]
    assert "lip_around" not in inds and "lip_color" in inds
    html = client.get("/record/2026-06-25").get_data(as_text=True)
    assert "口周轻度暗沉" not in html  # 观测视图不再渲染该字段
    # 修正流（内含 validator 全档校验）在遗留档案上照常工作
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "head_face", "indicator": "lip_color", "value": "红润"})
    assert resp.status_code == 200, resp.get_json()


def test_correction_redetects_danger_flags(client, data_root):
    """审查中危修复：修正写入红线词（强硬）→ danger_flags 重估并落盘。"""
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "body_dynamics", "value": "强硬"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert "tongue_rigid" in data["danger_triggered"]
    raw = _read_raw(data_root)
    assert "tongue_rigid" in raw["danger_flags"]["triggered"]
    # 改成正常值后旧触发仍保留（历史曾经触发，不归零——与向导并集语义一致）


def test_unscored_fields_show_ref_badge_not_zero(client, data_root):
    """不评分字段（如舌质光泽/舌体动态）显示「参考项」而非 0 分徽标。"""
    import records_store
    rec = records_store.load_record(
        os.path.join(data_root, "records", "daily"), "2026-06-25")
    detail = records_store.record_detail(rec)
    tongue = next(d for d in detail["dims"] if d["key"] == "tongue")
    fields = {f["ind"]: f for g in tongue["groups"] for f in g["fields"]}
    for ind in ("body_luster", "body_dynamics", "prickles"):
        if ind in fields:
            assert fields[ind].get("ref"), f"{ind} 缺参考项说明"
            assert fields[ind].get("s") is None, f"{ind} 不应显示分数徽标"
    # 评分字段不受影响
    assert fields["body_color"].get("ref") is None
    assert fields["body_color"]["s"] is not None


def test_correction_meta_marks_unscored():
    """correction_meta 的 scored 标记：向导复核卡「参考项」展示数据源。"""
    import records_store
    meta = records_store.correction_meta()
    assert meta["tongue"]["body.luster"]["scored"] is False
    assert meta["tongue"]["body.color"]["scored"] is True
    assert meta["hand"]["palm_temperature"]["scored"] is False


# ---------------- 恢复原始数据（/record/<date>/restore） ----------------

def test_restore_reverts_to_original(client, data_root):
    """修正两个字段 → 恢复当前代 pristine，并保留可撤销审计。"""
    client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "tooth_marks", "value": "重度"})
    client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "body_color", "value": "紫暗"})
    raw = _read_raw(data_root)
    assert raw["manually_corrected"] is True
    resp = client.post("/record/2026-06-25/restore")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True and data["restored_from"]
    raw = _read_raw(data_root)
    assert raw["observations"]["tongue"]["body"]["tooth_marks"] == "轻度"  # 回原值
    assert raw["observations"]["tongue"]["body"]["color"] != "紫暗"
    assert raw["manually_corrected"] is True
    # 恢复前当前状态已自动备份（可再撤销）
    assert data["safety_backup"]


def test_restore_without_prior_correction_400(client):
    resp = client.post("/record/2026-06-25/restore")
    assert resp.status_code == 400
    assert "未被修正" in resp.get_json()["error"]


def test_display_dedup_keeps_scoring_intact():
    """同义异形词显示去重（剥落/剥脱、紫暗/暗紫），评分双词兜底不变。"""
    import records_store
    from src.scoring import DIMENSION_RULES, score_indicators
    from src.dimensions import VisionDimension as V
    assert "剥脱" not in records_store._field_options(V.TONGUE, "coating_peeling")
    assert "剥落" in records_store._field_options(V.TONGUE, "coating_peeling")
    assert "暗紫" not in records_store._field_options(V.HAND, "nail_color")
    # 评分层不受影响
    assert DIMENSION_RULES[V.TONGUE]["coating_peeling"]["剥脱"] == 6
    assert DIMENSION_RULES[V.HAND]["nail_color"]["暗紫"] == 4
    assert score_indicators(V.TONGUE, {"coating_peeling": "剥脱"})["coating_peeling"] == 6


def test_skin_color_dedup_keeps_full_phrase():
    """肤色选项保留「黄如橘皮」全句，隐藏缩写「橘皮」，评分兜底不变。"""
    import records_store
    from src.scoring import DIMENSION_RULES, score_indicators
    from src.dimensions import VisionDimension as V
    opts = records_store._field_options(V.SKIN, "color")
    assert "橘皮" not in opts and "黄如橘皮" in opts
    assert DIMENSION_RULES[V.SKIN]["color"]["橘皮"] == 8
    assert score_indicators(V.SKIN, {"color": "橘皮"})["color"] == 8


def test_observation_options_put_zero_score_normal_terms_first(client, data_root):
    import records_store
    from src.dimensions import VisionDimension as V
    from src.record import _DIMENSION_INDICATORS
    from src.scoring import DIMENSION_RULES
    for dim, indicators in _DIMENSION_INDICATORS.items():
        for indicator in indicators:
            options = records_store._field_options(dim, indicator) or []
            rules = DIMENSION_RULES.get(dim, {}).get(indicator) or {}
            normal = [option for option in options if rules.get(option) == 0]
            assert options[:len(normal)] == normal, f"{dim.english_name}.{indicator}"
    assert records_store._field_options(V.HEAD_FACE, "lip_color") == [
        "淡红", "红润", "淡粉红", "淡白", "暗黄", "红", "紫暗", "青紫"]
    assert records_store._field_options(V.HAND, "nail_color") == ["红润", "紫暗", "淡白"]
    assert records_store._field_options(V.TONGUE, "coating_amount") == ["适中", "无苔", "苔少", "苔多"]

    record = records_store.load_record(
        os.path.join(data_root, "records", "daily"), "2026-06-25")
    detail = records_store.record_detail(record)
    metadata = records_store.correction_meta()
    compared = 0
    for dim_view in detail["dims"]:
        for group in dim_view["groups"]:
            for field in group["fields"]:
                path = ".".join(_DIMENSION_INDICATORS[V(dim_view["key"])][field["ind"]]["B"])
                assert field["opts"] == metadata[dim_view["key"]][path]["opts"]
                compared += 1
    assert compared > 0


@pytest.mark.parametrize("raw", [
    {"date": "2026-06-25", "vision_analysis": {"舌诊": {"舌体动态": "正常"}},
     "danger_flags": {}},
    {"date": "2026-06-25", "tongue": {"body_dynamics": "正常"},
     "danger_flags": {"triggered": [], "not_triggered": []}},
], ids=["shape-a", "shape-c"])
def test_correction_redetects_danger_for_legacy_shapes(client, data_root, raw):
    target = os.path.join(data_root, "records", "daily", "2026-06-25_analysis.json")
    with open(target, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)

    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "body_dynamics", "value": "强硬"})

    assert resp.status_code == 200, resp.get_json()
    assert "tongue_rigid" in resp.get_json()["danger_triggered"]
    assert "tongue_rigid" in _read_raw(data_root)["danger_flags"]["triggered"]


def test_correction_rejects_null_value(client, data_root):
    before = _read_raw(data_root)["observations"]["tongue"]["body"]["color"]
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "tongue", "indicator": "body_color", "value": None})

    assert resp.status_code == 400
    assert _read_raw(data_root)["observations"]["tongue"]["body"]["color"] == before


def test_yellow_sweat_correction_rejects_default_manual(client, data_root):
    before = _read_raw(data_root)["observations"]["skin"].get("yellow_sweat")
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "skin", "indicator": "yellow_sweat", "value": "色正黄"})

    assert resp.status_code == 400
    assert "不支持采集方式 manual" in resp.get_json()["errors"][0]
    assert _read_raw(data_root)["observations"]["skin"].get("yellow_sweat") == before


def test_yellow_sweat_correction_exposes_valid_capture_methods(client):
    import html as html_lib
    import re

    page = client.get("/record/2026-06-25").get_data(as_text=True)
    row = re.search(
        r'<div\b[^>]*data-dim="skin"[^>]*data-ind="yellow_sweat"[^>]*>', page)
    assert row is not None
    methods = re.search(r"data-methods='([^']+)'", row.group(0))
    assert methods is not None, "黄汗修正入口必须获得可用采集方式，不能回退默认 manual"
    assert json.loads(html_lib.unescape(methods.group(1))) == ["inquiry", "self_report"]


def test_wizard_capture_options_use_shared_labels(client):
    import re
    import records_store
    page = client.get('/wizard?new=1').get_data(as_text=True)
    select = re.search(r'<select id="capture-method">(.*?)</select>', page, re.S)
    assert select is not None
    options = re.findall(r'<option value="([^"]+)">([^<]+)</option>', select.group(1))
    assert options == [
        (method, records_store.CAPTURE_METHOD_LABELS[method])
        for method in ('manual', 'palpation', 'inquiry', 'measurement', 'video')
    ]


def test_yellow_sweat_correction_saves_inquiry_metadata(client, data_root):
    resp = client.post("/record/2026-06-25/field", json={
        "dim": "skin", "indicator": "yellow_sweat", "value": "色正黄",
        "method": "inquiry"})

    assert resp.status_code == 200, resp.get_json()
    raw = _read_raw(data_root)
    assert raw["observations"]["skin"]["yellow_sweat"] == "色正黄"
    assert raw["observation_meta"]["skin.yellow_sweat"]["method"] == "inquiry"
    assert raw["correction_audit"][-1]["method"] == "inquiry"
