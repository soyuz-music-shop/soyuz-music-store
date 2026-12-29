"""Ozon Pay Checkout. No standalone acquiring, card data, logging or redirects."""

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from http.client import HTTPSConnection
from urllib.parse import urlsplit

ORIGIN = "https://shop.soyuz-music.ru"
PROVIDER = {"seller": "PROVIDER_SELLERS", "b2c": "PROVIDER_B2C"}
PAYER = {"buyer": "PAY_MODE_CUSTOMER", "shop": "PAY_MODE_SELLER", "split": "PAY_MODE_SPLIT"}
VATS = {"VAT_" + v for v in "0 5 7 10 22 10_110 22_122 NONE 18 18_118 5_105 7_107".split()}
STATES = {
    "STATUS_NEW": "pending",
    "STATUS_PAYMENT_PENDING": "pending",
    "STATUS_PAID": "paid",
    "STATUS_CANCELED": "failed",
    "STATUS_EXPIRED": "expired",
    "STATUS_PARTITIONAL_REFUND": "partial_refund",
    "STATUS_REFUNDED": "refunded",
}
SHIPPING = {
    "DRAFT": "draft",
    "AWAITING_APPROVE": "pending",
    "AWAITING_DELIVER": "packing",
    "AWAITING_PACKAGING": "packing",
    "AWAITING_REGISTRATION": "pending",
    "AWAITING_VERIFICATION": "pending",
    "ACCEPTANCE_IN_PROGRESS": "shipped",
    "DRIVER_PICKUP": "transit",
    "DELIVERING": "transit",
    "DELIVERED": "delivered",
    "CANCELLED": "cancelled",
}


class Problem(Exception):
    """Only allow stable codes across the service boundary."""


def check(ok, code="conflict"):
    if not ok:
        raise Problem(code)


def unique(pairs):
    out = {}
    for k, v in pairs:
        check(k not in out, "invalid_request")
        out[k] = v
    return out


def money(n):
    check(type(n) is int and n >= 0)
    return {"currencyCode": "643", "value": str(n)}


def amount(obj):
    check(obj.get("currencyCode") == "643" and re.fullmatch(r"[0-9]{1,16}", obj["value"]))
    return int(obj["value"])


def dimensions(d):
    check(
        type(d) is dict
        and set(d) == {"length", "width", "height", "weight"}
        and all(type(n) is int and 0 < n <= 10**8 for n in d.values()),
        "delivery_unavailable",
    )
    return {k: str(v) for k, v in d.items()}


def digest(parts, sep=""):
    return hashlib.sha256(sep.join(map(str, parts)).encode("utf-8")).hexdigest()


def signature(method, body, secret):
    a = body["accessKey"]
    i, e = body.get("id", ""), body.get("extId", "")
    if method == "createOrder":
        parts = [a, body["expiresAt"], e, body["fiscalizationType"], body["paymentAlgorithm"]]
    elif method in ("getOrderStatus", "getOrderDetails", "refundOrder"):
        parts = [i, e, a]
    elif method == "cancelOrder":
        parts = [i, a]
    elif method == "listShipmentMethods":
        parts = [a, body.get("filter", {}).get("nameLike", ""), body["pagination"]["limit"]]
    elif method == "listPostings":
        parts = [body["orderId"], a]
    elif method == "cancelPostings":
        parts = [body["orderId"], *sorted(body["postingNumbers"]), a]
    elif method == "createPostings":
        parts = [body["orderId"], a]
        for p in body["postings"]:
            d = p["dimensions"]
            parts += [
                p["shipmentMethodId"],
                d["length"],
                d["height"],
                d["width"],
                d["weight"],
                *p["positions"],
            ]
    else:
        raise Problem("unsupported")
    if method in ("createOrder", "refundOrder"):
        parts += [body["amount"]["currencyCode"], body["amount"]["value"]]
    return digest([*parts, secret])


