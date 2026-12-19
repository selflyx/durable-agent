"""Manual paid-model sample evidence. The crash case terminates the Docker worker process."""
import argparse
import asyncio
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
import httpx
from .evidence import usage_totals, write_live_evidence

SCENARIOS=("normal-refund","approval-refund","crash-resume","malformed-tool-output")

async def compose(*args):
    proc=await asyncio.create_subprocess_exec("docker","compose",*args)
    if await proc.wait()!=0: raise RuntimeError("worker lifecycle command failed")

async def scenario(client, name, output, manual_approval=False, worker_command=compose):
    event="live-"+uuid.uuid4().hex[:20]
    request={"event_id":event,"order_id":event,"customer_id":"sample","goal":"refund",
             "amount_cents":300,"approval_timeout_seconds":180 if manual_approval else 30,
             "fault":{"crash-resume":"crash_after_commit","malformed-tool-output":"malformed_tool_output"}.get(name,"none")}
    trace=[]; state={}; db={}; before={}; failures=[]; started=time.monotonic()
    approval_seen=False; killed=False
    async def get(path,**kwargs):
        response=await client.get(path,**kwargs);response.raise_for_status();return response.json()
    async def post(path,payload):
        response=await client.post(path,json=payload);response.raise_for_status();return response.json()
    async def snapshot():
        return await get("/sample/orders/"+event,params={"customer_id":"sample"})
    async def traces():
        return (await get("/runs/"+event+"/trace"))["events"]
    try:
        await post("/sample/orders",{"order_id":event,"customer_id":"sample","total_cents":1200})
        run=await post("/runs",request)
        print(f"{name}: {event}; trace {client.base_url}{run['trace_path']}",flush=True)
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            # The trace endpoint does not need the worker, unlike workflow queries.
            trace=await traces()
            if name=="crash-resume" and not killed and any(t["step"]=="fault.after_commit" for t in trace):
                before=await snapshot()
                if before["effect_count"]!=1: failures.append("commit missing before worker kill")
                await worker_command("kill","-s","SIGKILL","worker")
                killed=True
                await worker_command("up","-d","--no-deps","worker")
            try:
                state=await get("/runs/"+event)
            except (httpx.HTTPError, httpx.TimeoutException):
                if killed:
                    await asyncio.sleep(.2);continue
                raise
            if state["phase"]=="finished":break
            if state["phase"]=="awaiting_approval" and not approval_seen:
                pending=await snapshot()
                if pending["effect_count"]!=0:failures.append("effect happened before approval")
                approval_seen=True
                print(f"{name}: approval requested; DB effect_count={pending['effect_count']}",flush=True)
                if manual_approval:
                    decision=await asyncio.to_thread(input,"Approve this exact sample refund? [y/N] ")
                    if decision.strip().lower()!="y": raise RuntimeError("manual approval declined")
                await post("/runs/"+event+"/approval",{"approval_id":state["approval"]["approval_id"],
                           "decision":"approve","actor":"live-reviewer"})
            await asyncio.sleep(.12)
        else: raise TimeoutError("workflow did not finish")
        db=await snapshot();trace=await traces()
        expected=("failed","invalid_tool_output",0,0) if name=="malformed-tool-output" else ("completed","refund_committed",1,300)
        if (state.get("status"),state.get("outcome"),db["effect_count"],db["refunded_cents"])!=expected:
            failures.append("unexpected terminal outcome or DB state")
        if name!="malformed-tool-output" and not approval_seen: failures.append("approval not observed")
        if name=="malformed-tool-output" and not any(t["step"]=="tool.lookup_order" and t["outcome"]=="invalid_tool_output" for t in trace):
            failures.append("malformed tool was not caught")
        if name=="crash-resume" and (not killed or before.get("effects")!=db.get("effects") or not any(t.get("deduplicated") and t["attempt"]>1 for t in trace)):
            failures.append("actual kill/retry/dedup evidence missing")
        if not any(t.get("provider_response") for t in trace):
            failures.append("no returned live model response")
    except Exception as exc:
        failures.append("execution interrupted: "+type(exc).__name__)
        # Best effort evidence; never log vendor response bodies or secret-bearing headers.
        try: trace=await traces()
        except Exception: pass
    result={"task":name,"trial":1,"passed":not failures,"failures":failures,
            "event_id":event,"trace_id":trace[0]["trace_id"] if trace else None,
            "latency_ms":round((time.monotonic()-started)*1000,3),"usage":usage_totals(trace)}
    output.mkdir(parents=True,exist_ok=True)
    (output/(name+".json")).write_text(json.dumps({"result":result,"state":state,"database":db,
        "before_kill":before,"worker_killed":killed,"trace":trace},indent=2)+"\n")
    print(f"{name}: {'PASS' if result['passed'] else 'FAIL'}",flush=True)
    return result

async def execute(args):
    results=[]
    async with httpx.AsyncClient(base_url=args.base_url,timeout=15,trust_env=False) as client:
        response=await client.get("/health");response.raise_for_status();health=response.json()
        if health.get("provider")!="litellm" or not health.get("sample_faults"):
            raise ValueError("Expected AGENT_PROVIDER=litellm and AGENT_SAMPLE_FAULTS=1")
        if not health.get("model"):raise ValueError("Live health did not report LLM_MODEL")
        for name in args.scenario or SCENARIOS:
            results.append(await scenario(client,name,Path(args.output),args.manual_approval))
    write_live_evidence(args.evidence,model=health["model"],commit=args.commit,results=results,
                        source_url=args.ci_url)
    return 1 if any(not r["passed"] for r in results) else 0

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://localhost:8000")
    parser.add_argument("--scenario",choices=SCENARIOS,action="append")
    parser.add_argument("--manual-approval",action="store_true")
    parser.add_argument("--output",default="artifacts/live-run")
    parser.add_argument("--evidence",default="docs/evidence/live-run.md")
    parser.add_argument("--commit",default=os.getenv("GITHUB_SHA","local unrecorded commit"))
    parser.add_argument("--ci-url",default=os.getenv("CI_RUN_URL"))
    try: raise SystemExit(asyncio.run(execute(parser.parse_args())))
    except (ValueError,OSError,httpx.HTTPError) as exc:
        print("Live run could not start: "+type(exc).__name__)
        raise SystemExit(2) from None

if __name__=="__main__":
    main()
