from durable_agent.evidence import usage_totals, write_live_evidence

def test_evidence_never_invents_missing_usage(tmp_path):
    usage=usage_totals([{"step":"model.plan","input_tokens":12,"output_tokens":4},
                        {"step":"model.plan","outcome":"error"},
                        {"step":"tool.lookup_order","input_tokens":999}])
    assert usage["input_tokens"]=={"value":12,"partial":True}
    assert usage["estimated_cost_usd"]["value"] is None
    output=tmp_path/"report.md"
    write_live_evidence(output,model="gpt-test",commit="abc",results=[{
        "task":"case","passed":False,"latency_ms":20.5,"usage":usage,"trace_id":"trace","failures":["wrong|tool"]}])
    report=output.read_text()
    assert "12 (partial)" in report and "unavailable" in report and "FAIL" in report
    assert "999" not in report and "wrong\\|tool" in report
