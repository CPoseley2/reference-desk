(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const studio = document.querySelector('.studio');
  function newMember() { return {id: '', age: null, direction: '', images: []}; }

  const storageKey = 'video-studio-draft';
  const draft = {
    cast: [newMember()], location: '', location_images: [], weather: '',
    canvas: 'landscape', seconds: 4, prompt: '', full_prompt: null
  };
  let catalog, engine = {ready: false}, jobs = [], shown = '', busy = false;
  let castIndex = 0, previewIndex = 0;
  let currentPage = 'character';
  let fullView = false;
  let activeTimer;
  let rewriteTimer;
  let rewriteConfigured = false;
  let rewriteSending = false;
  let rewriteLoading = false;
  let rewrite;
  let rewriteRequest;
  const rewriteStorageKey = 'video-studio-last-rewrite';
  const pendingRewrite = new Set(['submitting', 'queued', 'running']);
  try { rewriteRequest = JSON.parse(DESKStorage.getItem(rewriteStorageKey) || 'null'); } catch {}
  const cursors = {character: 0, location: 0};
  const activeStates = new Set(['submitting', 'accepted', 'running', 'saving']);
  try {
    const {cast, character, character_images, age, ...saved} = JSON.parse(DESKStorage.getItem(storageKey) || '{}');
    Object.assign(draft, saved);
    if (Array.isArray(cast) && cast.length) draft.cast = cast.map(item => ({...newMember(), ...item}));
    else if (character) draft.cast = [{...newMember(), id: character, images: character_images || [], age: age ?? null}];
  } catch {}

  function currentMember() { return draft.cast[castIndex]; }
  function completedDraft() { return {...draft, cast: draft.cast.filter(member => member.id)}; }

  function save() {
    try { DESKStorage.setItem(storageKey, JSON.stringify(draft)); } catch {}
  }

  async function api(path, payload) {
    const options = payload ? {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-DESK-CSRF': engine.csrf_token},
      body: JSON.stringify(payload)
    } : {};
    const response = await fetch('api/video/' + path, options);
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || 'Reference Desk could not complete the request.');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  const audio = DESKVideoAudio({
    draft, api, refresh: drawMonitor,
    commit(clip) {
      if (clip?.mode !== draft.audio?.mode) invalidatePrompt();
      if (clip) {
        draft.audio = clip;
        draft.seconds = clip.seconds;
        $('seconds').value = clip.seconds;
      } else delete draft.audio;
      showDraft(); save(); drawAttached(); drawMonitor();
    }
  });

  function openPage(page, focus = false) {
    if (page === 'preview' && !matchMedia('(max-width: 51rem)').matches) {
      document.querySelector('.monitor h2').focus();
      return;
    }
    if (page === 'preview' && currentPage !== 'preview') studio.dataset.returnPage = currentPage;
    if (currentPage === 'audio' && page !== 'audio') audio.stop();
    currentPage = page;
    studio.dataset.view = page;
    document.querySelectorAll('[data-page]').forEach(panel => { panel.hidden = panel.dataset.page !== page; });
    document.querySelectorAll('.work-tabs button, .engine-pill').forEach(control => {
      const parentPages = {performance: 'cast', age: 'character', 'character-images': 'character',
        'location-images': 'location', 'guide-references': 'guide', 'engine-help': 'engine', license: 'engine',
        assist: 'prompt', 'assist-key': 'prompt', 'assist-result': 'prompt'};
      if (control.dataset.open === (parentPages[page] || page)) control.setAttribute('aria-current', 'page');
      else control.removeAttribute('aria-current');
    });
    if (page === 'cast' && catalog) drawCast();
    if (page === 'audio') { $('video').pause(); audio.open(); }
    if (page === 'assist') {
      $('assist-images').checked = false;
      refreshRewriteConfig();
      if (rewriteRequest && !rewrite) readRewrite(rewriteRequest.id);
    }
    if (page === 'assist-result') {
      drawRewrite();
      if (rewriteRequest && !rewrite) readRewrite(rewriteRequest.id);
    }
    if (focus) (document.querySelector('[data-page="' + page + '"] h2') || document.querySelector('.monitor h2')).focus();
  }

  const compact = matchMedia('(max-width: 51rem)');
  compact.addEventListener('change', event => {
    if (!event.matches && currentPage === 'preview') openPage(studio.dataset.returnPage || 'character');
  });
  const shortWindow = matchMedia('(max-height: 27rem)');
  function reflow(event) {
    for (const kind of ['character', 'location']) {
      const picker = $(kind + '-picker');
      if (event.matches) document.querySelector('[data-page="' + kind + '-images"]').append(picker);
      else (kind === 'character' ? document.querySelector('.character-actions') : $('browse-location')).before(picker);
    }
    if (!event.matches && currentPage.endsWith('-images')) openPage(currentPage.replace('-images', ''));
  }
  shortWindow.addEventListener('change', reflow);
  reflow(shortWindow);

  const engineWindow = matchMedia('(max-height: 32rem)');
  const engineHelp = document.querySelector('.engine-help');
  function reflowEngine(event) {
    if (event.matches) document.querySelector('[data-page="engine-help"]').append(engineHelp);
    else document.querySelector('.engine-actions').before(engineHelp);
    if (!event.matches && currentPage === 'engine-help') openPage('engine');
  }
  engineWindow.addEventListener('change', reflowEngine);
  reflowEngine(engineWindow);
  const tinyWindow = matchMedia('(max-height: 20rem)');
  const ageRow = document.querySelector('.age-row');
  const format = document.querySelector('.format');
  const license = document.querySelector('.license-note');
  function reflowTiny(event) {
    if (event.matches) {
      document.querySelector('[data-page="age"]').append(ageRow);
      document.querySelector('[data-page="format"]').append(format);
      document.querySelector('[data-page="license"]').append(license);
    } else {
      const ageAnchor = shortWindow.matches ? document.querySelector('.character-actions') : $('character-picker');
      ageAnchor.before(ageRow);
      document.querySelector('[data-page="prompt"]').append(format);
      engineHelp.querySelector('[data-open="license"]').before(license);
      const returnPages = {age: 'character', format: 'prompt', license: engineWindow.matches ? 'engine-help' : 'engine'};
      if (returnPages[currentPage]) openPage(returnPages[currentPage]);
    }
  }
  tinyWindow.addEventListener('change', reflowTiny);
  reflowTiny(tinyWindow);

  document.querySelector('.monitor h2').tabIndex = -1;
  document.querySelectorAll('[data-page] h2').forEach(heading => { heading.tabIndex = -1; });
  document.querySelectorAll('[data-open]').forEach(control => {
    control.addEventListener('click', () => openPage(control.dataset.open, control.dataset.open.startsWith('assist')));
  });

  function option(value, label) { return new Option(label, value); }
  function entity(kind, member = currentMember()) {
    const id = kind === 'character' ? member.id : draft.location;
    return catalog?.[kind + 's'].find(row => row.id === id);
  }
  function same(a, b) { return a.id === b.id && a.sha256 === b.sha256; }
  function exactImages(record, refs) {
    return refs.map(ref => record?.images.find(image => same(image, ref))).filter(Boolean);
  }
  function referenceList() {
    const rows = [];
    for (const member of draft.cast) {
      const record = entity('character', member);
      for (const image of exactImages(record, member.images)) rows.push({image, kind: 'character', member, name: record.name});
    }
    const place = entity('location');
    for (const image of exactImages(place, draft.location_images)) rows.push({image, kind: 'location', name: place.name});
    return rows;
  }
  function referenceKey({id, sha256}) { return {id, sha256}; }
  function attachable(image) {
    const refs = referenceList();
    return refs.length < catalog.max_references && !refs.some(ref => ref.image.asset === image.asset);
  }
  function setSelectedImages(kind, images, member = currentMember()) {
    if (kind === 'character') member.images = images;
    else draft.location_images = images;
  }
  function setImage(img, data) {
    img.hidden = !data;
    if (!data) { img.removeAttribute('src'); return; }
    img.onerror = () => {
      if (img.getAttribute('src') !== data.asset) img.src = data.asset;
      else img.hidden = true;
    };
    if (img.getAttribute('src') !== data.thumbnail) img.src = data.thumbnail;
  }

  function drawPicker(kind, focusKey) {
    const container = $(kind + '-picker');
    const record = entity(kind);
    container.hidden = !record;
    $('browse-' + kind).disabled = !record;
    container.replaceChildren();
    if (!record) return;
    if (!record.images.length) {
      const notice = document.createElement('p');
      notice.className = 'supporting';
      notice.textContent = 'This record will be used as text context.';
      container.append(notice);
      return;
    }
    const index = cursors[kind];
    const image = record.images[index];
    const selected = kind === 'character' ? currentMember().images : draft.location_images;
    const included = selected.some(ref => same(ref, image));
    const refs = referenceList();
    const picture = included ? refs.findIndex(ref => same(ref.image, image)) + 1 : 0;
    const card = document.createElement('div');
    card.className = 'picker-image';
    const photo = document.createElement('img');
    photo.alt = '';
    setImage(photo, image);
    const details = document.createElement('div');
    const title = document.createElement('strong');
    title.textContent = image.title;
    title.title = image.title;
    const label = document.createElement('small');
    label.textContent = (picture ? 'Picture ' + picture + ' · ' : '') + image.label + ' · ' + (index + 1) + ' of ' + record.images.length;
    label.title = label.textContent;
    details.append(title, label);
    card.append(photo, details);
    const actions = document.createElement('div');
    actions.className = 'picker-actions';

    function control(key, text, name, action) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = text;
      button.setAttribute('aria-label', name);
      button.addEventListener('click', () => { action(); drawPicker(kind, key); drawMonitor(); });
      actions.append(button);
      if (focusKey === key) requestAnimationFrame(() => button.focus());
      return button;
    }
    const change = offset => { cursors[kind] = (index + record.images.length + offset) % record.images.length; };
    control('prev', '←', 'Previous ' + kind + ' image', () => change(-1)).disabled = record.images.length < 2;
    let action = included ? 'Remove image' : 'Attach image';
    const available = included || attachable(image);
    if (!available) action = refs.some(ref => ref.image.asset === image.asset) ? 'Already attached' : 'Image limit reached';
    const add = control('add', action, action + ': ' + image.title, () => {
      setSelectedImages(kind, included ? selected.filter(ref => !same(ref, image)) : [...selected, referenceKey(image)]);
      if (!included) previewIndex = referenceList().findIndex(ref => same(ref.image, image));
      draftChanged();
    });
    add.setAttribute('aria-pressed', included);
    add.disabled = !available;
    control('next', '→', 'Next ' + kind + ' image', () => change(1)).disabled = record.images.length < 2;
    container.append(card, actions);
  }

  function drawAge() {
    const {id, age} = currentMember();
    $('age').disabled = !id;
    $('browse-age').disabled = !id;
    $('age-reset').disabled = age === null;
    $('age').value = age ?? 30;
    $('age-value').textContent = age === null ? 'Desk age' : age + ' years';
    $('age').setAttribute('aria-valuetext', $('age-value').textContent);
  }

  function chooseMember(index) {
    castIndex = index;
    cursors.character = 0;
    const firstPicture = referenceList().findIndex(ref => ref.member === currentMember());
    if (firstPicture >= 0) previewIndex = firstPicture;
    showDraft(); drawCast(); drawPicker('character'); drawAttached(); drawMonitor();
  }

  function castCard(member, index) {
    const card = document.createElement('button');
    const record = entity('character', member);
    const selected = exactImages(record, member.images);
    card.className = 'cast-card';
    card.type = 'button';
    card.setAttribute('aria-pressed', String(index === castIndex));
    const name = record?.name || 'Choose a character';
    card.setAttribute('aria-label', name);
    card.addEventListener('click', () => {
      chooseMember(index);
      $('cast-cards').children[index]?.focus();
    });
    if (selected[0]) {
      const photo = document.createElement('img');
      photo.alt = '';
      setImage(photo, selected[0]);
      card.append(photo);
    } else {
      const placeholder = document.createElement('span');
      placeholder.className = 'cast-empty';
      placeholder.textContent = record ? 'No image attached' : '+';
      card.append(placeholder);
    }
    const title = document.createElement('strong');
    title.textContent = name;
    const details = document.createElement('small');
    details.textContent = record ? (member.age === null ? 'Desk age' : member.age + ' years')
      + ' · ' + selected.length + (selected.length === 1 ? ' image' : ' images') : '';
    card.append(title, details);
    return card;
  }

  function drawCast() {
    const menu = $('cast-member');
    menu.replaceChildren(...draft.cast.map((member, index) => option(index,
      entity('character', member)?.name || 'Choose a character')));
    menu.value = castIndex;
    menu.disabled = !catalog;
    $('cast-cards').replaceChildren(...draft.cast.map(castCard));
    $('cast-add').disabled = !catalog || (draft.cast.length >= catalog.max_characters && draft.cast.every(member => member.id));
    $('cast-remove').disabled = !currentMember().id && draft.cast.length === 1;
    $('cast-direction').disabled = !currentMember().id;
    $('character-slot').textContent = draft.cast.length > 1 ? 'Cast ' + (castIndex + 1) + ' of ' + draft.cast.length : 'MiniMax H3';
    const characterMenu = $('character');
    const used = new Set(draft.cast.filter(member => member !== currentMember()).map(member => member.id));
    for (const option of characterMenu.options) option.disabled = used.has(option.value);
    characterMenu.value = currentMember().id;
    const name = entity('character')?.name;
    $('performance').disabled = !name;
    $('performance').value = currentMember().direction;
    $('performance-label').textContent = name ? 'Action, expression or dialogue for ' + name : 'Action, expression or dialogue';
    drawAge();
  }

  function drawAttached() {
    $('reference-audio').textContent = draft.audio
      ? audio.modeLabel(draft.audio.mode) + ' · ' + draft.audio.seconds + ' s at ' + audio.clock(draft.audio.start_ms) : 'Add audio';
    $('reference-audio').title = draft.audio ? audio.label(draft.audio) : 'Add audio';
    $('audio-tab').classList.toggle('attached', !!draft.audio);
    $('audio-tab').title = $('reference-audio').title;
    $('seconds').disabled = !!draft.audio;
    $('seconds').title = draft.audio ? 'Duration matches the clip in Audio' : '';
    document.querySelector('label[for=seconds] span').textContent = draft.audio ? 'Duration · Audio' : 'Duration';
    const refs = referenceList();
    const menu = $('attached-reference');
    menu.replaceChildren(...refs.map(({image, name}, index) =>
      option(index, 'Picture ' + (index + 1) + ' · ' + name + ' · ' + image.title)));
    if (!refs.length) menu.add(option('', 'No images attached'));
    previewIndex = Math.max(0, Math.min(previewIndex, refs.length - 1));
    menu.value = refs.length ? String(previewIndex) : '';
    menu.disabled = !refs.length;
    $('reference-remove').disabled = !refs.length;
    $('reference-preview').disabled = !refs.length;
    $('references-summary').textContent = catalog ? refs.length + ' / ' + catalog.max_references + ' images' : '';
  }

  function draftChanged() {
    invalidatePrompt(); showDraft(); save(); drawAttached();
  }

  function audioIssue() {
    if (audio.pending()) return 'Attach or discard the selection in Audio.';
    if (!draft.audio) return '';
    if (engine.audio_modes?.[draft.audio.mode] === false) return 'This engine does not support the selected audio mode.';
    if (draft.audio.mode === 'reference' && !referenceList().length) return 'Attach an image or switch Audio to Lip sync.';
    return '';
  }
  function canRender() {
    return !busy && catalog && engine.ready && !jobs.some(item => activeStates.has(item.state)) && !audioIssue();
  }
  function drawMonitor() {
    const job = jobs.find(item => item.id === shown);
    const active = jobs.find(item => activeStates.has(item.state));
    const refs = referenceList();
    const selected = refs[previewIndex];
    const spec = job?.video ? job : draft;
    const size = catalog?.canvases[spec.canvas];
    $('shot-spec').textContent = size ? size.join(' × ') + ' · ' + spec.seconds + ' s'
      + (spec.audio ? ' · ' + audio.modeLabel(spec.audio.mode) : '') : '';
    const count = job?.video ? job.references.length : refs.length;
    const referenceStatus = !job?.video && selected
      ? 'Picture ' + (previewIndex + 1) + ' of ' + count + ' · ' + selected.name
      : count + (count === 1 ? ' image reference' : ' image references');
    if ($('reference-count').textContent !== referenceStatus) $('reference-count').textContent = referenceStatus;
    $('preview-steps').hidden = !!job?.video || refs.length < 2;
    const url = job?.video;
    const player = $('video');
    if (url && player.getAttribute('src') !== url) player.src = url;
    if (!url && player.hasAttribute('src')) { player.removeAttribute('src'); player.load(); }
    player.hidden = !url;
    $('download').hidden = !url;
    if (url) $('download').href = url + '?download=1';
    $('plate').hidden = !!url;
    setImage($('stage-character'), selected?.kind === 'character' ? selected.image : null);
    setImage($('stage-location'), selected?.kind === 'location' ? selected.image : refs.find(ref => ref.kind === 'location')?.image);
    $('stage-text').textContent = activeStates.has(job?.state) ? 'Rendering on this Mac' : refs.length ? 'Reference preview' : 'No clip rendered';
    $('cancel').hidden = !active || !['accepted', 'running'].includes(active.state);
    $('cancel').disabled = busy;
    $('render').disabled = !canRender();
    const renderStatus = active?.message || audioIssue() || job?.message || (!engine.ready ? 'Local engine setup required.'
      : draft.audio ? audio.modeLabel(draft.audio.mode) + ' · ' + draft.audio.seconds + ' s attached' : 'Ready to render locally.');
    if ($('render-status').textContent !== renderStatus) $('render-status').textContent = renderStatus;
    $('progress').hidden = !active;
    if (typeof active?.percent === 'number') $('progress').value = active.percent;
    else $('progress').removeAttribute('value');
  }

  function drawClips() {
    const menu = $('clips');
    menu.replaceChildren(option('', jobs.length ? 'Current shot' : 'No renders yet'));
    for (const job of jobs) {
      const time = new Date(job.created * 1000).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
      menu.add(option(job.id, time + ' · ' + job.state + (job.audio ? ' · ' + audio.modeLabel(job.audio.mode) + ' · ' + job.audio.name : '')));
    }
    menu.value = shown;
    $('clip-count').textContent = jobs.length ? String(jobs.length) : '';
    const job = jobs.find(item => item.id === shown);
    $('clip-detail').textContent = job ? job.message + (job.audio
      ? ' ' + job.audio.seconds + ' s at ' + audio.clock(job.audio.start_ms) : '') : 'Completed renders are saved with this library.';
  }

  async function checkEngine() {
    $('engine-check').disabled = true;
    try { engine = await api('config'); }
    catch (error) { engine = {ready: false, message: error.message}; }
    $('engine-short').textContent = engine.ready ? 'H3 · Local' : 'Engine setup';
    document.querySelector('.engine-pill').dataset.ready = String(engine.ready);
    $('engine-message').textContent = engine.message;
    $('engine-check').disabled = false;
    drawMonitor();
  }

  function showDraft() {
    if (!shown) return;
    shown = '';
    drawClips();
  }

  function initCatalog(data) {
    catalog = data;
    for (const kind of ['character', 'location']) {
      const menu = $(kind);
      for (const record of data[kind + 's']) menu.add(option(record.id, record.name));
      menu.addEventListener('change', () => {
        cursors[kind] = 0;
        if (kind === 'character') Object.assign(currentMember(), newMember(), {id: menu.value});
        else { draft.location = menu.value; draft.location_images = []; }
        const first = entity(kind)?.images.find(attachable);
        if (first) setSelectedImages(kind, [referenceKey(first)]);
        draftChanged(); drawCast(); drawPicker(kind); drawMonitor();
      });
    }
    for (const member of draft.cast) {
      const record = entity('character', member);
      if (record) member.images = exactImages(record, member.images).map(referenceKey);
      else Object.assign(member, newMember());
    }
    if (!entity('location')) draft.location = '';
    draft.location_images = exactImages(entity('location'), draft.location_images).map(referenceKey);
    $('location').value = draft.location;
    drawCast(); drawAttached(); drawPicker('character'); drawPicker('location');
    const weatherMenu = $('weather-select');
    function setWeather(value) {
      draft.weather = value;
      weatherMenu.value = value;
      for (const button of $('weather-options').children) button.setAttribute('aria-pressed', String(button.dataset.weather === value));
      invalidatePrompt(); showDraft(); save(); drawMonitor();
    }
    for (const [value, label] of Object.entries(data.weather)) {
      weatherMenu.add(option(value, label));
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.dataset.weather = value;
      button.setAttribute('aria-pressed', String(draft.weather === value));
      button.addEventListener('click', () => setWeather(value));
      $('weather-options').append(button);
    }
    weatherMenu.value = draft.weather;
    weatherMenu.addEventListener('change', () => setWeather(weatherMenu.value));
    for (const key of Object.keys(data.canvases)) {
      $('canvas').add(option(key, key[0].toUpperCase() + key.slice(1)));
    }
    for (const seconds of data.durations) $('seconds').add(option(seconds, seconds + ' seconds'));
    for (const key of ['canvas', 'seconds', 'prompt']) {
      $(key).value = draft[key];
      $(key).addEventListener('input', event => {
        draft[key] = key === 'seconds' ? Number(event.target.value) : event.target.value;
        if (key === 'prompt') invalidatePrompt();
        showDraft(); save(); drawMonitor();
      });
    }
    drawAge(); drawMonitor(); drawRewrite();
  }

  function updateJob(job) {
    jobs = [job, ...jobs.filter(item => item.id !== job.id)].sort((a, b) => b.created - a.created);
    drawClips(); drawMonitor(); schedulePoll();
  }

  function schedulePoll() {
    clearTimeout(activeTimer);
    const active = jobs.find(item => activeStates.has(item.state));
    if (!active) return;
    activeTimer = setTimeout(async () => {
      try { updateJob(await api('jobs/' + active.id)); }
      catch (error) { $('render-status').textContent = error.message; schedulePoll(); }
    }, document.hidden ? 9000 : 2200);
  }

  function showFullPrompt(visible) {
    fullView = visible;
    $('prompt').hidden = visible;
    document.querySelector('label[for="prompt"]').hidden = visible;
    $('full-prompt').hidden = !visible;
    $('full-label').hidden = !visible;
    $('prompt-title').textContent = visible ? 'Model prompt' : 'Scene prompt';
    $('prompt-review').textContent = visible ? 'Back' : 'Review';
    $('prompt-review').setAttribute('aria-label', visible ? 'Back to scene' : 'Review full prompt');
  }

  function invalidatePrompt() {
    draft.full_prompt = null;
    showFullPrompt(false);
  }

  $('prompt-review').addEventListener('click', async () => {
    if (fullView) { showFullPrompt(false); $('prompt').focus(); return; }
    if (!draft.prompt.trim()) { $('prompt').focus(); return; }
    $('prompt-review').disabled = true;
    try {
      const openingDraft = JSON.stringify(draft);
      const full = draft.full_prompt ?? (await api('prompt', completedDraft())).prompt;
      if (openingDraft !== JSON.stringify(draft) || currentPage !== 'prompt') return;
      $('full-prompt').value = full;
      showFullPrompt(true);
      $('full-prompt').focus();
    } catch (error) { $('render-status').textContent = error.message; }
    finally { $('prompt-review').disabled = false; }
  });
  $('full-prompt').addEventListener('input', () => {
    draft.full_prompt = $('full-prompt').value;
    showDraft(); save(); drawMonitor();
  });

  function draftSignature() { return JSON.stringify(completedDraft()); }

  function drawRewrite() {
    const count = referenceList().length;
    $('assist-images').disabled = count === 0 || rewriteSending;
    $('assist-images-label').textContent = count ? 'Include ' + count + ' attached ' + (count === 1 ? 'image' : 'images') : 'No images attached';
    $('assist-key-button').textContent = rewriteConfigured ? 'Change key' : 'Set key';
    $('assist-key-button').setAttribute('aria-label', rewriteConfigured ? 'Change key' : 'Set API key');
    $('assist-last').hidden = !rewriteRequest;
    $('assist-send').disabled = !catalog || !rewriteConfigured || !draft.prompt.trim()
      || rewriteSending || rewriteLoading || pendingRewrite.has(rewrite?.state);
    const box = $('assist-result');
    const ready = rewrite?.state === 'succeeded';
    const signature = draftSignature();
    const alreadyApplied = ready && rewriteRequest.applied === signature;
    const edited = rewriteRequest?.draft !== signature;
    const valid = !!box.value.trim() && box.value.length <= box.maxLength;
    box.hidden = !ready;
    $('assist-status').textContent = ready && alreadyApplied ? 'Applied to the model prompt.'
      : ready && edited ? 'The shot changed. Request a new rewrite to match its references.'
      : ready && !valid ? 'Use 1 to 16,000 characters.'
      : rewrite?.message || (rewriteRequest ? 'Looking up the rewrite…' : 'No rewrite requested.');
    $('assist-apply').disabled = !ready || edited || !valid;
  }

  async function refreshRewriteConfig() {
    drawRewrite();
    try { rewriteConfigured = (await api('context-ir/config')).configured; }
    catch (error) {
      rewriteConfigured = false;
      $('assist-config-status').textContent = error.message;
      drawRewrite();
      return;
    }
    $('assist-config-status').textContent = draft.prompt.trim() ? '' : 'Write a scene prompt first.';
    drawRewrite();
  }

  function saveRewriteRequest() {
    try { DESKStorage.setItem(rewriteStorageKey, JSON.stringify(rewriteRequest)); } catch {}
  }

  function setRewrite(job) {
    if (job.id !== rewriteRequest?.id) return;
    if (job.state === 'succeeded' && rewrite?.state !== 'succeeded') $('assist-result').value = job.prompt;
    rewrite = job;
    drawRewrite();
    clearTimeout(rewriteTimer);
    if (pendingRewrite.has(job.state)) {
      rewriteTimer = setTimeout(() => readRewrite(job.id), document.hidden ? 9000 : 3000);
    }
  }

  async function readRewrite(id) {
    if (rewriteLoading) return;
    rewriteLoading = true;
    drawRewrite();
    try { setRewrite(await api('context-ir/jobs/' + id)); }
    catch (error) {
      if (id !== rewriteRequest?.id) return;
      const retry = error.status === undefined || error.status >= 500;
      setRewrite({id, state: retry ? 'running' : 'failed', message: error.message});
    } finally {
      rewriteLoading = false;
      drawRewrite();
    }
  }

  $('assist-key-form').addEventListener('submit', async event => {
    event.preventDefault();
    const input = $('assist-key');
    const key = input.value.trim();
    input.value = '';
    $('assist-key-save').disabled = true;
    try {
      if (!engine.csrf_token) await checkEngine();
      rewriteConfigured = (await api('context-ir/config', {key})).configured;
      $('assist-key-status').textContent = '';
      openPage('assist', true);
    } catch (error) { $('assist-key-status').textContent = error.message; }
    finally { $('assist-key-save').disabled = false; }
  });

  $('assist-send').addEventListener('click', async () => {
    if ($('assist-send').disabled) return;
    const id = crypto.randomUUID().replaceAll('-', '');
    const payload = {...completedDraft(), id, include_images: $('assist-images').checked};
    rewriteRequest = {id, draft: draftSignature()};
    saveRewriteRequest();
    rewrite = {id, state: 'submitting', message: 'Sending the prompt to MiniMax…'};
    rewriteSending = true;
    openPage('assist-result', true);
    try {
      if (!engine.csrf_token) await checkEngine();
      setRewrite(await api('context-ir/jobs', payload));
    } catch (error) {
      if (error.status && error.status < 500) setRewrite({id, state: 'failed', message: error.message});
      else await readRewrite(id);
    } finally {
      rewriteSending = false;
      drawRewrite();
    }
  });

  $('assist-result').addEventListener('input', drawRewrite);
  $('assist-apply').addEventListener('click', () => {
    if ($('assist-apply').disabled || rewriteRequest.draft !== draftSignature()) return;
    draft.full_prompt = $('assist-result').value.trim();
    rewriteRequest.applied = draftSignature();
    saveRewriteRequest();
    $('full-prompt').value = draft.full_prompt;
    showDraft(); save(); drawMonitor();
    openPage('prompt');
    showFullPrompt(true);
    $('full-prompt').focus();
  });

  $('cast-member').addEventListener('change', () => chooseMember(Number($('cast-member').value)));
  $('cast-add').addEventListener('click', () => {
    let index = draft.cast.findIndex(member => !member.id);
    if (index < 0) { index = draft.cast.length; draft.cast.push(newMember()); }
    castIndex = index;
    cursors.character = 0;
    drawCast(); drawPicker('character'); save(); openPage('character'); $('character').focus();
  });
  $('cast-remove').addEventListener('click', () => {
    draft.cast.splice(castIndex, 1);
    if (!draft.cast.length) draft.cast.push(newMember());
    castIndex = Math.min(castIndex, draft.cast.length - 1);
    cursors.character = 0;
    draftChanged(); drawCast(); drawPicker('character'); drawMonitor();
    const compactCast = matchMedia('(max-height: 34rem)').matches;
    (compactCast ? $('cast-member') : $('cast-cards').children[castIndex])?.focus();
  });
  $('performance').addEventListener('input', () => {
    currentMember().direction = $('performance').value;
    draftChanged(); drawMonitor();
  });
  function selectPreview(index) {
    previewIndex = index;
    showDraft(); drawAttached(); drawMonitor();
  }
  $('attached-reference').addEventListener('change', () => {
    previewIndex = Number($('attached-reference').value);
    showDraft(); drawMonitor();
  });
  $('preview-prev').addEventListener('click', () => {
    const count = referenceList().length;
    selectPreview((previewIndex + count - 1) % count);
  });
  $('preview-next').addEventListener('click', () => selectPreview((previewIndex + 1) % referenceList().length));
  $('reference-remove').addEventListener('click', () => {
    const selected = referenceList()[previewIndex];
    if (!selected) return;
    const refs = selected.member?.images ?? draft.location_images;
    setSelectedImages(selected.kind, refs.filter(ref => !same(ref, selected.image)), selected.member);
    draftChanged(); drawPicker(selected.kind); drawMonitor(); $('attached-reference').focus();
  });
  $('age').addEventListener('input', () => { currentMember().age = Number($('age').value); draftChanged(); drawAge(); drawMonitor(); });
  $('age-reset').addEventListener('click', () => { currentMember().age = null; draftChanged(); drawAge(); drawMonitor(); $('age').focus(); });
  $('engine-check').addEventListener('click', checkEngine);
  $('clips').addEventListener('change', () => { shown = $('clips').value; drawClips(); drawMonitor(); });
  $('render').addEventListener('click', async () => {
    if (!canRender()) return;
    audio.stop();
    if (!draft.prompt.trim() || (draft.full_prompt !== null && !draft.full_prompt.trim())) {
      openPage('prompt');
      $(fullView ? 'full-prompt' : 'prompt').focus();
      return;
    }
    busy = true; drawMonitor();
    try {
      const id = crypto.randomUUID().replaceAll('-', '');
      const job = await api('jobs', {...completedDraft(), id});
      shown = job.id;
      updateJob(job);
      if (activeStates.has(job.state) && compact.matches) openPage('preview');
    } catch (error) { $('render-status').textContent = error.message; }
    finally { busy = false; $('render').disabled = !canRender(); }
  });
  $('cancel').addEventListener('click', async () => {
    const active = jobs.find(item => activeStates.has(item.state));
    if (!active) return;
    busy = true; drawMonitor();
    try { updateJob(await api('jobs/' + active.id + '/cancel', {})); }
    catch (error) { $('render-status').textContent = error.message; }
    finally { busy = false; $('cancel').disabled = false; }
  });

  checkEngine();
  if (location.hash === '#audio') openPage('audio');
  api('references').then(initCatalog).catch(error => { $('render-status').textContent = error.message; });
  api('jobs').then(data => {
    jobs = data.jobs;
    shown = jobs.find(item => activeStates.has(item.state))?.id || '';
    drawClips(); drawMonitor(); schedulePoll();
  }).catch(error => { $('render-status').textContent = error.message; });
})();
