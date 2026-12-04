from test_controlled_diet import _generated_diet_report, _render_controlled_diet_page


def test_report_success_navigates_back_to_report(tmp_path):
    html, _ = _render_controlled_diet_page(tmp_path, _generated_diet_report())

    assert 'id="record-report"' in html
    report_script = html.split("/* 辨证报告生成", 1)[1].split("</script>", 1)[0]
    success = report_script.split("if (data.ok) {", 1)[1].split(
        'else { alertBox("报告生成失败：', 1)[0]
    assert 'var reportUrl = "/record/" + RECORD_DATE + "#record-report";' in success
    assert 'history.replaceState(null, "", reportUrl);' in success
    assert 'if ("scrollRestoration" in history) { history.scrollRestoration = "manual"; }' in success
    assert 'location.reload();' in success
    assert 'location.href = reportUrl' not in success


def test_report_anchor_is_reapplied_after_load(tmp_path):
    html, _ = _render_controlled_diet_page(tmp_path, _generated_diet_report())

    report_script = html.split("/* 辨证报告生成", 1)[1].split("</script>", 1)[0]
    expected = '''var reportAnchor = document.getElementById("record-report");
  window.addEventListener("load", function () {
    if (reportAnchor && location.hash === "#record-report") {
      window.scrollTo(0, reportAnchor.getBoundingClientRect().top + window.scrollY);
    }
  });'''
    assert expected in report_script
