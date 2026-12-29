"""One fixed Ozon Pay test order for a manually dispatched, protected Actions job.

The provider uses the token to select its environment. Supply only test credentials
from the test environment. Keep OZON_TEST_ID stable for all reads and retries.
Never upload or log the plaintext file. Its consumer must remove it after use.
"""

import json
import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from time import time
from types import SimpleNamespace
from urllib.parse import quote, urlsplit
from uuid import UUID

from pay199 import acquiring as bank

REPOSITORY = "soyuz-music-shop/soyuz-music-store"
PAGE = "https://soyuz-music-shop.github.io/soyuz-music-store/test-1.html"
TTL = 45 * 60
PRODUCT = {
    "extId": "test-1",
    "type": "TYPE_PRODUCT",
    "name": "Тест",
    "quantity": 1,
    "price": bank.money(100),
    "vat": "VAT_22",
    "needMark": False,
}
SETTINGS = {
    "mode": "MODE_FULL",
    "paymentAlgorithm": "PAY_ALGO_SMS",
    "fiscalizationType": "FISCAL_TYPE_SINGLE",
}
RETURNS = {"successUrl": PAGE + "?return=success", "failUrl": PAGE + "?return=fail"}


def context(action):
    env = os.environ
    bank.check(
        action in ("create", "status")
        and env.get("GITHUB_ACTIONS") == "true"
        and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        and env.get("GITHUB_REF") == "refs/heads/main"
        and env.get("GITHUB_REPOSITORY", "").lower() == REPOSITORY
        and env.get("OZON_TEST_CONFIRMED") == "YES"
    )
    attempt = env["GITHUB_RUN_ATTEMPT"]
    bank.check(re.fullmatch(r"[1-9][0-9]*", attempt))
    external = env["OZON_TEST_ID"]
    uid = UUID(external)
    bank.check(str(uid) == external and uid.int != 0)
    folder = Path(env["RUNNER_TEMP"])
    bank.check(folder.is_absolute() and folder.is_dir())
    folder = folder.resolve(strict=True)
    workspace = Path(env.get("GITHUB_WORKSPACE") or Path(__file__).resolve().parents[1]).resolve()
    bank.check(not folder.is_relative_to(workspace))
    return external, folder, action == "create" and attempt == "1"


def client():
    access = os.environ["OZON_PAY_TEST_ACCESS_KEY"]
    secret = os.environ["OZON_PAY_TEST_SECRET_KEY"]
    bank.check(
        access.strip() and secret.strip() and access == access.strip() and secret == secret.strip()
    )
    # Only use Checkout.call for its existing signature and fixed HTTPS transport.
    return bank.Checkout(access, secret, None, None, send=bank.transport)


