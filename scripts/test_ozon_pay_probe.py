"""Offline-only checks using synthetic credentials and in-memory bank replies."""

import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import ozon_pay_probe as probe

UUID = "018f3ba0-b0b8-43b1-bec3-0347c7fea597"
BANK_ID = "a657a211-876d-4787-8bfd-b5ce7e092174"
URL = "https://checkout.pay.ozon.ru/test?token=fixture-only"
NOW = 1_800_000_000
MONEY = {"currencyCode": "643", "value": "100"}


def stamp(offset):
    return datetime.fromtimestamp(NOW + offset, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.folder / "ozon-order.json"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "GITHUB_ACTIONS": "true",
                    "GITHUB_EVENT_NAME": "workflow_dispatch",
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_REPOSITORY": "soyuz-music-shop/soyuz-music-store",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "RUNNER_TEMP": str(self.folder),
                    "OZON_TEST_CONFIRMED": "YES",
                    "OZON_TEST_ID": UUID,
                    "OZON_PAY_TEST_ACCESS_KEY": "fixture-access",
                    "OZON_PAY_TEST_SECRET_KEY": "fixture-secret",
                },
                clear=True,
            )
        )
        self.enterContext(patch.object(probe, "time", return_value=NOW))
        self.enterContext(
            patch.object(probe.bank, "HTTPSConnection", side_effect=AssertionError("network"))
        )
        self.transport = self.enterContext(patch.object(probe.bank, "transport", side_effect=self.send))
        self.created = {"id": BANK_ID, "extId": UUID, "isTestMode": True}
        self.status = {
            "orderId": BANK_ID,
            "extId": UUID,
            "isTestMode": True,
            "status": "STATUS_PAYMENT_PENDING",
            "originalAmount": MONEY,
            "remainingAmount": MONEY,
        }
        product = {
            "name": "Тест",
            "quantity": 1,
            "vat": "VAT_22",
            "type": "TYPE_PRODUCT",
            "extId": "test-1",
            "price": MONEY,
            "needMark": False,
            "positions": [{"price": MONEY}],
        }
        self.details = dict(
            self.created,
            status="STATUS_PAYMENT_PENDING",
            payLink=URL,
            mode="MODE_FULL",
            paymentAlgorithm="PAY_ALGO_SMS",
            fiscalizationType="FISCAL_TYPE_SINGLE",
            expiresAt=stamp(2700),
            deliverySettings={"isEnabled": False},
            amount=MONEY,
            items=[product],
        )
        self.lose_response = False

    def send(self, operation, body):
        if operation == "createOrder":
            if self.lose_response:
                raise TimeoutError(URL + UUID + "fixture-secret")
            return {"order": deepcopy(self.created)}
        if operation == "getOrderStatus":
            return deepcopy(self.status)
        if operation == "getOrderDetails":
            return {"item": deepcopy(self.details)}
        raise AssertionError(operation)

    def invoke(self, action="status", expected="pending", stage=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", ["probe", action]),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = probe.main()
        self.assertEqual(stderr.getvalue(), "")
        if expected == "verification_failed":
            self.assertRegex(
                stdout.getvalue(), r"^verification_failed:(context|create|status|details|link|file)\n\Z"
            )
            if stage:
                self.assertEqual(stdout.getvalue(), expected + ":" + stage + "\n")
        else:
            self.assertEqual(stdout.getvalue(), expected + "\n")
        self.assertEqual(code, int(expected == "verification_failed"))
        if expected != "pending":
            self.assertFalse(self.output.exists())

    def test_create_and_private_handoff(self):
        self.invoke("create")
        calls = [call.args for call in self.transport.call_args_list]
        self.assertEqual([op for op, _ in calls], ["createOrder", "getOrderStatus", "getOrderDetails"])
        for op, body in calls:
            self.assertEqual(body["accessKey"], "fixture-access")
            self.assertEqual(body["requestSign"], probe.bank.signature(op, body, "fixture-secret"))
            self.assertNotIn("fixture-secret", json.dumps(body))
        create, status, details = [body for _, body in calls]
        self.assertEqual(create["extId"], UUID)
        self.assertEqual(status["extId"], UUID)
        self.assertEqual(details["id"], BANK_ID)
        self.assertEqual(create["expiresAt"], stamp(2700))
        self.assertEqual(create["deliverySettings"], {"isEnabled": False})
        self.assertIs(create["enableFiscalization"], False)
        self.assertNotIn("notificationUrl", create)
        page = "https://soyuz-music-shop.github.io/soyuz-music-store/test-1.html"
        self.assertEqual(create["successUrl"], page + "?return=success")
        self.assertEqual(create["failUrl"], page + "?return=fail")
        for field in ("paymentAlgorithm", "mode", "fiscalizationType", "amount"):
            self.assertEqual(create[field], self.details[field])
        self.assertEqual(
            create["items"], [{k: v for k, v in self.details["items"][0].items() if k != "positions"}]
        )
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            json.loads(self.output.read_text()),
            {
                "payLink": URL,
                "approved": {
                    "test": True,
                    "amountMinor": 100,
                    "currency": "643",
                    "quantity": 1,
                    "name": "Тест",
                    "delivery": False,
                    "host": "checkout.pay.ozon.ru",
                    "until": (NOW + 2700) * 1000,
                    "sha256": hashlib.sha256(URL.encode()).hexdigest(),
                },
            },
        )

    def test_status_is_read_only_and_does_not_extend_expiration(self):
        self.status["id"] = self.status.pop("orderId")
        self.details["expiresAt"] = stamp(20)
        self.invoke()
        self.assertEqual(
            [c.args[0] for c in self.transport.call_args_list], ["getOrderStatus", "getOrderDetails"]
        )
        self.assertEqual(json.loads(self.output.read_text())["approved"]["until"], (NOW + 20) * 1000)

    def test_lost_create_no_duplicate_in_job_or_action_retry(self):
        self.lose_response = True
        self.invoke("create", "verification_failed")
        self.invoke("create")
        self.assertEqual(
            [c.args[0] for c in self.transport.call_args_list],
            ["createOrder", "getOrderStatus", "getOrderDetails"],
        )
        self.transport.reset_mock()
        with (
            TemporaryDirectory() as fresh,
            patch.dict(os.environ, {"GITHUB_RUN_ATTEMPT": "2", "RUNNER_TEMP": fresh}),
        ):
            self.invoke("create")
            self.assertEqual(
                [c.args[0] for c in self.transport.call_args_list], ["getOrderStatus", "getOrderDetails"]
            )

    def test_execution_gates_before_network(self):
        for key, value in {
            "OZON_TEST_CONFIRMED": "yes",
            "GITHUB_ACTIONS": "false",
            "GITHUB_RUN_ATTEMPT": "0",
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_REF": "refs/heads/another",
            "GITHUB_REPOSITORY": "other/soyuz-music-store",
            "OZON_TEST_ID": "invalid",
            "OZON_PAY_TEST_ACCESS_KEY": "",
            "OZON_PAY_TEST_SECRET_KEY": " ",
            "GITHUB_WORKSPACE": str(self.folder),
            "RUNNER_TEMP": ".",
        }.items():
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                self.invoke("create", "verification_failed")
        self.invoke(URL, "verification_failed", "context")
        self.transport.assert_not_called()

    def test_reject_production_create_before_followup(self):
        self.created["isTestMode"] = False
        self.invoke("create", "verification_failed", "create")
        self.assertEqual(self.transport.call_count, 1)

    def test_reject_wrong_create_identity(self):
        self.created["id"] = UUID
        self.invoke("create", "verification_failed", "status")
        self.assertEqual(self.transport.call_count, 2)

    def test_reject_conflicting_create_and_read_links(self):
        self.created["payLink"] = URL + "other"
        self.invoke("create", "verification_failed", "link")
        self.assertEqual(self.transport.call_count, 3)

    def test_reject_ambiguous_or_missing_delivery(self):
        for obj in (self.created, self.status, self.details):
            with patch.dict(obj, deliverySettings={"provider": "PROVIDER_SELLERS"}):
                self.invoke("create" if obj is self.created else "status", "verification_failed")
        del self.details["deliverySettings"]
        self.invoke(expected="verification_failed", stage="details")

    def test_receipt_off_in_test_mode_may_omit_fiscal_classification_value(self):
        for obj in (self.created, self.details):
            obj["fiscalizationType"] = "FISCAL_TYPE_UNSPECIFIED"
        self.invoke("create")
        for bad in ({"enableFiscalization": True}, {"enableFiscalization": "false"},
                    {"isTestMode": False}, {"fiscalizationType": "FISCAL_TYPE_DOUBLE"}):
            with self.subTest(field=next(iter(bad))), patch.dict(self.details, bad):
                self.invoke(expected="verification_failed", stage="details")

    def test_missing_essential_fields_and_unknown_status(self):
        for obj, keys in (
            (self.status, ("orderId", "originalAmount", "remainingAmount", "status", "extId")),
            (self.details, ("id", "items", "mode", "expiresAt", "payLink")),
        ):
            for key in keys:
                with self.subTest(key=key), patch.dict(obj):
                    del obj[key]
                    self.invoke(expected="verification_failed")
        self.status["status"] = self.details["status"] = URL
        self.invoke(expected="verification_failed")

    def test_temporary_file_failure_is_sanitized(self):
        with patch.object(probe.os, "replace", side_effect=OSError(URL)):
            self.invoke(expected="verification_failed", stage="file")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_no_handoff_for_unconfirmed_or_settled_status(self):
        for status, expected in (
            ("STATUS_NEW", "pending"),
            ("STATUS_PAID", "paid"),
            ("STATUS_CANCELED", "failed"),
            ("STATUS_EXPIRED", "expired"),
            ("STATUS_REFUNDED", "refunded"),
        ):
            with self.subTest(stage=status):
                self.output.write_text("stale")
                self.status["status"] = self.details["status"] = status
                if status == "STATUS_REFUNDED":
                    self.status["remainingAmount"] = dict(MONEY, value="0")
                self.invoke(expected=expected)
                self.assertFalse(self.output.exists())

    def test_readback_inconsistencies_fail_closed(self):
        item = self.details["items"][0]
        for obj, mutations in (
            (
                self.status,
                {
                    "orderId": UUID,
                    "id": UUID,
                    "extId": BANK_ID,
                    "isTestMode": 1,
                    "status": "STATUS_PAID",
                    "originalAmount": dict(MONEY, value="101"),
                    "remainingAmount": dict(MONEY, value="102"),
                },
            ),
            (
                self.details,
                {
                    "id": UUID,
                    "orderId": UUID,
                    "isTestMode": False,
                    "extId": BANK_ID,
                    "paymentAlgorithm": "OTHER",
                    "fiscalizationType": "OTHER",
                    "mode": "OTHER",
                    "amount": dict(MONEY, currencyCode="840"),
                    "deliverySettings": {"isEnabled": True},
                    "deliveryDetails": {"orderNumber": "abc"},
                    "notificationUrl": URL,
                    "successUrl": URL,
                    "failUrl": URL,
                    "postings": [{}],
                    "items": [item, item],
                    "expiresAt": stamp(0),
                },
            ),
            (
                item,
                {
                    "quantity": True,
                    "name": "other",
                    "price": dict(MONEY, value="1"),
                    "vat": "VAT_0",
                    "needMark": True,
                    "extId": UUID,
                    "type": "TYPE_SERVICE",
                    "positions": [{"price": dict(MONEY, value="0")}],
                },
            ),
        ):
            for key, value in mutations.items():
                with self.subTest(key=key), patch.dict(obj, {key: value}):
                    self.output.write_text("stale")
                    self.invoke(expected="verification_failed")
        for obj in (self.details, self.status):
            with patch.dict(obj):
                del obj["isTestMode"]
                self.invoke(expected="verification_failed")
        self.details["expiresAt"] = stamp(2701)
        self.invoke(expected="verification_failed")

    def test_reject_untrusted_links(self):
        for link in (
            "http://pay.ozon.ru/",
            "https://ozon.ru/",
            "https://pay.ozon.ru.evil.invalid/",
            "https://user@pay.ozon.ru/",
            "https://pay.ozon.ru:443/",
            "https://pay..ozon.ru/",
            "https://pay.ozon.ru\\@other.invalid/",
            URL + "\n",
            URL + " ",
            URL + "a" * 4097,
            None,
        ):
            with self.subTest(), patch.dict(self.details, payLink=link):
                self.invoke(expected="verification_failed")


if __name__ == "__main__":
    unittest.main()
