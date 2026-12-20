import unittest
from unittest.mock import MagicMock, patch
from app import catalog


class StoreUi19(unittest.TestCase):
    @patch.object(catalog, "format_rows", return_value=[
        ("a", "vinyl", True), ("b", "cd", True), ("c", "cd", False)
    ])
    def test_box_combines_with_category_and_stock(self, formats):
        conn = MagicMock()
        counts = {}
        conn.execute.return_value.mappings.return_value.one.return_value = dict(total=1, box_count=1)
        catalog.catalog_page(conn, *catalog.filters("", "cd", True, None),
                             "new", 48, 0, box_set=True, counts=counts)
        self.assertEqual(counts, {"box_set_count": 1})
        formats.assert_called_once()
        for call in conn.execute.call_args_list:
            sql, args = call.args
            self.assertIn("s.quantity > 0", str(sql))
            self.assertIn("p.ean = ANY(CAST(:box_eans AS text[]))", str(sql))
            self.assertEqual(args["box_eans"], ["b"])
            self.assertEqual(args["category_eans"], ["b", "c"])

    @patch.object(catalog, "format_rows", return_value=[("a", "vinyl", True)])
    def test_count_does_not_limit_page(self, formats):
        conn = MagicMock()
        conn.execute.return_value.mappings.return_value.one.return_value = dict(total=90, box_count=1)
        counts = {}
        total, _ = catalog.catalog_page(conn, "", {}, "new", 48, 48, counts=counts)
        self.assertEqual((total, counts["box_set_count"]), (90, 1))
        self.assertNotIn(":box_eans", str(conn.execute.call_args.args[0]))
        self.assertIn("FILTER", str(conn.execute.call_args_list[0].args[0]))
