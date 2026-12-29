"""One private Seller delivery preview. No payment, stock writes or shipping commands."""
import json
import os
import re
import sys
from datetime import UTC, datetime

from scripts import ozon_pay_probe as pay

bank = pay.bank
ORDER = "e87ed780-6b65-4e81-ad1f-08be37375fa6"
ANCHOR = "ac5900d5-a2fa-48f7-a928-176db3efcfcf"
# The unique EAN 4610297811096 on the test storefront resolves to this Seller offer.
ITEM = {**pay.PRODUCT, "extId": "4610297811096", "name": "Тест доставки · Ляпис Трубецкой · Свежий ветер (MC)"}
DELIVERY = {"isEnabled": True, "provider": bank.PROVIDER["seller"], "payMode": bank.PAYER["shop"]}


def request(api, operation, **args):
    bank.check(operation in ("getOrderStatus", "getOrderDetails", "createOrder"))
    print("request", operation)
    return api.call(operation, **args)


def verify(api, created):
    status = request(api, "getOrderStatus", extId=ORDER)
    oid = pay.identity(status, ORDER)
    if created is not None:
        bank.check(pay.identity(created, ORDER) == oid)
    item = request(api, "getOrderDetails", id=oid)["item"]
    bank.check(pay.identity(item, ORDER) == oid)
    bank.check(item["status"] == status["status"] and status["status"] in bank.STATES)
    state = bank.STATES[status["status"]]
    print("test_order", state)
    bank.check(bank.amount(status["originalAmount"]) == 100)
    if state in ("paid", "pending"):
        bank.check(bank.amount(status["remainingAmount"]) == 100)
    settings = item["deliverySettings"]
    print("settings_match", [settings.get(k) == v for k, v in DELIVERY.items()])
    bank.check(settings.get("isEnabled") is True and all(settings.get(k) == v for k, v in DELIVERY.items()))
    bank.check(not item.get("notificationUrl") and not item.get("enableFiscalization"))
    bank.check(item.get("mode") == "MODE_FULL" and item.get("paymentAlgorithm") == "PAY_ALGO_SMS")
    bank.check(all(item.get(k, v) == v for k, v in pay.RETURNS.items()))
    bank.check(len(item["items"]) == 1)
    row = item["items"][0]
    bank.check(all(row.get(k) == ITEM[k] for k in ("extId", "quantity", "type", "vat")))
    bank.check(bank.amount(row["price"]) == 100 and not row.get("needMark"))
    bank.check(not item.get("postings") and not item.get("postingsB2C"))
    details = item.get("deliveryDetails") or {}
    if details.get("receiverPrice"):
        bank.check(bank.amount(details["receiverPrice"]) == 0)
    print("validated: test, 100 kopecks, one matched Seller offer, delivery enabled, seller pays")
    print("delivery_data", bool(details), "receiver_price_present", bool(details.get("receiverPrice")))
    if status["status"] != "STATUS_PAYMENT_PENDING":
        return None
    url = item["payLink"]
    bank.check(url.startswith("https://checkout.ozon.ru/order/"))
    bank.check(pay.urlsplit(url).path.split("/")[2] == oid)
    return pay.approval(url, item["expiresAt"], int(pay.time()) + pay.TTL)["payLink"]


def run(op):
    external, folder, create = pay.context(op)
    bank.check(external == ORDER and os.environ.get("GITHUB_WORKFLOW") == "Ozon Delivery preview")
    api = pay.client()
    anchor = request(api, "getOrderStatus", extId=ANCHOR)
    pay.identity(anchor, ANCHOR)
    bank.check(anchor["status"] == "STATUS_PAID" and bank.amount(anchor["originalAmount"]) == 100)
    print("reference: paid test verified")
    created = None
    if create:
        expires = datetime.fromtimestamp(int(pay.time()) + pay.TTL, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        created = request(api, "createOrder", extId=external, expiresAt=expires,
                          **pay.SETTINGS, **pay.RETURNS, amount=bank.money(100),
                          items=[ITEM], enableFiscalization=False, deliverySettings=DELIVERY)["order"]
        pay.identity(created, ORDER)
    link = verify(api, created)
    if link:
        pay.save(folder / "ozon-order.json", {"payLink": link})


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except Exception as exc:
        # Never output URLs, provider responses, credentials or customer information.
        tb = exc.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename == __file__:
                print("check", tb.tb_lineno)
            tb = tb.tb_next
        print("preview failed")
        sys.exit(1)
