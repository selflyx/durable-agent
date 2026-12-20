"""Local sample API. No real customer data or production credentials required."""
import os
import html
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError
from .contracts import Request, Order, Approval, CONTRACT_VERSION, TASK_QUEUE
from .storage import Store, Conflict, PolicyDenied
from .telemetry import trace_id
from .workflow import AgentWorkflow
from .worker import connect
from .providers import sample_faults_enabled

class AgentService:
    def __init__(self,client:Client,store:Store):
        self.client=client
        self.store=store

    async def start(self, req:Request):
        tid=self.store.register(req,trace_id(req.event_id))
        try:
            await self.client.start_workflow(AgentWorkflow.run,req.model_dump(),
                id="agent-"+req.event_id,task_queue=TASK_QUEUE,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
        except WorkflowAlreadyStartedError:
            pass
        return {"event_id":req.event_id,"workflow_id":"agent-"+req.event_id,"trace_id":tid,
                "trace_path":"/runs/"+req.event_id+"/view","contract_version":CONTRACT_VERSION}

    def handle(self,event_id):
        return self.client.get_workflow_handle("agent-"+event_id)

    async def status(self,event_id):
        return await self.handle(event_id).query(AgentWorkflow.status)

    async def approve(self,event_id,decision:Approval):
        state=await self.status(event_id)
        pending=state.get("approval")
        if state["phase"]!="awaiting_approval" or not pending or pending["approval_id"]!=decision.approval_id:
            raise Conflict("no matching pending approval")
        await self.handle(event_id).signal(AgentWorkflow.decide,decision.model_dump())

def create_app(service:AgentService|None=None):
    @asynccontextmanager
    async def lifespan(app):
        if service is None:
            app.state.agent=AgentService(await connect(),Store(os.environ.get("AGENT_DB","./data/sample.db")))
        yield
    app=FastAPI(title="Durable Agent",version=CONTRACT_VERSION,lifespan=lifespan)
    if service: app.state.agent=service
    def svc(): return app.state.agent

    @app.get("/health")
    async def health():
        return {"status":"ok","contract_version":CONTRACT_VERSION,"provider":os.environ.get("AGENT_PROVIDER","scripted"),
                "model":os.environ.get("LLM_MODEL") or None,"sample_data":True,
                "sample_faults":os.environ.get("AGENT_PROVIDER","scripted")=="scripted" or sample_faults_enabled()}

    @app.post("/sample/orders",status_code=201)
    async def seed(order:Order):
        try: svc().store.seed(order)
        except Conflict as exc: raise HTTPException(409,str(exc))
        return order

    @app.post("/runs",status_code=202)
    async def start(req:Request):
        if req.fault!="none" and os.environ.get("AGENT_PROVIDER","scripted")!="scripted" and not sample_faults_enabled():
            raise HTTPException(400,"live fault injection requires AGENT_SAMPLE_FAULTS=1 in sample mode")
        try: return await svc().start(req)
        except Conflict as exc: raise HTTPException(409,str(exc))

    @app.get("/runs/{event_id}")
    async def status(event_id:str):
        try: return await svc().status(event_id)
        except RPCError as exc: raise HTTPException(404,"workflow unavailable") from exc

    @app.post("/runs/{event_id}/approval",status_code=202)
    async def approve(event_id:str,decision:Approval):
        try: await svc().approve(event_id,decision)
        except Conflict as exc: raise HTTPException(409,str(exc))
        except RPCError as exc: raise HTTPException(404,"workflow unavailable") from exc
        return {"accepted":True}

    @app.get("/sample/orders/{order_id}")
    async def snapshot(order_id:str,customer_id:str):
        try: return svc().store.snapshot(order_id,customer_id)
        except PolicyDenied: raise HTTPException(404,"order unavailable")

    @app.get("/runs/{event_id}/trace")
    async def traces(event_id:str):
        return {"trace_id":trace_id(event_id),"events":svc().store.traces(event_id)}

    @app.get("/runs/{event_id}/view",response_class=HTMLResponse)
    async def view(event_id:str):
        events=svc().store.traces(event_id)
        rows="".join("<tr>"+"".join(f"<td>{html.escape(str(e.get(k) if e.get(k) is not None else '—'))}</td>"
                     for k in ("step","attempt","outcome","latency_ms","input_tokens","output_tokens","estimated_cost_usd","deduplicated"))+"</tr>" for e in events)
        return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="2">
<title>Durable Agent | Run trace</title><style>body{{font:16px system-ui;background:#111827;color:#e5e7eb;margin:40px;max-width:1300px}}h1{{font-size:28px}}p{{color:#9ca3af}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{padding:12px 10px;border-bottom:1px solid #374151;text-align:left}}th{{color:#93c5fd}}code{{color:#a7f3d0}}a{{color:#93c5fd}}</style></head>
<body><h1>Durable Agent / Run trace</h1><p>Sample data · Live Activity evidence · refreshes automatically</p><p>Run <code>{html.escape(event_id)}</code> · Trace <code>{trace_id(event_id)}</code></p>
<table><thead><tr><th>Step</th><th>Attempt</th><th>Outcome</th><th>Latency (ms)</th><th>Input tokens</th><th>Output tokens</th><th>Estimated USD</th><th>Deduplicated</th></tr></thead><tbody>{rows}</tbody></table>
<p><a href="/runs/{html.escape(event_id,quote=True)}/trace">JSON trace</a> · <a href="/runs/{html.escape(event_id,quote=True)}">Workflow state</a></p></body></html>""")
    return app

app=create_app()
