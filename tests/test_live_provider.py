import pytest
import litellm
from types import SimpleNamespace
from durable_agent.contracts import Request
from durable_agent.providers import LiteLLMProvider, RateLimited, normalize_model

def request(fault="none"):
    return Request(event_id="test-live",order_id="order",customer_id="customer",goal="refund",amount_cents=300,fault=fault)

@pytest.fixture
def reply(monkeypatch):
    calls=[]
    async def completion(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"tool":"lookup_order","args":{"order_id":"order","customer_id":"customer"}}'))],usage=SimpleNamespace(prompt_tokens=12,completion_tokens=4))
    monkeypatch.setattr(litellm,"acompletion",completion)
    monkeypatch.setattr(litellm,"completion_cost",lambda **_: .002)
    return calls

def test_model_routing():
    assert normalize_model("claude-sonnet-5-5")=="anthropic/claude-sonnet-5-5"
    assert normalize_model("gpt-test")=="openai/gpt-test"
    with pytest.raises(ValueError): normalize_model("unknown")

@pytest.mark.asyncio
@pytest.mark.parametrize("fault,error",[("rate_limit",RateLimited),("provider_timeout",TimeoutError)])
async def test_live_retry_injection_before_real_call(reply,fault,error):
    provider=LiteLLMProvider("claude-sonnet-5-5",True)
    with pytest.raises(error): await provider.generate(request(fault),0,None,1,None)
    assert not reply
    result=await provider.generate(request(fault),0,None,2,None)
    assert len(reply)==1 and result.input_tokens==12

@pytest.mark.asyncio
@pytest.mark.parametrize("fault",["malformed_json","invalid_schema","invalid_schema_always","wrong_tool"])
async def test_live_corruption_retains_real_response_usage(reply,fault):
    result=await LiteLLMProvider("gpt-test",True).generate(request(fault),0,None,1,None)
    assert len(reply)==1
    assert result.input_tokens==12 and result.output_tokens==4 and result.estimated_cost_usd==.002
    assert result.text!= '{"tool":"lookup_order","args":{"order_id":"order","customer_id":"customer"}}'

@pytest.mark.asyncio
async def test_live_faults_require_explicit_opt_in(reply):
    with pytest.raises(ValueError): await LiteLLMProvider("gpt-test").generate(request("wrong_tool"),0,None,1,None)
    assert not reply
