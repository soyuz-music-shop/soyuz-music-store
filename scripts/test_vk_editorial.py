import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sync_vk_editorial as sync


def post(owner, number, photos=2):
    return {
        'owner_id': owner, 'id': number, 'date': 1_800_000_000 + number,
        'text': f'Публикация {number}',
        'attachments': [
            {'type': 'photo', 'photo': {'sizes': [
                {'url': f'https://a.userapi.com/{number}-{index}-small.jpg', 'width': 300, 'height': 300},
                {'url': f'https://a.userapi.com/{number}-{index}-large.jpg', 'width': 1200, 'height': 1200},
            ]}} for index in range(photos)
        ],
    }


class EditorialSyncTests(unittest.TestCase):
    def test_all_photos_in_original_order_with_largest_available_rendition(self):
        urls = sync.photo_urls(post(-10, 5, 3))
        self.assertEqual(urls, [f'https://a.userapi.com/5-{i}-large.jpg' for i in range(3)])

    def test_video_preview_and_post_without_media(self):
        video_post = post(-10, 6, 0)
        video_post['attachments'] = [{'type': 'video', 'video': {'image': [
            {'url': 'https://a.userapi.com/preview-small.jpg', 'width': 120, 'height': 90},
            {'url': 'https://a.userapi.com/preview-large.jpg', 'width': 1280, 'height': 720},
        ]}}]
        self.assertEqual(sync.photo_urls(video_post), ['https://a.userapi.com/preview-large.jpg'])
        with tempfile.TemporaryDirectory() as directory:
            item = sync.entry(post(-10, 7, 0), 'news', Path(directory))
        self.assertEqual(item['images'], [])
        self.assertIsNone(item['image'])

    def test_unavailable_large_photo_uses_smaller_size(self):
        def download(url, image_dir, key, index):
            if url.endswith('large.jpg'):
                raise ValueError('VK image download failed: HTTP 403')
            return f'editorial-images/{key}_{index}.jpg'
        with patch.object(sync, 'download_image', side_effect=download):
            images = sync.images_for_post(post(-10, 5, 1), Path('/unused'))
        self.assertEqual(images, ['editorial-images/vk_-10_5_0.jpg'])

    def test_initial_import_and_failure_do_not_replace_published_feed(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'editorial-data.json'
            destination.write_text('{"version":1,"news":[],"articles":[]}', encoding='utf-8')
            def pages(domain, offset, token):
                return [post(-10 if domain == 'soyuz_music_shop' else -20, 1, 3)] if offset == 0 else []
            def download(url, image_dir, key, index):
                image_dir.mkdir(exist_ok=True)
                path = image_dir / f'{key}_{index}.jpg'
                path.write_bytes(b'photo')
                return f'editorial-images/{path.name}'
            with patch.object(sync, 'wall_page', side_effect=pages), patch.object(sync, 'download_image', side_effect=download):
                self.assertEqual(sync.synchronize('fixture-token', destination), {'news':1,'articles':1})
            data = json.loads(destination.read_text(encoding='utf-8'))
            self.assertEqual(len(data['news'][0]['images']), 3)
            self.assertEqual(data['news'][0]['image'], data['news'][0]['images'][0])
            before = destination.read_bytes()
            def fail_second(url, image_dir, key, index):
                if index == 1: raise RuntimeError('disk failure')
                return download(url, image_dir, key, index)
            def newer(domain, offset, token):
                return [post(-10 if domain == 'soyuz_music_shop' else -20, 2, 3), post(-10 if domain == 'soyuz_music_shop' else -20, 1, 3)]
            with patch.object(sync, 'wall_page', side_effect=newer), patch.object(sync, 'download_image', side_effect=fail_second):
                with self.assertRaisesRegex(RuntimeError, 'disk failure'):
                    sync.synchronize('fixture-token', destination)
            self.assertEqual(destination.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
