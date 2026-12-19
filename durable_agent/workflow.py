"""Replay-safe agent control flow. All nondeterministic I/O uses Activities.

Activity scheduling and Signal patterns adapted from:
- temporal-community/temporal-ai-agent/workflows/agent_goal_workflow.py
  Copyright (c) 2025 Steve Androulakis.
- temporalio/samples-python/hello/hello_activity_retry.py, hello_signal.py
  Copyright (c) 2022 Temporal Technologies Inc.
MIT licenses: LICENSES/temporal-ai-agent.txt and LICENSES/temporal-samples-python.txt.
"""
import hashlib
import json
from datetime import timedelta
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from .contracts import Request, Approval, LookupArgs, RefundArgs, PolicyArgs
    from pydantic import ValidationError

def stable_key(event_id,tool,args):
    data={"event_id":event_id,"tool":tool,"args":args}
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()

@workflow.defn
class AgentWorkflow:
    def __init__(self):
        self.state={"status":"running","phase":"starting","approval":None,"outcome":None}
        self.decision=None
        self.deadline=None

    @workflow.query
    def status(self) -> dict:
        return self.state

    @workflow.signal
    def decide(self, payload: dict):
        try:
            decision=Approval.model_validate(payload)
        except ValidationError:
            return
        pending=self.state["approval"]
        if (self.state["phase"]!="awaiting_approval" or not pending or self.decision is not None
            or decision.approval_id!=pending["approval_id"] or workflow.now()>=self.deadline):
            return
        self.decision=decision.model_dump()

    async def call(self, name, payload, seconds=15):
        # Retry only a failed Activity, never the whole workflow. Bound both total time and attempts.
        return await workflow.execute_activity(
            name,payload,start_to_close_timeout=timedelta(seconds=seconds),
            schedule_to_close_timeout=timedelta(seconds=seconds*3+5),
            retry_policy=RetryPolicy(initial_interval=timedelta(milliseconds=250),
                                     backoff_coefficient=2,maximum_interval=timedelta(seconds=2),
                                     maximum_attempts=3))

    async def audit(self, req, step, outcome):
        try:
            await self.call("audit",{"event_id":req.event_id,"step":step,"outcome":outcome},3)
        except ActivityError:
            workflow.logger.warning("Audit Activity failed; workflow state remains authoritative")

    async def end(self, req, status, outcome):
        self.state.update(status=status,phase="finished",approval=None,outcome=outcome)
        await self.audit(req,"workflow.finish",outcome)
        return self.state

    @workflow.run
    async def run(self, data: dict) -> dict:
        req=Request.model_validate(data)
        await self.audit(req,"workflow.start","ok")
        observed=None
        try:
            # At most one read, one proposed write, with one schema repair per planning step.
            for step in range(2):
                self.state["phase"]="planning"
                plan=None
                hint=None
                for repair_attempt in range(2):
                    planned=await self.call("plan",{"request":data,"step":step,
                                            "repair":hint,"observation":observed})
                    if planned["valid"]:
                        plan=planned["plan"]
                        break
                    hint=planned["repair"]
                if plan is None:
                    return await self.end(req,"failed","invalid_model_output")
                tool,args=plan["tool"],plan["args"]
                self.state["phase"]="validation"
                identity={"order_id":req.order_id,"customer_id":req.customer_id}
                allowed=(tool=="lookup_order" and args==identity and step==0 and req.goal in ("status","refund"))
                allowed=allowed or (tool=="mcp_policy" and args=={"order_id":req.order_id} and req.goal=="policy" and step==0)
                allowed=allowed or (tool=="refund_order" and args=={**identity,"amount_cents":req.amount_cents}
                    and req.goal=="refund" and observed is not None and observed["refunded_cents"]==0
                    and req.amount_cents<=observed["total_cents"] and step==1)
                if not allowed:
                    await self.audit(req,"policy.check","denied")
                    return await self.end(req,"rejected","policy_denied")
                await self.audit(req,"policy.check","allowed")
                tool_payload={"request":data,"tool":tool,"args":args}
                if tool=="refund_order":
                    key=stable_key(req.event_id,tool,args)
                    self.deadline=workflow.now()+timedelta(seconds=req.approval_timeout_seconds)
                    self.state.update(phase="awaiting_approval",approval={"approval_id":key,"tool":tool,
                        "args":args,"expires_at":self.deadline.isoformat()})
                    await self.audit(req,"approval.requested","waiting")
                    try:
                        remaining=max(timedelta(0),self.deadline-workflow.now())
                        await workflow.wait_condition(lambda:self.decision is not None,timeout=remaining)
                    except TimeoutError:
                        await self.audit(req,"approval.decision","expired")
                        return await self.end(req,"rejected","approval_timeout")
                    await self.audit(req,"approval.decision",self.decision["decision"])
                    if self.decision["decision"]!="approve":
                        return await self.end(req,"rejected","approval_rejected")
                    tool_payload.update(operation_key=key,approval=self.decision)
                    self.state["approval"]=None
                self.state["phase"]="executing"
                result=await self.call("execute_tool",tool_payload,seconds=5)
                if "error" in result:
                    return await self.end(req,"failed",result["error"])
                observed=result["result"]
                if tool=="refund_order":
                    self.state["result"]=observed
                    return await self.end(req,"completed","refund_committed")
                if req.goal in ("status","policy"):
                    self.state["result"]=observed
                    return await self.end(req,"completed","read_completed")
            return await self.end(req,"failed","step_budget_exhausted")
        except ActivityError:
            return await self.end(req,"failed","activity_retries_exhausted")
