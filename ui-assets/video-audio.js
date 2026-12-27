/* The original song never leaves this page. Only an explicitly attached
   selection is posted to the library, as 48 kHz 16-bit PCM. */
'use strict';
window.DESKVideoAudio = function ({draft, api, commit, refresh}) {
  const $ = id => document.getElementById('audio-' + id);
  const page = document.querySelector('[data-page=audio]');
  const canvas = $('wave');
  const rate = 48000;
  const clock = ms => Math.floor(ms / 60000) + ':' +
    (Math.floor(ms / 1000) % 60).toString().padStart(2, '0') + '.' +
    String(ms % 1000).padStart(3, '0');
  const label = clip => clip.name + ' · ' + clock(clip.start_ms) + ' · ' + clip.seconds + ' s';
  const modeLabel = mode => mode === 'sync' ? 'Lip sync' : 'Reference';
  let buffer, context, player, playbackStart, animation, drag;
  let sourceName = '', base = 0, start = 0, seconds = 5, mode = draft.audio?.mode || 'sync';
  let library = [], savedClip, attachedStart, zoom = false, busy = false, initialized = false;
  let peaks = [], maxPeak = 0, viewStart = 0, viewLength = 0;

  function limit() { return buffer ? Math.floor(buffer.length / 48) - seconds * 1000 : 0; }
  function pending() {
    return !!buffer && (!draft.audio || !attachedStart || attachedStart.buffer !== buffer ||
      attachedStart.start !== start || draft.audio.seconds !== seconds || draft.audio.mode !== mode);
  }
  function status(text, error = false) {
    $('status').textContent = text;
    $('status').dataset.error = String(error);
  }
  function panel(name) {
    page.dataset.panel = name;
    if (name === 'source') stop();
    if (!page.hidden) requestAnimationFrame(draw);
  }
  function update() {
    const dirty = pending();
    const editable = !!buffer && !busy && limit() > 0;
    $('name').textContent = buffer ? sourceName + ' · ' + (savedClip
      ? 'Saved ' + savedClip.seconds + ' s clip' : clock(Math.floor(buffer.length / 48))) : 'No song selected';
    $('empty').hidden = !!buffer;
    $('choose').disabled = busy;
    $('saved').disabled = !library.length || busy;
    $('sync').disabled = $('reference').disabled = busy;
    $('sync').setAttribute('aria-pressed', String(mode === 'sync'));
    $('reference').setAttribute('aria-pressed', String(mode === 'reference'));
    $('explain').textContent = mode === 'sync' ? 'Keep the clip as the soundtrack. H3 matches the performance to it.'
      : 'Guide the sound and rhythm with this clip. H3 creates new audio. Attach an image too.';
    $('detach').hidden = !draft.audio;
    $('detach').disabled = busy;
    $('five').disabled = busy || !buffer;
    $('ten').disabled = busy || !buffer || buffer.duration < 10;
    $('five').setAttribute('aria-pressed', String(seconds === 5));
    $('ten').setAttribute('aria-pressed', String(seconds === 10));
    $('zoom').disabled = !editable || buffer.duration <= 2 * seconds;
    $('zoom').setAttribute('aria-pressed', String(zoom));
    $('zoom').textContent = zoom ? 'Full song' : 'Zoom in';
    $('play').disabled = $('loop').disabled = $('export').disabled = !buffer || busy;
    $('attach').disabled = !dirty || busy;
    $('attach').textContent = !dirty && draft.audio && buffer ? 'Attached' : 'Attach clip';
    $('discard').hidden = !dirty;
    $('discard').disabled = busy;
    $('start').disabled = !editable;
    canvas.tabIndex = editable ? 0 : -1;
    canvas.setAttribute('aria-disabled', String(!editable));
    $('saved').value = savedClip?.id || '';
    if (!busy) {
      status(!buffer ? 'Only attached clips are saved in this library.'
        : !dirty ? modeLabel(mode) + ' attached. The shot is ' + seconds + ' seconds.'
        : limit() ? 'Drag to trim. Use « and » to step by one clip.'
        : 'Attach to save and match the video length.');
    }
    updateTime();
    refresh();
  }
  function updateTime() {
    $('start').value = clock(base + start);
    $('end').textContent = clock(base + start + seconds * 1000);
    $('earlier').disabled = busy || !start;
    $('later').disabled = busy || start >= limit();
    $('previous').disabled = busy || start < seconds * 1000;
    $('next').disabled = busy || start + seconds * 1000 > limit();
    canvas.setAttribute('aria-valuemin', String(base / 1000));
    canvas.setAttribute('aria-valuemax', String((base + limit()) / 1000));
    canvas.setAttribute('aria-valuenow', String((base + start) / 1000));
    canvas.setAttribute('aria-valuetext', clock(base + start));
    draw();
  }

  // Millisecond offsets map to whole samples. Preview, export and attach
  // all read the same frame interval, including at the very end of a file.
  function wav() {
    const channels = Math.min(2, buffer.numberOfChannels);
    const frames = seconds * rate, size = frames * channels * 2;
    const data = new DataView(new ArrayBuffer(44 + size));
    function ascii(offset, text) {
      for (let i = 0; i < text.length; i++) data.setUint8(offset + i, text.charCodeAt(i));
    }
    ascii(0, 'RIFF'); data.setUint32(4, 36 + size, true);
    ascii(8, 'WAVEfmt '); data.setUint32(16, 16, true);
    data.setUint16(20, 1, true); data.setUint16(22, channels, true);
    data.setUint32(24, rate, true); data.setUint32(28, rate * channels * 2, true);
    data.setUint16(32, channels * 2, true); data.setUint16(34, 16, true);
    ascii(36, 'data'); data.setUint32(40, size, true);
    for (let ch = 0; ch < channels; ch++) {
      const samples = buffer.getChannelData(ch);
      for (let i = 0; i < frames; i++) {
        const sample = Math.max(-32768, Math.min(32767, Math.round(samples[start * 48 + i] * 32768)));
        data.setInt16(44 + 2 * (i * channels + ch), sample, true);
      }
    }
    return new Blob([data.buffer], {type: 'audio/wav'});
  }
  function encoded(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = () => reject(new Error('Could not encode the clip.'));
      reader.readAsDataURL(blob);
    });
  }

  // Cache peaks once so dragging, zooming and looping do not scan a long song.
  function samplePeaks() {
    const block = 240;
    peaks = new Float32Array(Math.ceil(buffer.length / block));
    maxPeak = 0.001;
    for (let ch = 0; ch < buffer.numberOfChannels; ch++) {
      const samples = buffer.getChannelData(ch);
      for (let i = 0; i < peaks.length; i++) {
        const end = Math.min(samples.length, (i + 1) * block);
        let peak = peaks[i];
        for (let j = i * block; j < end; j++) peak = Math.max(peak, Math.abs(samples[j]));
        peaks[i] = peak;
        maxPeak = Math.max(maxPeak, peak);
      }
    }
  }
  function draw() {
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * scale)) canvas.width = Math.round(width * scale);
    if (canvas.height !== Math.round(height * scale)) canvas.height = Math.round(height * scale);
    const g = canvas.getContext('2d');
    g.setTransform(scale, 0, 0, scale, 0, 0);
    g.clearRect(0, 0, width, height);
    if (!buffer) return;
    const length = seconds * 1000, total = Math.floor(buffer.length / 48);
    viewLength = zoom ? Math.min(total, length * 2) : total;
    if (!drag) viewStart = Math.max(0, Math.min(total - viewLength, start - (viewLength - length) / 2));
    const xAt = time => (time - viewStart) * width / viewLength;
    const left = xAt(start), right = xAt(start + length);
    const ruler = height >= 76 ? 30 : 0, mid = (height + ruler) / 2;
    g.fillStyle = '#263c26';
    g.fillRect(left, ruler, right - left, height - ruler);
    if (ruler) {
      const step = [100, 200, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000]
        .find(interval => interval * width / viewLength >= 74) || 3600000;
      g.font = '12px ui-monospace, monospace';
      for (let t = Math.ceil(viewStart / step) * step; t < viewStart + viewLength; t += step) {
        const x = xAt(t);
        g.fillStyle = '#324437'; g.fillRect(x, 20, 1, height - 20);
        g.fillStyle = '#bcc8b9';
        if (x < width - 58) g.fillText(clock(base + t).slice(0, step < 1000 ? -2 : -4), x + 4, 17);
      }
    }
    for (let x = 0; x < width; x += 3) {
      const i = Math.floor((viewStart + x / width * viewLength) / 5);
      const end = Math.min(peaks.length, Math.ceil((viewStart + (x + 3) / width * viewLength) / 5));
      let peak = 0;
      for (let j = i; j < end; j++) peak = Math.max(peak, peaks[j]);
      const amplitude = Math.max(1, Math.pow(peak / maxPeak, .72) * (height - ruler) * .44);
      g.fillStyle = x >= left && x <= right ? '#d8e697' : '#608573';
      g.fillRect(x, mid - amplitude, 2, amplitude * 2);
    }
    g.strokeStyle = '#d8e697'; g.lineWidth = 2;
    g.strokeRect(left + 1, ruler + 1, Math.max(1, right - left - 2), height - ruler - 2);
    if (player) {
      const elapsed = (context.currentTime - playbackStart) % seconds;
      g.fillStyle = '#fff'; g.fillRect(xAt(start + elapsed * 1000), ruler, 2, height - ruler);
    }
  }
  new ResizeObserver(draw).observe(canvas);
  function stop() {
    if (player) { player.onended = null; player.stop(); player.disconnect(); player = null; }
    cancelAnimationFrame(animation);
    $('play').textContent = '▶ Play';
    draw();
  }
  function play() {
    if (player) return stop();
    if (!buffer) return;
    try {
      context ||= new AudioContext();
      context.resume().catch(() => { stop(); status('Playback unavailable. Try Play again.', true); });
      player = context.createBufferSource();
      player.buffer = buffer;
      player.connect(context.destination);
      player.loop = $('loop').getAttribute('aria-pressed') === 'true';
      player.loopStart = start / 1000;
      player.loopEnd = start / 1000 + seconds;
      player.onended = stop;
      playbackStart = context.currentTime;
      if (player.loop) player.start(0, start / 1000);
      else player.start(0, start / 1000, seconds);
      $('play').textContent = '■ Stop';
      function tick() { draw(); animation = requestAnimationFrame(tick); }
      tick();
    } catch { stop(); status('Unable to play this clip.', true); }
  }
  $('play').onclick = play;
  $('loop').onclick = () => {
    $('loop').setAttribute('aria-pressed', String($('loop').getAttribute('aria-pressed') !== 'true'));
    if (player) { stop(); play(); }
  };
  function move(ms) {
    if (!buffer || busy) return;
    if (player) stop();
    const before = pending();
    start = Math.max(0, Math.min(limit(), Math.round(ms)));
    if (before !== pending()) update();
    else updateTime();
  }
  function duration(value) {
    stop();
    seconds = value;
    start = Math.min(start, limit());
    if (buffer.duration <= 2 * seconds) zoom = false;
    update();
  }
  $('five').onclick = () => duration(5);
  $('ten').onclick = () => duration(10);
  $('earlier').onclick = () => move(start - 100);
  $('later').onclick = () => move(start + 100);
  $('previous').onclick = () => move(start - seconds * 1000);
  $('next').onclick = () => move(start + seconds * 1000);
  $('start').onchange = () => {
    const match = /^(?:(\d+):)?(\d+(?:[.,]\d{1,3})?)$/.exec($('start').value.trim());
    if (!match || (match[1] && Number(match[2].replace(',', '.')) >= 60)) {
      updateTime(); status('Enter seconds or a time like 1:24.500.', true); return;
    }
    const ms = Math.round(((Number(match[1]) || 0) * 60 + Number(match[2].replace(',', '.'))) * 1000) - base;
    move(ms);
    update();
    if (ms !== start) status('Adjusted to the nearest start that fits the full clip.');
  };
  $('start').onkeydown = event => { if (event.key === 'Enter') $('start').blur(); };
  $('zoom').onclick = () => { zoom = !zoom; update(); };
  canvas.onkeydown = event => {
    if (canvas.tabIndex < 0) return;
    const step = event.shiftKey ? 1000 : 10;
    const targets = {ArrowLeft: start - step, ArrowDown: start - step, ArrowRight: start + step,
      ArrowUp: start + step, Home: 0, End: limit(), PageDown: start - seconds * 1000, PageUp: start + seconds * 1000};
    if (event.key === ' ') play();
    else if (event.key in targets) move(targets[event.key]);
    else return;
    event.preventDefault();
  };
  function pointerTime(event) {
    const rect = canvas.getBoundingClientRect();
    return viewStart + (event.clientX - rect.left) / rect.width * viewLength;
  }
  canvas.onpointerdown = event => {
    if (canvas.tabIndex < 0 || event.button !== 0 || drag) return;
    const time = pointerTime(event);
    drag = {id: event.pointerId, offset: time >= start && time <= start + seconds * 1000 ? time - start : seconds * 500};
    canvas.setPointerCapture(event.pointerId);
    move(time - drag.offset);
  };
  canvas.onpointermove = event => { if (drag?.id === event.pointerId) move(pointerTime(event) - drag.offset); };
  canvas.onlostpointercapture = () => { drag = null; draw(); };

  function options() {
    $('saved').replaceChildren(new Option(library.length ? 'Choose a saved clip…' : 'No saved clips', ''),
      ...library.map(clip => new Option(label(clip), clip.id)));
    $('saved').options[0].disabled = true;
  }
  async function load(file, clip) {
    if (busy) return;
    busy = true; stop(); panel('trim'); update(); status('Reading audio…');
    let error;
    try {
      let data;
      if (clip) {
        const response = await fetch('api/video/audio/' + clip.id + '.wav');
        if (!response.ok) throw new Error();
        data = await response.arrayBuffer();
      } else data = await file.arrayBuffer();
      const decoded = await new OfflineAudioContext(2, 1, rate).decodeAudioData(data);
      if (decoded.duration < 5) { error = 'Choose at least 5 seconds of audio.'; return; }
      if (decoded.numberOfChannels > 2) { error = 'Choose a mono or stereo file.'; return; }
      buffer = decoded;
      savedClip = clip;
      sourceName = clip ? clip.name : file.name.replace(/[\\/\x00-\x1f]/g, '-').slice(0, 255);
      base = clip?.start_ms || 0;
      seconds = clip?.seconds || (draft.seconds === 10 && buffer.duration >= 10 ? 10 : 5);
      start = 0;
      zoom = false;
      attachedStart = null;
      if (clip && clip.id === draft.audio?.id) attachedStart = {buffer, start};
      samplePeaks();
    } catch {
      error = clip ? 'Saved audio unavailable. Reattach it or choose another clip.'
        : 'Could not read this file. Try a WAV, MP3 or M4A song.';
    } finally {
      busy = false; update(); if (error) status(error, true);
    }
  }
  async function open() {
    if (initialized || busy) { draw(); return; }
    update();
    try {
      library = (await api('audio')).clips;
      options(); initialized = true; update();
      if (draft.audio && !buffer && !busy) {
        const clip = library.find(item => item.id === draft.audio.id);
        if (clip) await load(null, clip);
        else { panel('trim'); status('Saved audio unavailable. Detach it or add a new song.', true); }
      }
    } catch (error) { panel('trim'); status(error.message, true); }
  }
  $('choose').onclick = () => $('file').click();
  $('file').onchange = () => {
    const file = $('file').files[0];
    if (file) load(file);
    $('file').value = '';
  };
  page.ondragover = event => { event.preventDefault(); page.classList.add('dragging'); };
  page.ondragleave = () => page.classList.remove('dragging');
  page.ondrop = event => {
    event.preventDefault(); page.classList.remove('dragging');
    if (event.dataTransfer.files[0]) load(event.dataTransfer.files[0]);
  };
  $('saved').onchange = () => load(null, library.find(item => item.id === $('saved').value));
  $('source').onclick = () => { panel('source'); $('choose').focus(); };
  $('trim').onclick = () => { panel('trim'); $('source').focus(); };
  $('sync').onclick = () => { mode = 'sync'; update(); };
  $('reference').onclick = () => { mode = 'reference'; update(); };
  $('export').onclick = () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(wav());
    a.download = sourceName.replace(/\.[^.]*$/, '') + '-' + clock(base + start).replace(':', '-') + '-' + seconds + 's.wav';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  };
  $('attach').onclick = async () => {
    if (busy || !pending()) return;
    stop(); busy = true; update(); status('Saving clip…');
    let error;
    try {
      const sameRange = attachedStart?.buffer === buffer && attachedStart.start === start && seconds === draft.audio?.seconds;
      let clip = sameRange ? draft.audio : savedClip;
      if (!sameRange && (!clip || start !== 0 || seconds !== clip.seconds)) {
        clip = await api('audio', {name: sourceName, start_ms: base + start, seconds, wav: await encoded(wav())});
        library = [clip, ...library.filter(item => item.id !== clip.id)];
        options();
      }
      attachedStart = {buffer, start};
      commit({...clip, mode});
    } catch (err) { error = err.message; }
    finally { busy = false; update(); if (error) status(error, true); }
  };
  function clear() {
    stop(); buffer = savedClip = attachedStart = null; zoom = false;
    peaks = []; start = base = 0; seconds = 5;
    panel('source'); update();
  }
  $('detach').onclick = () => { commit(null); clear(); };
  $('discard').onclick = () => {
    mode = draft.audio?.mode || 'sync';
    if (draft.audio && attachedStart?.buffer === buffer) {
      start = attachedStart.start; duration(draft.audio.seconds);
    } else if (draft.audio) load(null, draft.audio);
    else clear();
  };
  return {open, stop, pending: () => busy || pending(), label, modeLabel, clock};
};
