"""Real Temporal integration tests with a deterministic model provider and sample DB."""
import asyncio
import json
import os
import sys
import time
import pytest
import pytest_asyncio
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker
from httpx import ASGITransport, AsyncClient
from durable_agent.activities import AgentActivities
from durable_agent.api import AgentService, create_app
from durable_agent.contracts import Request, Order, Approval, TASK_QUEUE
from durable_agent.providers import ScriptedProvider
from durable_agent.storage import Store
from durable_agent.telemetry import Telemetry
from durable_agent.workflow import AgentWorkflow

pytestmark=pytest.mark.asyncio(loop_scope="module")

@pytest_asyncio.fixture(scope="module",loop_scope="module")
async def env():
    async with await WorkflowEnvironment.start_local() as e:
        yield e

@pytest_asyncio.fixture(loop_scope="module")
async def harness(env,tmp_path):
    store=Store(tmp_path/"sample.db")
    store.seed(Order(order_id="o",customer_id="c",total_cents=1000))
    acts=AgentActivities(store,ScriptedProvider(),Telemetry(store))
    s=AgentService(env.client,store)
    async with Worker(env.client,task_queue=TASK_QUEUE,workflows=[AgentWorkflow],
                      activities=[acts.plan,acts.execute_tool,acts.audit]):
        yield s,store

async def wait_phase(s,event,phase,seconds=20):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        try:
            state=await asyncio.wait_for(s.status(event),timeout=2)
            if state["phase"]==phase: return state
            if state["phase"]=="finished": raise AssertionError(state)
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(.05)
    raise AssertionError(f"phase {phase} not reached")

def request(event,goal="refund",fault="none",timeout=10):
    return Request(event_id=event,order_id="o",customer_id="c",goal=goal,
                   amount_cents=300 if goal=="refund" else 0,approval_timeout_seconds=timeout,fault=fault)

async def approve(s,event):
    state=await wait_phase(s,event,"awaiting_approval")
    await s.approve(event,Approval(approval_id=state["approval"]["approval_id"],actor="sample-reviewer",decision="approve"))

async def result(s,event):
    return await asyncio.wait_for(s.handle(event).result(),timeout=30)

async def test_duplicate_delivery_approval_and_write(harness):
    s,store=harness
    async with AsyncClient(transport=ASGITransport(app=create_app(s)),base_url="http://test") as client:
        r=request("dup")
        a,b=await asyncio.gather(client.post("/runs",json=r.model_dump()),client.post("/runs",json=r.model_dump()))
        assert a.status_code==b.status_code==202
        assert a.json()==b.json()
        conflict=await client.post("/runs",json=r.model_copy(update={"amount_cents":400}).model_dump())
        assert conflict.status_code==409
        state=await wait_phase(s,"dup","awaiting_approval")
        assert store.snapshot("o","c")["effect_count"]==0
        bad=await client.post("/runs/dup/approval",json={"approval_id":"stale","actor":"reviewer","decision":"approve"})
        assert bad.status_code==409
        good=await client.post("/runs/dup/approval",json={"approval_id":state["approval"]["approval_id"],"actor":"reviewer","decision":"approve"})
        assert good.status_code==202
        assert (await result(s,"dup"))["outcome"]=="refund_committed"
        assert store.snapshot("o","c")["effect_count"]==1
        assert (await client.post("/runs",json=r.model_dump())).status_code==202
        assert store.snapshot("o","c")["refunded_cents"]==300
        assert (await client.get("/runs/dup/trace")).json()["events"]
        assert (await client.get("/runs/dup/view")).status_code==200

@pytest.mark.parametrize("fault",["provider_timeout","rate_limit"])
async def test_transient_provider_retry(harness,fault):
    s,store=harness
    event="retry-"+fault
    await s.start(request(event,goal="status",fault=fault))
    assert (await result(s,event))["status"]=="completed"
    spans=[e for e in store.traces(event) if e["step"]=="model.plan"]
    assert [e["attempt"] for e in spans]==[1,2]
    assert spans[0]["fault"]==fault
    assert spans[0]["outcome"]=="error" and spans[1]["outcome"]=="ok"
    if fault=="rate_limit": assert spans[1]["started_at"]-spans[0]["started_at"]>=0.8

@pytest.mark.parametrize("fault",["malformed_json","invalid_schema"])
async def test_schema_repair(harness,fault):
    s,store=harness
    event="repair-"+fault
    await s.start(request(event,goal="status",fault=fault))
    assert (await result(s,event))["outcome"]=="read_completed"
    spans=[e for e in store.traces(event) if e["step"]=="model.plan"]
    assert [e["outcome"] for e in spans]==["invalid_schema","ok"]

@pytest.mark.parametrize("fault,expected",[
    ("invalid_schema_always","invalid_model_output"),
    ("wrong_tool","policy_denied"),("malformed_tool_output","invalid_tool_output")])
