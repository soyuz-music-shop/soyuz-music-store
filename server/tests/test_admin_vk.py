import os, unittest
from unittest.mock import MagicMock,patch
from cryptography.exceptions import InvalidTag
from app import admin_vk as vault, vk_job, vk_editorial as vk

class VkAdminTests(unittest.TestCase):
    def test_cipher(self):
        key=os.urandom(32)
        token='private_test_fixture'
        data=vault.encrypt(key,token)
        self.assertNotEqual(data,vault.encrypt(key,token))
        self.assertNotIn(token.encode(),data)
        self.assertEqual(vault.decrypt(key,data),token)
        with self.assertRaises(InvalidTag):vault.decrypt(os.urandom(32),data)
        with self.assertRaises(InvalidTag):vault.decrypt(key,data[:-1]+bytes([data[-1]^1]))
    def test_stage(self):
        c=MagicMock()
        key=os.urandom(32)
        p=dict(op='vk_stage',revision='1',token='private_test_fixture')
        c.execute.return_value.fetchone.return_value=None
        self.assertIsNone(vault.stage(c,key,p))
        self.assertNotIn(p['token'],str(c.execute.call_args))
        for bad in ('',None,'has space inside', 'x'*4097):
            with self.assertRaises(ValueError):vault.stage(c,key,dict(p,token=bad))
        c.execute.return_value.fetchone.return_value=dict(revision=1,configured=True,pending=True,active=b'secret',last_success=None,last_attempt=None,result='checking')
        self.assertNotIn('secret',str(vault.status(c)))
    def test_rotate(self):
        with patch.object(vk,'wall_page',return_value=[1]) as page,patch.object(vk,'synchronize') as sync:
            def run():
                return vk_job.import_posts(dict(revision=1,pending='new',active='old'),'feed')
            self.assertEqual(run(),dict(revision=1,candidate='valid',ok=True))
            self.assertEqual(page.call_count,2)
            sync.assert_called_once_with('new','feed')
            page.side_effect=[ [1], ValueError('VK API error code 5') ]
            self.assertEqual(run()['candidate'],'rejected')
            sync.assert_called_with('old','feed')
            page.side_effect=None
            sync.side_effect=[TimeoutError(),{}]
            self.assertEqual(run(),dict(revision=1,candidate='retry',ok=True))
            sync.assert_called_with('old','feed')
    def test_stale(self):
        c=MagicMock()
        c.execute.return_value.fetchone.return_value=None
        with self.assertRaises(ValueError):vk_job.record(c,dict(revision=1,candidate='valid',ok=True))
