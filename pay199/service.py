"""Request transactions for the existing Store DB. No bank calls in a DB transaction."""

import json
import os
import re
import time
from uuid import UUID, uuid4

from sqlalchemy import text
from app import shadow_protocol as bridge
from .acquiring import ORIGIN, Checkout, Problem, check, digest, dimensions, VATS, PROVIDER
from .shadow import Shadow

PAID = {"paid", "partial_refund", "refunded"}
TERMINAL = {"expired", "failed"}
SETTINGS = {"enabled", "mode", "payer", "limit_minor", "ttl_minutes", "version"}


def now():
    return int(time.time())


def uid(value):
    try:
        check(isinstance(value, str) and str(UUID(value)) == value, "invalid_request")
    except ValueError:
        raise Problem("invalid_request") from None
    return value


def run(c, sql, **params):
    return c.execute(text(sql), params)


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def event(c, oid, source, kind, error=None, receipt=None):
    return run(
        c,
        """INSERT INTO store.pay_events(order_id,at,source,kind,error,receipt)
                     VALUES (:oid,:t,:src,:kind,:error,:receipt)
                     ON CONFLICT(receipt) DO NOTHING""",
        oid=oid,
        t=now(),
        src=source,
        kind=kind,
        error=error,
        receipt=receipt,
    ).rowcount


def settings(c, exclusive=False):
    row = (
        run(c, "SELECT * FROM store.pay_settings WHERE id=1 FOR " + ("UPDATE" if exclusive else "SHARE"))
        .mappings()
        .one()
    )
    return {k: row[k] for k in SETTINGS}


def public(o, admin=False):
    keys = "order_id quote_id created_at state payment mode payer goods_minor delivery_minor total_minor refunded_minor delivery inventory".split()
    out = {k: o[k] for k in keys if k in o}
    out["lines"] = [
        {k: l[k] for k in ("ean", "offer_id", "title", "quantity", "unit_price_minor")} for l in o["lines"]
    ]
    if "order_id" in o:
        out["shipments"] = [
            {
                "status": x["status"],
                **({"id": x["id"]} if admin else {}),
                **({"tracking_number": x["tracking_number"]} if x.get("tracking_number") else {}),
            }
            for x in o["shipments"]
        ]
        out["can_retry"] = (
            o["payment"] in TERMINAL
            and o["inventory"] in ("ozon", "cancelled")
            and bool(o.get("pay_id"))
            and o["state"] != "review"
        )
        if admin:
            out.update(
                pay_id=o["pay_id"],
                shadow_id=o.get("shadow_id") or ", ".join(o.get("links", {}).values()),
                methods=o.get("methods", []),
            )
            for line in out["lines"]:
                positions = o.get("positions", {}).get(line["offer_id"], [])
                line["refunded_quantity"] = sum(x["left"] == 0 for x in positions)
        elif (
            o["payment"] == "pending"
            and o["state"] == "awaiting_payment"
            and o["expires"] > now()
            and not o.get("cancel_sent")
        ):
            out["payment_url"] = o.get("payment_url")
    return {"ok": True, **out}


def save(c, o, due, *, release=False):
    run(
        c,
        """UPDATE store.pay_orders SET body=CAST(:data AS jsonb), due=:due,
             active=:active,generation=generation+1,
             lease=CASE WHEN :release THEN NULL ELSE lease END,
             lease_until=CASE WHEN :release THEN NULL ELSE lease_until END WHERE id=:oid""",
        data=encode(o),
        due=due,
        active=o["payment"] not in TERMINAL and o["state"] not in ("complete", "cancelled"),
        oid=o["order_id"],
        release=release,
    )


def owned(c, aid, oid, lock=False):
    result = run(
        c,
        """SELECT body FROM store.pay_orders WHERE id=:oid AND account_id=:a"""
        + (" FOR UPDATE" if lock else ""),
        oid=uid(oid),
        a=str(aid),
    ).scalar_one_or_none()
    check(result, "not_found")
    return result


def view(c, aid, oid=None):
    if oid:
        return public(owned(c, aid, oid))
    orders = run(
        c,
        """SELECT body FROM store.pay_orders WHERE account_id=:a
                       ORDER BY created_at DESC,id DESC LIMIT 100""",
        a=str(aid),
    ).scalars()
    return {"ok": True, "orders": [public(o) for o in orders]}


def source(lines):
    return [{k: x[k] for k in ("ean", "quantity", "unit_price_minor")} for x in lines]


