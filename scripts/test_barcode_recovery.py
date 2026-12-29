"""Offline regression tests for missing barcode metadata on Pages."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import sync_ozon as sync


class BarcodeRepair(unittest.TestCase):
    def setUp(self):
        self.offer = "native-offer"
        self.ean = "0012345678905"
        self.old = {"id": self.offer, "publishedAt": "2026-12-24", "source": "ozon-api",
                    "image": "https://ir.ozone.ru/item.jpg", "specs": {"Цвет": "синий"},
                    "_ozonUpdatedAt": "2026-12-24T13:23:05Z", "price": 3000, "available": True, "stock": 10}
        self.item = dict(offer_id=self.offer, id=31, sku=69, barcodes=[self.ean],
                         created_at="2026-12-24T13:23:05Z", primary_image=[self.old["image"]])
        self.attrs = dict(offer_id=self.offer, id=31, barcodes=[self.ean])

    def repair(self, products, info=None, attrs=None):
        data = {self.offer: self.item} if info is None else info
        attributes = {self.offer: self.attrs} if attrs is None else attrs
        codes = sync.seller_barcodes(data, attributes)
        return sync.restore_source_fields(products, data, attributes, codes)

    def test_exact_native_fields_and_idempotence(self):
        for fields in ({"barcode": self.ean}, {"barcodes": [self.ean, self.ean]}, {"ean": self.ean}):
            info = {self.offer: dict(self.item, barcodes=[])}
            info[self.offer].update(fields)
            row = self.old.copy()
            self.assertEqual(self.repair([row], info)["restored"], 1)
            self.assertEqual(row, dict(self.old, ean=self.ean, specs={"Штрихкод": self.ean, "Цвет": "синий"}))
            self.assertFalse(self.repair([row], info))

    def test_no_deduction_or_overwrite(self):
        for fields in ({"source":"music"}, {"publishedAt":"2025-01-01"}, {"image":"other"},
                       {"sku":13}, {"ozonProductId":"41"}, {"ean":self.ean[1:]},
                       {"specs":{"Штрихкод":"A;B"}}, {"barcode":1234}, {"_ozonUpdatedAt":""}):
            row = dict(self.old, **fields)
            self.assertFalse(self.repair([row])["restored"])
            self.assertEqual(row, dict(self.old, **fields))
        row = dict(self.old, id=self.ean)
        self.assertFalse(self.repair([row], {}, {})["restored"])
        self.assertIsNone(sync.product_ean(row))

    def test_source_disagreement_duplicate_missing_and_numeric(self):
        for fields in ({"barcodes":[self.ean,"111"]}, {"barcodes":[123]}, {"id":13},
                       {"barcode":self.ean[1:]}, {"offer_id":"other"}, {"barcodes":"001"}):
            self.assertFalse(self.repair([self.old.copy()], attrs={self.offer:dict(self.attrs,**fields)})["restored"])
        self.assertFalse(self.repair([self.old.copy()], attrs={})["restored"])
        self.assertFalse(self.repair([self.old.copy(), {"id":"two","ean":self.ean}])["restored"])
        self.assertFalse(self.repair([self.old.copy()], {self.offer:self.item,"dup":dict(self.item,offer_id="dup")})["restored"])
        self.assertFalse(sync.seller_barcodes({"a":{"offer_id":"a","barcodes":[]}}, {}))

    def test_repair_only_does_not_invoke_other_services_or_reorder(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = root / "products.json"
            original = [dict(id="first",price=30,stock=4), self.old]
            catalog.write_text(json.dumps(original))
            (root / ".github").mkdir()
            (root / ".github" / "refresh-catalog").write_text("barcodes-only one")
            event = root / "event.json"
            event.write_text(json.dumps({"before":"one"}))
            def forbidden(*args, **kwargs):
                raise AssertionError("Unexpected external operation")
            with patch.dict(os.environ, GITHUB_EVENT_NAME="push", GITHUB_EVENT_PATH=str(event)), \
                 patch.multiple(sync, ROOT=root, CATALOG=catalog, CLIENT_ID="offline", API_KEY="offline",
                                stock_map=forbidden, load_projection=forbidden,
                                notify_waitlist=forbidden, notify_newsletter=forbidden, post=forbidden,
                                all_product_ids=lambda *args:[] if args else [31], product_info=lambda ids:{self.offer:self.item},
                                product_attributes=lambda ids:{self.offer:self.attrs}):
                sync.main()
                after = json.loads(catalog.read_text())
                self.assertEqual(after[0], original[0])
                self.assertEqual(sync.product_ean(after[1]), self.ean)
                self.assertEqual(after[1]["price"], 3000)
                data = catalog.read_bytes()
                sync.main()
                self.assertEqual(data, catalog.read_bytes())
                event.write_text(json.dumps({"before":"two"}))
                self.assertFalse(sync.barcode_refresh_requested())
                os.environ["GITHUB_EVENT_NAME"]="schedule"
                self.assertFalse(sync.barcode_refresh_requested())

    def test_archive_is_read_only_for_missing_metadata(self):
        closed = dict(self.item, id=43, offer_id="old", barcodes=["0005"])
        data = {31: self.item, 43: closed}
        with patch.object(sync, "all_product_ids", side_effect=[[31], [43], [43], []]), \
             patch.object(sync, "product_info", side_effect=lambda ids:{data[i]["offer_id"]: data[i] for i in ids}), \
             patch.object(sync, "product_attributes", side_effect=[{self.offer:self.attrs}, {"old":closed}]) as reads:
            info, attrs, archived = sync.read_barcode_sources()
            reads.assert_called_with([43], "ARCHIVED")
            self.assertEqual(archived, {"old":"auto"})
            old = dict(self.old, id="old", stock=0, available=False)
            self.assertEqual(self.repair([old], info, attrs)["restored"], 1)
            self.assertEqual((old["ean"], old["stock"], old["available"]), ("0005", 0, False))

    def test_auto_and_manual_union_by_exact_barcode(self):
        data = {n: dict(self.item, id=n, offer_id=str(n), barcodes=["00"+str(n)]) for n in (31, 32, 33, 34)}
        def source(ids, *args):
            return {str(i):data[i] for i in ids}
        with patch.object(sync, "all_product_ids", side_effect=[[31], [32], [32,33], [34]]), \
             patch.object(sync, "product_info", side_effect=source), \
             patch.object(sync, "product_attributes", side_effect=source):
            info, attrs, archived = sync.read_barcode_sources()
            codes = sync.seller_barcodes(info, attrs)
            labels = sync.archive_by_ean(codes, archived)
            self.assertEqual(labels, {"0032":"auto","0033":"auto","0034":"manual"})
            products = [dict(self.old, id="0033", ean="33"), dict(self.old, id="other", ean="0033")]
            sync.mark_archives(products, labels)
            self.assertNotIn("ozonArchive", products[0])
            self.assertEqual(products[1]["ozonArchive"], "auto")
            self.assertEqual(products[1]["stock"], 10)
            self.assertFalse(sync.fresh_notification(products[1]))

    def test_archive_ignores_stale_stock_until_active_confirmed(self):
        rows = [dict(self.old, ean=self.ean)]
        archive = {self.offer:"auto"}
        with patch.object(sync, "read_barcode_sources", return_value=(
                {self.offer:self.item}, {self.offer:self.attrs}, archive)), \
             patch.object(sync, "product_description", return_value=""), \
             patch.object(sync, "stock_map", return_value={self.offer:2}) as stocks:
            sync.before_cutover(rows)
            self.assertEqual(rows[0]["ozonArchive"], "auto")
            self.assertEqual(rows[0]["stock"], 10)
            archive.clear()
            stocks.return_value = {}
            sync.before_cutover(rows)
            self.assertEqual(rows[0]["ozonArchive"], "auto")
            stocks.return_value = {self.offer:2}
            sync.before_cutover(rows)
            self.assertNotIn("ozonArchive", rows[0])
            self.assertEqual(rows[0]["stock"], 2)

