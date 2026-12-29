"""Temporary PostgreSQL only. No credentials, real bank, store or Shadow connections."""

import hashlib
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app import shadow_protocol as bridge
from app.auth_security import SESSION_COOKIE, new_token, token_digest
from app.pay199 import admin, worker, http, service
from app.pay199.acquiring import Checkout, Problem, ORIGIN, money, signature
from app.pay199.service import Service, run, view, now
from app.pay199.shadow import ShadowError

HERE = Path(__file__).resolve().parents[1] / "pay199"
DDL = """
CREATE SCHEMA store;
CREATE TABLE store.customer_accounts(id uuid PRIMARY KEY,email text,display_name text,first_name text,
  last_name text,phone text,phone_verified_at timestamptz,disabled_at timestamptz,email_verified_at timestamptz);
CREATE TABLE store.customer_sessions(account_id uuid,token_digest text,csrf_digest text,expires_at timestamptz,revoked_at timestamptz);
CREATE TABLE store.customer_auth_rate_limits(bucket_digest text PRIMARY KEY,attempts integer,window_until timestamptz);
CREATE TABLE store.customer_cart_items(account_id uuid,ean text,quantity int,updated_at timestamptz DEFAULT now());
CREATE TABLE store.catalog_products(ean text PRIMARY KEY,ozon_product_id text,ozon_offer_id text,card jsonb,hidden boolean,revision bigint);
CREATE VIEW store.catalog_effective_v1 AS SELECT ean,card FROM store.catalog_products WHERE NOT hidden;
CREATE VIEW store.catalog_effective_all_v1 AS SELECT ean,card,hidden,revision FROM store.catalog_products;
CREATE TABLE store.storefront_shared_stock_v1(ean text,quantity int,source_updated_at timestamptz);
CREATE TABLE store.shadow_delta_display_v1(id int,epoch text,activated_at bigint,verified_at bigint);
"""


