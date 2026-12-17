import unittest
from pathlib import Path
from app.catalog_labels import card_labels, facets

class StoreUi17(unittest.TestCase):
    def test_priority(self):
        self.assertEqual(card_labels({'Музыкальный лейбл':'A; B', 'Издатель':'C'}, 'D'), {'a':'A','b':'B'})
        self.assertEqual(card_labels({'Лейбл':'Не указан','Издательство':'C'}, '—'), {'c':'C'})
        self.assertEqual(card_labels(None,['Другой лейбл','N/A','нет','other']),{})
    def test_counts(self):
        rows = [dict(publisher=v,specs={}) for v in ['SOYUZ; SOYUZ', 'Soyuz', ' A  B ; T&R ', 'Ａ B']]
        self.assertEqual(facets(rows),[{'name':'A B','count':2},{'name':'Soyuz','count':2},{'name':'T&R','count':1}])
    def test_nav(self):
        root=Path(__file__).resolve().parents[1]/'app/storefront'
        for page in ('index','news','articles','publication'):
            html=(root/(page+'.html')).read_text()
            self.assertIn('href="https://t.me/shop_soyuz_music"',html)
            self.assertIn('>Лейбл</a>',html)
            self.assertIn('tel:+79647756123',html)
        self.assertIn('href="#catalog">Перейти в каталог</a>',(root/'index.html').read_text())
        self.assertEqual((root/'offer.html').read_text().count('tel:+79647756123'),2)
        for f in [*root.glob('*.html'),root/'assets/editorial.js',root/'assets/styles.css',root/'assets/catalog-ui.js']:
            self.assertNotRegex(f.read_text(),r'↗|&nearr;|&#8599;|&#x2197;|\\2197')
