"""Nondeterministic model/tool I/O stays outside workflow replay."""
import asyncio
import os
import signal
from datetime import timedelta
from temporalio import activity
from temporalio.exceptions import ApplicationError
from pydantic import ValidationError
from .contracts import Request, LookupArgs, RefundArgs, PolicyArgs, LookupResult, RefundResult, PolicyResult
from .providers import parse_plan, RateLimited
from .storage import PolicyDenied, Conflict, digest
from .mcp_tools import lookup_policy

class AgentActivities:
    def __init__(self, store, provider, telemetry):
        self.store=store
        self.provider=provider
        self.telemetry=telemetry

    @activity.defn
    async def plan(self, data: dict) -> dict:
        req=Request.model_validate(data["request"])
        attempt=activity.info().attempt
        with self.telemetry.step(req.event_id,"model.plan",attempt) as span:
            try:
                reply=await self.provider.generate(req,data["step"],data["repair"],attempt,data["observation"])
            except TimeoutError as e:
                span["fault"]="provider_timeout"
                raise ApplicationError("provider timeout",type="ProviderTimeout") from e
            except RateLimited as e:
                span["fault"]="rate_limit"
                raise ApplicationError("provider rate limited",type="RateLimited",
                                       next_retry_delay=timedelta(seconds=1)) from e
            except Exception:
                # Do not propagate vendor response bodies (which may contain sensitive request details).
                raise ApplicationError("provider call failed",type="ProviderError",non_retryable=True) from None
            span.update(provider_response=True,input_tokens=reply.input_tokens,output_tokens=reply.output_tokens,
                        estimated_cost_usd=reply.estimated_cost_usd)
            try:
                result=parse_plan(reply.text)
                # Validate arguments for known tools, not merely JSON syntax.
                schema={"lookup_order":LookupArgs,"refund_order":RefundArgs,"mcp_policy":PolicyArgs}.get(result.tool)
                if schema:
                    schema.model_validate(result.args)
            except ValidationError:
                span["outcome"]="invalid_schema"
                return {"valid":False,"repair":"Output must match tool and typed args schema."}
            span["tool"]=result.tool
            return {"valid":True,"plan":result.model_dump()}

    @activity.defn
    async def execute_tool(self, data: dict) -> dict:
        req=Request.model_validate(data["request"])
        tool=data["tool"]
        args=data["args"]
        attempt=activity.info().attempt
        with self.telemetry.step(req.event_id,"tool."+tool,attempt) as span:
            try:
                if tool=="lookup_order":
                    parsed=LookupArgs.model_validate(args)
                    if parsed.order_id!=req.order_id or parsed.customer_id!=req.customer_id:
                        raise PolicyDenied("lookup scope mismatch")
                    raw=self.store.lookup(parsed.order_id,parsed.customer_id)
                    if req.fault=="malformed_tool_output":
                        raw={"unexpected":"shape"}
                    return {"result":LookupResult.model_validate(raw).model_dump()}
                if tool=="mcp_policy" and req.goal=="policy":
                    parsed=PolicyArgs.model_validate(args)
                    if parsed.order_id!=req.order_id:
                        raise PolicyDenied("MCP order scope mismatch")
                    raw=await lookup_policy(parsed.order_id)
                    return {"result":PolicyResult.model_validate(raw).model_dump()}
                if tool=="refund_order" and req.goal=="refund":
                    parsed=RefundArgs.model_validate(args)
                    expected={"order_id":req.order_id,"customer_id":req.customer_id,
                              "amount_cents":req.amount_cents}
                    expected_key=digest({"event_id":req.event_id,"tool":tool,"args":expected})
                    if parsed.model_dump()!=expected or data.get("operation_key")!=expected_key:
                        raise PolicyDenied("operation scope or key mismatch")
                    approval=data.get("approval")
                    if not approval or approval.get("decision")!="approve" or approval.get("approval_id")!=expected_key:
                        raise PolicyDenied("missing matching approval")
                    raw,dedup=self.store.refund(req.event_id,expected_key,parsed)
                    span["deduplicated"]=dedup
                    span["operation_key"]=expected_key
                    # Test the exact dangerous window: DB commit, then no Activity completion.
                    if req.fault in ("crash_after_commit","kill_worker") and attempt==1:
                        kill=req.fault=="kill_worker"
                        self.store.record_trace(req.event_id,{"step":"fault.after_commit","attempt":attempt,
                            "trace_id":span["trace_id"],"operation_key":expected_key,"outcome":"worker_killed" if kill else "waiting_for_worker_kill",
                            "input_tokens":None,"output_tokens":None,"estimated_cost_usd":None,"latency_ms":None})
                        if kill: os.kill(os.getpid(),getattr(signal,"SIGKILL",signal.SIGTERM))
                        await asyncio.sleep(120)
                    return {"result":RefundResult.model_validate(raw).model_dump()}
                raise PolicyDenied("tool not allowed")
            except (PolicyDenied,Conflict) as e:
                span["outcome"]="policy_denied"
                return {"error":"policy_denied"}
            except (ValidationError,ValueError):
                span["outcome"]="invalid_tool_output"
                return {"error":"invalid_tool_output"}

    @activity.defn
    async def audit(self, data: dict) -> None:
        with self.telemetry.step(data["event_id"],data["step"],activity.info().attempt) as span:
            span["outcome"]=data["outcome"]