def notification(data, access, notification_secret):
    check(isinstance(data, dict), "forbidden")
    tx = data.get("transactionID")
    if tx is None:
        tx = data.get("transactionUid") or data.get("transactionUID")
    check(
        (type(tx) is int and tx > 0) or (type(tx) is str and re.fullmatch("[0-9a-fA-F-]{36}", tx)),
        "forbidden",
    )
    check(
        data.get("operationType") == "Payment"
        and data.get("status") in ("Completed", "Rejected", "Authorized")
        and data.get("currencyCode") == "643"
        and type(data.get("testMode")) is int
        and data["testMode"] == 1
        and type(data.get("amount")) is int
        and data["amount"] > 0,
        "forbidden",
    )
    for k in ("orderID", "extOrderID"):
        check(isinstance(data.get(k), str) and re.fullmatch("[0-9a-fA-F-]{36}", data[k]), "forbidden")
    expected = digest(
        [access, data["orderID"], tx, data["extOrderID"], data["amount"], "643", notification_secret], "|"
    )
    given = data.get("requestSign")
    check(isinstance(given, str) and given.isascii() and hmac.compare_digest(given, expected), "forbidden")
    # The signature does not cover status. A notification can only schedule a server read.
    return digest([data["orderID"], tx, data["extOrderID"], data["amount"]], "|")


def transport(method, body):
    # No user-controlled origin or redirect. The token determines Ozon's test mode.
    conn = HTTPSConnection("payapi.ozon.ru", timeout=6)
    try:
        conn.request(
            "POST",
            "/v1/" + method,
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Accept": "application/json"},
        )
        response = conn.getresponse()
        check(response.status == 200, "provider_error")
        raw = response.read(2_000_001)
        check(len(raw) <= 2_000_000, "provider_error")
        result = json.loads(raw or b"{}", object_pairs_hook=unique)
        check(isinstance(result, dict) and "error" not in result, "provider_error")
        return result
    except (OSError, ValueError):
        raise Problem("unavailable") from None
    finally:
        conn.close()


