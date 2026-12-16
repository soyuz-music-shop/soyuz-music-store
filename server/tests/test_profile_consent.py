from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from app import account_service as svc

class ProfileConsentTests(unittest.TestCase):
    def test_names(self):
        for bad in (None, '', '  ', 'a'*101, 'a\nb', 42):
            with self.assertRaises(ValueError):
                svc.profile_names('Иван',bad)
        result=svc.profile_names('А'*100,'Б'*100)
        self.assertEqual(len(result['name']),80)
        self.assertEqual(len(result['last']),100)

    def test_consent_before_writes(self):
        conn=MagicMock()
        with self.assertRaises(ValueError):
            svc.register(conn,'example@example.org')
        conn.execute.assert_not_called()

    def test_link_specific_evidence(self):
        token='a'*43
        conn=MagicMock()
        with patch.object(svc,'account',return_value=dict(id='test',email_verified_at=None,disabled_at=None)), patch.object(svc,'issue',return_value=token):
            self.assertEqual(svc.register(conn,'example@example.org',token,consent=True),token)
        data=conn.execute.call_args.args[1]
        self.assertEqual(data['id'],svc.consent_id(token))
        self.assertNotEqual(data['id'],svc.consent_id('b'*43))
        self.assertEqual(data['sha'],svc.CONSENT_SHA)

    def test_form_version(self):
        page=Path(svc.__file__).parent/'storefront'/'account.html'
        self.assertIn(f'data-version="{svc.CONSENT_VERSION}"',page.read_text(encoding='utf-8'))
