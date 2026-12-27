"""Opt-in MiniMax prompt rewriting for the local Reference Desk."""
import base64
import hashlib
import json
import mimetypes
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from linked_media import reference_path
from video_generation import EngineError, ID, NoRedirect, prepare, validate_model_prompt

ORIGIN = 'https://api.minimax.io'
CREATE = '/v2/h3_context_ir'
QUERY = '/v2/query/video_generation/'
OPENER = build_opener(NoRedirect())
LOCK = threading.RLock()
TASK_ID = re.compile(r'[0-9]{1,40}')
RATIOS = {'landscape': '16:9', 'portrait': '9:16', 'square': '1:1'}
IMAGE_LIMIT = 30_000_000
REQUEST_LIMIT = 64_000_000
API_MESSAGES = {
    400: 'MiniMax rejected the prompt or image format.',
    401: 'MiniMax did not accept this API key. Use a Pay-as-you-go key.',
    402: 'MiniMax requires an API balance to rewrite this prompt.',
    403: 'This API key does not have access to MiniMax Context-IR.',
    404: 'MiniMax could not find this prompt task.',
    422: 'MiniMax could not process this prompt or its reference images.',
    429: 'The MiniMax API is busy. Wait before checking or requesting another rewrite.',
}


def key_path(store):
    return getattr(store, 'api_state_dir', store.dir) / 'minimax-context-ir-key'


def api_key(store):
    try:
        key = key_path(store).read_text().strip()
    except FileNotFoundError:
        key = os.environ.get('MINIMAX_API_KEY', '').strip()
    if not key:
        raise EngineError(409, 'Set a MiniMax Pay-as-you-go API key first.')
    return key


def configured(store):
    try:
        api_key(store)
    except EngineError:
        return False
    return True


