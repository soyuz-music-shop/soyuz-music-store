"""Owner-only commands. All external effects run in the reconciler."""

from .service import run, settings, public, now, event, encode, uid
from .acquiring import check, PAYER, PROVIDER, dimensions, money


def dashboard(c, svc):
    cfg = settings(c)
    catalog = dict(
        run(
            c,
            """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE a.price_source='avito') AS avito,
               count(*) FILTER (WHERE a.price_source='formula') AS formula,
               count(*) FILTER (WHERE a.price_minor IS NULL) AS missing,
               count(*) FILTER (WHERE s.quantity>0) AS available,
               (SELECT items_count FROM store.pay_catalog_batch) AS source_count,
               (SELECT extract(epoch FROM generated_at)::bigint FROM store.pay_catalog_batch) AS generated_at
        FROM store.pay_effective_v1 p LEFT JOIN store.pay_catalog a USING(ean)
        LEFT JOIN store.pay_stock_v1 s USING(ean)
    """,
        )
        .mappings()
        .one()
    )
    orders = []
    for row in run(
        c, "SELECT id,body FROM store.pay_orders ORDER BY created_at DESC,id DESC LIMIT 200"
    ).mappings():
        item = public(row["body"], True)
        item["events"] = [
            dict(x)
            for x in run(
                c,
                """SELECT at,source,kind,error FROM store.pay_events
                    WHERE order_id=:id ORDER BY seq DESC LIMIT 20""",
                id=row["id"],
            ).mappings()
        ]
        orders.append(item)
    return dict(
        ok=True, settings=cfg, ready=bool(svc and cfg["mode"] == svc.mode), orders=orders, catalog=catalog
    )


def configure(c, svc, cfg):
    old = settings(c, exclusive=True)
    check(
        type(cfg) is dict
        and set(cfg) == set(old)
        and type(cfg["version"]) is int
        and old["version"] == cfg["version"]
    )
    check(
        cfg["mode"] in PROVIDER
        and cfg["payer"] in PAYER
        and type(cfg["enabled"]) is bool
        and type(cfg["limit_minor"]) is int
        and 0 <= cfg["limit_minor"] <= 10**9
        and (cfg["limit_minor"] > 0) == (cfg["payer"] == "split")
        and type(cfg["ttl_minutes"]) is int
        and 5 <= cfg["ttl_minutes"] <= 1440,
        "invalid_request",
    )
    if old["mode"] != cfg["mode"]:
        check(
            not old["enabled"]
            and not cfg["enabled"]
            and not run(
                c,
                """SELECT EXISTS(SELECT FROM store.pay_orders WHERE active OR lease IS NOT NULL OR body->>'inventory'='pending_inventory')
            OR EXISTS(SELECT FROM store.pay_commands WHERE state<>'confirmed')""",
            ).scalar(),
            "conflict",
        )
    if cfg["enabled"]:
        check(svc and cfg["mode"] == svc.mode, "not_ready")
        check(
            run(
                c,
                """SELECT EXISTS(SELECT FROM store.pay_products f JOIN store.pay_prices_v1 p USING(ean)
            JOIN store.pay_stock_v1 s USING(ean) WHERE f.eligible AND NOT f.marked
            AND p.status='MATCH' AND s.quantity>0)""",
            ).scalar(),
            "not_ready",
        )
        if cfg["mode"] == "b2c":
            check(
                run(
                    c, "SELECT enabled AND checkout_enabled FROM store.shadow_bridge_control_v1 WHERE id=1"
                ).scalar(),
                "not_ready",
            )
    run(
        c,
        """UPDATE store.pay_settings SET mode=:mode,payer=:payer,limit_minor=:limit_minor,
              ttl_minutes=:ttl_minutes,enabled=:enabled,version=version+1 WHERE id=1""",
        **cfg,
    )
    event(c, None, "owner", "configure")


