import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import vk_editorial as vk

class EditorialTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.feed=Path(tmp.name)/'feed.json'
        self.feed.write_text('{"version":1,"news":[],"articles":[]}')
        self.posts=[{'id':i,'owner_id':-9,'date':1777777700+i,'text':'test'} for i in [3,2,1]]

    def test_import(self):
        with patch.object(vk,'wall_page',return_value=self.posts):
            self.assertEqual(vk.synchronize('fixture',self.feed),{'news':3,'articles':3})
            self.posts[0]['is_pinned']=1
            self.posts.insert(1,dict(self.posts[1],id=4))
            self.assertEqual(vk.synchronize('fixture',self.feed),{'news':1,'articles':1})
            self.assertEqual(vk.synchronize('fixture',self.feed),{'news':0,'articles':0})
            self.assertEqual(len(json.loads(self.feed.read_text())['news']),4)
            self.assertEqual(self.feed.stat().st_mode & 0o777,0o644)

    def test_second_source_failure(self):
        before=self.feed.read_bytes()
        with patch.object(vk,'wall_page',side_effect=[self.posts,ValueError('bad')]):
            with self.assertRaises(ValueError):vk.synchronize('fixture',self.feed)
        self.assertEqual(before,self.feed.read_bytes())

    def test_bad_image(self):
        before=self.feed.read_bytes()
        self.posts[0]['attachments']=[{'type':'photo','photo':{'url':'http://invalid.example'}}]
        with patch.object(vk,'wall_page',return_value=self.posts):
            with self.assertRaises(ValueError):vk.synchronize('fixture',self.feed)
        self.assertEqual(before,self.feed.read_bytes())

    def test_permissions(self):
        p=self.feed.parent/'token'
        p.write_text('example-test-token')
        p.chmod(0o644)
        with self.assertRaises(ValueError):vk.secret(p)
        p.chmod(0o600)
        self.assertEqual(vk.secret(p),'example-test-token')
        with self.assertRaises(ValueError):vk.configure({'sources':{},'interval_seconds':300})

    def test_ui(self):
        site=Path(__file__).resolve().parents[1]/'app/storefront'
        for page in ['index','news','articles','publication']:
            html=(site/(page+'.html')).read_text()
            for item in ['id="year"','id="theme-toggle"','marketplace-avito','data-cookie-settings','/assets/editorial.js']:
                self.assertIn(item,html)
            self.assertNotIn('VK_EDITORIAL_TOKEN',html)
        self.assertIn("data.news,'news',5",(site/'assets/editorial.js').read_text())
