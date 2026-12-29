"""Run as a separate process in the Store image. Durable claims, bounded retries."""

import time
from uuid import uuid4

from app import shadow_protocol as bridge
from . import admin
from .service import run, now, save, source, settings, event, configured, PAID, TERMINAL
from .acquiring import check, Problem
from .shadow import ShadowError


def claim(db):
    lease = str(uuid4())
    with db.begin() as c:
        row = (
            run(
                c,
                """WITH job AS (
              SELECT id FROM store.pay_orders WHERE (due<=:t AND lease IS NULL) OR (lease IS NOT NULL AND lease_until<=:t)
              ORDER BY due,created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            UPDATE store.pay_orders o SET lease=:lease,lease_until=:t+120,due=NULL
              FROM job WHERE o.id=job.id RETURNING o.body,o.account_id""",
                t=now(),
                lease=lease,
            )
            .mappings()
            .one_or_none()
        )
    return (row["body"], row["account_id"], lease) if row else None


def lock(c, o, lease):
    check(
        run(
            c,
            """SELECT 1 FROM store.pay_orders WHERE id=:oid AND lease=:lease
               AND body->>'attempt'=:ext AND lease_until>:t FOR UPDATE""",
            oid=o["order_id"],
            lease=lease,
            ext=o["attempt"],
            t=now(),
        ).scalar(),
        "lease_lost",
    )


def finish(c, o, delay):
    o["failures"] = 0
    save(c, o, None if delay is None else now() + delay, release=True)


def inventory(c, o):
    if o["mode"] == "b2c":
        bridge.lock(c)
        o["inventory"] = run(
            c,
            """SELECT state FROM store.shadow_bridge_orders_v1
            WHERE id=:sid""",
            sid=o["shadow_id"],
        ).scalar_one()


def cancel_local(c, o):
    # Only before createOrder was ever dispatched, or after a terminal bank read.
    check(not o["create_sent"] or o["payment"] in TERMINAL)
    if o["mode"] == "b2c" and o["inventory"] in ("pending_inventory", "inventory_confirmed"):
        bridge.advance_lifecycle(c, o["shadow_id"], "cancelled")
        inventory(c, o)
    o.update(state="cancelled", payment_url=None)
    if o["payment"] not in TERMINAL:
        o["payment"] = "expired"
    event(c, o["order_id"], "store", "cancelled")
    finish(c, o, 5 if o["inventory"] == "pending_inventory" else None)


def before_create(c, svc, o, lease):
    lock(c, o, lease)
    inventory(c, o)
    cfg = settings(c)
    if o["inventory"] == "inventory_rejected":
        o["payment"] = "failed"
        cancel_local(c, o)
        return False
    if not o["create_sent"] and (
        o["expires"] <= now() or not cfg["enabled"] or cfg["version"] != o["version"]
    ):
        cancel_local(c, o)
        return False
    if o["inventory"] == "pending_inventory":
        finish(c, o, 3)
        return False
    check(o["inventory"] in ("inventory_confirmed", "ozon"))
    if o["create_sent"]:
        # Lost response. Same immutable extId, never a new attempt on timeout.
        return True
    try:
        lines = svc.validate(c, source(o["lines"]), o["mode"], exclude=o["order_id"], admitted=True)
        check(lines == o["lines"], "price_changed")
    except (Problem, ShadowError) as err:
        if str(err) in ("insufficient_stock", "price_changed", "delivery_unavailable", "conflict"):
            event(c, o["order_id"], "store", "recheck_failed", str(err))
            o["payment"] = "failed"
            cancel_local(c, o)
            return False
        raise
    o["create_sent"] = True
    save(c, o, None)
    event(c, o["order_id"], "store", "create_dispatched")
    return True


