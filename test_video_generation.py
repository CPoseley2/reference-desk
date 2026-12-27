import base64
import hashlib
import io
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import h3_context_ir
import video_audio
from local_review_server import Store
from video_generation import EngineError, prepare, submit


class VideoReferenceTest(unittest.TestCase):
    atomic = Store.atomic

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.dir = self.root / '.state'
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

    def audio(self, seconds=5, channels=1):
        stream = io.BytesIO()
        with wave.open(stream, 'wb') as output:
            output.setparams((channels, 2, 48000, 0, 'NONE', 'not compressed'))
            output.writeframes(b'\x01\x00' * channels * seconds * 48000)
        return {'name': 'singer.wav', 'start_ms': 41503, 'seconds': seconds,
                'wav': base64.b64encode(stream.getvalue()).decode()}

    def test_fixed_length_clip_roundtrip_and_library_isolation(self):
        for seconds, channels in ((5, 1), (10, 2)):
            with self.subTest(seconds=seconds):
                payload = self.audio(seconds, channels)
                info = video_audio.save(self, payload)
                self.assertEqual(info, video_audio.save(self, payload))
                self.assertNotIn('wav', info)
                self.assertIn(info, video_audio.clips(self))
                key = info['id']
                self.assertEqual(video_audio.read(self, key)[2], base64.b64decode(payload['wav']))
                other = SimpleNamespace(dir=self.root / 'other')
                with self.assertRaises(ValueError):
                    video_audio.read(other, key)
        self.assertEqual(len(video_audio.clips(self)), 2)

    def test_audio_validation_rejects_bad_metadata_length_encoding_and_changed_content(self):
        payload = self.audio()
        for change in ({'name': '../file'}, {'start_ms': -1}, {'start_ms': True}, {'seconds': 4},
                       {'seconds': 10}, {'wav': '!'}, {'wav': payload['wav'][:-4]},
                       {'wav': base64.b64encode(b'X' * 480044).decode()}):
            with self.assertRaises(ValueError):
                video_audio.save(self, {**payload, **change})
        clip = video_audio.save(self, payload)
        shot = {**self.payload, 'seconds': 5, 'audio': {**clip, 'mode': 'sync'}}
        with self.assertRaisesRegex(ValueError, 'duration'):
            prepare(self, {**shot, 'seconds': 10})
        for ref in ({'mode': 'sync', 'id': '../track.wav'}, {'mode': 'invalid', 'id': clip['id']}, []):
            with self.assertRaises(ValueError):
                prepare(self, {**shot, 'audio': ref})
        path = video_audio.read(self, clip['id'])[1]
        path.write_bytes(path.read_bytes()[:-1] + b'X')
        with self.assertRaisesRegex(ValueError, 'changed'):
            prepare(self, shot)

    def test_sync_uses_only_verified_excerpt_without_reapplying_original_offset(self):
        clip = video_audio.save(self, self.audio(10, 2))
        shot = {'id': 'a' * 32, 'prompt': 'A soloist sings.', 'seconds': 10, 'canvas': 'landscape',
                'audio': {**clip, 'mode': 'sync', 'start_ms': 0, 'path': '/untrusted.wav'}}
        with patch('video_generation.engine', side_effect=[{'valid': True}, {'job_id': 'test'}]) as engine:
            job = submit(self, shot)
        self.assertEqual(engine.call_args_list[0].args[0], '/api/validate')
        path, request = engine.call_args.args
        self.assertEqual(path, '/api/generate')
        self.assertEqual(request['forced_audio_offset'], 0)
        self.assertEqual(request['reference_paths'], [])
        self.assertEqual(Path(request['forced_audio_path']), video_audio.read(self, clip['id'])[1])
        self.assertEqual(job['audio'], {**clip, 'mode': 'sync'})
        self.assertNotIn(str(self.root), json.dumps(job))

    def test_blocked_audio_shot_does_not_queue_a_job(self):
        clip = video_audio.save(self, self.audio())
        shot = {**self.payload, 'id': 'b' * 32, 'seconds': 5, 'audio': {**clip, 'mode': 'sync'}}
        with patch('video_generation.engine', return_value={'valid': False, 'problems': ['GPU busy']}) as engine:
            with self.assertRaisesRegex(EngineError, 'GPU busy'):
                submit(self, shot)
        engine.assert_called_once()
        self.assertEqual(engine.call_args.args[0], '/api/validate')
        self.assertFalse((self.dir / 'video-generation' / (shot['id'] + '.json')).exists())

    def test_reference_audio_preserves_picture_numbers_and_needs_image(self):
        clip = video_audio.save(self, self.audio())
        shot = {**self.payload, 'seconds': 5, 'audio': {**clip, 'mode': 'reference'}}
        request, refs = prepare(self, shot)
        self.assertEqual([ref['picture'] for ref in refs], [1, 2, 3, 4, 5])
        self.assertEqual(len(request['reference_paths']), 6)
        self.assertTrue(request['reference_paths'][-1].endswith('.wav'))
        self.assertIn('<Audio 1>', request['prompt'])
        self.assertNotIn('forced_audio_path', request)
        with self.assertRaisesRegex(ValueError, 'Attach an image'):
            prepare(self, {**shot, 'cast': [], 'location_images': []})

    def test_audio_never_sent_to_rewrite_provider(self):
        clip = video_audio.save(self, self.audio())
        for mode in ('sync', 'reference'):
            shot = {**self.payload, 'seconds': 5, 'audio': {**clip, 'mode': mode},
                    'full_prompt': 'Keep these edits.', 'include_images': True}
            self.assertEqual(prepare(self, shot)[0]['prompt'], shot['full_prompt'])
            body, _ = h3_context_ir.package(self, shot)
            self.assertNotIn(clip['name'].encode(), body)
            self.assertNotIn(clip['id'].encode(), body)
            self.assertNotIn(b'audio/wav', body)
            self.assertEqual([x['type'] for x in json.loads(body)['content']], ['text'] + ['image_url'] * 5)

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
