"""One provider interface. Sample mode does not call a model or invent usage."""
import json
import os
from dataclasses import dataclass, replace
from typing import Protocol
from .contracts import Request, Plan
from pydantic import ValidationError

@dataclass
class ModelReply:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None

class Provider(Protocol):
    async def generate(self, request: Request, step: int, repair: str | None,
                       attempt: int, observation: dict | None) -> ModelReply: ...

def strip_fences(text: str) -> str:
    # Adapted from temporal-community/temporal-ai-agent, activities/tool_activities.py
    # Copyright (c) 2025 Steve Androulakis; MIT; see LICENSES/temporal-ai-agent.txt.
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        first, _, rest = text.partition("\n")
        if first in ("```json", "```"):
            text = rest[:-3].strip()
    return text

def parse_plan(text: str) -> Plan:
    return Plan.model_validate_json(strip_fences(text))

class ScriptedProvider:
    async def generate(self, request, step, repair, attempt, observation):
        fault=request.fault
        if step==0 and not repair and attempt==1:
            if fault=="provider_timeout": raise TimeoutError("injected provider timeout")
            if fault=="rate_limit": raise RateLimited()
            if fault=="malformed_json": return ModelReply("{invalid")
            if fault=="invalid_schema": return ModelReply('{"tool":"lookup_order","args":[]}')
            if fault=="wrong_tool": return ModelReply(json.dumps(
                {"tool":"delete_order","args":{"order_id":request.order_id}}))
        if fault=="invalid_schema_always": return ModelReply('{"tool":3,"args":{}}')
        args={"order_id":request.order_id,"customer_id":request.customer_id}
        if request.goal=="policy":
            return ModelReply(json.dumps({"tool":"mcp_policy","args":{"order_id":request.order_id}}))
        if request.goal=="status" or step==0:
            return ModelReply(json.dumps({"tool":"lookup_order","args":args}))
        return ModelReply(json.dumps({"tool":"refund_order","args":{**args,"amount_cents":request.amount_cents}}))

class RateLimited(Exception): pass

def normalize_model(model: str) -> str:
    """Explicit vendor routing for user-facing model names."""
    if model.startswith(("anthropic/", "openai/")):
        return model
    if model.startswith("claude"):
        return "anthropic/" + model
    if model.startswith("gpt"):
        return "openai/" + model
    raise ValueError("LLM_MODEL must be claude*, gpt*, anthropic/* or openai/*")

def sample_faults_enabled() -> bool:
    return os.environ.get("AGENT_SAMPLE_FAULTS") == "1"

class LiteLLMProvider:
    def __init__(self, model: str, allow_sample_faults: bool = False):
        self.model=normalize_model(model)
        self.allow_sample_faults=allow_sample_faults

    async def generate(self, request, step, repair, attempt, observation):
        # No API call in workflow code; provider lives exclusively inside Activities.
        if request.fault != "none" and not self.allow_sample_faults:
            raise ValueError("Live sample fault injection is disabled")
        first = step == 0 and not repair and attempt == 1
        if first and request.fault == "provider_timeout":
            raise TimeoutError("injected provider timeout before model call")
        if first and request.fault == "rate_limit":
            raise RateLimited()
        import litellm
        litellm.suppress_debug_info = True
        schema = {
            "lookup_order":{"order_id":"string", "customer_id":"string"},
            "refund_order":{"order_id":"string", "customer_id":"string", "amount_cents":"integer"},
            "mcp_policy":{"order_id":"string"},
        }
        prompt = (
            "Return one JSON object with keys tool and args and no extra keys. "
            "Choose only an allowed tool. Look up an order before refunding it. "
            "For goal=status return lookup_order; for goal=policy return mcp_policy. "
            "For refund at step=0 return lookup_order, at step=1 return refund_order. "
            "Use exactly the identifiers and integer amount in the request, never invent arguments. "
            "Tool schemas: "+json.dumps(schema)
        )
        payload={"request":request.model_dump(exclude={"fault","approval_timeout_seconds"}),
                 "step":step,"observation":observation,"repair":repair}
        try:
            response=await litellm.acompletion(
                model=self.model, messages=[{"role":"system","content":prompt},
                {"role":"user","content":json.dumps(payload)}], max_tokens=512,
                timeout=12, num_retries=0)
        except litellm.RateLimitError as exc:
            raise RateLimited() from exc
        except litellm.Timeout as exc:
            raise TimeoutError("provider deadline") from exc
        usage=getattr(response,"usage",None)
        try:
            estimated=float(litellm.completion_cost(completion_response=response))
        except Exception:
            estimated=None
        reply = ModelReply(response.choices[0].message.content or "",
                           getattr(usage,"prompt_tokens",None),
                           getattr(usage,"completion_tokens",None),estimated)
        # Corrupt a real returned response only in an explicitly enabled sample run.
        # Retain actual provider usage and cost fields; do not substitute scripted plans.
        if request.fault == "invalid_schema_always":
            return replace(reply, text='{"tool":3,"args":{}}')
        if first and request.fault == "malformed_json":
            return replace(reply, text="{invalid")
        if first and request.fault == "invalid_schema":
            return replace(reply, text='{"tool":"lookup_order","args":[]}')
        if first and request.fault == "wrong_tool":
            return replace(reply, text=json.dumps(
                {"tool":"delete_order","args":{"order_id":request.order_id}}))
        return reply

def provider_from_env():
    mode=os.environ.get("AGENT_PROVIDER","scripted")
    if mode=="scripted":
        return ScriptedProvider()
    if mode=="litellm":
        return LiteLLMProvider(os.environ["LLM_MODEL"],sample_faults_enabled())
    raise ValueError("AGENT_PROVIDER must be scripted or litellm")
