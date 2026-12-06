"""Offline annotation validation and intercepted API payload; no paid requests."""
import base64
import copy
import hashlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import image_annotations
import location_editing
from image_generation import JobError

# Minimal frame header exercises the bounded JPEG parser; no image decoder needed.
GUIDE = b'\xff\xd8\xff\xc0' + struct.pack('>HBHHB', 8, 8, 360, 640, 0) + b'\xff\xd9'
PNG = b'\x89PNG\r\n\x1a\nfixture'

class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        (root / 'assets').mkdir(); (root / 'assets/parent.png').write_bytes(PNG)
        self.parent = {'id': 'TEST', 'sha256': hashlib.sha256(PNG).hexdigest()}
        (root / 'manifest.json').write_text(json.dumps({'characters': [], 'locations': [
            {'id': 'camp', 'name': 'Camp', 'references': {'landscape-wide': ['TEST']}}],
            'assets': [{**self.parent, 'asset': 'assets/parent.png', 'title': 'Parent'}]}))
        self.manager = SimpleNamespace(store=SimpleNamespace(root=root, read=lambda: {'choices': {}}), dir=root/'jobs')

    def request(self):
        return {'request_id': '1'*32, 'session_id': '2'*32, 'job_kind': 'reference',
            'generation_mode': 'location-beta', 'location_id': 'camp', 'slot_id': 'landscape-wide',
            'reference_type': 'Scene reference', 'operation': 'refine', 'instruction': 'Remove the circled wagon.',
            'parent_asset': self.parent, 'quality': 'medium', 'aspect': '16:9 widescreen',
            'annotations': {'version': 1, 'parent_asset': self.parent,
                'marks': [{'tool': 'circle', 'points': [[.2,.3],[.4,.6]]}], 'notes': 'Keep the road.'},
            'annotation_guide': 'data:image/jpeg;base64,' + base64.b64encode(GUIDE).decode()}

    def test_exact_parent_then_guide_and_durable_metadata(self):
        original = self.request()
        _, request, snapshots = location_editing.validate(self.manager, original)
        self.assertEqual([x[2] for x in snapshots], [PNG, GUIDE])
        self.assertEqual(request['annotations']['guide_input_number'], 2)
        self.assertEqual(request['annotations']['guide_width'], 640)
        self.assertNotIn('annotation_guide', request)
        self.assertIn('annotation_guide', original)  # validation does not mutate caller
        self.assertEqual(location_editing.public(request)['annotations']['marks'], original['annotations']['marks'])
        self.assertIn('Do not reproduce the red marks', request['api_prompt'])
        self.assertIn('Keep the road.', request['api_prompt'])
        self.assertEqual(len(request['input_references']), 1)

    def test_api_receives_original_and_guide_without_real_network(self):
        _, request, snapshots = location_editing.validate(self.manager, self.request())
        response = io.BytesIO(json.dumps({'status':'completed','id':'response-test','output':[
            {'type':'image_generation_call','id':'call-test','result':base64.b64encode(PNG).decode()}]}).encode())
        response.headers = {}
        with patch('urllib.request.urlopen', return_value=response) as send:
            result, _ = location_editing.call_openai(request, [(mime,raw) for _,mime,raw in snapshots], 'fake-test-key')
        payload = json.loads(send.call_args.args[0].data)
        content = payload['input'][0]['content']
        self.assertEqual(result, PNG)
        self.assertEqual(payload['tools'][0]['action'], 'edit')
        self.assertEqual([base64.b64decode(x['image_url'].split(',')[1]) for x in content[1:]], [PNG, GUIDE])
        self.assertEqual(send.call_count, 1)

    def test_legacy_requests_still_work_without_annotations(self):
        request = self.request(); del request['annotations']; del request['annotation_guide']
        _, validated, snapshots = location_editing.validate(self.manager, request)
        self.assertEqual(len(snapshots), 1)
        self.assertNotIn('annotations', validated)

    def test_rejects_wrong_parent_invalid_coordinates_and_oversize(self):
        mutations = [
            lambda r: r.update(operation='generate'),
            lambda r: r['annotations'].update(parent_asset={'id':'OTHER','sha256':'b'*64}),
            lambda r: r['annotations'].update(marks=[]),
            lambda r: r['annotations'].update(marks=r['annotations']['marks']*65),
            lambda r: r['annotations'].update(notes='x'*2001),
            lambda r: r.update(annotation_guide='data:image/jpeg;base64,broken'),
            lambda r: r.update(annotation_guide='data:image/jpeg;base64,'+'a'*2800000),
        ]
        for n in [float('nan'), float('inf'), -0.1, 1.1, True, '0.2']:
            mutations.append(lambda r,n=n:r['annotations']['marks'][0].update(points=[[n,.2],[.5,.8]]))
        for change in mutations:
            request=copy.deepcopy(self.request());change(request)
            with self.subTest(request=str(request)[:100]), self.assertRaises(JobError):
                location_editing.validate(self.manager, request)

    def test_parent_file_hash_is_still_checked(self):
        (self.manager.store.root/'assets/parent.png').write_bytes(b'changed')
        with self.assertRaisesRegex(JobError, 'hash'):
            location_editing.validate(self.manager,self.request())

if __name__ == '__main__': unittest.main()