def apply_payment(db, svc, o, aid, lease):
    snap = svc.bank.snapshot(o)
    old = o["payment"]
    check(old not in PAID or snap["payment"] in PAID, "state_regression")
    check(snap["refunded_minor"] >= o["refunded_minor"], "state_regression")
    check(old not in TERMINAL or snap["payment"] == old, "state_regression")
    o.update(snap)
    oid = o["order_id"]
    cancel = False
    with db.begin() as c:
        run(c, "SELECT id FROM store.customer_accounts WHERE id=:a FOR UPDATE", a=aid)
        lock(c, o, lease)
        inventory(c, o)
        run(
            c,
            "UPDATE store.pay_attempts SET pay_id=:pid WHERE ext_id=:ext",
            pid=o["pay_id"],
            ext=o["attempt"],
        )
        if old != o["payment"]:
            event(c, oid, "ozon", o["payment"])
        if o["payment"] in TERMINAL:
            cancel_local(c, o)
            return False
        if o["payment"] == "review":
            o["state"] = "review"
            finish(c, o, 180)
            return False
        if o["payment"] == "pending":
            cfg = settings(c)
            cancel = o.get("cancel_sent") or o["expires"] <= now() or not cfg["enabled"]
            if not cancel:
                try:
                    current = svc.validate(c, source(o["lines"]), o["mode"], exclude=oid, admitted=True)
                    cancel = current != o["lines"]
                except (Problem, ShadowError):
                    cancel = True
            if cancel:
                o["payment_url"] = None
            o["state"] = "awaiting_payment"
            if cancel and o["remote_status"] == "STATUS_PAYMENT_PENDING" and not o.get("cancel_sent"):
                o["cancel_sent"] = True
                event(c, oid, "store", "cancel_dispatched")
                save(c, o, None)
            else:
                finish(c, o, 6)
                return False
        else:
            if old not in PAID:
                # The customer may have edited the cart since leaving for payment.
                for ean, stamp in o["cart_stamps"].items():
                    run(
                        c,
                        """DELETE FROM store.customer_cart_items WHERE account_id=:a
                       AND ean=:e AND updated_at::text=:stamp""",
                        a=aid,
                        e=ean,
                        stamp=stamp,
                    )
            if o["state"] not in ("complete", "review"):
                o["state"] = "processing"
            save(c, o, None)
    if cancel:
        svc.bank.call("cancelOrder", id=o["pay_id"])
        # Even a successful cancellation response is not proof of terminal nonpayment.
        with db.begin() as c:
            lock(c, o, lease)
            finish(c, o, 1)
        return False
    return True


def confirmed(cmd, o):
    data = cmd["input"]
    if data["action"] in ("unshipped", "return_requested"):
        return o["inventory"] == cmd["params"]["target"]
    if data["action"] == "cancel_shipment":
        return any(s["id"] == data["shipment_id"] and s["status"] == "cancelled" for s in o["shipments"])
    if data["action"] == "pack":
        return bool(o["shipments"]) and all(
            s["status"] in ("pending", "packing", "shipped", "transit", "delivered") for s in o["shipments"]
        )
    left = {p["id"]: p["left"] for group in o["positions"].values() for p in group}
    return all(left.get(p["id"]) == 0 for p in cmd["params"]["positions"])


