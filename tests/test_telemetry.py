from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from durable_agent.storage import Store
from durable_agent.telemetry import Telemetry,trace_id

def test_actual_otel_span_matches_local_trace(tmp_path):
    store=Store(tmp_path/"otel.db")
    provider=TracerProvider()
    exporter=InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    with Telemetry(store,provider.get_tracer("test")).step("event","model.plan") as data:
        data["input_tokens"]=7
        data["output_tokens"]=2
    span=exporter.get_finished_spans()[0]
    assert f"{span.context.trace_id:032x}"==trace_id("event")
    assert span.attributes["agent.input_tokens"]==7
    assert store.traces("event")[0]["latency_ms"]>=0
    provider.shutdown()
