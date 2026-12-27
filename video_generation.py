"""Reference Desk video assembly and the loopback-only MiniMax H3 adapter."""
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import canon_manifest
import linked_media
import location_catalog
import video_audio

WEATHER = {
    '': 'As described in the prompt', 'clear': 'Clear skies', 'overcast': 'Overcast',
    'fog': 'Fog or low mist', 'rain': 'Steady rain', 'storm': 'Thunderstorm',
    'snow': 'Falling snow', 'blizzard': 'Blizzard', 'wind': 'Strong wind',
}
CANVASES = {'landscape': (640, 384), 'portrait': (384, 640), 'square': (512, 512)}
DURATIONS = (4, 5, 6, 8, 10)
MAX_REFERENCES = 9
MAX_CHARACTERS = 9
MAX_MODEL_PROMPT = 16000
ACTIVE = {'submitting', 'accepted', 'running', 'saving'}
ID = re.compile(r'[a-f0-9]{32}')
ENDPOINT = 'http://127.0.0.1:8420'
TOKEN_FILE = Path.home() / 'Library/Application Support/H3cApp/api-token'
LOCK = threading.RLock()


class EngineError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


ENGINE_OPENER = build_opener(ProxyHandler({}), NoRedirect())


def engine(path, payload=None):
    try:
        token = TOKEN_FILE.read_text().strip()
    except OSError:
        token = ''
    if not token:
        raise EngineError(503, 'Open H3cApp and turn on Use the API in General Settings.')
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    request = Request(ENDPOINT + path, headers=headers,
                      data=None if payload is None else json.dumps(payload).encode())
    try:
        with ENGINE_OPENER.open(request, timeout=6) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 401:
            raise EngineError(503, 'H3cApp is reconnecting. Recheck its local API setting.') from None
        try:
            message = json.load(error).get('error')
        except (ValueError, AttributeError):
            message = None
        raise EngineError(error.code, message or 'H3cApp could not complete the request.') from None
    except (URLError, OSError, ValueError):
        raise EngineError(503, 'The H3cApp local API is unavailable.') from None


def engine_config():
    try:
        capabilities = engine('/api/capabilities')
        model = capabilities.get('video_model')
        if not capabilities.get('jobs', {}).get('client_request_id'):
            return {'ready': False, 'message': 'Update H3cApp to a release with the video job API.'}
        if not model:
            return {'ready': False, 'message': 'Select an authorized MiniMax H3 video model in H3cApp.'}
        if not model.get('has_standard_text_encoder'):
            return {'ready': False, 'message': 'Select an H3 model with its standard text encoder in H3cApp.'}
        support = next((e['can'] for e in capabilities.get('text_encoders', [])
                        if e.get('id') == 'standard' and e.get('can')), {})
        return {'ready': True, 'model': model['name'], 'message': 'Local engine ready',
                'audio_modes': {'sync': support.get('forced_audio'),
                                'reference': support.get('video_audio_references')}}
    except EngineError as error:
        return {'ready': False, 'message': str(error)}


