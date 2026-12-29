"""Regression cases for the Seller response. No network, addresses or real payments."""
import unittest
from unittest.mock import patch

from scripts import ozon_delivery_probe as delivery

bank = delivery.bank


class SellerDelivery(unittest.TestCase):
    def setUp(self):
        self.api = bank.Checkout("test", "fixture", None, "checkout.ozon.ru", send=self.send)
        self.calls = []
        self.line = dict(offer_id=delivery.OFFER, title="Артист · Альбом", quantity=1, vat="VAT_22", unit_price_minor=100)
        self.order = dict(mode="seller", payer="shop", attempt=delivery.ORDER, order_id="demo", lines=[self.line],
                          goods_minor=100, fiscal="FISCAL_TYPE_SINGLE", bank_receipt=False, expires=1900000000)
        self.state = dict(isTestMode=True, id="preview", extId=delivery.ORDER, status="STATUS_PAYMENT_PENDING",
                          originalAmount=bank.money(100), remainingAmount=bank.money(100))
        self.details = dict(**self.state, fiscalizationType="FISCAL_TYPE_UNSPECIFIED",
                            deliverySettings=dict(isEnabled=True,provider="PROVIDER_SELLERS",payMode="PAY_MODE_SELLER"),
                            mode="MODE_FULL", paymentAlgorithm="PAY_ALGO_SMS", deliveryDetails={},
                            payLink="https://checkout.ozon.ru/order/preview",
                            items=[dict(extId=delivery.OFFER,type="TYPE_PRODUCT",vat="VAT_22",quantity=1,
                                        price=bank.money(100),positions=[dict(id="p",price=bank.money(100),
                                                                           remainingAmount=bank.money(100))])])

    def send(self, name, body):
        self.calls.append(name)
        if name == "getOrderStatus":
            self.assertEqual(body["extId"], delivery.ORDER)
            return self.state
        if name == "getOrderDetails":
            self.assertEqual(body["id"], "preview")
            return {"item": self.details}
        raise AssertionError(name)

    def test_read_only(self):
        with patch("builtins.print"):
            delivery.verify(self.api)
        self.assertEqual(self.calls, ["getOrderStatus", "getOrderDetails"])

    def test_item_label_only(self):
        with patch.object(self.api, "send", return_value={"order":self.state}) as send:
            self.api.create(self.order)
        item = send.call_args.args[1]["items"][0]
        self.assertEqual(item["name"], "Артист Альбом")
        self.assertEqual(item["extId"], delivery.OFFER)
        self.assertEqual(self.line["title"], "Артист · Альбом")

    def test_conflicting_receipts_blocked(self):
        for key, value in [("enableFiscalization", True), ("fiscalizationType", "FISCAL_TYPE_DOUBLE"),
                           ("isTestMode", False)]:
            with self.subTest(key=key), patch.dict(self.details, {key:value}), self.assertRaises(bank.Problem):
                self.api.snapshot(self.order)
        for key, value in [("bank_receipt", True), ("bank_receipt", None), ("fiscal", "FISCAL_TYPE_DOUBLE")]:
            with self.subTest(key=key), patch.dict(self.order, {key:value}), self.assertRaises(bank.Problem):
                self.api.snapshot(self.order)

    def test_reject_wrong_delivery(self):
        for key, value in [("provider", "PROVIDER_B2C"), ("isEnabled", False), ("payMode", "PAY_MODE_CUSTOMER")]:
            with self.subTest(key=key), patch.dict(self.details["deliverySettings"], {key:value}), self.assertRaises(bank.Problem):
                self.api.snapshot(self.order)
        self.details["deliveryDetails"]["receiverPrice"] = bank.money(1)
        with self.assertRaises(bank.Problem):
            self.api.snapshot(self.order)