@pytest.fixture(scope="module")
def database():
    value = os.getenv("PAY_TEST_DSN")
    if not value:
        pytest.skip("Set PAY_TEST_DSN to an empty disposable local PostgreSQL cluster")
    url = make_url(value)
    assert url.host == "127.0.0.1" and url.database == "pay_test" and not url.query
    name = "checkout_" + uuid4().hex
    with psycopg.connect(value.replace("postgresql+psycopg:", "postgresql:"), autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        engine = create_engine(url.set(database=name))
        try:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                for script in [
                    DDL,
                    *[(HERE / f).read_text() for f in ("catalog_up.sql", "up.sql", "down.sql", "up.sql")],
                ]:
                    conn.connection.driver_connection.execute(script)
            bridge.metadata.create_all(engine)
            yield engine
        finally:
            engine.dispose()
            db.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


class Source:
    qty = 1

    def edition(self, ean, offer_id=None, *, seller):
        if self.qty is None:
            raise ShadowError("stale_stock")
        return dict(ean=ean, offer_id="item" + ean, sku=ean, available=self.qty if seller else None)

    def link(self, number, posts, lines, *, tracking):
        tracking.update({p: "track-" + p for p in posts})
        assert number == "order-number"
        return {p: "existing-" + p for p in posts}


class Provider:
    def __init__(self):
        self.by_ext = {}
        self.calls = []
        self.posts = []
        self.status = "STATUS_PAYMENT_PENDING"
        self.down = False
        self.lost = False
        self.cancel_race = False
        self.wrong = False
        self.amount_error = 0

    def send(self, op, b):
        self.calls.append(op)
        if self.down:
            raise TimeoutError
        if op == "createOrder":
            assert b["requestSign"] and b["mode"] == "MODE_FULL"
            if b["extId"] not in self.by_ext:
                data = deepcopy(b)
                self.by_ext[b["extId"]] = data
                data.update(
                    id=str(uuid4()),
                    isTestMode=True,
                    payLink="https://pay.invalid/pay",
                    deliveryDetails=dict(orderNumber="order-number", receiverPrice=money(0)),
                )
                for x in data["items"]:
                    x["positions"] = [
                        dict(id=str(uuid4()), price=x["price"], remainingAmount=x["price"])
                        for _ in range(x["quantity"])
                    ]
            self.data = self.by_ext[b["extId"]]
            if self.lost:
                self.lost = False
                raise TimeoutError
            return dict(order=self.data)
        if op == "getOrderStatus":
            d = self.data
            shipping = int(d["deliveryDetails"]["receiverPrice"]["value"])
            original = int(d["amount"]["value"]) + shipping
            left = sum(int(p["remainingAmount"]["value"]) for x in d["items"] for p in x["positions"])
            return dict(
                extId=d["extId"],
                id=d["id"],
                status=self.status,
                isTestMode=not self.wrong,
                originalAmount=money(original + self.amount_error),
                remainingAmount=money(left + shipping),
            )
        if op == "getOrderDetails":
            return dict(item=dict(self.data, status=self.status))
        if op == "listPostings":
            key = "postingsB2C" if self.data["deliverySettings"]["provider"] == "PROVIDER_B2C" else "postings"
            return {key: self.posts}
        if op == "listShipmentMethods":
            return dict(items=[dict(id="12", name="FBS test")])
        if op == "createPostings":
            self.posts[0]["status"] = "POSTING_STATUS_AWAITING_DELIVER"
        elif op == "cancelOrder":
            self.status = "STATUS_PAID" if self.cancel_race else "STATUS_CANCELED"
        elif op == "cancelPostings":
            for p in self.posts:
                if p["number"] in b["postingNumbers"]:
                    p["status"] = "POSTING_STATUS_CANCELLED"
        elif op == "refundOrder":
            ids = {p["id"] for p in b["positions"]}
            pos = [p for x in self.data["items"] for p in x["positions"]]
            for p in pos:
                if p["id"] in ids:
                    p["remainingAmount"] = money(0)
            self.status = (
                "STATUS_PARTITIONAL_REFUND"
                if any(int(p["remainingAmount"]["value"]) for p in pos)
                else "STATUS_REFUNDED"
            )
        else:
            raise AssertionError(op)
        return {}


@pytest.fixture
def env(database):
    aid, other = uuid4(), uuid4()
    source = Source()
    fake = Provider()
    svc = Service(
        Checkout(*[secrets.token_urlsafe(32) for _ in range(3)], "pay.invalid", fake.send),
        source,
        "seller",
        "bank_single",
    )
    with database.begin() as c:
        run(
            c,
            """TRUNCATE store.pay_orders,store.pay_quotes,store.pay_products,store.pay_catalog_batch,
            store.catalog_products,store.pay_catalog_rows,store.pay_catalog_bindings,store.customer_cart_items,store.customer_accounts,
            store.storefront_shared_stock_v1,store.shadow_bridge_stock_v1,store.shadow_bridge_control_v1,
            store.shadow_bridge_holds_v1,store.shadow_bridge_orders_v1,store.shadow_bridge_events_v1 CASCADE""",
        )
        run(c, "UPDATE store.pay_settings SET mode='seller',payer='shop',limit_minor=0,enabled=true,version=1")
        run(
            c, "INSERT INTO store.pay_catalog_batch VALUES (1,now(),now()+interval '180 seconds','oz','av',2)"
        )
        for user in [aid, other]:
            run(c, "INSERT INTO store.customer_accounts(id,email_verified_at) VALUES (:id,now())", id=user)
            run(
                c,
                "INSERT INTO store.customer_cart_items(account_id,ean,quantity) VALUES (:a,'00123',1)",
                a=user,
            )
        bridge.initialize(c, str(uuid4()))
        run(c, "UPDATE store.shadow_bridge_control_v1 SET enabled=true,checkout_enabled=true")
        for code in ["00123", "00124"]:
            run(
                c,
                """INSERT INTO store.pay_catalog_rows VALUES (:e,:offer,:e,:e,10000,'avito',1,now(),
                '{"name":"LP"}')""",
                e=code,
                offer="item" + code,
            )
            run(
                c,
                """INSERT INTO store.catalog_products VALUES(:e,:e,:offer,'{"name":"LP"}',false,1)""",
                e=code,
                offer="item" + code,
            )
            run(
                c,
                "INSERT INTO store.pay_catalog_bindings VALUES (:e,:offer,:e,:e)",
                e=code,
                offer="item" + code,
            )
            run(
                c,
                """INSERT INTO store.pay_products VALUES(:e,true,'VAT_22',false,
                '{"length": 300,"width": 300,"height": 40,"weight": 600}')""",
                e=code,
            )
            run(c, "INSERT INTO store.storefront_shared_stock_v1 VALUES(:e,1,now())", e=code)
            run(c, "INSERT INTO store.shadow_bridge_stock_v1 VALUES(:e,1,1,:t,false)", e=code, t=now())
    return Flow(database, aid, other, svc, source, fake)


class Flow:
    def __init__(self, db, aid, other, svc, src, fake):
        self.db, self.aid, self.other, self.svc, self.src, self.fake = db, aid, other, svc, src, fake
        self.lines = [dict(ean="00123", quantity=1, unit_price_minor=10000)]

    def sql(self, sql, **params):
        with self.db.begin() as c:
            r = run(c, sql, **params)
            return r.scalar() if r.returns_rows else None

    def quote(self, aid=None):
        with self.db.begin() as c:
            return self.svc.quote(c, aid or self.aid, self.lines)["quote_id"]

    def place(self, q=None):
        self.oid = q or self.quote()
        with self.db.begin() as c:
            return self.svc.place(c, self.aid, self.oid)

    def tick(self):
        self.sql("UPDATE store.pay_orders SET due=0 WHERE lease IS NULL")
        assert worker.tick(self.db, self.svc)
        return self.sql("SELECT body FROM store.pay_orders")

    def b2c(self):
        self.svc.mode = "b2c"
        self.sql("UPDATE store.pay_settings SET mode='b2c'")
        order = self.place()
        assert order["inventory"] == "pending_inventory"
        assert not self.tick()["pay_id"] and not self.fake.calls
        with self.db.begin() as c:
            s = bridge.lock(c)
            sid = run(c, "SELECT id FROM store.shadow_bridge_orders_v1").scalar()
            bridge.decide(c, s, s["epoch"], sid, 1, "accepted", {"00123": 2})
        assert self.tick()["payment_url"]

    def command(self, data):
        with self.db.begin() as c:
            admin.command(c, self.svc, dict(data, order_id=self.oid))

    def multi(self):
        self.lines.append(dict(self.lines[0], ean="00124"))
        self.sql(
            "INSERT INTO store.customer_cart_items(account_id,ean,quantity) VALUES(:a,'00124',1)", a=self.aid
        )


def test_same_quote_and_lost_create(env):
    f = env
    q1, q2 = f.quote(), f.quote()
    o = f.place(q1)
    assert f.place(q1) == f.place(q2) == o
    f.fake.lost = True
    assert f.tick()["payment_url"] is None
    assert f.tick()["payment_url"] and len(f.fake.by_ext) == 1
    assert f.sql("SELECT count(*) FROM store.shadow_bridge_orders_v1") == 0
    assert f.sql("SELECT count(*) FROM store.pay_orders") == 1


def test_crash_lost_webhook_split(env):
    f = env
    f.multi()
    f.place()
    assert worker.claim(f.db)
    assert not worker.claim(f.db)
    f.sql("UPDATE store.pay_orders SET lease_until=0")
    assert worker.tick(f.db, f.svc)
    f.fake.status = "STATUS_PAID"
    f.fake.posts = [
        dict(number=n, schema="SCHEMA_FBS", status="POSTING_STATUS_AWAITING_DELIVER") for n in ["A", "B"]
    ]
    result = f.tick()
    assert result["total_minor"] == 20000 and result["payment"] == "paid"
    assert service.public(result)["shipments"] == [
        dict(status="packing", tracking_number="track-" + p) for p in ["A", "B"]
    ]
    assert result["links"] == {"A": "existing-A", "B": "existing-B"}
    assert f.sql("SELECT count(*) FROM store.customer_cart_items WHERE account_id=:a", a=f.aid) == 0
    assert "createPostings" not in f.fake.calls


def test_last_copy(env):
    f = env
    jobs = [(a, f.quote(a)) for a in (f.aid, f.other)]

    def buy(pair):
        try:
            with f.db.begin() as c:
                return f.svc.place(c, *pair)["state"]
        except Problem as ex:
            return str(ex)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(buy, jobs)) == ["created", "insufficient_stock"]


