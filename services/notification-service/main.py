"""Consumes bank.events (transfer.completed, user.login) from RabbitMQ and records notifications.
The transfer API never waits for this service; the durable queue holds events while it is down."""
import json
import os
import threading
import time

import pika
from fastapi import Depends
from psycopg.types.json import Jsonb

from common import EXCHANGE, User, correlation_id, create_app, current_user, db_check, log, make_pool

QUEUE = "notification-service"
BINDINGS = ("transfer.completed", "user.login")

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications(
  id BIGSERIAL PRIMARY KEY,
  event_id TEXT UNIQUE NOT NULL,
  user_id UUID,
  event_type TEXT NOT NULL,
  channel TEXT NOT NULL DEFAULT 'IN_APP',
  message TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now());
"""
pool = make_pool(SCHEMA)
app = create_app("notification-service", health_check=db_check(pool))


def notifications_for(evt: dict) -> list[tuple]:
    """(event_id, user_id, message) rows; event_id is unique so redelivered events are not duplicated."""
    if evt["type"] == "transfer.completed":
        return [
            (f"{evt['event_id']}:debit", evt["from_user_id"],
             f"INR {evt['amount']} sent from account ...{evt['from_account_number'][-4:]} "
             f"to ...{evt['to_account_number'][-4:]} (ref {evt['request_id']})"),
            (f"{evt['event_id']}:credit", evt["to_user_id"],
             f"INR {evt['amount']} received in account ...{evt['to_account_number'][-4:]} "
             f"from ...{evt['from_account_number'][-4:]} (ref {evt['request_id']})"),
        ]
    if evt["type"] == "user.login":
        return [(evt["event_id"], evt["user_id"], f"New login to your account at {evt['occurred_at']}")]
    return []


def on_message(ch, method, props, body):
    correlation_id.set((props.headers or {}).get("X-Correlation-Id", "-"))
    try:
        evt = json.loads(body)
        rows = notifications_for(evt)
    except (ValueError, KeyError) as e:
        log.error("dropping malformed event: %s", e)
        ch.basic_ack(method.delivery_tag)
        return
    try:
        with pool.connection() as conn:
            for event_id, user_id, message in rows:
                conn.execute("INSERT INTO notifications(event_id,user_id,event_type,message,payload) "
                             "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (event_id) DO NOTHING",
                             (event_id, user_id, evt["type"], message, Jsonb(evt)))
        ch.basic_ack(method.delivery_tag)
        log.info("recorded %d notification(s) for %s", len(rows), evt["type"])
    except Exception as e:
        log.warning("db error, requeueing event: %s", e)
        time.sleep(1)
        ch.basic_nack(method.delivery_tag, requeue=True)


def consume_forever():
    while True:
        try:
            conn = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
            ch = conn.channel()
            ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
            ch.queue_declare(QUEUE, durable=True)
            for key in BINDINGS:
                ch.queue_bind(QUEUE, EXCHANGE, routing_key=key)
            ch.basic_qos(prefetch_count=10)
            ch.basic_consume(QUEUE, on_message)
            log.info("consuming %s", ", ".join(BINDINGS))
            ch.start_consuming()
        except Exception as e:
            log.warning("broker connection lost (%s); reconnecting", e)
            time.sleep(3)


threading.Thread(target=consume_forever, daemon=True, name="consumer").start()


@app.get("/notifications")
def list_notifications(user: User = Depends(current_user)):
    with pool.connection() as conn:
        if user.is_admin:
            rows = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 100").fetchall()
        else:
            rows = conn.execute("SELECT * FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 50",
                                (user.id,)).fetchall()
    return [{"id": r["id"], "event_type": r["event_type"], "channel": r["channel"], "message": r["message"],
             "user_id": str(r["user_id"]) if r["user_id"] else None, "created_at": r["created_at"]} for r in rows]
