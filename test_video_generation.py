import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path

from video_generation import prepare


class VideoReferenceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lock = threading.RLock()
        (self.root / 'assets').mkdir()
        assets = []
        self.images = {}
        for asset_id, owner, asset_type in (
            ('anna-portrait', 'anna', 'Portrait / likeness'),
            ('anna-wardrobe', 'anna', 'Full-body / costume'),
            ('ben-portrait', 'ben', 'Portrait / likeness'),
            ('place-wide', None, 'Location reference'),
            ('place-detail', None, 'Location reference'),
        ):
            path = 'assets/' + asset_id + '.png'
            data = asset_id.encode()
            digest = hashlib.sha256(data).hexdigest()
            (self.root / path).write_bytes(data)
            assets.append({'id': asset_id, 'asset': path, 'sha256': digest, 'title': asset_id,
                           'character_ids': [owner] if owner else [], 'type': asset_type})
            self.images[asset_id] = {'id': asset_id, 'sha256': digest}
        manifest = {
            'assets': assets,
            'characters': [{'id': 'anna', 'name': 'Anna'}, {'id': 'ben', 'name': 'Ben'}],
            'locations': [{'id': 'ridge', 'name': 'Ridge',
                           'references': {'landscape-wide': ['place-wide', 'place-detail']}}]
        }
        (self.root / 'manifest.json').write_text(json.dumps(manifest))
        self.cast = [
            {'id': 'anna', 'age': 21, 'direction': 'Anna stops at the gate.',
             'images': [self.images['anna-portrait'], self.images['anna-wardrobe']]},
            {'id': 'ben', 'age': 48, 'direction': 'Ben continues toward the house.',
             'images': [self.images['ben-portrait']]},
        ]
        self.payload = {
            'prompt': 'A slow tracking shot in cool morning light.',
            'canvas': 'landscape', 'seconds': 4, 'weather': 'snow',
            'cast': self.cast, 'location': 'ridge',
            'location_images': [self.images['place-wide'], self.images['place-detail']]
        }

    def read(self):
        return {'choices': {}}

    def test_cast_and_location_images_follow_slot_order(self):
        request, refs = prepare(self, self.payload)
        self.assertEqual([Path(path).stem for path in request['reference_paths']],
                         ['anna-portrait', 'anna-wardrobe', 'ben-portrait', 'place-wide', 'place-detail'])
        self.assertEqual([row['subject'] for row in refs], ['Anna', 'Anna', 'Ben', 'Ridge', 'Ridge'])
        self.assertIn('<Subject 1> (Anna): Anna stops', request['prompt'])
        self.assertIn('<Subject 2> (Ben): Ben continues', request['prompt'])
        self.assertIn('21 years old', request['prompt'])
        self.assertIn('48 years old', request['prompt'])
        self.assertIn('<Picture 2> for the costume and silhouette', request['prompt'])
        self.assertIn('<Picture 5> for the geography', request['prompt'])

    def test_image_cannot_be_assigned_to_other_character(self):
        self.cast[1]['images'] = [self.images['anna-portrait']]
        with self.assertRaisesRegex(ValueError, 'belongs to another record'):
            prepare(self, self.payload)

    def test_duplicate_references_and_cast_members_are_rejected(self):
        self.cast[0]['images'].append(self.images['anna-portrait'])
        with self.assertRaisesRegex(ValueError, 'reference image once'):
            prepare(self, self.payload, verify_images=False)
        self.cast[1]['id'] = 'anna'
        with self.assertRaisesRegex(ValueError, 'character once'):
            prepare(self, self.payload)

    def test_shared_image_limit_applies_across_cast_and_location(self):
        self.payload['location_images'] = [self.images['place-wide']] * 7
        with self.assertRaisesRegex(ValueError, 'up to 9 images'):
            prepare(self, self.payload)

    def test_preexisting_single_character_request_keeps_exact_edited_prompt(self):
        legacy = {**self.payload, 'character': 'anna', 'age': 21,
                  'character_images': [self.images['anna-portrait']], 'full_prompt': 'The edited prompt.'}
        del legacy['cast']
        request, refs = prepare(self, legacy)
        self.assertEqual(request['prompt'], 'The edited prompt.')
        self.assertEqual([row['subject'] for row in refs], ['Anna', 'Ridge', 'Ridge'])


if __name__ == '__main__':
    unittest.main()
