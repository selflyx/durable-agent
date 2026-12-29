"""Versioned, strict wire contracts; deterministic validation shared by API and worker."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1"
TASK_QUEUE = "durable-agent"
Fault = Literal["none", "provider_timeout", "rate_limit", "malformed_json",
                "invalid_schema", "invalid_schema_always", "wrong_tool",
                "malformed_tool_output", "crash_after_commit", "kill_worker"]

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

class Request(Strict):
    event_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    order_id: str = Field(min_length=1, max_length=80)
    customer_id: str = Field(min_length=1, max_length=80)
    goal: Literal["refund", "status", "policy"]
    amount_cents: int = Field(default=0, ge=0, le=1_000_000)
    approval_timeout_seconds: int = Field(default=30, ge=1, le=3600)
    fault: Fault = "none"

    @model_validator(mode="after")
    def check_amount(self):
        if (self.goal == "refund") != (self.amount_cents > 0):
            raise ValueError("Only refund goals require a positive amount")
        return self

class Order(Strict):
    order_id: str = Field(min_length=1, max_length=80)
    customer_id: str = Field(min_length=1, max_length=80)
    total_cents: int = Field(gt=0, le=1_000_000)

class Plan(Strict):
    tool: str = Field(min_length=1, max_length=40)
    args: dict

class LookupArgs(Strict):
    order_id: str
    customer_id: str

class RefundArgs(LookupArgs):
    amount_cents: int = Field(gt=0, le=1_000_000)

class PolicyArgs(Strict):
    order_id: str

class Approval(Strict):
    approval_id: str
    decision: Literal["approve", "reject"]
    actor: str = Field(min_length=1, max_length=80)

class LookupResult(Strict):
    order_id: str
    customer_id: str
    total_cents: int
    refunded_cents: int

class RefundResult(Strict):
    order_id: str
    amount_cents: int
    operation_key: str

class PolicyResult(Strict):
    order_id: str
    policy: str