def catalog(store):
    with store.lock:
        manifest = json.loads((store.root / 'manifest.json').read_text())
        choices = store.read()['choices']
    assets = {asset['id']: asset for asset in manifest['assets']}
    obsolete = {row['id']: row.get('obsolete') for row in choices.get('items', [])}
    images_by_character = {}
    for asset in assets.values():
        for owner in asset.get('character_ids', []):
            images_by_character.setdefault(owner, []).append(asset)

    def reference(asset_id, sha=None):
        asset = assets.get(asset_id)
        if not asset or obsolete.get(asset_id, asset.get('status') == 'Obsolete'):
            return None
        sha = sha or asset['sha256']
        version = asset if sha == asset['sha256'] else next(
            (row for row in asset.get('previous_versions', []) if row['sha256'] == sha), {})
        path = version.get('asset', '')
        if not path.startswith('assets/') or Path(path).suffix.lower() not in {'.jpg', '.jpeg', '.png', '.webp'}:
            return None
        return {'id': asset_id, 'sha256': sha, 'title': asset.get('title') or asset_id,
                'thumbnail': version.get('thumbnail') or path, 'asset': path, 'type': asset.get('type', '')}

    def entries(pinned, candidates):
        result = {}
        for asset_id, sha, label in pinned + candidates:
            item = reference(asset_id, sha)
            if item:
                result.setdefault((asset_id, item['sha256']), {**item, 'label': label})
        return list(result.values())

    characters = []
    for character in manifest['characters']:
        cid = character['id']
        active_looks = {look['id'] for look in character.get('looks', []) if look.get('active_story') is not False}
        pinned = [(row['id'], row.get('source_sha256'), 'Desk selection')
                  for row in canon_manifest.current(character, choices, assets).values()
                  if row.get('role') in {'likeness', 'body', 'wardrobe'}
                  and (not row.get('look_id') or row['look_id'] in active_looks)]
        approvals = choices.get('reference_approvals', {}).get(cid, {})
        candidates = []
        for asset in images_by_character.get(cid, []):
            if asset.get('type') not in ('Portrait / likeness', 'Full-body / costume', 'Mannequin outfit study', 'Scene reference'):
                continue
            decision = approvals.get(asset['id'], {})
            approved = decision.get('approved') and decision.get('source_sha256') == asset['sha256']
            candidates.append((asset['id'], None, 'Approved image' if approved else asset['type']))
        candidates.sort(key=lambda row: row[2] != 'Approved image')
        characters.append({'id': cid, 'name': character['name'], 'description': character.get('description', ''),
                           'age_note': character.get('age_note', ''), 'images': entries(pinned, candidates)})

    locations = []
    slots = {row['id']: row['label'] for row in location_catalog.slot_definitions()}
    for location in manifest.get('locations', []):
        selections = location.get('selections', {})
        pinned = [((value or {}).get('id'), (value or {}).get('source_sha256'), 'Desk selection')
                  for value in [location.get('canonical_source')] + list(selections.values())]
        candidates = [(asset_id, None, 'Approved image' if location_catalog.image_approved(
                       location, assets.get(asset_id), slot) else slots.get(slot, 'Location reference'))
                      for slot, ids in location.get('references', {}).items() for asset_id in ids]
        candidates.sort(key=lambda row: row[2] != 'Approved image')
        locations.append({'id': location['id'], 'name': location['name'],
                          'description': location.get('description', ''), 'images': entries(pinned, candidates)})
    order = lambda row: row['name'].casefold()
    return {'characters': sorted(characters, key=order), 'locations': sorted(locations, key=order),
            'weather': WEATHER, 'durations': DURATIONS, 'canvases': CANVASES,
            'max_references': MAX_REFERENCES, 'max_characters': MAX_CHARACTERS}


def cast_inputs(payload):
    cast = payload.get('cast')
    if cast is None:
        # Drafts and clients created before cast support still use one character.
        cast = [{'id': payload.get('character'), 'images': payload.get('character_images', []),
                 'age': payload.get('age')}] if payload.get('character') or payload.get('character_images') else []
    if not isinstance(cast, list) or len(cast) > MAX_CHARACTERS:
        raise ValueError(f'Choose up to {MAX_CHARACTERS} characters from this library.')
    ids = set()
    for member in cast:
        if not isinstance(member, dict) or not isinstance(member.get('id'), str) or not member['id']:
            raise ValueError('Choose a library character for each cast member.')
        if member['id'] in ids:
            raise ValueError('Use each character once in the cast.')
        ids.add(member['id'])
        age = member.get('age')
        if age is not None and (type(age) is not int or not 1 <= age <= 100):
            raise ValueError('Choose a character age from 1 to 100.')
        direction = member.get('direction', '')
        if not isinstance(direction, str) or len(direction) > 400 or '\x00' in direction:
            raise ValueError('An individual performance direction can contain up to 400 characters.')
    return cast


def prepare(store, payload, verify_images=True):
    request, references, _ = assemble(store, payload, verify_images)
    return request, references