def test_stock_price_barcode_and_delivery(env):
    f = env
    q = f.quote()
    f.src.qty = None
    with pytest.raises(ShadowError):
        f.place(q)
    f.src.qty = 0
    with pytest.raises(Problem, match="insufficient_stock"):
        f.place(q)
    f.src.qty = 1
    f.sql("UPDATE store.pay_catalog_rows SET price_minor=20000")
    with pytest.raises(Problem, match="price_changed"):
        f.place(q)
    f.sql("UPDATE store.pay_catalog_rows SET price_minor=10000")
    f.sql("UPDATE store.pay_products SET eligible=false")
    with pytest.raises(Problem, match="delivery_unavailable"):
        f.place(q)
    f.lines[0]["ean"] = "123"
    with pytest.raises(Problem):
        f.quote()
    f.lines[0]["ean"] = 123
    with pytest.raises(Problem):
        f.quote()
    assert not f.fake.calls


def test_webhook_replay_and_amount(env):
    f = env
    f.place()
    o = f.tick()
    tx = 777
    notice = dict(
        transactionID=tx,
        orderID=o["pay_id"],
        extOrderID=o["attempt"],
        amount=10000,
        currencyCode="643",
        operationType="Payment",
        testMode=1,
        status="Completed",
    )
    bank = f.svc.bank
    with f.db.begin() as c:
        with pytest.raises(Problem):
            f.svc.notify(c, dict(notice, requestSign="bad"))
        raw = f"{bank.access}|{o['pay_id']}|{tx}|{o['attempt']}|10000|643|{bank.notify}"
        notice["requestSign"] = hashlib.sha256(raw.encode()).hexdigest()
        f.svc.notify(c, notice)
        f.svc.notify(c, notice)
        assert view(c, f.aid, f.oid)["payment"] == "pending"
        assert (
            run(
                c, "SELECT count(*) FROM store.pay_events WHERE source='ozon' AND kind='notification'"
            ).scalar()
            == 1
        )
    f.fake.status = "STATUS_PAID"
    f.fake.amount_error = 1
    assert f.tick()["state"] == "review"
    f.fake.amount_error = 0
    f.fake.wrong = True
    assert f.tick()["payment"] != "paid"