def deliveries(db, svc, o, lease):
    posts = svc.bank.postings(o)
    statuses = {s["status"] for s in posts}
    status = next(iter(statuses)) if len(statuses) == 1 else "mixed" if statuses else "pending"
    if status == "draft" and o["mode"] == "b2c":
        o["methods"] = svc.bank.methods()
    links = None
    error = None
    if o["mode"] == "seller" and posts:
        try:
            tracking = {}
            links = svc.shadow.link(
                o.get("delivery_number"), [s["id"] for s in posts], o["lines"], tracking=tracking
            )
            if links:
                for s in posts:
                    if s["id"] in tracking:
                        s["tracking_number"] = tracking[s["id"]]
        except ShadowError as err:
            error = str(err)
    oid = o["order_id"]
    dispatch = None
    with db.begin() as c:
        lock(c, o, lease)
        inventory(c, o)
        if o["shipments"] != posts:
            event(c, oid, "ozon", status)
        if o["mode"] == "seller":
            if links:
                if links != o.get("links"):
                    event(c, oid, "shadow", "linked")
                    o.update(links=links, linked_at=now())
            else:
                o.pop("linked_at", None)
                o.pop("links", None)
                if error and o.get("link_error") != error:
                    event(c, oid, "shadow", "link", error)
            o["link_error"] = error
        elif o["inventory"] == "inventory_confirmed" and statuses & {"shipped", "transit", "delivered"}:
            bridge.advance_lifecycle(c, o["shadow_id"], "handed_off")
            inventory(c, o)
            event(c, oid, "shadow", "handed_off")
        o.update(delivery=status, shipments=posts)
        if status == "delivered" and o["inventory"] != "return_requested" and (o["mode"] == "b2c" or links):
            o["state"] = "complete"
        elif status == "cancelled" and o["payment"] == "refunded":
            # Never restore physical stock merely because money was refunded.
            o["state"] = "cancelled" if o["mode"] == "seller" or o["inventory"] == "cancelled" else "review"
        cmd = (
            run(
                c,
                """SELECT id,body,state FROM store.pay_commands WHERE order_id=:oid
                     AND state<>'confirmed' FOR UPDATE""",
                oid=oid,
            )
            .mappings()
            .one_or_none()
        )
        if cmd:
            task = cmd["body"]
            if confirmed(task, o):
                run(c, "UPDATE store.pay_commands SET state='confirmed' WHERE id=:id", id=cmd["id"])
                event(c, oid, "ozon", task["method"] + "_confirmed")
            elif cmd["state"] == "queued":
                try:
                    check(admin.request(o, task["input"]) == (task["method"], task["params"]))
                    check(task["prior"] == o["refunded_minor"])
                    if task["method"] == "createPostings":
                        o["pack_sent"] = True
                    dispatch = task
                except Problem as ex:
                    event(c, oid, "store", "command_blocked", str(ex))
                if dispatch and dispatch["method"] in ("shadow_cancel", "shadow_return"):
                    # An explicit owner decision, rechecked against a fresh Pay and Delivery read.
                    # Advance only through Store's existing transactional Shared protocol.
                    bridge.advance_lifecycle(c, o["shadow_id"], dispatch["params"]["target"])
                    inventory(c, o)
                    check(confirmed(task, o))
                    o["state"] = "cancelled" if o["inventory"] == "cancelled" else "review"
                    run(c, "UPDATE store.pay_commands SET state='confirmed' WHERE id=:id", id=cmd["id"])
                    event(c, oid, "shadow", o["inventory"])
                    finish(c, o, 30)
                    return
                run(
                    c,
                    "UPDATE store.pay_commands SET state=:s WHERE id=:id",
                    s="sent" if dispatch else "review",
                    id=cmd["id"],
                )
                if dispatch:
                    event(c, oid, "store", task["method"] + "_dispatched")
            elif cmd["state"] == "sent":
                # Non-idempotent shipping operations must not be sent twice.
                run(c, "UPDATE store.pay_commands SET state='review' WHERE id=:id", id=cmd["id"])
                event(c, oid, "store", "command_pending", "review")
        if not dispatch:
            delay = 15 if cmd or status in ("draft", "pending") or error else 120
            if o["state"] in ("complete", "cancelled") and not cmd and not error:
                delay = 3600 if now() - o["created_at"] < 90 * 86400 else None
            finish(c, o, delay)
            return
        save(c, o, None)
    svc.bank.call(dispatch["method"], **dispatch["params"])
    with db.begin() as c:
        lock(c, o, lease)
        finish(c, o, 2)


def process(db, svc, o, aid, lease):
    check(o["merchant"] == svc.bank.merchant, "configuration_mismatch")
    if not o["pay_id"]:
        recovery = o["create_sent"]
        with db.begin() as c:
            if not before_create(c, svc, o, lease):
                return
        if not recovery or now() < o["expires"]:
            o["pay_id"] = svc.bank.create(o)
            with db.begin() as c:
                lock(c, o, lease)
                run(
                    c,
                    "UPDATE store.pay_attempts SET pay_id=:p WHERE ext_id=:x",
                    p=o["pay_id"],
                    x=o["attempt"],
                )
                save(c, o, None)
    if apply_payment(db, svc, o, aid, lease):
        deliveries(db, svc, o, lease)


def tick(db, svc):
    task = claim(db)
    if not task:
        return False
    try:
        process(db, svc, *task)
    except Exception as exc:
        # Never log HTTP bodies, DB parameters, DSNs or provider errors.
        code = str(exc) if isinstance(exc, (Problem, ShadowError, bridge.Reject)) else "unavailable"
        with db.begin() as c:
            data = run(
                c,
                "SELECT body FROM store.pay_orders WHERE id=:oid AND lease=:lease FOR UPDATE",
                oid=task[0]["order_id"],
                lease=task[2],
            ).scalar_one_or_none()
            if data:
                data["failures"] = min(10, data["failures"] + 1)
                data["payment_url"] = None
                if code in (
                    "identity_mismatch",
                    "amount_mismatch",
                    "configuration_mismatch",
                    "state_regression",
                    "warehouse_mismatch",
                    "invalid_link",
                    "conflict",
                ):
                    data["state"] = "review"
                event(c, data["order_id"], "worker", "retry", code)
                save(c, data, now() + min(300, 2 ** data["failures"]), release=True)
    return True


def main():
    from app.db import engine

    svc = configured()
    if not svc:
        raise SystemExit("Payment worker disabled")
    db = engine()
    while True:
        try:
            if not tick(db, svc):
                time.sleep(2)
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    main()
