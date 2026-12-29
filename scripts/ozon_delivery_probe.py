"""Reconcile the existing unpaid Seller preview. No writes or personal data in logs."""
import os
import sys

from scripts import ozon_pay_probe as pay

bank = pay.bank
ORDER = "e87ed780-6b65-4e81-ad1f-08be37375fa6"
OFFER = "4610297811096"  # unique Seller offer matched by cassette barcode


def verify(api):
    status = api.call("getOrderStatus", extId=ORDER)
    oid = pay.identity(status, ORDER)
    item = api.call("getOrderDetails", id=oid)["item"]
    bank.check(pay.identity(item, ORDER) == oid)
    bank.check(item["status"] == status["status"] and status["status"] in bank.STATES)
    state = bank.STATES[status["status"]]
    print("test_order", state)
    bank.check(bank.amount(status["originalAmount"]) == 100)
    if state in ("paid", "pending"):
        bank.check(bank.amount(status["remainingAmount"]) == 100)
    settings = item["deliverySettings"]
    bank.check(settings["isEnabled"] is True and settings["provider"] == "PROVIDER_SELLERS"
               and settings["payMode"] == "PAY_MODE_SELLER")
    bank.check(not item.get("notificationUrl") and not item.get("enableFiscalization"))
    bank.check(item["mode"] == "MODE_FULL" and item["paymentAlgorithm"] == "PAY_ALGO_SMS")
    bank.check(all(item.get(k, v) == v for k, v in pay.RETURNS.items()))
    bank.check(len(item["items"]) == 1)
    row = item["items"][0]
    bank.check(row["extId"] == OFFER and row["type"] == "TYPE_PRODUCT" and row["quantity"] == 1)
    bank.check(row["vat"] == "VAT_22" and bank.amount(row["price"]) == 100 and not row.get("needMark"))
    details = item.get("deliveryDetails") or {}
    if details.get("receiverPrice"):
        bank.check(bank.amount(details["receiverPrice"]) == 0)
    print("validated: test, 100 kopecks, one matched Seller offer, delivery enabled, seller pays")
    print("delivery_data", {k: bool(details.get(k)) for k in (
        "senderPrice", "deliveryPrice", "merchantPrice", "receiverPrice", "sellerPrice",
        "cost", "price", "orderNumber", "deliveryMethod", "deliveryDate")})
    print("delivery_mode", {
        "no_receipt": item.get("fiscalizationType") == "FISCAL_TYPE_UNSPECIFIED",
        "position_ids": all(p.get("id") for p in row.get("positions", [])),
        "amounts": all(p.get("remainingAmount") for p in row.get("positions", [])),
        "postings_in_details": bool(item.get("postings") or item.get("postingsB2C"))})
    # Replay the same two responses through the GitHub checkout adapter in memory.
    def replay(method, body):
        if method == "getOrderStatus" and body["extId"] == ORDER:
            return status
        if method == "getOrderDetails" and body["id"] == oid:
            return {"item": item}
        raise bank.Problem("unexpected_method")

    verifier = bank.Checkout("fixture", "fixture", None, "checkout.ozon.ru", send=replay)
    result = verifier.snapshot({
        "attempt": ORDER, "pay_id": oid, "mode": "seller", "payer": "shop", "goods_minor": 100,
        "bank_receipt": False, "fiscal": "FISCAL_TYPE_SINGLE",
        "lines": [{"offer_id": OFFER, "unit_price_minor": 100, "quantity": 1, "vat": "VAT_22"}],
    })
    bank.check(result["payment"] == state and result["total_minor"] == 100 and result["delivery_minor"] == 0)
    print("validated: checkout snapshot")


if __name__ == "__main__":
    try:
        external, _, create = pay.context("status")
        bank.check(external == ORDER and not create and os.environ.get("GITHUB_WORKFLOW") == "Ozon Delivery preview")
        verify(pay.client())
    except Exception as exc:
        tb = exc.__traceback__
        while tb:
            name = tb.tb_frame.f_code.co_filename.rsplit("/", 1)[-1]
            if name in {"acquiring.py", "ozon_delivery_probe.py"}:
                print("check", name, tb.tb_lineno)
            tb = tb.tb_next
        sys.exit(1)
