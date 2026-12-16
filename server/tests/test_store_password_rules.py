from pathlib import Path
import unittest
from app.auth_security import validate_new_password, validate_password

class CustomerPasswords(unittest.TestCase):
    def test_new(self):
        for value in ('Abcd1234', 'aA1$abcd', 'X9'+'a'*126):
            self.assertEqual(value, validate_new_password(value))
        for value in ('Ab12345','abcdefg1','ABCDEFG1','Abcdefgh','Аbcdefg1','Abcdefg١','Aa1 test','Aa1тесты','X9'+'a'*127,None):
            with self.assertRaises(ValueError):
                validate_new_password(value)

    def test_current(self):
        for value in ('abcdefgh1234','прошлый пароль', 'Abcd1234'):
            self.assertEqual(value,validate_password(value))

    def test_storefront(self):
        root=Path(__file__).resolve().parents[1]/'app/storefront'
        for page in root.glob('*.html'):
            html=page.read_text()
            self.assertNotIn('↗',html)
            self.assertNotIn('635-91-81',html)
            self.assertNotIn('9646359181',html)
            self.assertEqual(html.count('href="tel:+79647756123"'),2 if page.name=='offer.html' else 1)
        self.assertNotIn('↗',(root/'assets/editorial.js').read_text())
        self.assertNotIn('minlength="12"',(root/'account.html').read_text())