def test_refund_one_then_all(env):
    f = env
    f.multi()
    f.place()
    f.tick()
    f.fake.status = "STATUS_PAID"
    f.fake.posts = [dict(number="a", schema="SCHEMA_FBS", status="POSTING_STATUS_AWAITING_PACKAGING")]
    f.tick()
    cmd = dict(
        action="refund", expected_refunded_minor=0, items=[{"ean": "00123", "quantity": 1}], key=str(uuid4())
    )
    with pytest.raises(Problem, match="active_shipments"):
        f.command(cmd)
    f.command(dict(action="cancel_shipment", shipment_id="a", key=str(uuid4())))
    f.tick()
    assert f.tick()["delivery"] == "cancelled"
    f.command(cmd)
    f.command(cmd)
    f.tick()
    assert f.tick()["refunded_minor"] == 10000
    stale = dict(cmd, items=[dict(ean="00124", quantity=1)], key=str(uuid4()))
    with pytest.raises(Problem, match="conflict"):
        f.command(stale)
    f.command(dict(stale, expected_refunded_minor=10000))
    f.tick()
    assert f.tick()["payment"] == "refunded"
    assert f.fake.calls.count("refundOrder") == 2 and f.fake.calls.count("cancelPostings") == 1
    assert f.sql("SELECT count(*) FROM store.shadow_bridge_events_v1") == 0


@pytest.mark.parametrize("race", [False, True])
def test_shared_timeout_confirmation(env, race):
    f = env
    f.b2c()
    f.fake.cancel_race = race
    f.sql("UPDATE store.pay_orders SET body=jsonb_set(body,'{expires}','0')")
    f.fake.down = True
    assert f.tick()["inventory"] == "inventory_confirmed"
    f.fake.down = False
    assert f.tick()["inventory"] == "inventory_confirmed"
    result = f.tick()
    assert result["inventory"] == ("inventory_confirmed" if race else "cancelled")
    assert f.sql(
        "SELECT count(*) FROM store.shadow_bridge_events_v1 WHERE body->>'state'='cancelled'"
    ) == int(not race)


