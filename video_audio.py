"""Short, library-scoped PCM excerpts for Video Studio. No client file paths."""
import base64
import hashlib
import json
import re
import struct
import uuid

DURATIONS = (5, 10)
MODES = ('sync', 'reference')
CLIP_ID = re.compile(r'[a-f0-9]{64}')
SAMPLE_RATE = 48000
MAX_BYTES = 44 + SAMPLE_RATE * 4 * max(DURATIONS)


def directory(store):
    folder = store.dir / 'video-generation' / 'audio'
    if folder.parent.is_symlink() or folder.is_symlink():
        raise ValueError('The audio folder must belong to this library.')
    return folder


def header(seconds, channels):
    # Accept only the exact PCM format produced by the trimmer, without
    # additional chunks, embedded metadata, compressed data or padding.
    step = channels * 2
    size = SAMPLE_RATE * seconds * step
    return struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36 + size, b'WAVE', b'fmt ', 16,
                       1, channels, SAMPLE_RATE, SAMPLE_RATE * step, step, 16, b'data', size)


def validate(data, seconds):
    for channels in (1, 2):
        if len(data) == 44 + SAMPLE_RATE * channels * seconds * 2 and data.startswith(header(seconds, channels)):
            return
    raise ValueError('Choose an exact 5 or 10 second clip in the audio editor.')


def metadata(payload):
    name = payload.get('name')
    seconds = payload.get('seconds')
    start = payload.get('start_ms')
    if (not isinstance(name, str) or not name.strip() or len(name) > 255
            or re.search(r'[\\/\x00-\x1f]', name)
            or type(seconds) is not int or seconds not in DURATIONS
            or type(start) is not int or not 0 <= start <= 2**53 - 1):
        raise ValueError('Invalid audio clip details.')
    return {'name': name, 'start_ms': start, 'seconds': seconds}


def digest(info, data):
    return hashlib.sha256(json.dumps(info, sort_keys=True).encode() + data).hexdigest()


def save(store, payload):
    info = metadata(payload)
    encoded = payload.get('wav')
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
        raise ValueError('Choose a 5 or 10 second audio clip.')
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError('Invalid audio data. Attach the clip again.') from None
    validate(data, info['seconds'])
    key = digest(info, data)
    folder = directory(store)
    folder.mkdir(parents=True, exist_ok=True)
    temp = folder / ('.' + uuid.uuid4().hex)
    try:
        with temp.open('xb') as stream:
            stream.write(data)
        temp.replace(folder / (key + '.wav'))
        store.atomic(folder / (key + '.json'), info)
    finally:
        temp.unlink(missing_ok=True)
    return {**info, 'id': key}


def read(store, key, verify=True):
    if not isinstance(key, str) or not CLIP_ID.fullmatch(key):
        raise ValueError('Choose an audio clip from this library.')
    folder = directory(store)
    path = folder / (key + '.wav')
    details = folder / (key + '.json')
    try:
        if path.is_symlink() or details.is_symlink() or not path.is_file():
            raise ValueError()
        info = metadata(json.loads(details.read_text()))
        data = None
        if verify:
            with path.open('rb') as stream:
                data = stream.read(MAX_BYTES + 1)
            validate(data, info['seconds'])
            if digest(info, data) != key:
                raise ValueError()
    except (OSError, ValueError, AttributeError):
        raise ValueError('Audio clip missing or changed. Reattach it in Audio.') from None
    return {**info, 'id': key}, path, data


def clips(store):
    files = sorted(directory(store).glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
    result = []
    for details in files:
        try:
            result.append(read(store, details.stem, verify=False)[0])
        except ValueError:
            continue
    return result


def selection(store, payload, verify=True):
    ref = payload.get('audio')
    if not isinstance(ref, dict) or ref.get('mode') not in MODES:
        raise ValueError('Choose Lip sync or Reference in Audio.')
    info, path, _ = read(store, ref.get('id'), verify)
    if info['seconds'] != payload['seconds']:
        raise ValueError('Match the video duration to the attached audio clip.')
    return {**info, 'mode': ref['mode']}, path