async def test_unsafe_outputs_stop_without_effect(harness,fault,expected):
    s,store=harness
    event="blocked-"+fault
    await s.start(request(event,fault=fault))
    assert (await result(s,event))["outcome"]==expected
    assert store.snapshot("o","c")["effect_count"]==0

async def test_approval_timeout(harness):
    s,store=harness
    await s.start(request("expire",timeout=1))
    assert (await result(s,"expire"))["outcome"]=="approval_timeout"
    assert store.snapshot("o","c")["effect_count"]==0

async def test_approval_rejected(harness):
    s,store=harness
    await s.start(request("reject"))
    state=await wait_phase(s,"reject","awaiting_approval")
    await s.approve("reject",Approval(approval_id=state["approval"]["approval_id"],actor="reviewer",decision="reject"))
    assert (await result(s,"reject"))["outcome"]=="approval_rejected"
    assert store.snapshot("o","c")["effect_count"]==0

async def test_real_mcp_read(harness):
    s,store=harness
    await s.start(request("mcp",goal="policy"))
    out=await result(s,"mcp")
    assert out["status"]=="completed",out
    assert out["result"]["order_id"]=="o"
    assert any(e["step"]=="tool.mcp_policy" and e["outcome"]=="ok" for e in store.traces("mcp"))

@pytest.mark.parametrize("fault",["crash_after_commit","kill_worker"])
async def test_worker_process_killed_after_commit_resumes(env,tmp_path,fault):
    event="crash-"+fault
    db=tmp_path/"crash.db"
    store=Store(db)
    store.seed(Order(order_id="o",customer_id="c",total_cents=1000))
    s=AgentService(env.client,store)
    child_env={**os.environ,"AGENT_DB":str(db),"AGENT_PROVIDER":"scripted",
               "TEMPORAL_ADDRESS":env.client.service_client.config.target_host}
    async def launch():
        p=await asyncio.create_subprocess_exec(sys.executable,"-m","durable_agent.worker",
                env=child_env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
        while True:
            line=await asyncio.wait_for(p.stdout.readline(),timeout=15)
            if b"worker ready" in line:return p
            if not line: raise AssertionError("worker exited before ready")
    p=await launch()
    try:
        await s.start(request(event,fault=fault))
        await approve(s,event)
        deadline=time.monotonic()+20
        while not any(e["step"]=="fault.after_commit" for e in store.traces(event)):
            assert time.monotonic()<deadline,store.traces(event)
            await asyncio.sleep(.05)
        before=store.snapshot("o","c")
        assert before["effect_count"]==1 and before["refunded_cents"]==300
        if fault=="crash_after_commit": p.kill()
        await asyncio.wait_for(p.wait(),timeout=15)
        assert p.returncode!=0
        p=await launch()
        out=await result(s,event)
        assert out["outcome"]=="refund_committed",out
        after=store.snapshot("o","c")
        assert after==before
        assert any(e["step"]=="tool.refund_order" and e["attempt"]>1 and e.get("deduplicated")
                   for e in store.traces(event))
        print("RECOVERY_EVIDENCE "+json.dumps({"before":before,"after":after,"workflow":out,
            "trace":store.traces(event),"worker_killed":True},sort_keys=True))
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()

async def test_live_scenario_runner_terminates_worker_and_checks_receipt(env,tmp_path):
    """Exercise the new runner's orchestration against a real worker, without paid API calls."""
    from durable_agent.live_run import scenario
    db=tmp_path/"live-run-crash.db"
    store=Store(db)
    child_env={**os.environ,"AGENT_DB":str(db),"AGENT_PROVIDER":"scripted",
               "TEMPORAL_ADDRESS":env.client.service_client.config.target_host}
    async def launch():
        proc=await asyncio.create_subprocess_exec(sys.executable,"-m","durable_agent.worker",
            env=child_env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
        while True:
            line=await asyncio.wait_for(proc.stdout.readline(),timeout=15)
            if b"worker ready" in line:return proc
            if not line:raise AssertionError("worker exited before ready")
    worker=await launch()
    calls=[]
    async def lifecycle(*args):
        nonlocal worker
        calls.append(args)
        if args==("kill","-s","SIGKILL","worker"):
            worker.kill()
            await worker.wait()
            assert worker.returncode!=0
        elif args==("up","-d","--no-deps","worker"):
            worker=await launch()
        else:
            raise AssertionError("unexpected lifecycle command")
    try:
        app=create_app(AgentService(env.client,store))
        async with AsyncClient(transport=ASGITransport(app=app),base_url="http://test") as client:
            result=await scenario(client,"crash-resume",tmp_path,worker_command=lifecycle)
        assert result["passed"],result
        assert calls==[("kill","-s","SIGKILL","worker"),("up","-d","--no-deps","worker")]
        evidence=json.loads((tmp_path/"crash-resume.json").read_text())
        assert evidence["worker_killed"] and evidence["before_kill"]==evidence["database"]
        assert evidence["database"]["effect_count"]==1
    finally:
        if worker.returncode is None:
            worker.kill()
            await worker.wait()
