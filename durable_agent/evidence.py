"""Render evidence from measured wall time and returned model telemetry; never impute usage."""
from datetime import datetime, timezone
from pathlib import Path
import json

def usage_totals(trace):
    responses=[event for event in trace if event.get("step")=="model.plan"]
    def measure(key):
        values=[x[key] for x in responses if x.get(key) is not None]
        return {"value":sum(values) if values else None,
                "partial":len(values)<len(responses)}
    return {key:measure(key) for key in ("input_tokens","output_tokens","estimated_cost_usd")}

def metric(value, cost=False):
    if value["value"] is None:
        return "unavailable"
    number=f'{value["value"]:.8f}' if cost else str(value["value"])
    return number + (" (partial)" if value["partial"] else "")

def _cell(value):
    return str(value).replace("|","\\|").replace("\n"," ")

def write_live_evidence(path, *, model, commit, results, source_url=None, target_commit=None):
    """A failed run is still evidence. The caller decides its exit status."""
    lines=["# Live model run", "",f"Date (UTC): {datetime.now(timezone.utc).isoformat()}",
           f"Model: `{_cell(model)}`",f"Commit SHA: `{_cell(commit)}`"]
    if target_commit: lines.append(f"Target commit SHA: `{_cell(target_commit)}`")
    if source_url: lines.append(f"CI run: {source_url}")
    lines+=["","Sample data. Latency is elapsed wall time; usage and estimated USD reflect reported model attempts only. "
             "Partial means one or more plan attempts did not return usage. Unavailable is not zero.",
             "", "| Task | Trial | Result | Latency (ms) | Input tokens | Output tokens | Est. USD | Trace ID | Findings |",
             "|---|---|---|---:|---:|---:|---:|---|---|"]
    for r in results:
        usage=r["usage"]
        row=[r["task"],r.get("trial",1),"PASS" if r["passed"] else "FAIL",r["latency_ms"],
             metric(usage["input_tokens"]),metric(usage["output_tokens"]),
             metric(usage["estimated_cost_usd"],True),r.get("trace_id") or "unavailable",
             "; ".join(r["failures"]) or "—"]
        lines.append("| "+" | ".join(map(_cell,row))+" |")
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text("\n".join(lines)+"\n",encoding="utf-8")