def test_b2c_pack_once(env):
    f = env
    f.b2c()
    f.fake.status = "STATUS_PAID"
    f.fake.posts = [
        dict(
            number="P",
            status="POSTING_STATUS_DRAFT",
            positions=[f.fake.data["items"][0]["positions"][0]["id"]],
        )
    ]
    assert f.tick()["delivery"] == "draft"
    cmd = dict(
        action="pack",
        method_id="12",
        dimensions=dict(height=50, width=370, length=360, weight=900),
        key=str(uuid4()),
    )
    f.command(cmd)
    f.tick()
    f.command(cmd)
    assert f.tick()["delivery"] == "packing"
    assert f.fake.calls.count("createPostings") == 1
    assert f.sql("SELECT count(*) FROM store.shadow_bridge_orders_v1") == 1


def test_expired_retry(env):
    f = env
    f.place()
    first = f.tick()
    f.fake.status = "STATUS_EXPIRED"
    assert f.tick()["state"] == "cancelled"
    f.fake.status = "STATUS_PAYMENT_PENDING"
    with f.db.begin() as c:
        f.svc.retry(c, f.aid, f.oid)
        f.svc.retry(c, f.aid, f.oid)
    assert f.tick()["pay_id"] != first["pay_id"]
    assert f.sql("SELECT count(*) FROM store.pay_orders") == 1


def test_http_session_csrf_and_return(env, monkeypatch):
    f = env
    app = FastAPI()
    http.install(app, f.db, secrets.token_bytes(32))
    client = TestClient(app, base_url=ORIGIN)
    assert client.get("/api/v1/pay/orders").status_code == 401
    raw, csrf = new_token(), new_token()
    f.sql(
        """INSERT INTO store.customer_sessions VALUES(:aid,:tk,:csrf,now()+interval '5 minutes',NULL)""",
        aid=f.aid,
        tk=token_digest(raw),
        csrf=token_digest(csrf),
    )
    client.cookies.set(SESSION_COOKIE, raw)
    url = "/api/v1/pay/quote"
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    assert client.post(url, headers=headers, json={"lines": f.lines}).status_code == 503
    monkeypatch.setattr(http, "configured", lambda: f.svc)
    assert client.post(url, headers={"Origin": ORIGIN}, json={"lines": f.lines}).status_code == 403
    assert (
        client.post(
            url, headers={**headers, "Origin": "https://other.invalid"}, json={"lines": f.lines}
        ).status_code
        == 403
    )
    q = client.post(url, headers=headers, json={"lines": f.lines}).json()["quote_id"]
    res = client.post("/api/v1/pay/orders", headers=headers, json={"quote_id": q}).json()
    assert res["payment"] == "pending"
    assert client.get("/api/v1/pay/orders/" + q + "?success=true").json()["payment"] == "pending"
    f.sql("UPDATE store.customer_sessions SET account_id=:a", a=f.other)
    assert client.get("/api/v1/pay/orders/" + q).status_code == 404


def test_signature_order_and_unsafe_links(env):
    fields = dict(
        accessKey="a",
        expiresAt="b",
        extId="c",
        fiscalizationType="d",
        paymentAlgorithm="e",
        amount=money(123),
    )
    assert signature("createOrder", fields, "f") == hashlib.sha256(b"abcde643123f").hexdigest()
    for url in ["https://pay.invalid@attacker.invalid/", "http://pay.invalid", "javascript:void(0)"]:
        with pytest.raises(Problem):
            env.svc.bank.link(url)
    assert service.configured() is None


