"""Run a sample case against the HTTP API and print actual results."""
import argparse
import asyncio
import json
import time
import uuid
import httpx

async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://localhost:8000")
    parser.add_argument("--fault",default="none")
    parser.add_argument("--goal",default="refund")
    args=parser.parse_args()
    event="demo-"+uuid.uuid4().hex[:12]
    async with httpx.AsyncClient(base_url=args.base_url,timeout=15,trust_env=False) as c:
        r=await c.post("/sample/orders",json={"order_id":event,"customer_id":"sample","total_cents":1200});r.raise_for_status()
        r=await c.post("/runs",json={"event_id":event,"order_id":event,"customer_id":"sample",
            "goal":args.goal,"amount_cents":300 if args.goal=="refund" else 0,"fault":args.fault});r.raise_for_status()
        print("Trace:",args.base_url+r.json()["trace_path"],flush=True)
        approved=False
        deadline=time.monotonic()+80
        while time.monotonic()<deadline:
            r=await c.get("/runs/"+event);r.raise_for_status();state=r.json()
            if state["phase"]=="awaiting_approval" and not approved:
                print("Approving sample action:",state["approval"],flush=True)
                response=await c.post("/runs/"+event+"/approval",json={"approval_id":state["approval"]["approval_id"],"decision":"approve","actor":"sample-reviewer"})
                response.raise_for_status()
                approved=True
            if state["phase"]=="finished":
                db=(await c.get("/sample/orders/"+event,params={"customer_id":"sample"})).json()
                print(json.dumps({"event_id":event,"state":state,"database":db},indent=2))
                if args.fault=="none" and (
                    state["status"]!="completed"
                    or state["outcome"]!=("refund_committed" if args.goal=="refund" else "read_completed")
                    or db["effect_count"]!=(1 if args.goal=="refund" else 0)
                    or db["refunded_cents"]!=(300 if args.goal=="refund" else 0)
                    or (args.goal=="refund" and not approved)
                ):
                    raise RuntimeError("normal sample failed")
                return
            await asyncio.sleep(.2)
        raise TimeoutError("sample workflow did not finish")

if __name__=="__main__": asyncio.run(main())