class Checkout:
    def __init__(self, access, secret, notify, host, send=transport):
        self.access, self.secret, self.notify = access, secret, notify
        self.host, self.send = host, send

    @property
    def merchant(self):
        return digest([self.access])

    def call(self, method, **fields):
        body = {"accessKey": self.access, **fields}
        body["requestSign"] = signature(method, body, self.secret)
        return self.send(method, body)

    def verify(self, data):
        return notification(data, self.access, self.notify)

    def link(self, url):
        if not url:
            return None
        u = urlsplit(url)
        check(
            u.scheme == "https"
            and u.netloc == self.host
            and "\\" not in url
            and not any(ord(ch) <= 32 for ch in url),
            "invalid_link",
        )
        return url

    def create(self, order):
        delivery = {"isEnabled": True, "provider": PROVIDER[order["mode"]], "payMode": PAYER[order["payer"]]}
        if order["payer"] == "split":
            delivery["limitAmount"] = money(order["limit_minor"])
        items = []
        for line in order["lines"]:
            item = dict(
                extId=line["offer_id"],
                type="TYPE_PRODUCT",
                # Keep storefront punctuation out of the bank's item-name field.
                name=" ".join(line["title"].replace("·", " ").split()),
                price=money(line["unit_price_minor"]),
                quantity=line["quantity"],
                vat=line["vat"],
                needMark=False,
            )
            if order["mode"] == "b2c":
                item["dimensions"] = dimensions(line["dimensions"])
            items.append(item)
        return_url = ORIGIN + "/?pay_order=" + order["order_id"]
        stamp = datetime.fromtimestamp(order["expires"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        response = self.call(
            "createOrder",
            mode="MODE_FULL",
            extId=order["attempt"],
            deliverySettings=delivery,
            items=items,
            amount=money(order["goods_minor"]),
            fiscalizationType=order["fiscal"],
            paymentAlgorithm="PAY_ALGO_SMS",
            enableFiscalization=order["bank_receipt"],
            expiresAt=stamp,
            successUrl=return_url,
            failUrl=return_url,
            notificationUrl=ORIGIN + "/api/v1/pay/notify",
        )
        obj = response["order"]
        self.identity(order, obj)
        return obj["id"]

    @staticmethod
    def identity(order, obj):
        check(
            obj.get("isTestMode") is True
            and obj.get("extId") == order["attempt"]
            and isinstance(obj.get("id"), str)
            and obj["id"]
            and (not order.get("pay_id") or obj["id"] == order["pay_id"]),
            "identity_mismatch",
        )

    def snapshot(self, order):
        status = self.call("getOrderStatus", extId=order["attempt"])
        self.identity(order, status)
        obj = self.call("getOrderDetails", id=status["id"])["item"]
        self.identity(order, obj)
        check(obj["id"] == status["id"] and obj["status"] == status["status"], "status_changed")
        settings = obj["deliverySettings"]
        # The test API reports UNSPECIFIED when receipt issuance is explicitly off.
        no_test_receipt = (
            order.get("bank_receipt") is False
            and order["fiscal"] == "FISCAL_TYPE_SINGLE"
            and obj.get("isTestMode") is True
            and obj.get("enableFiscalization", False) is False
            and obj.get("fiscalizationType") == "FISCAL_TYPE_UNSPECIFIED"
        )
        check(
            settings["isEnabled"] is True
            and settings["provider"] == PROVIDER[order["mode"]]
            and settings["payMode"] == PAYER[order["payer"]]
            and obj["mode"] == "MODE_FULL"
            and obj["paymentAlgorithm"] == "PAY_ALGO_SMS"
            and (obj["fiscalizationType"] == order["fiscal"] or no_test_receipt),
            "configuration_mismatch",
        )
        if order["payer"] == "split":
            check(amount(settings["limitAmount"]) == order["limit_minor"], "configuration_mismatch")
        stage = STATES.get(obj["status"], "review")
        details = obj.get("deliveryDetails") or {}
        price = details.get("receiverPrice")
        charge = amount(price) if price else (0 if order["payer"] == "shop" else None)
        check(order["payer"] != "shop" or charge == 0)
        if stage in ("paid", "partial_refund", "refunded"):
            check(charge is not None, "amount_mismatch")
        total = order["goods_minor"] + (charge or 0)
        check(amount(status["originalAmount"]) == total, "amount_mismatch")
        remaining = amount(status["remainingAmount"])
        check(
            remaining <= total
            and (stage != "paid" or remaining == total)
            and (stage != "partial_refund" or 0 < remaining < total)
            and (stage != "refunded" or not remaining),
            "amount_mismatch",
        )
        positions, seen, refunded_goods = {}, set(), 0
        lines = {x["offer_id"]: x for x in order["lines"]}
        for row in obj["items"]:
            ident = row["extId"]
            check(ident in lines and ident not in positions)
            x = lines[ident]
            unit = x["unit_price_minor"]
            check(
                row["quantity"] == x["quantity"]
                and amount(row["price"]) == unit
                and row["vat"] == x["vat"]
                and not row.get("needMark")
                and row["type"] == "TYPE_PRODUCT"
                and len(row["positions"]) == x["quantity"]
            )
            if row.get("sku") and x.get("sku"):
                check(str(row["sku"]) == x["sku"])
            positions[ident] = []
            for p in row["positions"]:
                check(p["id"] and p["id"] not in seen and amount(p["price"]) == unit)
                seen.add(p["id"])
                left = amount(p["remainingAmount"])
                check(0 <= left <= unit)
                positions[ident].append({"id": p["id"], "left": left})
                refunded_goods += unit - left
        check(set(positions) == set(lines))
        refunded = total - remaining if stage in ("partial_refund", "refunded") else 0
        if stage in ("paid", "partial_refund", "refunded"):
            check(refunded_goods <= refunded <= refunded_goods + charge, "amount_mismatch")
        return dict(
            pay_id=obj["id"],
            payment=stage,
            positions=positions,
            payment_url=self.link(obj.get("payLink")) if obj["status"] == "STATUS_PAYMENT_PENDING" else None,
            delivery_minor=charge,
            total_minor=total if charge is not None else None,
            delivery_number=details.get("orderNumber"),
            refunded_minor=refunded,
            remote_status=obj["status"],
        )

    def postings(self, order):
        data = self.call("listPostings", orderId=order["pay_id"])
        key, other = ("postings", "postingsB2C") if order["mode"] == "seller" else ("postingsB2C", "postings")
        check(not data.get(other))
        out = []
        for p in data.get(key, []):
            if key == "postings":
                check(p.get("schema") == "SCHEMA_FBS", "warehouse_mismatch")
            check(p["number"] and all(s["id"] != p["number"] for s in out))
            out.append(
                dict(
                    id=p["number"],
                    status=SHIPPING.get(p["status"].removeprefix("POSTING_STATUS_"), "review"),
                    cancel_status=p.get("cancelStatus"),
                    positions=p.get("positions", []),
                )
            )
        return out

    def methods(self):
        items, cursor = [], ""
        for _ in range(20):
            page = self.call("listShipmentMethods", pagination={"limit": "50", "cursor": cursor})
            items.extend({"id": x["id"], "name": x["name"]} for x in page["items"])
            cursor = page.get("nextCursor")
            if not cursor:
                return items
        raise Problem("provider_error")
