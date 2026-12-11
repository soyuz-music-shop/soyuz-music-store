"""The VK import must preserve every post image or retain the old feed."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vk_editorial_sync as sync
from app import editorial
from import_editorial import validate


def post(owner, number, urls):
    return {'owner_id': owner, 'id': number, 'date': 1796983200 + number,
            'text': 'Заголовок\nТекст публикации', 'attachments': [
                {'type': 'photo', 'photo': {'sizes': [
                    {'width': 100, 'height': 100, 'url': 'https://sun9-1.userapi.com/small'},
                    {'width': 1000, 'height': 1000, 'url': url}]}}
                for url in urls]}


class EditorialGalleryTests(unittest.TestCase):
    def test_indexed_image_is_served_from_own_media(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'vk_-101_2_1.jpg'
            path.write_bytes(b'\xff\xd8\xffimage')
            with patch.object(editorial, 'IMAGES', Path(temporary)):
                response = editorial.public_image(path.name)
            self.assertEqual(Path(response.path), path)

    def test_all_photos_remain_ordered_and_highest_available_resolution(self):
        urls = ['https://sun9-1.userapi.com/first', 'https://sun9-1.userapi.com/second']
        item = post(-101, 2, urls)
        self.assertEqual(sync.photo_urls(item), urls)
        with patch.object(sync, 'download_image', side_effect=lambda url, directory, key, index: f'/api/v1/editorial/images/{key}_{index}.jpg') as download:
            entry = sync.entry(item, 'news', Path('/unused'))
        self.assertEqual([call.args[0] for call in download.call_args_list], urls)
        self.assertEqual(len(entry['images']), 2)
        self.assertEqual(entry['image'], entry['images'][0])
        validate({'version': 1, 'news': [entry], 'articles': [], 'marketplaces': []})

    def test_failed_second_image_preserves_published_feed(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / 'feed.json'
            original = sync.BASELINE.read_bytes()
            destination.write_bytes(original)
            pages = lambda domain, offset, token: [post(-101, 2, ['https://sun9-1.userapi.com/first', 'https://sun9-1.userapi.com/second'])] if domain == 'soyuz_music_shop' else []
            def download(url, directory, key, index):
                if index == 1: raise ValueError('VK image download failed')
                return f'/api/v1/editorial/images/{key}_{index}.jpg'
            with patch.object(sync, 'wall_page', side_effect=pages), patch.object(sync, 'download_image', side_effect=download):
                with self.assertRaisesRegex(ValueError, 'image download failed'):
                    sync.synchronize('fixture-token', destination, initial_limit=100)
            self.assertEqual(destination.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