def save_key(store, value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,512}', value.strip()):
        raise ValueError('Paste a MiniMax Pay-as-you-go API key.')
    path = key_path(store)
    descriptor, temporary = tempfile.mkstemp(prefix='.minimax-key-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            stream.write(value.strip() + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def provider(key, path, body=None):
    request = Request(ORIGIN + path, data=body,
                      headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    try:
        with OPENER.open(request, timeout=35 if body is not None else 10) as response:
            data = json.loads(response.read(512 * 1024))
        if not isinstance(data, dict):
            raise ValueError('Invalid MiniMax response')
        return data
    except HTTPError as error:
        message = API_MESSAGES.get(error.code, 'MiniMax could not complete the prompt request.')
        raise EngineError(error.code, message) from None
    except (URLError, OSError, ValueError):
        raise EngineError(503, 'The MiniMax prompt service did not answer.') from None


def package(store, payload):
    include = payload.get('include_images', False)
    if type(include) is not bool:
        raise ValueError('Choose whether to include reference images.')
    scripted, refs = prepare(store, {**payload, 'full_prompt': None}, verify_images=False)
    instruction = (
        'Rewrite this shot for MiniMax H3. Preserve its cast, ages, timing, actions, location and weather. '
        'Keep the Subject and Picture numbers in the supplied definitions. '
        'Describe visible movement, camera and sound without inventing a new story.'
    )
    if not include:
        instruction += ' The picture labels describe stills that will be supplied only during the separate local render.'
    edited = payload.get('full_prompt')
    if edited is not None:
        validate_model_prompt(edited)
        edited = edited.strip()
    raw = scripted['prompt']
    definitions = raw.partition('\n\ndetailed_description:\n')[0] if raw.startswith('subject_definitions:\n') else ''
    text = raw if edited is None else edited
    if edited is not None and definitions and not text.startswith(definitions):
        text = definitions + '\n\n' + text
    content = [{'type': 'text', 'text': instruction + '\n\n' + text}]
    wire_size = len(text.encode('utf-8'))
    if include:
        for relative, ref in zip(scripted['reference_paths'], refs):
            try:
                path = reference_path(store.root, relative)
                with path.open('rb') as image:
                    data = image.read(IMAGE_LIMIT + 1)
            except (OSError, ValueError):
                raise ValueError(f"Reference image unavailable: {ref['title']}") from None
            size = len(data)
            wire_size += (size + 2) // 3 * 4
            if size > IMAGE_LIMIT or wire_size > REQUEST_LIMIT:
                raise ValueError('The reference images exceed MiniMax’s upload size. Remove some images or send text only.')
            if hashlib.sha256(data).hexdigest() != ref['sha256']:
                raise ValueError(f"Reference image changed: {ref['title']}")
            mime = mimetypes.guess_type(path.name)[0]
            encoded = base64.b64encode(data).decode('ascii')
            content.append({'type': 'image_url', 'role': 'reference_image',
                            'image_url': {'url': f'data:{mime};base64,{encoded}'}})
    body = json.dumps({'model': 'MiniMax-H3', 'duration': scripted['seconds'],
                       'ratio': RATIOS[payload['canvas']], 'content': content}, ensure_ascii=False).encode()
    if len(body) > REQUEST_LIMIT:
        raise ValueError('The reference images exceed MiniMax’s upload size. Remove some images or send text only.')
    return body, definitions


def job_path(store, job_id):
    return store.dir / 'h3-context-ir' / (job_id + '.json')


def save_job(store, job):
    path = job_path(store, job['id'])
    path.parent.mkdir(exist_ok=True)
    job['updated'] = time.time()
    store.atomic(path, job)


def read_job(store, job_id):
    try:
        return json.loads(job_path(store, job_id).read_text())
    except FileNotFoundError:
        raise EngineError(404, 'This prompt rewrite is unavailable in this library.') from None


def public(job):
    fields = ('id', 'state', 'message', 'prompt')
    return {key: job[key] for key in fields if key in job}


def ambiguous(job, message):
    job.update(state='unknown', message=message + ' Check MiniMax task history before trying again.')


def submit(store, payload):
    job_id = payload.get('id')
    if not isinstance(job_id, str) or not ID.fullmatch(job_id):
        raise ValueError('Invalid prompt request ID.')
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    key = api_key(store)
    with LOCK:
        if job_path(store, job_id).is_file():
            previous = read_job(store, job_id)
            if previous['fingerprint'] != fingerprint:
                raise EngineError(409, 'This prompt request ID belongs to another draft.')
            return public(previous)
        body, definitions = package(store, payload)
        job = {'id': job_id, 'fingerprint': fingerprint, 'definitions': definitions, 'state': 'submitting',
               'message': 'Sending the prompt to MiniMax…'}
        save_job(store, job)
    try:
        task_id = provider(key, CREATE, body).get('task_id')
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            ambiguous(job, 'MiniMax did not return a prompt task ID.')
        else:
            job.update(task_id=task_id, state='queued', message='MiniMax is preparing the rewrite.')
    except EngineError as error:
        if error.status >= 500:
            ambiguous(job, str(error))
        else:
            job.update(state='failed', message=str(error))
    with LOCK:
        save_job(store, job)
    return public(job)


def bind_rewrite(definitions, prompt):
    if not definitions:
        return prompt
    # Keep the library's actual picture and subject order. MiniMax supplies the shot language.
    sections = re.split(r'(?im)^\s*(summary|retention_analysis|detailed_description|integrated_multimodal_description|overall_soundscape|non_diegetic_music)\s*:', prompt, maxsplit=1)
    if re.match(r'(?i)^subject_definitions\s*:', prompt) and len(sections) == 3:
        prompt = sections[1] + ':' + sections[2]
    return definitions + '\n\n' + prompt


def status(store, job_id):
    with LOCK:
        job = read_job(store, job_id)
        elapsed = time.time() - job['updated']
        if job['state'] == 'submitting' and elapsed > 70:
            ambiguous(job, 'The Desk restarted before it could confirm submission.')
            save_job(store, job)
        if job['state'] not in ('queued', 'running') or elapsed < 2:
            return public(job)
        try:
            task = provider(api_key(store), QUERY + job['task_id']).get('task')
        except EngineError as error:
            if error.status not in (429, 503):
                job.update(state='failed', message=str(error))
                save_job(store, job)
                return public(job)
            return {**public(job), 'message': str(error)}
        state = task.get('status') if isinstance(task, dict) else None
        if state == 'succeeded':
            content = task.get('content') or {}
            prompt = content.get('prompt') if isinstance(content, dict) else None
            if isinstance(prompt, str) and prompt.strip():
                job.update(state='succeeded', message='Rewrite ready for review.',
                           prompt=bind_rewrite(job.pop('definitions'), prompt.strip()))
            else:
                job.update(state='failed', message='MiniMax returned an empty rewrite.')
        elif state in ('failed', 'cancelled'):
            job.update(state=state, message='MiniMax could not finish this rewrite.')
        elif state in ('queued', 'running'):
            job.update(state=state, message='MiniMax is rewriting the prompt…')
        else:
            return {**public(job), 'message': 'MiniMax returned an unexpected task status.'}
        save_job(store, job)
        return public(job)


def get(handler, path):
    try:
        if path == '/api/video/context-ir/config':
            return handler.reply(200, {'configured': configured(handler.store)})
        match = re.fullmatch(r'/api/video/context-ir/jobs/([a-f0-9]{32})', path)
        if match:
            return handler.reply(200, status(handler.store, match[1]))
        return handler.reply(404, {'error': 'Unknown prompt assist route.'})
    except EngineError as error:
        return handler.reply(error.status, {'error': str(error)})


def post(handler, path, payload):
    try:
        if path == '/api/video/context-ir/config':
            save_key(handler.store, payload.get('key'))
            return handler.reply(200, {'configured': True})
        if path == '/api/video/context-ir/jobs':
            return handler.reply(202, submit(handler.store, payload))
        return handler.reply(404, {'error': 'Unknown prompt assist route.'})
    except EngineError as error:
        return handler.reply(error.status, {'error': str(error)})
