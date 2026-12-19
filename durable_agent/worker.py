"""Run a real Temporal worker as an independent process."""
import asyncio
import os
from temporalio.client import Client
from temporalio.worker import Worker
from .activities import AgentActivities
from .contracts import TASK_QUEUE
from .providers import provider_from_env
from .storage import Store
from .telemetry import init_tracing, Telemetry
from .workflow import AgentWorkflow

async def connect():
    for i in range(45):
        try:
            return await Client.connect(os.environ.get("TEMPORAL_ADDRESS","127.0.0.1:7233"))
        except Exception:
            if i==44: raise
            await asyncio.sleep(1)

async def main():
    client=await connect()
    store=Store(os.environ.get("AGENT_DB","./data/sample.db"))
    tracer=init_tracing(os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))
    acts=AgentActivities(store,provider_from_env(),Telemetry(store,tracer))
    worker=Worker(client,task_queue=TASK_QUEUE,workflows=[AgentWorkflow],
                  activities=[acts.plan,acts.execute_tool,acts.audit])
    print("durable-agent worker ready",flush=True)
    await worker.run()

if __name__=="__main__":
    asyncio.run(main())
