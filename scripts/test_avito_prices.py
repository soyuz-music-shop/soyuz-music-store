"""Price and product identity from an isolated Shadow publication. No network."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import sync_ozon as sync


class AvitoPriceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.catalog = root / "products.json"
        self.report = root / "avito-price-report.json"
        self.path = root / "data" / "shadow-catalog-v1.json"
        self.path.parent.mkdir()
        self.code = "0727361192396"
        self.old = {"id": "offer-1", "artist": "Artist", "title": "Title",
                    "specs": {"Штрихкод": self.code}, "description": "Сохранить",
                    "price": 7999, "oldPrice": 8500, "ozonPrice": 6800, "available": True, "stock": 7}
        self.catalog.write_text(json.dumps([self.old]))
        self.now = datetime.now(timezone.utc)
        self.item = dict(offer_id="offer-1", ean=self.code, product_id="202", sku="700",
                         title="Artist — Title (LP)", image=None, images=[],
                         price_minor=546099, price_source="avito", active=True, available=2, observed_at=self.now.isoformat())
        self.batch = dict(version=1, complete=True, currency="RUB", price_source="avito",
                          generated_at=self.now.isoformat(), expires_at=(self.now + timedelta(seconds=180)).isoformat(),
                          ozon_snapshot_id="ozon-snapshot", avito_snapshot_id="avito-snapshot",
                          items_count=1, items=[self.item])

    def export(self, *rows, **kwargs):
        data = dict(self.batch, items=list(rows), items_count=len(rows))
        self.path.write_text(json.dumps({**data, **kwargs}), encoding="utf-8")

    def sync(self):
        with patch.multiple(sync, CATALOG=self.catalog, AVITO_REPORT=self.report,
                            CLIENT_ID="not-used", API_KEY="not-used"), \
             patch.object(sync, "notify_newsletter"), patch.object(sync, "notify_waitlist"), \
             patch.object(sync.urllib.request, "urlopen", side_effect=AssertionError("network")):
            sync.main()
        return json.loads(self.catalog.read_text())

    def test_exact_barcode_only(self):
        self.assertEqual(sync.product_ean(self.old), self.code)
        for value in (int(self.code), self.code + " ", "EAN " + self.code, "123,456", "１２３４", ""):
            self.assertIsNone(sync.product_ean({"ean": value}))
        self.assertIsNone(sync.product_ean({**self.old, "ean": self.code[1:]}))
        self.assertIsNone(sync.product_ean({"id": self.code, "title": self.code, "sku": self.code,
                                           "specs": {"Артикул": self.code, "ISBN": self.code}}))
        self.export(dict(self.item, ean=self.code[1:]))
        self.assertNotEqual(self.sync()[0]["description"], self.old["description"])

    def test_full_catalog_prices_and_availability(self):
        self.export(self.item,
                    dict(self.item, offer_id="2", ean="0889854513016", price_minor=None),
                    dict(self.item, offer_id="3", ean="4050538801354", active=False),
                    dict(self.item, offer_id="4", ean=None),
                    dict(self.item, offer_id="5", ean="0001", title=None),
                    dict(self.item, offer_id="6", ean="0002", observed_at=(self.now-timedelta(minutes=6)).isoformat()))
        first, *rest = self.sync()
        self.assertEqual((first["ean"], first["price"], first["stock"]), (self.code, 5460.99, 2))
        self.assertNotIn("ozonPrice", first)
        self.assertEqual(first["description"], self.old["description"])
        self.assertEqual(len(rest), 5)
        self.assertTrue(all(not p["available"] and not p["stock"] for p in rest))
        missing = rest[0]
        self.assertEqual((missing["price"], missing["priceSource"]), (0, "missing"))
        self.assertEqual(self.sync(), [first, *rest])

    def test_shadow_formula_is_separate_and_guarded(self):
        computed = dict(self.item, price_minor=546000, price_source="formula")
        self.export(self.item,
                    dict(computed, offer_id="2", ean="0889854513016"),
                    dict(computed, offer_id="3", ean="4610297810013"),
                    dict(computed, offer_id="4", ean="2000123456789"),
                    dict(computed, offer_id="5", ean="0123456789123", price_minor=546001),
                    dict(computed, offer_id="6", ean="0223456789123", price_source="ozon"),
                    dict(computed, offer_id="7", ean="0323456789123", price_source=None),
                    dict(computed, offer_id="8", ean="123"))
        direct, formula, *blocked = self.sync()
        self.assertEqual((direct["priceSource"], direct["price"]), ("avito", 5460.99))
        self.assertEqual((formula["priceSource"], formula["price"]), ("formula", 5460))
        self.assertTrue(all(not p["available"] and not p["price"] for p in blocked))
        report = json.loads(self.report.read_text())
        self.assertEqual((report["matched"], report["calculated"], report["unmatchedCount"]), (1, 1, 6))

    def test_ambiguous_ean_does_not_transfer_old_data(self):
        self.export(self.item, dict(self.item, offer_id="second"),
                    dict(self.item, offer_id="other", ean="0194397055511"))
        first, second, _ = self.sync()
        for p in (first, second):
            self.assertFalse(p["available"])
            self.assertEqual(p["price"], 0)
            self.assertFalse(p["description"])

    def test_changed_edition_stays_blocked_across_syncs(self):
        self.export(self.item)
        self.sync()
        self.export(dict(self.item, sku="999"))
        for _ in range(2):
            product, = self.sync()
            self.assertTrue(product["shadowBindingConflict"])
            self.assertEqual((product["stock"], product["price"], product["description"]), (0, 0, ""))

    def test_reject_partial_or_stale_without_replacing_catalog(self):
        before = self.catalog.read_bytes()
        for patch_data in (dict(complete=False), dict(currency="USD"), dict(price_source="ozon"),
                           dict(items_count=2), dict(ozon_snapshot_id=""), dict(avito_snapshot_id=None),
                           dict(expires_at=(self.now - timedelta(days=1)).isoformat()),
                           dict(items=[dict(self.item, price_minor=1.5)]),
                           dict(items=[dict(self.item, ean=123)]),
                           dict(items=[self.item, self.item], items_count=2)):
            with self.subTest(patch=patch_data):
                self.export(self.item, **patch_data)
                with self.assertRaises(ValueError):
                    self.sync()
                self.assertEqual(self.catalog.read_bytes(), before)

    def test_missing_prices_and_missing_snapshot_never_fall_back(self):
        self.export(self.item)
        self.sync()
        self.export(dict(self.item, price_minor=None), avito_snapshot_id=None)
        product = self.sync()[0]
        self.assertEqual((product["stock"], product["price"], product["available"]), (0, 0, False))
        self.path.unlink()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse(sync.fresh_notification(dict(product, shadowExpiresAt="2000-01-01T00:00:00Z")))

    def test_before_cutover_does_not_change_prices_or_join_by_title_or_offer(self):
        info = {"offer-1": {"name": "Artist — Title", "price": "25000", "barcodes": [self.code]},
                "new": {"name": "New", "price": "500", "barcodes": ["111222"]}}
        with patch.object(sync, "all_product_ids", return_value=[1, 2]), \
             patch.object(sync, "product_info", return_value=info), \
             patch.object(sync, "product_attributes", return_value={}), \
             patch.object(sync, "product_description", return_value=""), \
             patch.object(sync, "stock_map", return_value={"offer-1": 4, "new": 9}):
            old, new = self.sync()
            self.assertEqual((old["price"], old["stock"]), (7999, 4))
            self.assertEqual((new["price"], new["stock"], new["available"]), (0, 0, False))
            info["offer-1"]["barcodes"] = [self.code[1:]]
            info["offer-1"]["name"] = "Другая запись"
            self.assertEqual(self.sync()[0], old)

    def test_cutover_guard_preserves_file_on_unexpected_price_change(self):
        before = self.catalog.read_bytes()
        with patch.object(sync, "before_cutover", return_value=[dict(self.old, price=1)]):
            with self.assertRaisesRegex(ValueError, "pre-cutover price"):
                self.sync()
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_seller_requires_confirmed_stock_and_matching_attributes(self):
        info = {"offer-1": {"name": "Artist — New", "barcodes": [self.code]}}
        attrs = {}
        seller = {"items": []}
        with patch.object(sync, "all_product_ids", return_value=[1]), \
             patch.object(sync, "product_info", return_value=info), \
             patch.object(sync, "product_attributes", return_value=attrs), \
             patch.object(sync, "post", return_value=seller):
            valid = {"offer_id": "offer-1", "stocks": [{"present": 2, "reserved": 2}]}
            for rows in ([], [valid, valid], [dict(valid, stocks=[])],
                         [dict(valid, stocks=[{"present": 0}])],
                         [dict(valid, stocks=[{"present": "?", "reserved": 1}])]):
                seller["items"] = rows
                self.assertEqual(self.sync(), [self.old])
            seller["items"] = [valid]
            attrs["offer-1"] = {"barcodes": [self.code[1:]]}
            self.assertEqual(self.sync(), [self.old])
            attrs.clear()
            self.catalog.write_text(json.dumps([dict(self.old, price="7999")]))
            self.assertEqual(self.sync(), [dict(self.old, price="7999")])
            self.catalog.write_text(json.dumps([self.old]))
            result, = self.sync()
            self.assertEqual((result["price"], result["stock"], result["available"]), (7999, 0, False))

    def test_excel_rejects_empty_or_ambiguous_workbook_before_workflow_cleanup(self):
        from openpyxl import Workbook
        from scripts import import_ozon_excel as excel
        before = self.catalog.read_bytes()

        def save(name, *rows):
            book = Workbook()
            sheet = book.active
            for n, label in enumerate(["Артикул", "Название товара", "Штрихкод", "EAN"], 1):
                sheet.cell(2, n, label)
            for n, row in enumerate(rows, 5):
                for col, value in enumerate(row, 1):
                    sheet.cell(n, col, value)
            source = self.catalog.parent / name
            book.save(source)
            return str(source)

        valid = save("ok.xlsx", ["offer-1", "Changed", self.code])
        for rows in ([["offer-1", "Invalid", int(self.code)]],
                     [["offer-1", "Conflict", self.code, self.code[1:]]],
                     [["offer-1", "Wrong EAN", self.code[1:]]],
                     [["new", "One", "001"], ["new", "Two", "002"]],
                     [["a", "One", "012"], ["b", "Two", "012"]], []):
            invalid = save("bad.xlsx", *rows)
            for files in ([invalid], [valid, invalid]):
                with patch.object(sys, "argv", ["import_ozon_excel.py", "--catalog", str(self.catalog), *files]):
                    with self.assertRaises(SystemExit) as failure:
                        excel.main()
                self.assertTrue(failure.exception.code)
                self.assertEqual(self.catalog.read_bytes(), before)
                self.assertTrue(all(Path(path).exists() for path in files))

    def test_excel_cannot_override_stock_price_or_membership(self):
        from openpyxl import Workbook
        from scripts import import_ozon_excel as excel
        self.export(self.item)
        self.sync()
        book = Workbook()
        sheet = book.active
        for n, label in enumerate(["Артикул", "Название товара", "Штрихкод", "Предельная цена, руб.",
                                   "Аннотация"], 1):
            sheet.cell(2, n, label)
        for n, code in enumerate((self.code, self.code[1:], int(self.code)), 5):
            for col, value in enumerate(["offer-1", "Artist — Title", code, 1, f"Описание {n}"], 1):
                sheet.cell(n, col, value)
        sheet.append(["new-offer", "Extra", "4567", 1, "Extra"])
        source = self.catalog.parent / "data.xlsx"
        book.save(source)
        with patch.object(sys, "argv", ["import_ozon_excel.py", "--catalog", str(self.catalog), str(source)]):
            excel.main()
        product, = json.loads(self.catalog.read_text())
        self.assertEqual((product["price"], product["stock"], product["description"]),
                         (5460.99, 2, "Описание 5"))
        self.assertEqual((product["id"], product["ean"]), ("offer-1", self.code))


if __name__ == "__main__":
    unittest.main()
