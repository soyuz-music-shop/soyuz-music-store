import unittest
from app.catalog_formats import resolve
from app.catalog import public_item


class StoreUi18(unittest.TestCase):
    def test_book(self):
        for attrs in [
            dict(type_id=971445087),
            dict(specs={"9236": "Печатная книга"}),
            dict(type_name="Печатная книга"),
        ]:
            self.assertEqual(
                resolve("x", dict(name="Book (DVD)", media="Компакт-диск", **attrs)),
                ("book", "Книга", False),
            )
        self.assertEqual(
            resolve("x", dict(name="А. Б (книга, твердый переплет)", media="Компакт-диск"))[0], "book"
        )
        self.assertEqual(
            resolve("x", dict(name="Rammstein (2LP + 38стр Книга с фото)")), ("vinyl", "LP", False)
        )

    def test_carrier(self):
        for fmt, category, label in [
            ("CD", "cd", "CD"),
            ("MC/Аудиокассета", "tape", "MC"),
            ("DVD", "movie", "DVD"),
            ("Blu-ray", "movie", "Blu-ray"),
            ("2 CD + DVD", "cd", "CD + DVD"),
            ("2LP", "vinyl", "LP"),
        ]:
            self.assertEqual(
                resolve("x", dict(name="X (" + fmt + ")", media="Компакт-диск", type_id=392547272)),
                (category, label, False),
            )
        self.assertEqual(resolve("x", dict(name="X", type_name="Музыкальный диск")), ("other", "", False))
        self.assertEqual(
            resolve("4607141680670S", dict(name="Вернись в Сорренто")), ("cd", "CD + DVD", False)
        )
        self.assertEqual(resolve("4607141680670", dict(name="Вернись в Сорренто"))[0], "other")

    def test_box(self):
        for fmt in [
            "4LP",
            "4CD",
            "LP + CD",
            "LP+MC",
            "LP + DVD",
            "LP + Blu-ray",
            "3CD + DVD",
            "2CD + 2 x Blu-Ray",
            "2CD Бокс-сет",
            "CD Box Set",
        ]:
            self.assertTrue(resolve("x", dict(name="Y (" + fmt + ")"))[2], fmt)
        for fmt in [
            "3LP",
            "CD+DVD",
            "2CD+DVD",
            "3CD Jewel Box",
            "DVD Box",
            "CD/Компакт-диск/CD",
            "CD DigiBook",
        ]:
            self.assertFalse(resolve("x", dict(name="Y (Live '07) (" + fmt + ")"))[2], fmt)
        for data in [
            dict(packaging="Box Set"),
            dict(specs={"Упаковка": "box-set"}),
            dict(media_qty="4 шт."),
            dict(specs={"4311": 4}),
            dict(specs={"4384": "LP+CD"}),
        ]:
            self.assertTrue(resolve("x", dict(name="Y", media="Компакт-диск", **data))[2])
        self.assertFalse(
            resolve("x", dict(name="Y", media_qty=3, description="also available as a Box Set"))[2]
        )

    def test_view(self):
        row = dict(
            ean="x",
            card=dict(name="X (LP+CD)", media="Компакт-диск"),
            quantity=1,
            status="MATCH",
            amount_minor=50,
            source_updated_at=None,
        )
        for detail in (True, False):
            v = public_item(row, detail=detail)
            self.assertEqual(
                (v["category"], v["carrier_label"], v["box_set"]), ("vinyl", "LP + CD", True)
            )
            self.assertEqual(v["media"], "Компакт-диск")
            self.assertEqual(v["display_media"], "LP + CD")
