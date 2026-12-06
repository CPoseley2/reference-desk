"""Bounded image-edit guides, tied to an exact parent; never catalog references."""
import base64
import binascii
import hashlib
import math
import struct

MAX_BYTES = 2 * 1024 * 1024
MAX_MARKS = 64
MAX_POINTS = 12000


def jpeg_size(raw):
    """Read bounded JPEG frame dimensions without trusting client declarations."""
    if not raw.startswith(b'\xff\xd8') or not raw.endswith(b'\xff\xd9'):
        raise ValueError('The marked guide must be a JPEG image.')
    pos = 2
    while pos < len(raw):
        if raw[pos] != 255:
            break
        while pos < len(raw) and raw[pos] == 255:
            pos += 1
        if pos >= len(raw):
            break
        marker = raw[pos]; pos += 1
        if marker in (0xD9, 0xDA):
            break
        if pos + 2 > len(raw):
            break
        length = int.from_bytes(raw[pos:pos + 2], 'big')
        if length < 2 or pos + length > len(raw):
            break
        if marker in (0xC0, 0xC1, 0xC2):
            if length < 8:
                break
            height, width = struct.unpack('>HH', raw[pos + 3:pos + 7])
            if not 1 <= min(width, height) <= max(width, height) <= 1280:
                raise ValueError('The marked guide exceeds its image size limit.')
            return width, height
        pos += length
    raise ValueError('The marked guide has invalid image dimensions.')


def validate(request):
    """Strip raster data from request metadata; return an immutable job input."""
    from image_generation import JobError
    annotation = request.pop('annotations', None)
    guide = request.pop('annotation_guide', None)
    if annotation is None and guide is None:
        return None
    try:
        if request.get('operation') != 'refine' or not request.get('parent_asset'):
            raise ValueError('Annotations require a starting image and Refine selected image.')
        if not isinstance(annotation, dict) or type(annotation.get('version')) is not int or annotation['version'] != 1:
            raise ValueError('Unsupported image annotations.')
        if annotation.get('parent_asset') != request['parent_asset']:
            raise ValueError('These marks belong to a different image version. Reopen the starting image.')
        notes = annotation.get('notes', '')
        if not isinstance(notes, str) or len(notes) > 2000:
            raise ValueError('Keep annotation notes within 2,000 characters.')
        marks = annotation.get('marks')
        if not isinstance(marks, list) or not 1 <= len(marks) <= MAX_MARKS:
            raise ValueError('Use between one and 64 image marks.')
        clean = []; total = 0
        for mark in marks:
            if not isinstance(mark, dict) or mark.get('tool') not in ('circle', 'draw'):
                raise ValueError('Unknown annotation tool.')
            points = mark.get('points')
            if not isinstance(points, list) or not 2 <= len(points) <= 1500 or (mark['tool'] == 'circle' and len(points) != 2):
                raise ValueError('Invalid annotation points.')
            total += len(points)
            if total > MAX_POINTS:
                raise ValueError('Too many drawing points. Remove some marks before generating.')
            checked = []
            for point in points:
                if not isinstance(point, list) or len(point) != 2 or any(type(n) not in (int, float) or not math.isfinite(n) or not 0 <= n <= 1 for n in point):
                    raise ValueError('Image marks must stay within the starting image.')
                checked.append(list(point))
            clean.append({'tool': mark['tool'], 'points': checked})
        prefix = 'data:image/jpeg;base64,'
        if not isinstance(guide, str) or not guide.startswith(prefix) or len(guide) > len(prefix) + 4 * ((MAX_BYTES + 2) // 3):
            raise ValueError('The marked guide is missing or too large. Reopen Mark areas.')
        raw = base64.b64decode(guide[len(prefix):], validate=True)
        if not raw or len(raw) > MAX_BYTES:
            raise ValueError('The marked guide is too large.')
        width, height = jpeg_size(raw)
        request['annotations'] = {'version': 1, 'parent_asset': dict(request['parent_asset']),
            'marks': clean, 'notes': notes.strip(), 'guide_sha256': hashlib.sha256(raw).hexdigest(),
            'guide_width': width, 'guide_height': height}
        return '.jpg', 'image/jpeg', raw
    except (ValueError, binascii.Error) as error:
        raise JobError(str(error)) from None