def request(o, data):
    """Build from the latest verified positions, never from client amounts."""
    action = data["action"]
    if action in ("unshipped", "return_requested"):
        check(o["mode"] == "b2c" and o["payment"] == "refunded" and o["shipments"])
        check(data["shipment_ids"] == sorted(s["id"] for s in o["shipments"]))
        if action == "unshipped":
            check(o["inventory"] == "inventory_confirmed" and o["delivery"] == "cancelled")
            return "shadow_cancel", {"target": "cancelled"}
        check(o["inventory"] == "handed_off" and o["delivery"] in ("cancelled", "delivered"))
        return "shadow_return", {"target": "return_requested"}
    check(o["payment"] in ("paid", "partial_refund") and o["state"] != "review")
    base = dict(orderId=o["pay_id"])
    if action == "cancel_shipment":
        check(
            any(
                x["id"] == data["shipment_id"]
                and x["status"] in ("packing", "pending", "draft", "shipped", "transit")
                and x.get("cancel_status")
                not in ("POSTING_CANCEL_STATUS_PENDING", "POSTING_CANCEL_STATUS_ON_APPROVAL")
                for x in o["shipments"]
            )
        )
        return "cancelPostings", dict(base, postingNumbers=[data["shipment_id"]])
    if action == "pack":
        check(
            o["mode"] == "b2c"
            and o["payment"] == "paid"
            and o["delivery"] == "draft"
            and o["inventory"] == "inventory_confirmed"
            and not o.get("pack_sent")
        )
        check(any(m["id"] == data["method_id"] for m in o["methods"]), "delivery_unavailable")
        ids = [p["id"] for group in o["positions"].values() for p in group if p["left"]]
        check(ids and sorted(ids) == sorted(pos for x in o["shipments"] for pos in x["positions"]))
        return "createPostings", dict(
            base,
            postings=[
                dict(
                    shipmentMethodId=data["method_id"],
                    dimensions=dimensions(data["dimensions"]),
                    positions=ids,
                )
            ],
        )
    check(
        action == "refund"
        and o["shipments"]
        and all(s["status"] in ("cancelled", "delivered", "returned") for s in o["shipments"]),
        "active_shipments",
    )
    check(len({s["status"] for s in o["shipments"]}) == 1, "conflict")
    check(
        type(data["expected_refunded_minor"]) is int
        and data["expected_refunded_minor"] == o["refunded_minor"],
        "conflict",
    )
    check(type(data["items"]) is list and 1 <= len(data["items"]) <= 100, "invalid_request")
    lines = {x["ean"]: x for x in o["lines"]}
    positions, total = [], 0
    for item in data["items"]:
        check(set(item) == {"ean", "quantity"} and item["ean"] in lines)
        x = lines.pop(item["ean"])
        valid = [p for p in o["positions"][x["offer_id"]] if p["left"] == x["unit_price_minor"]]
        n = item["quantity"]
        check(type(n) is int and 1 <= n <= len(valid))
        positions.extend({"id": p["id"], "amount": money(p["left"])} for p in valid[:n])
        total += x["unit_price_minor"] * n
    check(0 < total <= o["total_minor"] - o["refunded_minor"])
    return "refundOrder", dict(id=o["pay_id"], extId=data["key"], amount=money(total), positions=positions)


def command(c, svc, data):
    action = data["action"]
    if action == "configure":
        configure(c, svc, data["settings"])
        return
    oid = uid(data["order_id"])
    check(svc, "disabled")
    o = run(c, "SELECT body FROM store.pay_orders WHERE id=:oid FOR UPDATE", oid=oid).scalar_one_or_none()
    check(o and o["merchant"] == svc.bank.merchant and o["mode"] == svc.mode)
    if action != "refresh":
        fields = {
            "unshipped": {"shipment_ids"},
            "return_requested": {"shipment_ids"},
            "refund": {"items", "expected_refunded_minor"},
            "cancel_shipment": {"shipment_id"},
            "pack": {"method_id", "dimensions"},
        }
        check(
            action in fields and set(data) == fields[action] | {"action", "key", "order_id"},
            "invalid_request",
        )
        key = uid(data["key"])
        previous = run(c, "SELECT body FROM store.pay_commands WHERE id=:k", k=key).scalar_one_or_none()
        if previous:
            check(previous["input"] == data)
            return
        check(
            not run(
                c, "SELECT 1 FROM store.pay_commands WHERE order_id=:oid AND state<>'confirmed'", oid=oid
            ).scalar()
        )
        method, params = request(o, data)
        body = dict(input=data, method=method, params=params, prior=o["refunded_minor"])
        run(
            c,
            "INSERT INTO store.pay_commands VALUES (:k,:oid,CAST(:b AS jsonb),'queued')",
            k=key,
            oid=oid,
            b=encode(body),
        )
    run(c, "UPDATE store.pay_orders SET due=:t WHERE id=:oid", t=now(), oid=oid)
    event(c, oid, "owner", action)
