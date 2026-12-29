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


def preview_transport(method, body):
    bank.check(method in ("getOrderStatus","getOrderDetails","createOrder"))
    conn = bank.HTTPSConnection("payapi.ozon.ru",timeout=12)
    try:
        conn.request("POST","/v1/"+method,json.dumps(body).encode(),
                     {"Content-Type":"application/json","Accept":"application/json"})
        response = conn.getresponse()
        raw = response.read(2_000_001)
        bank.check(len(raw)<=2_000_000)
        try:
            result = json.loads(raw or b"{}", object_pairs_hook=bank.unique)
        except ValueError:
            print("bank_error", response.status,"non-json")
            raise bank.Problem("non_json") from None
        bank.check(isinstance(result,dict))
        if response.status == 200 and "error" not in result:
            return result
        error = result.get("error", result)
        if not isinstance(error,dict):
            error = result
        code = str(error.get("code",""))
        if not re.fullmatch(r"[0-9-]{1,10}|(?:ERROR|CODE|INVALID|DELIVERY|ORDER|ITEM|PRODUCT|TEST|NOT|MERCHANT|VALIDATION)_[A-Z_]{1,95}",code):
            code = "unknown"
        clues = ("dimensions","item","extid","product","name","sku","seller","delivery","minimum","amount",
                 "test","mode","disabled","enabled","prohibit","forbid","not support","not allow","limit",
                 "paymode","price","tax","vat","duplicate","already","invalid","not found","required",
                 "currency","provider","warehouse","weight","in stock","stock","unavailable","missing",
                 "товар","тестов","доставк","недоступ","цен","миним","поддерж","артикул","остат","габарит")
        low = json.dumps(error,ensure_ascii=False).lower()
        print("bank_error", response.status,code,[x for x in clues if x in low])
        if method == "createOrder":
            # Keep only a short scrubbed API diagnostic in the sealed output.
            data = {}
            for k in ("code","message","description","reason","details","error"):
                if k not in error:
                    continue
                val = json.dumps(error[k], ensure_ascii=False)[:1200]
                for token in (body.get("accessKey"),body.get("requestSign"),os.environ.get("OZON_PAY_TEST_SECRET_KEY")):
                    if token:
                        val = val.replace(token, "[redacted]")
                data[k]=re.sub(r"https?://\S+|[\w/+=.-]{25,}|[0-9]{5,}","[redacted]",val)
            return {"rejected": data or {"status":response.status}}
        raise bank.Problem("provider_error")
    finally:
        conn.close()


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
    api.send = preview_transport
    anchor = request(api, "getOrderStatus", extId=ANCHOR)
    pay.identity(anchor, ANCHOR)
    bank.check(anchor["status"] == "STATUS_PAID" and bank.amount(anchor["originalAmount"]) == 100)
    print("reference: paid test verified")
    created = None
    if create:
        expires = datetime.fromtimestamp(int(pay.time()) + pay.TTL, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        reply = request(api, "createOrder", extId=external, expiresAt=expires,
                          **pay.SETTINGS, **pay.RETURNS, amount=bank.money(100),
                          items=[ITEM], enableFiscalization=False, deliverySettings=DELIVERY)
        if "rejected" in reply:
            pay.save(folder / "ozon-order.json", reply)
            print("bank_error create declined, sealed reason")
            return
        created = reply["order"]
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
