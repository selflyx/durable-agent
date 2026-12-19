"""OpenTelemetry spans and a local, sanitized evidence log."""
import hashlib
import logging
import time
from contextlib import contextmanager
from opentelemetry import trace
from opentelemetry.trace import SpanContext, TraceFlags, TraceState, NonRecordingSpan
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

log=logging.getLogger(__name__)

def init_tracing(endpoint=None):
    provider=TracerProvider(resource=Resource.create({"service.name":"durable-agent"}))
    if endpoint:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    return trace.get_tracer("selflyx.durable_agent")

def trace_id(event_id):
    # Sample run IDs are stable across worker processes. No customer payload is included.
    return hashlib.sha256(("durable-agent:"+event_id).encode()).hexdigest()[:32]

class Telemetry:
    def __init__(self, store, tracer=None):
        self.store=store
        self.tracer=tracer or trace.get_tracer("selflyx.durable_agent")
    @contextmanager
    def step(self,event_id,name,attempt=1):
        started=time.monotonic()
        tid=trace_id(event_id)
        context=trace.set_span_in_context(NonRecordingSpan(SpanContext(
            trace_id=int(tid,16), span_id=int(tid[:16],16), is_remote=True,
            trace_flags=TraceFlags(TraceFlags.SAMPLED), trace_state=TraceState())))
        result={"step":name,"attempt":attempt,"trace_id":tid,"started_at":time.time(),
                "input_tokens":None,"output_tokens":None,"estimated_cost_usd":None,
                "outcome":"ok"}
        with self.tracer.start_as_current_span(name,context=context,
                                               record_exception=False,set_status_on_exception=False) as span:
            span.set_attribute("agent.run_id",event_id)
            span.set_attribute("agent.attempt",attempt)
            try:
                yield result
            except BaseException as e:
                result["outcome"]="error"
                result["error_type"]=type(e).__name__
                span.set_status(trace.Status(trace.StatusCode.ERROR,type(e).__name__))
                raise
            finally:
                result["latency_ms"]=round((time.monotonic()-started)*1000,3)
                for k,v in result.items():
                    if v is not None and isinstance(v,(str,int,float,bool)):
                        span.set_attribute("agent."+k,v)
                try:
                    self.store.record_trace(event_id,result)
                except Exception:
                    log.exception("Local telemetry persistence failed")