def configured():
    env = os.environ
    # This release has no live switch. Only an independently confirmed test token on a test Store.
    if (
        ORIGIN == "https://shop.soyuz-music.ru"
        or env.get("PAY_ENV") != "test"
        or env.get("PAY_ISOLATED_STORE") != "1"
    ):
        return None
    if not all(
        env.get(k)
        for k in (
            "PAY_ACCESS_KEY",
            "PAY_SECRET_KEY",
            "PAY_NOTIFICATION_SECRET_KEY",
            "PAY_SHADOW_DSN",
            "PAY_WAREHOUSE_ID",
            "PAY_EXTERNAL_PLATFORM",
            "PAY_TOKEN_TEST_CONFIRMED",
            "PAY_RECEIPT",
            "PAY_LINK_HOST",
            "PAY_MODE",
        )
    ):
        return None
    if env["PAY_TOKEN_TEST_CONFIRMED"] != "1" or env["PAY_MODE"] not in PROVIDER:
        return None
    if env["PAY_RECEIPT"] not in ("bank_single", "own") or not re.fullmatch(
        r"(?:[a-z0-9-]+\.)+ozon\.ru", env["PAY_LINK_HOST"]
    ):
        return None
    return Service(
        Checkout(
            env["PAY_ACCESS_KEY"],
            env["PAY_SECRET_KEY"],
            env["PAY_NOTIFICATION_SECRET_KEY"],
            env["PAY_LINK_HOST"],
        ),
        Shadow(env["PAY_SHADOW_DSN"], env["PAY_WAREHOUSE_ID"], env["PAY_EXTERNAL_PLATFORM"]),
        env["PAY_MODE"],
        env["PAY_RECEIPT"],
    )