def assemble(store, payload, verify_images=True):
    prompt = payload.get('prompt')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 5000 or '\x00' in prompt:
        raise ValueError('Write a scene prompt of 1–5,000 characters.')
    weather = payload.get('weather', '')
    canvas = payload.get('canvas')
    seconds = payload.get('seconds')
    if (not isinstance(weather, str) or weather not in WEATHER or not isinstance(canvas, str)
            or canvas not in CANVASES or type(seconds) is not int or seconds not in DURATIONS):
        raise ValueError('Choose available weather, format and duration settings.')
    cast = cast_inputs(payload)
    location = {'id': payload.get('location'), 'images': payload.get('location_images', [])}
    inputs = [('character', member) for member in cast] + [('location', location)]
    sources = catalog(store)
    notes, directions, references, paths = [], [], [], []
    for kind, selection in inputs:
        owner = selection['id']
        images = selection.get('images', [])
        if (not isinstance(images, list) or (not owner and images) or len(paths) + len(images) > MAX_REFERENCES):
            raise ValueError(f'Attach up to {MAX_REFERENCES} images across the cast and location.')
        if not owner:
            continue
        record = next((row for row in sources[kind + 's'] if row['id'] == owner), None)
        if record is None:
            raise ValueError('This library record is no longer available.')
        binding = f'<Subject {len(notes) + 1}>'
        definition = [f"{binding} is {record['name']} ({kind})."]
        if record['description']:
            limit = 480 if kind == 'character' else 850
            definition.append(f"Desk context: {record['description'][:limit]}")
        if kind == 'character':
            age = selection.get('age')
            if age is not None:
                definition.append(f"Depict {binding} at approximately {age} years old, taking precedence over the age shown in the references.")
            elif record.get('age_note') not in ('', 'Age not recorded.'):
                definition.append(f"Age guidance: {record['age_note'][:160]}")
            if direction := selection.get('direction', '').strip():
                directions.append(f"{binding} ({record['name']}): {direction}")
        for choice in images:
            if not isinstance(choice, dict):
                raise ValueError('Choose a valid reference image.')
            ref = next((image for image in record['images'] if image['id'] == choice.get('id')
                        and image['sha256'] == choice.get('sha256')), None)
            if ref is None:
                raise ValueError('A reference changed, was set aside, or belongs to another record.')
            try:
                path = str(checked_image(store, ref)) if verify_images else ref['asset']
            except (OSError, ValueError):
                raise ValueError(f"Reference file unavailable or changed: {ref['title']}") from None
            if path in paths:
                raise ValueError('Use each reference image once.')
            paths.append(path)
            picture = len(paths)
            references.append({**{key: ref[key] for key in ('id', 'sha256', 'title')},
                               'picture': picture, 'subject': record['name']})
            purpose = 'geography, setting and period details' if kind == 'location' else {
                'Portrait / likeness': 'likeness',
                'Full-body / costume': 'costume and silhouette',
                'Mannequin outfit study': 'wardrobe details'
            }.get(ref.get('type'), 'appearance')
            definition.append(f"Use <Picture {picture}> for the {purpose} of {binding} ({record['name']}).")
        notes.append('\n'.join(definition))
    if weather:
        directions.append(f"Weather throughout the clip: {WEATHER[weather]}.")
    audio = None
    audio_options = {}
    if payload.get('audio') is not None:
        audio, clip = video_audio.selection(store, payload, verify=verify_images)
        if audio['mode'] == 'sync':
            directions.append('Match the performance, mouth movements and phrasing to the supplied soundtrack.')
            if verify_images:
                audio_options = {'forced_audio_path': str(clip), 'forced_audio_offset': 0}
        else:
            if not paths and verify_images:
                raise ValueError('Attach an image for Reference audio or choose Lip sync in Audio.')
            directions.append('Use <Audio 1> as the sound and rhythm reference for the performance.')
            # Only local generation consumes the WAV. The rewrite adapter sees image paths only.
            if verify_images:
                paths.append(str(clip))
    final_prompt = payload.get('full_prompt')
    if final_prompt is None:
        description = '\n\n'.join(filter(None, [prompt.strip(), '\n'.join(directions)]))
        final_prompt = '\n\n'.join(filter(None, [
            'subject_definitions:\n' + '\n\n'.join(notes) if notes else '',
            'detailed_description:\n' + description if notes else description,
        ]))
    validate_model_prompt(final_prompt)
    width, height = CANVASES[canvas]
    return {'prompt': final_prompt.strip(),
            'reference_paths': paths, 'size_profile': f'custom-{width}x{height}', 'seconds': seconds,
            'compute_mode': 'ssdStreaming', 'kind': 'video', 'reuse': 1, **audio_options}, references, audio


def validate_model_prompt(prompt):
    if (not isinstance(prompt, str) or not prompt.strip()
            or len(prompt) > MAX_MODEL_PROMPT or '\x00' in prompt):
        raise ValueError(f'The full model prompt must contain 1–{MAX_MODEL_PROMPT:,} characters.')