@pytest.mark.parametrize("handed_off", [False, True])
def test_b2c_physical_and_financial_are_separate(env, handed_off):
    f = env
    f.b2c()
    f.fake.status = "STATUS_PAID"
    f.fake.posts = [
        dict(number="parcel", status="POSTING_STATUS_DELIVERED" if handed_off else "POSTING_STATUS_CANCELLED")
    ]
    f.tick()
    f.command(
        dict(
            action="refund",
            items=[dict(ean="00123", quantity=1)],
            expected_refunded_minor=0,
            key=str(uuid4()),
        )
    )
    f.tick()
    o = f.tick()
    assert o["payment"] == "refunded" and o["inventory"] == (
        "handed_off" if handed_off else "inventory_confirmed"
    )
    action = "return_requested" if handed_off else "unshipped"
    cmd = dict(action=action, shipment_ids=["parcel"], key=str(uuid4()))
    with pytest.raises(Problem):
        f.command(dict(cmd, shipment_ids=["wrong"]))
    f.command(cmd)
    o = f.tick()
    target = "return_requested" if handed_off else "cancelled"
    assert o["inventory"] == target
    f.command(cmd)
    f.tick()
    assert (
        f.sql(
            "SELECT count(*) FROM store.shadow_bridge_events_v1 WHERE body->>'state'=:target", target=target
        )
        == 1
    )
    assert f.sql("SELECT quantity FROM store.shadow_bridge_stock_v1 WHERE ean='00123'") == 1


@pytest.mark.parametrize("payer,limit", [("buyer", 0), ("split", 20000)])
def test_payment_includes_provider_delivery_charge(env, payer, limit):
    f = env
    f.sql("UPDATE store.pay_settings SET payer=:p,limit_minor=:n", p=payer, n=limit)
    original = f.place()
    assert original["delivery_minor"] is None and original["total_minor"] is None
    f.tick()
    if payer == "split":
        assert f.fake.data["deliverySettings"]["limitAmount"] == money(limit)
    f.fake.data["deliveryDetails"]["receiverPrice"] = money(29990)
    f.fake.status = "STATUS_PAID"
    result = f.tick()
    assert result["total_minor"] == 39990 and result["payment"] == "paid"
    assert result["delivery_minor"] == 29990


def test_new_catalog_and_prices_rechecked_after_place(env):
    f = env
    f.place()
    f.sql("UPDATE store.pay_catalog_rows SET price_minor=21000")
    assert f.tick()["state"] == "cancelled" and not f.fake.calls


def test_use_formula_in_checkout(env):
    f = env
    f.sql("UPDATE store.pay_catalog_rows SET price_source='formula'")
    f.place()
    o = f.tick()
    assert o["payment_url"] and o["lines"][0]["price_source"] == "formula"
    assert f.fake.data["items"][0]["price"] == money(10000)
    f.sql("UPDATE store.pay_catalog_rows SET price_minor=NULL, price_source=NULL,available=0")
    assert f.tick()["payment_url"] is None
    assert f.tick()["payment"] == "failed"


def test_mode_switch_requires_drain(env):
    f = env
    f.place()
    with f.db.begin() as c:
        config = service.settings(c)
        with pytest.raises(Problem):
            admin.configure(c, f.svc, dict(config, mode="b2c"))
        admin.configure(c, f.svc, dict(config, enabled=False))
        with pytest.raises(Problem):
            admin.configure(c, f.svc, dict(service.settings(c), mode="b2c"))
    assert f.tick()["state"] == "cancelled"
    with f.db.begin() as c:
        admin.configure(c, f.svc, dict(service.settings(c), mode="b2c"))
        assert service.settings(c)["enabled"] is False
        with pytest.raises(Problem):
            admin.configure(c, f.svc, dict(service.settings(c), enabled=True))


def test_test_credentials_and_production_lock(monkeypatch):
    for name in (
        "ACCESS_KEY",
        "SECRET_KEY",
        "NOTIFICATION_SECRET_KEY",
        "SHADOW_DSN",
        "WAREHOUSE_ID",
        "EXTERNAL_PLATFORM",
    ):
        monkeypatch.setenv("PAY_" + name, secrets.token_urlsafe(32))
    for k, v in dict(
        ENV="test",
        MODE="seller",
        ISOLATED_STORE="1",
        TOKEN_TEST_CONFIRMED="1",
        RECEIPT="bank_single",
        LINK_HOST="example.ozon.ru",
    ).items():
        monkeypatch.setenv("PAY_" + k, v)
    monkeypatch.setattr(service, "ORIGIN", "https://shop.soyuz-music.ru")
    assert service.configured() is None
    monkeypatch.setattr(service, "ORIGIN", "https://a.soyuz-music.ru")
    assert service.configured().mode == "seller"
    monkeypatch.setenv("PAY_ENV", "live")
    assert service.configured() is None
