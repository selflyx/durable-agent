"""Run one sample refund against the HTTP API and print what really happened."""
import argparse
import asyncio
import json
import time
import uuid
import httpx

async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://localhost:8000")
    parser.add_argument("--fault",default="none",help="for example kill_worker, wrong_tool or malformed_tool_output")
    parser.add_argument("--goal",default="refund")
    parser.add_argument("--json",action="store_true",help="also print the final state and database row")
    args=parser.parse_args()
    event="demo-"+uuid.uuid4().hex[:12]
    say=lambda text,refunds=None:print(text if refunds is None else f"{text:<49}Refunds in the database: {refunds}",flush=True)
    async with httpx.AsyncClient(base_url=args.base_url,timeout=15,trust_env=False) as c:
        async def get(path,**params):
            r=await c.get(path,params=params);r.raise_for_status();return r.json()
        async def post(path,payload):
            r=await c.post(path,json=payload);r.raise_for_status();return r.json()
        async def order(): return await get("/sample/orders/"+event,customer_id="sample")
        await post("/sample/orders",{"order_id":event,"customer_id":"sample","total_cents":1200})
        run=await post("/runs",{"event_id":event,"order_id":event,"customer_id":"sample",
            "goal":args.goal,"amount_cents":300 if args.goal=="refund" else 0,"fault":args.fault})
        approved=killed=False
        deadline=time.monotonic()+80
        while time.monotonic()<deadline:
            events=(await get("/runs/"+event+"/trace"))["events"]
            if not killed and any(e["outcome"]=="worker_killed" for e in events):
                killed=True
                say("Worker killed right after it wrote the refund.",(await order())["effect_count"])
            try:
                state=await get("/runs/"+event)
            except httpx.HTTPError:
                # No worker, no answer to a status query. Expected only while the killed worker restarts.
                if args.fault!="kill_worker": raise
                await asyncio.sleep(.2)
                continue
            if state["phase"]=="awaiting_approval" and not approved:
                say("The agent wants to refund $3.00 and waits.",(await order())["effect_count"])
                await post("/runs/"+event+"/approval",{"approval_id":state["approval"]["approval_id"],"decision":"approve","actor":"sample-reviewer"})
                approved=True
                say("A reviewer approves this exact refund.")
            if state["phase"]=="finished": break
            await asyncio.sleep(.2)
        else: raise TimeoutError("sample workflow did not finish")
        db=await order()
        events=(await get("/runs/"+event+"/trace"))["events"]
        recovered=any(e.get("deduplicated") and e["attempt"]>1 for e in events)
        if recovered: say("A new worker runs the step again and finds the receipt.")
        say(f"Finished: {state['status']}, {state['outcome']}.",db["effect_count"])
        say("Trace: "+args.base_url+run["trace_path"])
        if args.json: say(json.dumps({"event_id":event,"state":state,"database":db},indent=2))
        refund=args.goal=="refund"
        if args.fault in ("none","kill_worker"):
            expected=("completed","refund_committed",1,300) if refund else ("completed","read_completed",0,0)
            if (state["status"],state["outcome"],db["effect_count"],db["refunded_cents"])!=expected or approved!=refund:
                raise RuntimeError("the sample run did not end as expected")
        if args.fault=="kill_worker" and not (killed and recovered):
            raise RuntimeError("the worker was not killed, or the step did not find its receipt")

if __name__=="__main__": asyncio.run(main())