def checked_image(store, ref):
    path = linked_media.reference_path(store.root, ref['asset'])
    with path.open('rb') as image:
        digest = hashlib.sha256()
        for block in iter(lambda: image.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != ref['sha256']:
        raise ValueError('Image contents changed')
    return path


def job_dir(store):
    return store.dir / 'video-generation'


def job_file(store, job_id):
    if not ID.fullmatch(job_id):
        raise ValueError('Unknown video render.')
    return job_dir(store) / (job_id + '.json')


def read_job(store, job_id):
    try:
        return json.loads(job_file(store, job_id).read_text())
    except FileNotFoundError:
        raise ValueError('Unknown video render.') from None


def write_job(store, job):
    job_dir(store).mkdir(exist_ok=True)
    store.atomic(job_file(store, job['id']), job)


def public(job):
    return {key: value for key, value in job.items() if key not in ('engine_id', 'fingerprint')}


def list_jobs(store):
    paths = sorted(job_dir(store).glob('*.json'), key=lambda path: path.stat().st_mtime, reverse=True)
    return [public(json.loads(path.read_text())) for path in paths[:100]]


def submit(store, payload):
    job_id = payload.get('id')
    if not isinstance(job_id, str) or not ID.fullmatch(job_id):
        raise ValueError('Invalid render request ID.')
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with LOCK:
        existing = job_file(store, job_id)
        if existing.is_file():
            old = read_job(store, job_id)
            if old['fingerprint'] != fingerprint:
                raise EngineError(409, 'This render ID belongs to an earlier draft.')
            return public(refresh_job(store, old))
        request, refs, audio = assemble(store, payload)
        if audio:
            # The model may advertise audio support while another local
            # model holds the GPU. Don't queue an invalid shot.
            check = engine('/api/validate', request)
            if not check.get('valid'):
                problems = check.get('problems') or ['H3cApp could not validate this audio shot.']
                raise EngineError(409, str(problems[0]))
        job = {'id': job_id, 'created': time.time(), 'state': 'submitting',
               'fingerprint': fingerprint, 'prompt': request['prompt'], 'references': refs,
               'canvas': payload['canvas'], 'seconds': request['seconds']}
        if audio:
            job['audio'] = audio
        write_job(store, job)
        try:
            accepted = engine('/api/generate', {**request, 'client_request_id': job_id})
            job.update(engine_id=accepted['job_id'], state='accepted', message='Preparing the local render.')
        except EngineError as error:
            # A lost reply can still belong to a running job. Look it up by our ID.
            if error.status < 500:
                job['state'] = 'failed'
            job['message'] = str(error)
        write_job(store, job)
        return public(job)


def archive(store, job_id, result):
    source_path = result.get('result')
    project_path = result.get('project_path')
    if not source_path or not project_path:
        raise ValueError('The engine did not report a saved clip.')
    project = Path(project_path).resolve()
    source = Path(source_path).resolve()
    if not source.is_relative_to(project) or source.suffix.lower() != '.mp4' or not source.is_file():
        raise ValueError('The clip is no longer available in the engine project.')
    target = job_dir(store) / (job_id + '.mp4')
    temp = target.with_name('.' + target.name + '.' + uuid.uuid4().hex)
    try:
        shutil.copyfile(source, temp)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def refresh_job(store, job):
    if job['state'] not in ACTIVE:
        return job
    before = job.copy()
    job_id = job['id']
    remote_id = job.get('engine_id')
    try:
        path = '/api/jobs/' + quote(remote_id, safe='') if remote_id else '/api/jobs?client_request_id=' + job_id
        result = engine(path)
        job['engine_id'] = result['job_id']
        state = result['state']
        job.update(state=state, message=result.get('message') or '')
        if state == 'completed':
            if not (job_dir(store) / (job_id + '.mp4')).is_file():
                try:
                    archive(store, job_id, result)
                except (OSError, ValueError):
                    job.update(state='saving', message='Clip is still in H3cApp. Keep the engine project available while Reference Desk retries the copy.')
            if job['state'] == 'completed':
                job.update(video=f'api/video/media/{job_id}.mp4', percent=100, message='Clip saved to this library.')
        elif state in ('running', 'accepted'):
            status = engine('/api/status')
            if status.get('job_id') == result['job_id']:
                job['message'] = status.get('stage_title') or status.get('phase') or 'Rendering locally…'
                fraction = status.get('progress_fraction')
                if isinstance(fraction, (int, float)) and 0 <= fraction <= 1:
                    job['percent'] = round(100 * fraction)
    except EngineError as error:
        if error.status == 404:
            job.update(state='interrupted', message='The engine did not keep this render. Start another render from your draft.')
        else:
            job['message'] = str(error)
    if job != before:
        write_job(store, job)
    return job


def cancel(store, job_id):
    with LOCK:
        job = refresh_job(store, read_job(store, job_id))
        if job['state'] in ('accepted', 'running'):
            engine('/api/cancel', {'job_id': job['engine_id']})
            job.update(message='Cancelling the local render…')
            write_job(store, job)
        return public(job)


def send_media(handler, job_id):
    if not ID.fullmatch(job_id):
        return handler.reply(404, {'error': 'Clip unavailable.'})
    path = job_dir(handler.store) / (job_id + '.mp4')
    try:
        stream = path.open('rb')
    except FileNotFoundError:
        return handler.reply(404, {'error': 'Clip unavailable.'})
    with stream:
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        header = handler.headers.get('Range')
        if header:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
            if match and match[1]:
                start = int(match[1])
                end = min(end, int(match[2])) if match[2] else end
            elif match and match[2]:
                start = max(0, size - int(match[2]))
            else:
                start = size
            if not 0 <= start <= end:
                handler.send_response(416)
                handler.send_header('Content-Range', f'bytes */{size}')
                handler.send_header('Content-Length', '0')
                handler.end_headers()
                return
            status = 206
        handler.send_response(status)
        handler.send_header('Content-Type', 'video/mp4')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Cache-Control', 'private, no-store')
        handler.send_header('Accept-Ranges', 'bytes')
        handler.send_header('Content-Length', str(end - start + 1))
        if status == 206:
            handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        if handler.path.endswith('?download=1'):
            handler.send_header('Content-Disposition', f'attachment; filename="reference-desk-{job_id[:8]}.mp4"')
        handler.end_headers()
        if handler.command == 'HEAD':
            return
        stream.seek(start)
        left = end - start + 1
        try:
            while left:
                block = stream.read(min(left, 128 * 1024))
                if not block:
                    break
                handler.wfile.write(block)
                left -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            pass


def get(handler, path):
    if path.startswith('/api/video/context-ir/'):
        import h3_context_ir
        return h3_context_ir.get(handler, path)
    if path == '/api/video/config':
        return handler.reply(200, {**engine_config(), 'csrf_token': handler.store.token})
    if path == '/api/video/references':
        return handler.reply(200, catalog(handler.store))
    if path == '/api/video/audio':
        try:
            return handler.reply(200, {'clips': video_audio.clips(handler.store)})
        except (ValueError, OSError):
            return handler.reply(503, {'error': 'This library’s audio folder is unavailable.'})
    match = re.fullmatch(r'/api/video/audio/([a-f0-9]{64})\.wav', path)
    if match:
        try:
            _, _, data = video_audio.read(handler.store, match[1])
        except (ValueError, OSError):
            return handler.reply(404, {'error': 'Audio clip unavailable.'})
        handler.send_response(200)
        handler.send_header('Content-Type', 'audio/wav')
        handler.send_header('Content-Length', str(len(data)))
        handler.send_header('Cache-Control', 'private, no-store')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.end_headers()
        return handler.write_bytes(data)
    if path == '/api/video/jobs':
        return handler.reply(200, {'jobs': list_jobs(handler.store)})
    match = re.fullmatch(r'/api/video/jobs/([a-f0-9]{32})', path)
    if match:
        with LOCK:
            try:
                return handler.reply(200, public(refresh_job(handler.store, read_job(handler.store, match[1]))))
            except ValueError as error:
                return handler.reply(404, {'error': str(error)})
    match = re.fullmatch(r'/api/video/media/([a-f0-9]{32})\.mp4', path)
    if match:
        return send_media(handler, match[1])
    return handler.reply(404, {'error': 'Unknown video route.'})


def post(handler, path, payload):
    if path.startswith('/api/video/context-ir/'):
        import h3_context_ir
        return h3_context_ir.post(handler, path, payload)
    try:
        if path == '/api/video/audio':
            return handler.reply(201, video_audio.save(handler.store, payload))
        if path == '/api/video/prompt':
            request, _ = prepare(handler.store, {**payload, 'full_prompt': None}, verify_images=False)
            return handler.reply(200, {'prompt': request['prompt']})
        if path == '/api/video/jobs':
            return handler.reply(202, submit(handler.store, payload))
        match = re.fullmatch(r'/api/video/jobs/([a-f0-9]{32})/cancel', path)
        if match:
            return handler.reply(200, cancel(handler.store, match[1]))
        return handler.reply(404, {'error': 'Unknown video route.'})
    except EngineError as error:
        return handler.reply(error.status, {'error': str(error)})
