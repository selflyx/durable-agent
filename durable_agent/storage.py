"""Sample CRM. The write and operation ledger share one SQLite transaction."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from .contracts import Order, Request, RefundArgs

class Conflict(Exception): pass
class PolicyDenied(Exception): pass

def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

def digest(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()

class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS orders(
                order_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL,
                total_cents INTEGER NOT NULL CHECK(total_cents > 0),
                refunded_cents INTEGER NOT NULL DEFAULT 0
                    CHECK(refunded_cents >= 0 AND refunded_cents <= total_cents));
            CREATE TABLE IF NOT EXISTS requests(
                event_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, trace_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS effects(
                operation_key TEXT PRIMARY KEY, event_id TEXT NOT NULL,
                order_id TEXT NOT NULL REFERENCES orders(order_id),
                payload_hash TEXT NOT NULL, result TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS traces(
                id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL,
                body TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
        finally:
            c.close()

    @contextmanager
    def write(self):
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    def seed(self, order: Order):
        with self.write() as c:
            old = c.execute("SELECT * FROM orders WHERE order_id=?", (order.order_id,)).fetchone()
            if old:
                if old["customer_id"] != order.customer_id or old["total_cents"] != order.total_cents:
                    raise Conflict("order already exists with different data")
                return
            c.execute("INSERT INTO orders(order_id,customer_id,total_cents) VALUES(?,?,?)",
                      (order.order_id, order.customer_id, order.total_cents))

    def register(self, request: Request, trace_id: str):
        h = digest(request.model_dump())
        with self.write() as c:
            row = c.execute("SELECT payload_hash,trace_id FROM requests WHERE event_id=?",
                            (request.event_id,)).fetchone()
            if row:
                if row["payload_hash"] != h:
                    raise Conflict("event ID reused with a different payload")
                return row["trace_id"]
            c.execute("INSERT INTO requests VALUES(?,?,?)", (request.event_id, h, trace_id))
            return trace_id

    def lookup(self, order_id, customer_id):
        with self.connection() as c:
            row = c.execute("SELECT * FROM orders WHERE order_id=? AND customer_id=?",
                            (order_id, customer_id)).fetchone()
            if not row:
                raise PolicyDenied("order not owned by customer")
            return dict(row)

    def refund(self, event_id, key, args: RefundArgs):
        h = digest(args.model_dump())
        with self.write() as c:
            old = c.execute("SELECT payload_hash,result FROM effects WHERE operation_key=?",
                            (key,)).fetchone()
            if old:
                if old["payload_hash"] != h:
                    raise Conflict("operation key reused with different arguments")
                return json.loads(old["result"]), True
            row = c.execute("SELECT * FROM orders WHERE order_id=? AND customer_id=?",
                            (args.order_id, args.customer_id)).fetchone()
            if not row or row["refunded_cents"] != 0 or args.amount_cents > row["total_cents"]:
                raise PolicyDenied("refund is not permitted by current order state")
            result = {"order_id":args.order_id,"amount_cents":args.amount_cents,"operation_key":key}
            c.execute("UPDATE orders SET refunded_cents=? WHERE order_id=?",
                      (args.amount_cents, args.order_id))
            c.execute("INSERT INTO effects VALUES(?,?,?,?,?)",
                      (key, event_id, args.order_id, h, canonical(result)))
            return result, False

    def snapshot(self, order_id, customer_id):
        row = self.lookup(order_id, customer_id)
        with self.connection() as c:
            effects = c.execute("SELECT operation_key,event_id,result FROM effects WHERE order_id=?",
                                (order_id,)).fetchall()
        return {**row, "effect_count":len(effects),
                "effects":[{"operation_key":e["operation_key"],"event_id":e["event_id"],
                            "result":json.loads(e["result"])} for e in effects]}

    def record_trace(self, event_id, event):
        with self.write() as c:
            c.execute("INSERT INTO traces(event_id,body) VALUES(?,?)",
                      (event_id, canonical(event)))

    def traces(self, event_id):
        with self.connection() as c:
            return [json.loads(r[0]) for r in c.execute(
                "SELECT body FROM traces WHERE event_id=? ORDER BY id", (event_id,))]