def identity(obj, external):
    bank.check(
        obj.get("isTestMode") is True
        and obj.get("extId") == external
        and obj.get("extOrderId", external) == external
    )
    order_id = obj.get("orderId", obj.get("id"))
    bank.check(
        isinstance(order_id, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", order_id)
        and obj.get("id", order_id) == order_id
    )
    return order_id


def validate_fields(obj):
    """Reject contradictory optional fields in any of the three replies."""
    for key in ("amount", "originalAmount"):
        if key in obj:
            bank.check(bank.amount(obj[key]) == 100)
    # This isolated test explicitly disables receipt issuance. Ozon returns
    # FISCAL_TYPE_UNSPECIFIED in this case even when SINGLE was requested.
    bank.check(obj.get("enableFiscalization", False) is False)
    for key, value in SETTINGS.items():
        if (key == "fiscalizationType" and obj.get("isTestMode") is True
                and obj.get(key) == "FISCAL_TYPE_UNSPECIFIED"):
            continue
        bank.check(obj.get(key, value) == value)
    bank.check(all(obj.get(key, value) == value for key, value in RETURNS.items()))
    bank.check(
        not obj.get("notificationUrl")
        and not obj.get("deliveryDetails")
        and not obj.get("postings")
        and not obj.get("postingsB2C")
    )
    if "deliverySettings" in obj:
        bank.check(obj["deliverySettings"].get("isEnabled") is False)
    if "items" not in obj:
        return
    items = obj["items"]
    bank.check(isinstance(items, list) and len(items) == 1)
    item = items[0]
    bank.check(type(item["quantity"]) is int and item.get("needMark", False) is False)
    bank.check(all(item.get(k) == PRODUCT[k] for k in ("name", "quantity", "vat", "type", "extId")))
    bank.check(bank.amount(item["price"]) == 100)
    if "positions" in item:
        positions = item["positions"]
        bank.check(
            isinstance(positions, list)
            and len(positions) == 1
            and bank.amount(positions[0]["price"]) == 100
        )


def approval(link, expires, deadline):
    bank.check(
        isinstance(link, str)
        and link.startswith("https://")
        and len(quote(link, safe="")) <= 4096
        and "\\" not in link
        and all(ch.isprintable() and not ch.isspace() for ch in link)
    )
    parsed = urlsplit(link)
    host = parsed.hostname
    bank.check(
        host
        and parsed.netloc == host
        and len(host) <= 253
        and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+ozon\.ru", host)
    )
    stamp = datetime.fromisoformat(expires)
    bank.check(stamp.tzinfo is not None)
    until = int(stamp.timestamp() * 1000)
    bank.check(time() * 1000 < until <= deadline * 1000)
    return {
        "payLink": link,
        "approved": {
            "test": True,
            "amountMinor": 100,
            "currency": "643",
            "quantity": 1,
            "name": "Тест",
            "delivery": False,
            "host": host,
            "sha256": bank.digest([link]),
            "until": until,
        },
    }


def report_schema(stage, obj):
    """Only protocol enums and boolean checks. Never print IDs, URLs or response bodies."""
    if os.getenv("GITHUB_WORKFLOW") != "Ozon Pay 1 RUB test":
        return
    flags = {}
    for key in ("mode", "paymentAlgorithm", "fiscalizationType", "status"):
        value = obj.get(key)
        if isinstance(value, str) and re.fullmatch(r"(?:MODE|PAY_ALGO|FISCAL_TYPE|STATUS)_[A-Z_]{1,39}", value):
            flags[key] = value
        else:
            flags[key] = "other" if key in obj else "absent"
    for key in ("isTestMode", "enableFiscalization"):
        flags[key] = obj.get(key) if type(obj.get(key)) is bool else "absent"
    for key in ("items", "expiresAt", "payLink", "originalAmount", "remainingAmount",
                "deliveryDetails", "notificationUrl", "extId", "id", "orderId"):
        flags[key] = bool(obj.get(key))
    for key, wanted in RETURNS.items():
        flags[key] = "matches" if obj.get(key) == wanted else "other" if obj.get(key) else "absent"
    settings = obj.get("deliverySettings")
    flags["delivery"] = ("absent" if settings is None else "off"
                         if isinstance(settings, dict) and settings.get("isEnabled") is False else "check")
    if isinstance(obj.get("items"), list) and len(obj["items"]) == 1 and isinstance(obj["items"][0], dict):
        x = obj["items"][0]
        flags["matches"] = [k for k in PRODUCT if x.get(k) == PRODUCT[k]]
    print("test_schema", stage, json.dumps(flags, separators=(",", ":")))


def verify(api, external, created, deadline, progress):
    progress.stage = "status"
    status = api.call("getOrderStatus", extId=external)
    report_schema("status", status)
    order_id = identity(status, external)
    if created is not None:
        bank.check(identity(created, external) == order_id)
    progress.stage = "details"
    details = api.call("getOrderDetails", id=order_id)["item"]
    report_schema("details", details)
    progress.stage = "status"
    validate_fields(status)
    state = bank.STATES[status["status"]]
    bank.check(bank.amount(status["originalAmount"]) == 100)
    remaining = bank.amount(status["remainingAmount"])
    bank.check(
        remaining <= 100
        and (state != "paid" or remaining == 100)
        and (state != "refunded" or remaining == 0)
        and (state != "partial_refund" or 0 < remaining < 100)
    )
    progress.stage = "details"
    bank.check(identity(details, external) == order_id and status["status"] == details["status"])
    bank.check(all(key in details for key in (*SETTINGS, "items", "deliverySettings")))
    validate_fields(details)
    if status["status"] != "STATUS_PAYMENT_PENDING":
        return state, None
    if created is not None:
        bank.check(created.get("status") in (None, "STATUS_NEW", "STATUS_PAYMENT_PENDING"))
    progress.stage = "link"
    link = details["payLink"]
    for obj in (created, status):
        if obj and obj.get("payLink"):
            bank.check(obj["payLink"] == link)
    return state, approval(link, details["expiresAt"], deadline)


def save(path, result):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as file:
        tmp = Path(file.name)
        try:
            os.fchmod(file.fileno(), 0o600)
            json.dump(result, file, ensure_ascii=False, separators=(",", ":"))
            file.flush()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def run(action, progress):
    external, folder, create = context(action)
    output = folder / "ozon-order.json"
    output.unlink(missing_ok=True)
    api = client()
    deadline = int(time()) + TTL
    created = None
    if create:
        # Mark the attempt before sending. Even a lost response must lead only to reads.
        marker = folder / (".ozon-test-" + bank.digest([external]))
        try:
            marker.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            create = False
    if create:
        progress.stage = "create"
        stamp = datetime.fromtimestamp(deadline, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        response = api.call(
            "createOrder",
            extId=external,
            expiresAt=stamp,
            **SETTINGS,
            **RETURNS,
            items=[PRODUCT.copy()],
            amount=bank.money(100),
            enableFiscalization=False,
            deliverySettings={"isEnabled": False},
        )
        created = response["order"]
        identity(created, external)
        validate_fields(created)
    state, result = verify(api, external, created, deadline, progress)
    if result is not None:
        progress.stage = "file"
        save(output, result)
    return state


def main():
    progress = SimpleNamespace(stage="context")
    try:
        bank.check(len(sys.argv) == 2)
        state = run(sys.argv[1], progress)
    except Exception as error:  # noqa: BLE001
        # Provider data, arguments, URLs and exception texts must never reach the job log.
        if os.getenv("GITHUB_WORKFLOW") == "Ozon Pay 1 RUB test":
            tb = error.__traceback__
            locations = []
            while tb:
                module = tb.tb_frame.f_code.co_filename.rsplit("/", 1)[-1]
                if module in {"ozon_pay_probe.py", "acquiring.py"}:
                    locations.append(f"{module}#{tb.tb_lineno}")
                tb = tb.tb_next
            print("validation_steps", " ".join(locations))
        print("verification_failed:" + progress.stage)
        return 1
    print(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