class Service:
    def __init__(self, bank, shadow, mode, receipt):
        self.bank, self.shadow = bank, shadow
        self.mode, self.receipt = mode, receipt

    def current(self, c):
        cfg = settings(c)
        check(cfg["enabled"] and cfg["mode"] == self.mode, "disabled")
        return cfg

    def validate(self, c, lines, mode, *, exclude=None, admitted=False):
        check(isinstance(lines, list) and 1 <= len(lines) <= 100, "invalid_request")
        for x in lines:
            check(
                type(x) is dict
                and set(x) == {"ean", "quantity", "unit_price_minor"}
                and isinstance(x["ean"], str)
                and re.fullmatch("[0-9]{1,80}", x["ean"])
                and type(x["quantity"]) is int
                and 1 <= x["quantity"] <= 99
                and type(x["unit_price_minor"]) is int
                and 1 <= x["unit_price_minor"] <= 10**9,
                "invalid_request",
            )
        check(len({x["ean"] for x in lines}) == len(lines), "invalid_request")
        output = []
        for x in sorted(lines, key=lambda x: x["ean"]):
            ean, qty = x["ean"], x["quantity"]
            # Serialize local checkout of the last FBS copy without writing a stock quantity.
            if mode == "seller":
                run(c, "SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))", k="pay199:" + ean)
            row = (
                run(
                    c,
                    """SELECT p.card->>'name' AS title,a.price_source,r.amount_minor,r.currency,r.status,
                     a.offer_id,a.sku,f.vat,f.marked,f.dimensions,f.eligible,s.quantity
                FROM store.pay_effective_v1 p JOIN store.pay_catalog a USING(ean)
                JOIN store.pay_prices_v1 r USING(ean) JOIN store.pay_stock_v1 s USING(ean)
                LEFT JOIN store.pay_products f USING(ean) WHERE p.ean=:e""",
                    e=ean,
                )
                .mappings()
                .one_or_none()
            )
            check(
                row
                and row["status"] == "MATCH"
                and row["currency"] == "RUB"
                and row["amount_minor"] == x["unit_price_minor"],
                "price_changed",
            )
            check(
                row["eligible"] and row["title"] and row["vat"] in VATS and row["marked"] is False,
                "delivery_unavailable",
            )
            if mode == "b2c":
                dimensions(row["dimensions"])
            edition = self.shadow.edition(ean, None, seller=mode == "seller")
            check(
                edition["ean"] == ean
                and edition["offer_id"] == row["offer_id"]
                and edition["sku"] == row["sku"],
                "conflict",
            )
            if mode == "seller":
                busy = run(
                    c,
                    """SELECT coalesce(sum((l->>'quantity')::integer),0)
                    FROM store.pay_orders o CROSS JOIN LATERAL jsonb_array_elements(o.body->'lines') l
                    WHERE o.body->>'mode'='seller' AND l->>'ean'=:ean AND o.id<>:excluded
                      AND (o.body->>'payment' IN ('pending','review') OR
                      (o.body->>'payment' IN ('paid','partial_refund','refunded') AND
                       coalesce((o.body->>'linked_at')::bigint,:t) >= :t-300))""",
                    ean=ean,
                    excluded=exclude or str(UUID(int=0)),
                    t=now(),
                ).scalar_one()
                check(min(edition["available"], row["quantity"] or 0) >= busy + qty, "insufficient_stock")
            elif not admitted:
                check((row["quantity"] or 0) >= qty, "insufficient_stock")
            output.append(
                dict(
                    x,
                    **{k: row[k] for k in ("title", "offer_id", "sku", "vat", "dimensions", "price_source")},
                )
            )
        check(len({x["offer_id"] for x in output}) == len(lines))
        return output

    def quote(self, c, aid, lines):
        cfg = self.current(c)
        checked = self.validate(c, lines, cfg["mode"])
        goods = sum(x["unit_price_minor"] * x["quantity"] for x in checked)
        free = cfg["payer"] == "shop"
        q = dict(
            cfg,
            lines=checked,
            goods_minor=goods,
            delivery_minor=0 if free else None,
            total_minor=goods if free else None,
            quote_id=str(uuid4()),
            bank_receipt=self.receipt == "bank_single",
            fiscal="FISCAL_TYPE_SINGLE",
            merchant=self.bank.merchant,
        )
        run(c, "DELETE FROM store.pay_quotes WHERE expires<:t", t=now())
        run(
            c,
            """INSERT INTO store.pay_quotes VALUES(:id,:a,:exp,CAST(:body AS jsonb))""",
            id=q["quote_id"],
            a=aid,
            exp=now() + 180,
            body=encode(q),
        )
        return public(q)

    def start(self, c, aid, o):
        new = self.validate(c, source(o["lines"]), o["mode"], exclude=o["order_id"])
        check(
            o["lines"] == new
            and self.bank.merchant == o["merchant"]
            and o["bank_receipt"] == (self.receipt == "bank_single")
        )
        attempt = str(uuid4())
        sid = None
        if o["mode"] == "b2c":
            sid = bridge.create_pending(c, str(aid), attempt, source(new))
        o.update(
            attempt=attempt,
            shadow_id=sid,
            pay_id=None,
            state="created",
            payment="pending",
            delivery="pending",
            shipments=[],
            inventory="pending_inventory" if sid else "ozon",
            refunded_minor=0,
            payment_url=None,
            expires=now() + o["ttl_minutes"] * 60,
            create_sent=False,
            failures=0,
        )
        run(
            c,
            "INSERT INTO store.pay_attempts(ext_id,order_id,shadow_id) VALUES (:ext,:oid,:sid)",
            ext=attempt,
            oid=o["order_id"],
            sid=sid,
        )
        save(c, o, now())
        event(c, o["order_id"], "store", "created")
        return public(o)

    def place(self, c, aid, qid):
        # Caller holds the verified customer's row lock. The quote ID is the stable order ID.
        uid(qid)
        cfg = self.current(c)
        old = run(
            c, "SELECT body FROM store.pay_orders WHERE id=:q AND account_id=:a", q=qid, a=str(aid)
        ).scalar_one_or_none()
        if old:
            return public(old)
        q = run(
            c,
            """SELECT body FROM store.pay_quotes WHERE id=:q AND account_id=:a
                     AND expires>=:t FOR UPDATE""",
            q=qid,
            a=aid,
            t=now(),
        ).scalar_one_or_none()
        check(q and q["version"] == cfg["version"] and q["mode"] == cfg["mode"])
        fingerprint = digest([encode(source(q["lines"]))])
        prior = run(
            c,
            """SELECT body FROM store.pay_orders WHERE account_id=:a
                     AND fingerprint=:fp AND active""",
            a=str(aid),
            fp=fingerprint,
        ).scalar_one_or_none()
        if prior:
            return public(prior)
        cart = (
            run(
                c,
                """SELECT ean,quantity,updated_at::text AS stamp FROM store.customer_cart_items
                         WHERE account_id=:a ORDER BY ean""",
                a=aid,
            )
            .mappings()
            .all()
        )
        check([(x["ean"], x["quantity"]) for x in cart] == [(x["ean"], x["quantity"]) for x in q["lines"]])
        q.update(order_id=qid, created_at=now(), cart_stamps={x["ean"]: x["stamp"] for x in cart})
        run(
            c,
            """INSERT INTO store.pay_orders(id,account_id,created_at,active,fingerprint,body)
                 VALUES(:id,:aid,:t,true,:fp,CAST(:data AS jsonb))""",
            id=qid,
            aid=str(aid),
            t=q["created_at"],
            fp=fingerprint,
            data=encode(q),
        )
        return self.start(c, aid, q)

    def retry(self, c, aid, oid):
        cfg = self.current(c)
        o = owned(c, aid, oid, True)
        if o["payment"] == "pending":
            return public(o)
        check(public(o)["can_retry"] and cfg["version"] == o["version"])
        for k in ("remote_status", "positions", "linked_at", "delivery_number", "links", "cancel_sent"):
            o.pop(k, None)
        o.update(
            delivery_minor=0 if o["payer"] == "shop" else None,
            total_minor=o["goods_minor"] if o["payer"] == "shop" else None,
        )
        return self.start(c, aid, o)

    def notify(self, c, data):
        receipt = self.bank.verify(data)
        row = (
            run(
                c,
                """SELECT o.id,o.body FROM store.pay_orders o JOIN store.pay_attempts a
            ON a.order_id=o.id WHERE a.ext_id=:ext AND a.pay_id=:pid""",
                ext=uid(data["extOrderID"]),
                pid=data["orderID"],
            )
            .mappings()
            .one_or_none()
        )
        check(row and row["body"]["merchant"] == self.bank.merchant, "forbidden")
        o = row["body"]
        check(
            o["attempt"] == data["extOrderID"]
            and (
                data["amount"] == o["total_minor"]
                if o["total_minor"] is not None
                else data["amount"] >= o["goods_minor"]
            ),
            "forbidden",
        )
        if event(c, row["id"], "ozon", "notification", receipt=receipt):
            run(c, "UPDATE store.pay_orders SET due=:t WHERE id=:id", t=now(), id=row["id"])
        return {"ok": True}
