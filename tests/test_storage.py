import pytest
from durable_agent.contracts import Order, Request, RefundArgs
from durable_agent.storage import Store, Conflict, PolicyDenied

def test_duplicate_event(tmp_path):
    s=Store(tmp_path/"db")
    r=Request(event_id="e",order_id="o",customer_id="c",goal="status")
    assert s.register(r,"trace")=="trace"
    assert s.register(r,"other")=="trace"
    with pytest.raises(Conflict):
        s.register(r.model_copy(update={"customer_id":"x"}),"other")

def test_atomic_refund_deduplicates(tmp_path):
    s=Store(tmp_path/"db")
    s.seed(Order(order_id="o",customer_id="c",total_cents=1000))
    args=RefundArgs(order_id="o",customer_id="c",amount_cents=300)
    first,duplicate=s.refund("e","same",args)
    assert not duplicate
    assert s.refund("e","same",args)==(first,True)
    assert s.snapshot("o","c")["effect_count"]==1
    with pytest.raises(Conflict): s.refund("e","same",args.model_copy(update={"amount_cents":400}))
    with pytest.raises(PolicyDenied): s.refund("new","different",args)
