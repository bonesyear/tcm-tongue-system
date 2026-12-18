from pathlib import Path
import re

import mdmini

from diet_control import candidate_to_advice, describe_candidate
from diet_view import diet_result_label
from test_controlled_diet import ref


SYNTHETIC_REPORT = """## 五、辨证结论

**方剂建议**

- **主方**：合成主方。
- **合方**：合成合方。
- **选方依据**：
  ① 合成依据一。
  ② 合成依据二。
  ③ 合成依据三。
- **核心药组**：甲药、乙药、丙药。
- **剂量建议（常规成人一日量，单值）**：甲药 10g、乙药 9g、丙药 8g。⚠️ 合成警示。
- **煎服法**：冷水浸泡。常规同煎。温服。
- **加减建议**：合成加减。
**禁忌反向核对（出方前逐项回应）**
- 合成核对。

## 六、后续事项

不得进入方药区。"""


def test_formula_fixture_exercises_mixed_paragraphs_and_lists():
    html = mdmini.render(SYNTHETIC_REPORT)
    assert "<strong>选方依据</strong>" in html
    rationale = re.search(r"<p>\s*① 合成依据一。</p>", html)
    assert rationale is not None
    assert html.index("<strong>选方依据</strong>") < rationale.start()
    assert "<strong>核心药组</strong>" in html
    assert "<strong>加减建议</strong>" in html


def test_formula_movement_does_not_stop_at_first_non_list():
    source = Path("web/templates/record.html").read_text(encoding="utf-8")
    assert 'while (wrap.nextElementSibling && wrap.nextElementSibling.tagName === "UL")' not in source
    assert 'current.tagName !== "H3" && current.tagName !== "H4"' in source
    assert "wrap.appendChild(current)" in source


def test_diet_card_fields_come_from_same_candidate():
    group, item = candidate_to_advice(describe_candidate(ref()))
    assert group == "daily_foods"
    assert item["name"] == "气虚质：合成食养"
    assert item["full_name"] == "气虚质：合成食养"
    assert item["short_name"] == "合成食养"
    assert item["kind"] == "日常食材"
    assert item["boundary"] == "合成边界"
    assert item["safety_note"] == ""


def test_diet_result_labels_preserve_meaning():
    assert diet_result_label("是") == "符合该体质特征"
    assert diet_result_label("基本是") == "大体符合"
    assert diet_result_label("倾向是") == "有该体质倾向"
    assert diet_result_label("否") == "暂不符合"
    assert diet_result_label("unknown") == "信息不足，暂不判断"
    assert diet_result_label("unexpected") == "判定状态需复核"


def test_diet_template_uses_bottom_closed_source_and_med_fields():
    source = Path("web/templates/record.html").read_text(encoding="utf-8")
    assert source.count('class="diet-source"') == 3
    assert '<summary>来源</summary>' in source
    assert 'class="diet-source" open' not in source
    assert "item.short_name" in source
    assert "item.full_name" in source
    assert "item.safety_note" in source
    assert "item.boundary" in source
    assert "含药材，请结合体质和用药情况适量食用" not in source
    med_block = source.split('class="diet-entry-card diet-med-card"', 1)[1].split(
        "</article>", 1)[0]
    assert "来源所述功效" in med_block
    assert "item.purpose" in med_block
