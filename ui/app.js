const PLATFORMS = ['Fansly', 'RedGifs', 'Pornhub Shorts'];
const SWATCH = name => `p${PLATFORMS.indexOf(name) + 1 || 4}`;
const $ = id => document.getElementById(id);
const state = {folders: [], folder: localStorage.getItem('folder') || null, clips: [], status: '', selected: null,
               chosen: [], seed: 1, release: null};

// The bar along the bottom of the window: real progress for file copying the app does in the background, and a
// moving bar for any other action that takes more than a moment.
const work = {waiting: 0, slow: false, task: null, timer: null};

function showProgress() {
  const task = work.task?.active ? work.task : null;
  $('progress').hidden = !task && !work.slow;
  document.body.classList.toggle('working', !$('progress').hidden);
  const known = task && task.total > 0;
  $('progress').classList.toggle('unknown', !known);
  $('progress-bar').style.width = known ? `${Math.round(task.done / task.total * 100)}%` : '';
  $('progress-text').textContent = !task ? 'Working…' : known ? `${task.label}: ${task.done} of ${task.total} files` : `${task.label}…`;
}

async function followTask() {
  clearTimeout(work.timer);
  const was = work.task?.active;
  work.task = await fetch('/api/progress', {headers: {'X-Clip-Organizer': '1'}}).then(r => r.json()).catch(() => null);
  showProgress();
  if (work.task?.active) work.timer = setTimeout(followTask, 400);
  else if (was) {
    toast(work.task?.error || 'The upload folder is ready.', !!work.task?.error);
    if (location.hash === '#manual') run(loadManual)();
  }
}

async function api(path, body) {
  const post = body !== undefined;
  const slow = post && setTimeout(() => { work.slow = true; showProgress(); }, 400);
  if (post) work.waiting++;
  try {
    const response = await fetch(path, !post ? {headers: {'X-Clip-Organizer': '1'}} : {
      method: 'POST', headers: {'X-Clip-Organizer': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  } finally {
    if (post) {
      clearTimeout(slow);
      if (!--work.waiting) work.slow = false;
      followTask();  // the action may have started background copying
    }
  }
}

function toast(text, error = false) {
  const el = $('toast');
  el.textContent = text;
  el.classList.toggle('error', error);
  el.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.remove('show'), error ? 6000 : 3200);
}

const run = fn => async (...args) => { try { await fn(...args); } catch (e) { toast(e.message, true); } };

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v === true ? '' : v);
  }
  node.append(...children.flat().filter(c => c != null && c !== false));
  return node;
}

function thumb(fp, cls = 'thumb') {
  const img = el('img', {class: cls, src: `/thumb/${fp}.jpg`, alt: '', loading: 'lazy'});
  img.onerror = () => img.removeAttribute('src');
  return img;
}

function ago(text) {
  if (!text) return '';
  const days = Math.floor((Date.now() - new Date(text.replace(' ', 'T'))) / 86400000);
  return days <= 0 ? 'today' : days === 1 ? 'yesterday' : days < 60 ? `${days} days ago` : `${Math.round(days / 30)} months ago`;
}

const STATUS = {fresh: 'Never posted', rested: 'Rested', recent: 'Recent'};
// "likeCount" -> "Likes", "tipAmount" -> "Tip amount": readable names for whatever numbers the site sends.
const label = key => {
  const words = key.replace(/yCount$/, 'ies').replace(/Count$/, 's').replace(/([a-z])([A-Z])/g, '$1 $2').replace(/_/g, ' ').toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

/* Routing and shell */
function view() {
  const name = location.hash.slice(1) || 'library';
  for (const v of ['welcome', 'library', 'organize', 'batch', 'manual', 'backgrounds', 'activity', 'sites']) $(`view-${v}`).hidden = true;
  for (const a of document.querySelectorAll('.nav a')) {
    if (a.dataset.view === name) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  const needsFolder = !['activity', 'sites'].includes(name);
  if (needsFolder && !state.folder) {
    $('view-welcome').hidden = false;
    $('title').textContent = 'Welcome';
    $('folder-path').textContent = '';
    $('top-actions').textContent = '';
    return;
  }
  $(`view-${name}`).hidden = false;
  const folder = state.folders.find(f => f.path === state.folder);
  $('title').textContent = name === 'activity' ? 'Activity' : name === 'sites' ? 'Sites' : folder ? folder.name : '';
  $('folder-path').textContent = !needsFolder || !folder ? '' : folder.path;
  $('top-actions').replaceChildren(...(name === 'library' && folder ? [
    el('button', {class: 'ghost', onclick: run(rescan)}, 'Rescan'),
    el('button', {class: 'ghost', onclick: run(() => removeFolder(folder.path))}, 'Remove from library')] : []));
  run({library: loadLibrary, organize: loadOrganize, batch: loadBatch, manual: loadManual, backgrounds: loadBackgrounds, activity: loadActivity,
       sites: loadSites}[name])();
}

async function refreshState() {
  const data = await api('/api/state');
  state.folders = data.folders;
  if (!state.folders.some(f => f.path === state.folder)) state.folder = state.folders[0]?.path || null;
  $('version').textContent = `v${data.version}`;
  $('helper-status').classList.toggle('on', data.helper);
  $('helper-status').title = data.helper ? 'Post Helper has been in touch recently' : 'Open Post Helper in Firefox to connect';
  if (data.release) showRelease(data.release);
  showFfmpeg(data.ffmpeg);
  $('folder-list').replaceChildren(...state.folders.map(f => el('li', {}, el('button', {
    'aria-current': f.path === state.folder ? 'true' : false, title: f.path,
    onclick: () => { state.folder = f.path; localStorage.setItem('folder', f.path); state.selected = null; refreshState().then(view); }},
    el('span', {class: 'name'}, f.name), el('span', {class: 'count'}, f.count),
    el('span', {class: 'fresh'}, f.fresh ? `${f.fresh} never posted` : 'all posted at least once')))));
}

async function addFolder() {
  const result = await api('/api/folders', {});
  if (result.cancelled) return;
  state.folder = result.path;
  localStorage.setItem('folder', result.path);
  toast(`Added ${result.count} clips.`);
  await refreshState();
  location.hash = '#library';
  view();
}

async function removeFolder(path) {
  if (!confirm('Remove this folder from the library? Files stay on disk, and posting history is kept.')) return;
  await api('/api/folders/remove', {path});
  state.folder = null;
  await refreshState();
  view();
}

async function rescan() {
  const result = await api('/api/scan', {folder: state.folder});
  toast(`${result.count} clips in this folder.`);
  await refreshState();
  view();
}

/* Library */
async function loadLibrary() {
  state.clips = await api(`/api/clips?folder=${encodeURIComponent(state.folder)}`);
  renderLibrary();
  if (state.selected) showDetail(state.selected);
}

function renderLibrary() {
  const term = $('search').value.trim().toLowerCase();
  const rows = state.clips.filter(c => (!state.status || c.status === state.status) && c.name.toLowerCase().includes(term));
  const counts = Object.fromEntries(Object.keys(STATUS).map(s => [s, state.clips.filter(c => c.status === s).length]));
  $('library-summary').textContent = `${state.clips.length} clips · ${counts.fresh} never posted · ${counts.recent} recent`;
  $('clip-rows').replaceChildren(...rows.map(c => el('tr', {
    'aria-selected': c.fp === state.selected ? 'true' : 'false', tabindex: 0,
    onclick: () => showDetail(c.fp), onkeydown: e => e.key === 'Enter' && showDetail(c.fp)},
    el('td', {}, thumb(c.fp)),
    el('td', {}, el('div', {class: 'clip-name'}, c.name.split('/').pop(),
        c.teaser ? el('span', {class: 'tag teaser-tag', title: c.teaser.split('/').pop()}, '+ teaser') : null),
      c.name.includes('/') ? el('div', {class: 'muted small'}, c.name.split('/').slice(0, -1).join(' / ')) : null),
    el('td', {}, el('span', {class: `status ${c.status}`}, STATUS[c.status])),
    el('td', {}, el('div', {class: 'posted'}, Object.keys(c.posts).length ? Object.entries(c.posts).map(([p, v]) =>
      el('span', {title: `${p}: last ${v.last}`}, el('i', {class: `swatch ${SWATCH(p)}`}), `${v.count}`)) : el('span', {class: 'muted'}, '–'))),
    el('td', {class: 'num muted'}, ago(c.last) || '–'))));
  $('library-empty').hidden = rows.length > 0;
  $('library-empty').textContent = state.clips.length
    ? 'No clips match this filter.'
    : 'No clips in this folder yet. Add videos or images, then click Rescan.';
}

async function showDetail(fp) {
  state.selected = fp;
  renderLibrary();
  const d = await api(`/api/clip/${fp}`);
  const panel = $('detail');
  panel.hidden = false;
  panel.parentElement.classList.add('has-detail');
  const select = el('select', {'aria-label': 'Site'}, ...[...PLATFORMS, 'Instagram', 'TikTok', 'Reddit'].map(p => el('option', {}, p)));
  const close = () => {
    state.selected = null;
    panel.hidden = true;
    panel.parentElement.classList.remove('has-detail');
    renderLibrary();
  };
  panel.replaceChildren(...[
    el('button', {class: 'close', 'aria-label': 'Close details', onclick: close}, '✕'),
    thumb(fp, ''),
    el('div', {}, el('h2', {}, d.name), el('div', {class: 'muted'}, `${(d.size / 1048576).toFixed(1)} MB`)),
    el('div', {}, el('h3', {}, `Posted ${d.posts.length} time${d.posts.length === 1 ? '' : 's'}`),
      d.posts.length ? el('ul', {}, d.posts.map(p => el('li', {}, el('span', {}, el('i', {class: `swatch ${SWATCH(p.platform)}`}), ' ', p.platform),
        el('span', {class: 'muted'}, p.at)))) : el('p', {class: 'muted'}, 'Not posted yet.')),
    Object.keys(d.totals).length ? el('div', {}, el('h3', {}, `How it did · ${d.site_posts.length} post${d.site_posts.length === 1 ? '' : 's'}`),
      el('ul', {}, Object.entries(d.totals).map(([k, v]) => el('li', {}, el('span', {}, label(k)),
        el('span', {class: 'num'}, v.toLocaleString())))),
      el('p', {class: 'muted small'}, 'Added up across every post of this clip that Post Helper has seen.')) : null,
    d.site_posts.length ? el('div', {}, el('h3', {}, 'Its posts'), el('ul', {}, d.site_posts.map(p => el('li', {},
      p.url ? el('a', {href: p.url, target: '_blank', rel: 'noreferrer'}, `${p.platform} · ${p.created || 'post ' + p.post_id}`)
            : el('span', {}, `${p.platform} · ${p.created || p.post_id}`),
      el('span', {class: 'muted'}, Object.entries(p.counters).slice(0, 2).map(([k, v]) => `${v.toLocaleString()} ${label(k).toLowerCase()}`).join(' · ')))))) : null,
    d.planned.filter(p => !p.done).length ? el('div', {}, el('h3', {}, 'Planned'),
      el('ul', {}, d.planned.filter(p => !p.done).map(p => el('li', {}, el('span', {}, p.platform), el('span', {class: 'muted'}, p.at))))) : null,
    d.batches.length ? el('div', {}, el('h3', {}, 'In batches'), el('ul', {}, d.batches.map(b => el('li', {},
      el('button', {class: 'link', onclick: run(() => api('/api/open', {path: b.path}))}, b.path.split(/[\\/]/).pop()),
      el('span', {class: 'muted'}, ago(b.created)))))) : null,
    el('div', {}, el('h3', {}, 'Log a post'), el('div', {class: 'log-post'}, select,
      el('button', {class: 'ghost', onclick: run(async () => {
        await api('/api/posted', {fp, platform: select.value, source: 'manual'});
        toast(`Logged a ${select.value} post.`);
        await refreshState();
        await loadLibrary();
      })}, 'Log')))].filter(Boolean));
}

/* Organize */
let renameTimer;
const leftOut = {}, renamePicked = new Set();
const renameOut = () => leftOut[state.folder] ??= new Set();
function loadOrganize() {
  const folder = state.folders.find(f => f.path === state.folder);
  if (!$('prefix').value && folder?.prefix) $('prefix').value = folder.prefix;
  $('autosort').checked = !!folder?.autosort;
  previewRename();
  run(previewSort)();
  run(previewCleanup)();
}

async function previewCleanup() {
  const box = $('cleanup-preview');
  try {
    const {plan} = await api('/api/cleanup', {folder: state.folder});
    movesList(box, plan, 'No Discord IDs or teasers to tidy up.');
    $('apply-cleanup').disabled = !plan.length;
    $('apply-cleanup').textContent = plan.length ? `Clean up ${plan.length} name${plan.length === 1 ? '' : 's'}` : 'Clean up names';
  } catch (e) {
    box.replaceChildren(el('p', {}, e.message));
    $('apply-cleanup').disabled = true;
  }
}

async function applyCleanup() {
  const button = $('apply-cleanup');
  button.classList.add('busy');
  try {
    const {plan} = await api('/api/cleanup', {folder: state.folder, apply: true});
    toast(`Cleaned up ${plan.length} names.`);
    await refreshState();
    loadOrganize();
  } finally {
    button.classList.remove('busy');
  }
}

function movesList(box, plan, empty) {
  box.replaceChildren(...(plan.length ? plan.map(([a, b]) => el('div', {}, el('span', {}, a), el('span', {class: 'arrow'}, '→'),
    el('span', {class: 'new'}, b))) : [el('p', {}, empty)]));
}

async function previewSort() {
  let plan;
  try {
    ({plan} = await api('/api/sort', {folder: state.folder}));
  } catch (e) {
    $('sort-preview').replaceChildren(el('p', {class: 'note'}, e.message));
    $('apply-sort').disabled = true;
    return;
  }
  movesList($('sort-preview'), plan, 'Every clip is already in its year and month folder.');
  $('apply-sort').disabled = !plan.length;
  $('apply-sort').textContent = plan.length ? `Sort ${plan.length} file${plan.length === 1 ? '' : 's'}` : 'Sort files';
}

async function applySort() {
  const button = $('apply-sort');
  button.classList.add('busy');
  try {
    const {plan} = await api('/api/sort', {folder: state.folder, apply: true});
    toast(`Sorted ${plan.length} files into year and month folders.`);
    await refreshState();
    await previewSort();
    previewRename();
  } finally {
    button.classList.remove('busy');
  }
}

async function previewRename() {
  const prefix = $('prefix').value.trim();
  $('prefix-example').textContent = /\{(N|DATE|NAME|T)/.test(prefix)
    ? '{N} numbers the files 1, 2, 3… in alphabetical order of their current names; a teaser shares its clip’s number. ' +
      '{T} adds a T to teasers only (a teaser of a clip, or anything under 50 seconds): "SFW {N}{T}" gives SFW 12 and SFW 12T. ' +
      '{DATE} keeps the date in the name, or uses the date the file was saved.'
    : `Just a name numbers files oldest first: "${prefix || 'SFW'} 1", "${prefix || 'SFW'} 2"… Files already named that way keep their number.`;
  const box = $('rename-preview');
  if (!prefix) {
    box.replaceChildren(el('p', {}, 'Type a name to see what each file will be called.'));
    $('apply-rename').disabled = true;
    return;
  }
  try {
    const {plan, notes, excluded} = await api('/api/rename', {folder: state.folder, prefix, exclude: [...renameOut()]});
    movesList(box, plan, 'Every file already follows this name.');
    box.prepend(...notes.map(n => el('p', {class: 'note'}, n)));
    plan.forEach(([old], i) => box.querySelectorAll('div')[i].dataset.name = old);
    box.append(...leftOutRows(excluded));
    pickRename();
    $('apply-rename').disabled = !plan.length;
    $('apply-rename').textContent = plan.length ? `Rename ${plan.length} file${plan.length === 1 ? '' : 's'}` : 'Rename files';
  } catch (e) {
    box.replaceChildren(el('p', {}, e.message), ...leftOutRows([...renameOut()]));
    pickRename();
    $('apply-rename').disabled = true;
  }
}

// A teaser left out because its clip is comes back with the clip, so it can't be picked on its own.
const leftOutRows = names => names.map(name => el('div', {class: 'out', ...(renameOut().has(name) ? {'data-name': name} : {})},
  el('span', {}, name), el('span', {}), el('span', {}, renameOut().has(name) ? 'left out' : 'left out with its clip')));

async function applyRename() {
  const button = $('apply-rename');
  button.classList.add('busy');
  try {
    const {plan} = await api('/api/rename', {folder: state.folder, prefix: $('prefix').value.trim(), exclude: [...renameOut()], apply: true});
    toast(`Renamed ${plan.length} files. Their posting history came with them.`);
    await refreshState();
    previewRename();
  } finally {
    button.classList.remove('busy');
  }
}

function pickRename(row, e = {}) {
  const rows = [...$('rename-preview').querySelectorAll('[data-name]')];
  if (row) {
    const name = row.dataset.name;
    if (e.shiftKey && pickRename.last && rows.some(r => r.dataset.name === pickRename.last)) {
      const [a, b] = [rows.findIndex(r => r.dataset.name === pickRename.last), rows.indexOf(row)].sort((x, y) => x - y);
      if (!e.ctrlKey) renamePicked.clear();
      rows.slice(a, b + 1).forEach(r => renamePicked.add(r.dataset.name));
    } else if (e.ctrlKey || e.metaKey) {
      renamePicked.has(name) ? renamePicked.delete(name) : renamePicked.add(name);
      pickRename.last = name;
    } else {
      const only = renamePicked.size === 1 && renamePicked.has(name);
      renamePicked.clear();
      if (!only) renamePicked.add(name);
      pickRename.last = name;
    }
  }
  const names = new Set(rows.map(r => r.dataset.name));
  for (const name of [...renamePicked]) if (!names.has(name)) renamePicked.delete(name);
  for (const r of rows) {
    r.tabIndex = 0;
    r.setAttribute('aria-selected', String(renamePicked.has(r.dataset.name)));
  }
  const putBack = renamePicked.size && [...renamePicked].every(n => renameOut().has(n));
  const button = $('exclude-rename');
  button.hidden = !renamePicked.size;
  button.textContent = `${putBack ? 'Put back' : 'Leave out'} ${renamePicked.size} file${renamePicked.size === 1 ? '' : 's'}`;
  button.dataset.putBack = putBack ? '1' : '';
}

/* Batch */
let batchTimer;
function loadBatch() {
  $('batch-name').placeholder = new Date().toLocaleDateString('en-US', {month: 'long', year: 'numeric'});
  run(renderPlatforms)();
  previewBatch();
}

async function previewBatch() {
  const rules = $('order').value === 'rules';
  for (const id of ['recent', 'window', 'reshuffle']) $(id).disabled = !rules && !(id === 'reshuffle' && $('order').value === 'random');
  $('rules').textContent = rules
    ? 'Never-posted clips first, then the longest-rested, picked with a little variety, never anything recent.'
    : `The first ${+$('count').value || 1} clips in ${$('order').selectedOptions[0].textContent.toLowerCase()} order. Teasers go along with their clips.`;
  const result = await api('/api/batch/preview', {folder: state.folder, count: +$('count').value || 1, order: $('order').value,
    recent_days: +$('recent').value || 0, window: +$('window').value || 1, seed: state.seed});
  state.chosen = result.chosen;
  renderBatch(result.total);
}

function renderBatch(total) {
  $('batch-list').replaceChildren(...state.chosen.map((c, i) => el('li', {},
    thumb(c.fp), el('span', {class: 'clip-name'}, c.name),
    el('span', {class: `reason ${c.reason === 'never posted' ? 'fresh' : ''}`}, c.reason),
    el('button', {class: 'remove', 'aria-label': `Leave out ${c.name}`, title: 'Leave out', onclick: () => {
      state.chosen.splice(i, 1);
      renderBatch(total);
    }}, '✕'))));
  const want = +$('count').value || 0;
  $('batch-summary').textContent = state.chosen.length < want && total !== undefined
    ? `Only ${state.chosen.length} of ${want} available: the rest were used too recently.`
    : `${state.chosen.length} clips (and their teasers) will be ${$('transfer').value === 'move' ? 'moved' : 'copied'} into the folder.`;
  $('create-batch').disabled = !state.chosen.length;
  $('create-batch').textContent = `${$('transfer').value === 'move' ? 'Move' : 'Copy'} ${state.chosen.length} clips`;
}

async function createBatch() {
  const platforms = [...document.querySelectorAll('.platforms input:checked')].map(i => i.value);
  const presets = Object.fromEntries([...document.querySelectorAll('.platforms select')].map(s => [s.name, Number(s.value)]));
  const button = $('create-batch');
  button.classList.add('busy');
  try {
    const move = $('transfer').value === 'move';
    const result = await api('/api/batch', {folder: state.folder, names: state.chosen.map(c => c.name), presets,
      platforms, name: $('batch-name').value.trim(), move});
    toast(`${move ? 'Moved' : 'Copied'} ${result.copied} clips into "${result.name}"` + (platforms.length ? `, ${result.planned} posts planned for Post Helper.` : '.') +
      (result.skipped.length ? ` ${result.skipped.length} skipped by site rules.` : ''));
    await api('/api/open', {path: result.path});
    $('batch-name').value = '';
    state.seed += 1;
    await refreshState();
    previewBatch();
  } finally {
    button.classList.remove('busy');
  }
}

/* Manual uploads */
const MANUAL_SITES = [...PLATFORMS, 'Instagram', 'TikTok', 'Reddit'];
const manual = {items: [], labels: [], month: '', show: '', picked: new Set()};
const manualSite = () => $('manual-site').value;
const manualSize = () => Math.max(1, Math.min(+$('manual-size').value || 30, 500));
const baseName = name => name.split('/').pop();

// A real Windows file drag, started by the app: the page's own drag is cancelled and can't carry files out.
function dragFiles(id, part) {
  return e => {
    e.preventDefault();
    e.stopPropagation();
    run(() => api('/api/rotation/drag', {id, part}))();
  };
}

async function loadManual() {
  if (!$('manual-site').options.length) {
    $('manual-site').replaceChildren(...MANUAL_SITES.map(p => el('option', {}, p)));
    $('manual-site').value = localStorage.getItem('manual-site') || 'Instagram';
    $('manual-size').value = localStorage.getItem('manual-size') || 30;
  }
  $('manual-summary').textContent = 'Loading…';
  const data = await api(`/api/rotation?folder=${encodeURIComponent(state.folder)}&platform=${encodeURIComponent(manualSite())}&size=${manualSize()}`);
  Object.assign(manual, data);
  manual.picked = new Set([...manual.picked].filter(id => manual.items.some(i => i.id === id)));
  renderManual();
}

function renderLabels() {
  const left = 100 - manual.labels.reduce((sum, l) => sum + l.percent, 0);
  $('label-list').replaceChildren(...manual.labels.map(l => el('li', {class: l.exclude ? 'exclude' : ''},
    el('span', {class: 'tag'}, l.name),
    el('span', {}, l.exclude ? 'Never picked' : `${l.percent}% of the picks`),
    el('span', {class: 'muted'}, l.exclude ? '' : l.solo ? 'teaser not needed' : 'needs a teaser'),
    el('span', {class: 'muted'}, l.exclude ? `${l.available} kept out in this folder` : `${l.available} ready in this folder`),
    el('button', {class: 'ghost small', 'aria-label': `Remove the ${l.name} label`,
      onclick: run(async () => {
        if (!confirm(`Remove the ${l.name} label? Clips already picked stay; it stops applying from the next New rotation.`)) return;
        await api('/api/labels/remove', {id: l.id});
        await loadManual();
        toast(`Removed the ${l.name} label.`);
      })}, 'Remove label'))),
    ...(manual.labels.length ? [el('li', {class: 'muted'}, el('span'), el('span', {}, `${left}% of the picks`), el('span', {}, 'clips with no label'))] : []));
}

function renderManual() {
  renderLabels();
  const done = manual.items.filter(i => i.uploaded).length;
  const source = manual.items.at(-1)?.folder;
  $('manual-summary').textContent = `${manual.month}${source ? ` · from ${source.split(/[\\/]/).pop()}` : ''}` +
    ` · ${done} of ${manual.items.length} entries uploaded`;
  const rows = manual.items.filter(i => !manual.show || (manual.show === 'uploaded') === !!i.uploaded)
    .sort((a, b) => !!a.uploaded - !!b.uploaded || (a.number || 0) - (b.number || 0));  // queued in upload-folder order, uploaded last
  $('manual-list').replaceChildren(...rows.map(i => {
    const name = baseName(i.name);
    const month = i.uploaded && new Date(i.uploaded.replace(' ', 'T')).toLocaleDateString('en-US', {month: 'long', year: 'numeric'});
    return el('li', {class: i.uploaded ? 'done' : '', draggable: 'true', title: 'Drag onto a site to add the clip and its teaser',
        ondragstart: dragFiles(i.id)},
      el('input', {type: 'checkbox', 'aria-label': `Select ${name}`, checked: manual.picked.has(i.id),
        onchange: e => { e.target.checked ? manual.picked.add(i.id) : manual.picked.delete(i.id); manualFooter(); }}),
      thumb(i.fp),
      el('div', {},
        el('div', {class: 'clip-name part', draggable: 'true', title: 'Drag just the clip', ondragstart: dragFiles(i.id, 'clip')}, name),
        i.teaser ? el('div', {class: 'small part', draggable: 'true', title: 'Drag just the teaser', ondragstart: dragFiles(i.id, 'teaser')},
                      baseName(i.teaser))
                 : el('div', {class: `small ${i.label ? 'muted' : 'failed'}`}, 'No teaser'),
        i.uploaded ? el('div', {class: 'tags'}, el('span', {class: 'tag'}, manualSite()), el('span', {class: 'tag'}, month))
          : el('div', {class: 'muted small'}, i.label ? el('span', {class: 'tag'}, i.label) : null, i.missing ? ' File missing'
              : ` Queued · in the upload folder as ${i.number}${i.teaser ? ` and ${i.number}T` : ''}`)),
      el('button', {class: 'ghost small', onclick: run(() => api('/api/rotation/reveal', {id: i.id}))}, 'Show files'),
      i.uploaded
        ? el('button', {class: 'ghost small', onclick: run(() => unmarkUploaded([i.id]))}, 'Unmark')
        : el('button', {class: 'ghost small', onclick: run(() => markUploaded([i.id]))}, 'Uploaded'));
  }));
  $('manual-empty').hidden = manual.items.length > 0;
  $('manual-empty').textContent = !manual.files ? 'No clips found in this folder yet. Click Rescan, or check the folder in the sidebar.'
    : !manual.videos ? `None of the ${manual.files} files in this folder are videos (.mp4, .mov, .mkv, .webm, .m4v, .avi).`
    : !manual.paired ? `This folder has ${manual.videos} videos, but none has a teaser beside it, and only clips with a teaser are picked.`
    : `All ${manual.paired} clips with a teaser in this folder have already been uploaded to ${manualSite()}, so there's nothing new to pick. ` +
      'Add new clips, or use Grab any files to allow repeats.';
  $('manual-folder').disabled = !manual.items.length;
  manualFooter();
}

// The rows the filter shows; Select all and the tick boxes only ever cover these.
const manualShown = () => manual.items.filter(i => !manual.show || (manual.show === 'uploaded') === !!i.uploaded);
const manualPicked = uploaded => manual.items.filter(i => manual.picked.has(i.id) && !!i.uploaded === uploaded).map(i => i.id);

function manualFooter() {
  const shown = manualShown(), queued = manualPicked(false).length, uploaded = manualPicked(true).length;
  $('manual-all').checked = shown.length > 0 && shown.every(i => manual.picked.has(i.id));
  $('manual-all').disabled = !shown.length;
  $('manual-all-label').textContent = manual.show === 'uploaded' ? 'Select all uploaded' : manual.show === 'queued' ? 'Select all queued' : 'Select all';
  $('manual-mark').disabled = !queued;
  $('manual-mark').textContent = queued ? `Mark ${queued} uploaded` : 'Mark uploaded';
  $('manual-unmark').hidden = !uploaded;
  $('manual-unmark').textContent = `Unmark ${uploaded}`;
}

async function unmarkUploaded(ids) {
  if (ids.length > 1 && !confirm(`Unmark ${ids.length} entries? They go back to queued and count as not uploaded to ${manualSite()}.`)) return;
  await api('/api/rotation/undo', {ids});
  ids.forEach(id => manual.picked.delete(id));
  toast(`${ids.length === 1 ? 'Unmarked: it is' : `Unmarked ${ids.length} entries: they are`} queued again.`);
  await loadManual();
}

async function markUploaded(ids) {
  await api('/api/rotation/uploaded', {ids});
  ids.forEach(id => manual.picked.delete(id));
  toast(`${ids.length === 1 ? 'Logged' : `Logged ${ids.length} clips`} as uploaded to ${manualSite()}.`);
  await loadManual();
}

async function refreshRotation(force = false) {
  const queued = manual.items.filter(i => !i.uploaded).length;
  const from = state.folders.find(f => f.path === state.folder)?.name || 'this folder';
  if (queued && !confirm(`Replace the ${queued} clip${queued === 1 ? '' : 's'} not uploaded yet with ${manualSize()} new random ones from ${from} for ${manualSite()}? ` +
               'Uploaded clips stay logged.')) return;
  localStorage.setItem('manual-size', manualSize());
  await api('/api/rotation/refresh', {folder: state.folder, platform: manualSite(), force, size: manualSize()});
  manual.picked.clear();
  await loadManual();
  const got = manual.items.filter(i => !i.uploaded).length;
  if (got < manualSize() && !force) toast(`Picked ${got}: that's every clip in ${from} that has a teaser and hasn't been uploaded to ${manualSite()} yet.`);
}

/* Backgrounds */
const bg = {images: [], job: {status: 'idle', items: []}, ready: {}, sizes: {}, picked: new Set(), timer: null};
const BG_HINTS = {general: 'Standard is the steadiest at telling the subject from the scenery.',
  people: 'People keeps only the person, and drops props and things they hold or wear that stick out.',
  soft: 'Soft edges keeps the finest hair and fur, but leaves in scenery more often.'};
const bgModel = () => $('bg-model').value;
const bgReady = () => !!bg.ready[bgModel()];
const bgBusy = () => ['running', 'downloading'].includes(bg.job.status);

async function loadBackgrounds() {
  clearTimeout(bg.timer);
  $('bg-model').value = localStorage.getItem('bg-model') || 'general';
  const was = bg.job.status;
  Object.assign(bg, await api(`/api/backgrounds?folder=${encodeURIComponent(state.folder)}`));
  bg.picked = new Set([...bg.picked].filter(fp => bg.images.some(i => i.fp === fp)));
  renderBackgrounds();
  if (was === 'running' && bg.job.status === 'done') toast('Backgrounds removed.');
  if (bgBusy() && location.hash === '#backgrounds') bg.timer = setTimeout(run(loadBackgrounds), 1000);
}

function renderBackgrounds() {
  const job = bg.job, working = Object.fromEntries(job.items.map(i => [i.file, i]));
  const next = job.status === 'running' && job.items.find(i => i.status === 'queued');
  $('bg-setup').hidden = bgReady();
  $('bg-model').disabled = bgBusy();
  $('bg-uninstall').hidden = !bg.sizes[bgModel()] || bgBusy();
  $('bg-uninstall').textContent = `Delete this download (${Math.round((bg.sizes[bgModel()] || 0) / 1e6)} MB)`;
  $('bg-model-hint').textContent = BG_HINTS[bgModel()];
  $('bg-download').disabled = job.status === 'downloading';
  $('bg-download').textContent = job.status === 'downloading' ? `Downloading ${Math.round(job.progress * 100)}%` : 'Download';
  const done = bg.images.filter(i => i.done).length;
  $('bg-status').textContent = job.status === 'running'
    ? `${job.items.filter(i => i.status !== 'queued').length} of ${job.items.length} done` +
      (job.gpu === false ? ' · on the processor, which is slow (the graphics card ran out of memory)' : job.gpu ? ' · on the graphics card' : ' · starting')
    : job.status === 'error' ? job.message : `${bg.images.length} images · ${done} with the background removed`;
  $('bg-status').classList.toggle('error', job.status === 'error');
  $('bg-list').replaceChildren(...bg.images.map(i => {
    const item = working[i.path], name = i.name.split('/').pop();
    const status = item?.status === 'error' ? `Failed: ${item.error}` : item === next ? 'Working…'
      : item?.status === 'queued' && job.status === 'running' ? 'Queued'
      : item?.redone ? 'Background removed (the graphics card gave a blank result, so this one was redone on the processor)'
      : i.done ? 'Background removed' : 'Not done';
    return el('li', {},
      el('input', {type: 'checkbox', 'aria-label': `Select ${name}`, checked: bg.picked.has(i.fp), disabled: bgBusy(),
        onchange: e => { e.target.checked ? bg.picked.add(i.fp) : bg.picked.delete(i.fp); bgFooter(); }}),
      thumb(i.fp),
      el('div', {}, el('div', {class: 'clip-name'}, name),
        el('div', {class: `small ${item?.status === 'error' ? 'failed' : i.done ? 'reason fresh' : 'muted'}`}, status)),
      i.done ? el('button', {class: 'ghost small', onclick: run(() => api('/api/backgrounds/open', {folder: state.folder, fp: i.fp}))}, 'Show cutout') : el('span'),
      el('span'));
  }));
  $('bg-empty').hidden = bg.images.length > 0;
  bgFooter();
}

function bgFooter() {
  const todo = bg.picked.size || bg.images.filter(i => !i.done).length;
  $('bg-all').checked = bg.images.length > 0 && bg.picked.size === bg.images.length;
  $('bg-all').disabled = !bg.images.length || bgBusy();
  $('bg-cancel').hidden = bg.job.status !== 'running';
  $('bg-start').disabled = !bgReady() || bgBusy() || !todo;
  $('bg-start').textContent = bg.picked.size ? `Remove ${todo} background${todo === 1 ? '' : 's'}`
    : todo ? `Remove ${todo} remaining` : 'Remove backgrounds';
}

/* Activity */
async function loadActivity() {
  const data = await api('/api/activity');
  const used = PLATFORMS.concat(Object.keys(Object.assign({}, ...data.weeks.map(w => w.platforms))).filter(p => !PLATFORMS.includes(p)));
  const series = used.filter(p => data.weeks.some(w => w.platforms[p]));
  $('legend').replaceChildren(...series.map(p => el('span', {}, el('i', {class: `swatch ${SWATCH(p)}`}), p)));
  drawChart(data.weeks, series);
  $('chart-table').replaceChildren(el('tr', {}, el('th', {}, 'Week of'), ...series.map(p => el('th', {class: 'num'}, p))),
    ...data.weeks.map(w => el('tr', {}, el('td', {}, w.week), ...series.map(p => el('td', {class: 'num'}, w.platforms[p] || 0)))));
  $('recent-rows').replaceChildren(...data.recent.map(r => el('tr', {}, el('td', {}, r.at),
    el('td', {}, el('span', {class: 'posted'}, el('span', {}, el('i', {class: `swatch ${SWATCH(r.platform)}`}), r.platform))),
    el('td', {}, r.name || 'Unknown clip'), el('td', {class: 'muted'}, r.source === 'post-helper' ? 'Post Helper' : 'You'))));
  $('activity-empty').hidden = data.recent.length > 0;
  const keys = [...new Set(data.watched.flatMap(p => Object.keys(p.counters)))].slice(0, 6);
  $('watched').hidden = !data.watched.length;
  $('watched-table').replaceChildren(
    el('tr', {}, el('th', {}, 'Posted'), el('th', {}, 'Clip'), ...keys.map(k => el('th', {class: 'num'}, label(k))),
      el('th', {class: 'num'}, 'Checked')),
    ...data.watched.map(p => el('tr', {}, el('td', {}, p.url
        ? el('a', {href: p.url, target: '_blank', rel: 'noreferrer'}, p.created || 'Open post') : p.created || '–'),
      el('td', {}, p.name ? p.name.split('/').pop() : el('span', {class: 'muted'}, 'Not from Post Helper')),
      ...keys.map(k => el('td', {class: 'num'}, k in p.counters ? p.counters[k].toLocaleString() : '–')),
      el('td', {class: 'num muted'}, ago(p.updated)))));
}

function drawChart(weeks, series) {
  const W = 760, H = 220, left = 28, bottom = 22, top = 8;
  const totals = weeks.map(w => series.reduce((n, p) => n + (w.platforms[p] || 0), 0));
  const max = Math.max(4, ...totals);
  const step = Math.ceil(max / 4);
  const y = v => H - bottom - (H - bottom - top) * v / (step * 4);
  const slot = (W - left) / weeks.length, bar = Math.min(34, slot * 0.6);
  let svg = '';
  for (let i = 0; i <= 4; i++) svg += `<line x1="${left}" x2="${W}" y1="${y(i * step)}" y2="${y(i * step)}" stroke="var(--line-soft)"/>
    <text x="${left - 8}" y="${y(i * step) + 4}" text-anchor="end">${i * step}</text>`;
  weeks.forEach((w, i) => {
    const x = left + slot * i + (slot - bar) / 2;
    let base = 0;
    series.forEach(p => {
      const v = w.platforms[p] || 0;
      if (!v) return;
      const y0 = y(base), y1 = y(base + v);
      // 2px surface gap between stacked segments; rounded top on the last one.
      svg += `<rect class="bar" data-tip="${p}: ${v} · week of ${w.week}" x="${x}" y="${y1}" width="${bar}" height="${Math.max(0, y0 - y1 - 2)}"
        rx="${base + v === totals[i] ? 4 : 0}" fill="var(--${SWATCH(p)})"/>`;
      base += v;
    });
    if (i % 2 === 0) svg += `<text x="${x + bar / 2}" y="${H - 6}" text-anchor="middle">${new Date(w.week).toLocaleDateString(undefined, {month: 'short', day: 'numeric'})}</text>`;
  });
  const chart = $('chart');
  chart.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${svg}</svg>`;
  chart.setAttribute('aria-label', `Posts per week for the last 12 weeks: ${totals.join(', ')}`);
}

function showFfmpeg(status) {
  $('ffmpeg-banner').hidden = status === 'ready';
  $('get-ffmpeg').hidden = status === 'downloading';
  $('ffmpeg-text').textContent = {
    downloading: 'Downloading FFmpeg… thumbnails appear when it finishes.',
    error: 'FFmpeg could not be downloaded. Check the internet connection and try again.',
  }[status] || 'Thumbnails and site length checks need FFmpeg, a free video tool (about 90 MB, downloaded once and checksum-verified).';
  if (status === 'downloading') setTimeout(run(refreshState), 3000);
}

/* Sites: named presets per site (tags, categories, captions, times...), chosen per batch and in Post Helper. */
const FIELD_ORDER = ['tags', 'categories', 'niches', 'audience', 'who', 'shorties', 'private', 'caption', 'times', 'clip',
                     'max_seconds', 'max_mb', 'vertical', 'nsfw', 'keep_audio', 'price', 'min_tags', 'min_categories',
                     'subreddit', 'flair', 'url'];
const LISTS = ['tags', 'categories', 'niches'];  // edited as chips
const HIDDEN = ['enabled', 'preset'];
const FIELD_HELP = {
  tags: 'Type a tag and press Enter. Suggestions are tags this site has shown on its own upload page.',
  categories: "Pornhub needs 2 to 8, from its own category list.",
  niches: 'As named on RedGifs.', audience: 'Straight, Gay, Lesbian, Trans, Bisexual or Animated.',
  who: '"Performer(s)" or "Solo/Animation" (Pornhub), or leave empty.',
  shorties: 'Turns on Pornhub\'s "Publish to Shorties Only" switch for each video.',
  caption: 'Uses {name} (the clip name) and {tags}.', times: 'Daily posting times, e.g. 12:00, 20:00.',
  clip: 'teaser, full or any.', max_seconds: '0 means no limit.', max_mb: '0 means no limit.', price: '0 means free.',
  url: 'The page "Open site" goes to.',
};
const FIELD_NAME = {who: 'Who is in it', max_seconds: 'Longest clip (seconds)', max_mb: 'Largest file (MB)', nsfw: 'NSFW',
                    keep_audio: 'Keep audio', shorties: 'Publish to Shorties only', min_tags: 'Fewest tags',
                    min_categories: 'Fewest categories', url: 'Upload page'};
let presetData = null, presetId = null;
const splitList = text => String(text || '').split(',').map(t => t.trim().replace(/^#/, '')).filter(Boolean);

async function loadPresets() {
  presetData = await api('/api/presets');
  return presetData;
}

async function loadSites() {
  await loadPresets();
  if (!presetData.presets.some(p => p.id === presetId)) presetId = presetData.presets[0].id;
  renderSites();
}

function renderSites() {
  const current = presetData.presets.find(p => p.id === presetId);
  $('preset-list').replaceChildren(...presetData.sites.map(site => el('div', {class: 'preset-group'},
    el('div', {class: 'preset-site'}, el('i', {class: `swatch ${SWATCH(site)}`}), site,
      presetData.helper.includes(site) ? null : el('span', {class: 'muted small'}, ' manual')),
    ...presetData.presets.filter(p => p.platform === site).map(p => el('button', {
      class: 'preset-item', 'aria-current': p.id === presetId ? 'true' : false,
      onclick: () => { presetId = p.id; renderSites(); }}, p.name)),
    el('button', {class: 'link small add-preset', onclick: run(() => newPreset(site))}, '+ New preset'))));
  $('preset-site').textContent = `${current.platform} preset name`;
  $('preset-name').value = current.name;
  $('site-note').textContent = presetData.helper.includes(current.platform)
    ? 'Post Helper fills these into the site\'s form, and batches use the times and limits.'
    : "This site's terms don't allow automation: presets here only shape planning and exported captions.";
  const known = presetData.tags[current.platform] || {};
  const values = current.settings;
  const keys = FIELD_ORDER.filter(k => k in values)
    .concat(Object.keys(values).filter(k => !FIELD_ORDER.includes(k) && !HIDDEN.includes(k)));
  $('site-form').replaceChildren(...keys.map(key => field(key, values[key], known[key] || [], current.platform)));
}

function field(key, value, known, site) {
  const title = FIELD_NAME[key] || label(key);
  const help = FIELD_HELP[key] ? el('small', {class: 'muted'}, FIELD_HELP[key]) : null;
  if (typeof value === 'boolean') {
    return el('label', {class: 'field check'}, el('input', {type: 'checkbox', name: key, checked: value}), el('span', {}, title), help);
  }
  if (LISTS.includes(key)) return chips(key, title, value, known, site, help);
  return el('label', {class: 'field'}, el('span', {}, title),
    el('input', {name: key, type: typeof value === 'number' ? 'number' : 'text', step: 'any', value: String(value)}), help);
}

// Tag-style list: each entry a chip; entries the site has never suggested are flagged before you post.
function chips(key, title, value, known, site, help) {
  const items = splitList(value);
  const lower = new Set(known.map(k => k.toLowerCase()));
  const listId = `known-${key}`;
  const box = el('div', {class: 'chips', 'data-name': key});
  const input = el('input', {list: listId, placeholder: items.length ? '' : `Add ${key}`, 'aria-label': `Add ${key}`});
  const draw = () => {
    box.replaceChildren(...items.map((item, i) => el('span', {
      class: `chip${known.length && !lower.has(item.toLowerCase()) ? ' unknown' : ''}`,
      title: known.length && !lower.has(item.toLowerCase()) ? `${site} hasn't suggested this yet. Check the spelling.` : ''},
      item, el('button', {type: 'button', 'aria-label': `Remove ${item}`, onclick: () => { items.splice(i, 1); draw(); }}, '✕'))), input);
    box.dataset.value = items.join(', ');
  };
  const add = () => {
    for (const item of splitList(input.value)) if (!items.some(x => x.toLowerCase() === item.toLowerCase())) items.push(item);
    input.value = '';
    draw();
    input.focus();
  };
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add(); }
    if (e.key === 'Backspace' && !input.value && items.length) { items.pop(); draw(); input.focus(); }
  });
  input.addEventListener('change', () => { if (known.includes(input.value)) add(); });  // picked from suggestions
  input.addEventListener('blur', () => { if (input.value.trim()) add(); });
  draw();
  const count = known.length ? el('small', {class: 'muted'}, `${known.length} names learned from ${site}.`) : null;
  return el('div', {class: 'field wide'}, el('span', {}, title), box,
    el('datalist', {id: listId}, ...known.map(k => el('option', {value: k}))), help, count);
}

function formValues() {
  const values = {};
  for (const input of $('site-form').querySelectorAll('input[name]')) {
    values[input.name] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value;
  }
  for (const box of $('site-form').querySelectorAll('.chips')) values[box.dataset.name] = box.dataset.value;
  return values;
}

async function saveSite() {
  const current = presetData.presets.find(p => p.id === presetId);
  const saved = await api('/api/presets', {id: presetId, platform: current.platform, name: $('preset-name').value, values: formValues()});
  toast(`Saved "${saved.name}" for ${saved.platform}.`);
  await loadSites();
}

async function newPreset(site, from) {
  const base = from || presetData.presets.find(p => p.platform === site);
  let name = from ? `${from.name} copy` : 'New preset', n = 1;
  while (presetData.presets.some(p => p.platform === site && p.name === name)) name = `${from ? from.name + ' copy' : 'New preset'} ${++n}`;
  const saved = await api('/api/presets', {platform: site, name, values: from ? formValues() : base.settings});
  presetId = saved.id;
  await loadSites();
  $('preset-name').select();
}

async function deletePreset() {
  const current = presetData.presets.find(p => p.id === presetId);
  if (!confirm(`Delete the "${current.name}" preset for ${current.platform}?`)) return;
  await api('/api/presets/delete', {id: presetId});
  presetId = null;
  await loadSites();
}

// Batch view: tick sites to plan, each with its preset.
async function renderPlatforms() {
  const data = await loadPresets();
  const fieldset = $('platforms');
  const ticked = new Set([...fieldset.querySelectorAll('input:checked')].map(i => i.value));
  const chosen = Object.fromEntries([...fieldset.querySelectorAll('select')].map(s => [s.name, s.value]));
  fieldset.replaceChildren(fieldset.querySelector('legend') || el('legend', {}, 'Also plan posts for Post Helper'),
    ...data.helper.map(site => el('div', {class: 'platform-choice'},
      el('label', {}, el('input', {type: 'checkbox', value: site, checked: ticked.has(site)}),
        el('i', {class: `swatch ${SWATCH(site)}`}), site),
      el('select', {name: site, 'aria-label': `${site} preset`},
        ...data.presets.filter(p => p.platform === site).map(p => el('option', {value: p.id, selected: String(p.id) === chosen[site]}, p.name))))));
}

/* Updates */
function showRelease(release) {
  const box = $('update');
  if (release.available) {
    box.replaceChildren(el('span', {}, `v${release.version} available`), el('button', {class: 'link', onclick: run(installUpdate)}, 'Install'));
  }
}

async function checkUpdate() {
  $('check-update').textContent = 'Checking…';
  try {
    const release = await api('/api/update', {});
    if (!release.available) $('check-update').textContent = 'Up to date';
    showRelease(release);
  } catch (e) {
    $('check-update').textContent = 'Check for updates';
    throw e;
  }
}

async function installUpdate() {
  if (!confirm('Install the update now? Ducky’s Clip Organizer restarts and this page reloads.')) return;
  await api('/api/update', {install: true});
  toast('Installing the update…');
  setTimeout(() => location.reload(), 4000);
}

/* Wiring */
$('add-folder').onclick = run(addFolder);
$('welcome-add').onclick = run(addFolder);
$('folder-path').onclick = run(() => api('/api/open', {path: state.folder}));
$('check-update').onclick = run(checkUpdate);
$('get-ffmpeg').onclick = run(async () => showFfmpeg((await api('/api/ffmpeg', {})).ffmpeg));
$('search').oninput = renderLibrary;
for (const b of document.querySelectorAll('#status-filter button')) b.onclick = () => {
  state.status = b.dataset.status;
  for (const o of document.querySelectorAll('#status-filter button')) o.setAttribute('aria-checked', String(o === b));
  renderLibrary();
};
$('prefix').oninput = () => { clearTimeout(renameTimer); renameTimer = setTimeout(previewRename, 200); };
for (const b of document.querySelectorAll('.token')) b.onclick = () => {
  const input = $('prefix');
  const at = input.selectionStart ?? input.value.length;
  const before = input.value.slice(0, at), after = input.value.slice(input.selectionEnd ?? at);
  const pad = before && !before.endsWith(' ') && !(b.dataset.token === '{T}' && /\{N(:\d+)?\}$/.test(before)) ? ' ' : '';
  input.value = before + pad + b.dataset.token + after;
  input.focus();
  input.setSelectionRange(before.length + pad.length + b.dataset.token.length, before.length + pad.length + b.dataset.token.length);
  previewRename();
};
$('apply-rename').onclick = run(applyRename);
$('rename-preview').onclick = e => { const row = e.target.closest('[data-name]'); if (row) { e.preventDefault(); pickRename(row, e); } };
$('rename-preview').onkeydown = e => {
  if ((e.key === ' ' || e.key === 'Enter') && e.target.dataset.name) { e.preventDefault(); pickRename(e.target, e); }
};
$('rename-preview').onmousedown = e => { if (e.shiftKey) e.preventDefault(); };
$('exclude-rename').onclick = () => {
  for (const name of renamePicked) $('exclude-rename').dataset.putBack ? renameOut().delete(name) : renameOut().add(name);
  renamePicked.clear();
  previewRename();
};
$('apply-sort').onclick = run(applySort);
$('save-site').onclick = run(saveSite);
$('site-form').onsubmit = e => { e.preventDefault(); run(saveSite)(); };
$('duplicate-preset').onclick = run(() => newPreset(presetData.presets.find(p => p.id === presetId).platform,
                                                     presetData.presets.find(p => p.id === presetId)));
$('delete-preset').onclick = run(deletePreset);
$('autosort').onchange = run(async () => {
  const on = $('autosort').checked;
  await api('/api/sort', {folder: state.folder, autosort: on});
  toast(on ? 'New clips in this folder will be sorted automatically.' : 'Automatic sorting is off for this folder.');
  await refreshState();
});
for (const id of ['count', 'recent', 'window']) $(id).oninput = () => { clearTimeout(batchTimer); batchTimer = setTimeout(run(previewBatch), 250); };
$('reshuffle').onclick = run(() => { state.seed += 1; return previewBatch(); });
$('order').onchange = run(previewBatch);
$('transfer').onchange = () => renderBatch();
$('apply-cleanup').onclick = run(applyCleanup);
$('create-batch').onclick = run(createBatch);
$('manual-site').onchange = run(() => { localStorage.setItem('manual-site', manualSite()); manual.picked.clear(); return loadManual(); });
for (const b of document.querySelectorAll('#manual-filter button')) b.onclick = () => {
  manual.show = b.dataset.show;
  manual.picked.clear();  // ticks on rows the filter now hides would be acted on unseen
  for (const o of document.querySelectorAll('#manual-filter button')) o.setAttribute('aria-checked', String(o === b));
  renderManual();
};
$('manual-all').onchange = () => {
  manual.picked = new Set($('manual-all').checked ? manualShown().map(i => i.id) : []);
  renderManual();
};
$('manual-mark').onclick = run(() => markUploaded(manualPicked(false)));
$('manual-unmark').onclick = run(() => unmarkUploaded(manualPicked(true)));
// Files dropped back on the app (a drag that ends here) must not make the window open them.
for (const type of ['dragover', 'drop']) window.addEventListener(type, e => e.preventDefault());
$('label-form').onsubmit = run(async e => {
  e.preventDefault();
  await api('/api/labels', {name: $('label-name').value, percent: $('label-percent').value, solo: $('label-solo').checked,
                            exclude: $('label-kind').value === 'exclude'});
  $('label-name').value = '';
  $('label-solo').checked = false;
  await loadManual();
  toast('Label saved. It applies from the next New rotation.');
});
$('label-kind').onchange = () => {
  const exclude = $('label-kind').value === 'exclude';
  $('label-percent-field').hidden = exclude;
  $('label-solo-field').hidden = exclude;
};
$('manual-refresh').onclick = run(() => refreshRotation());
$('manual-force').onclick = run(() => refreshRotation(true));
$('bg-download').onclick = run(async () => { await api('/api/backgrounds/setup', {model: bgModel()}); await loadBackgrounds(); });
$('bg-uninstall').onclick = run(async () => {
  const name = $('bg-model').selectedOptions[0].textContent;
  if (!confirm(`Delete the ${name} download to free ${Math.round(bg.sizes[bgModel()] / 1e6)} MB? Your cutouts stay, and it can be downloaded again.`)) return;
  await api('/api/backgrounds/uninstall', {model: bgModel()});
  await loadBackgrounds();
});
$('bg-model').onchange = () => { localStorage.setItem('bg-model', bgModel()); renderBackgrounds(); };
$('bg-start').onclick = run(async () => {
  await api('/api/backgrounds/start', {folder: state.folder, fps: [...bg.picked], model: bgModel()});
  bg.picked.clear();
  await loadBackgrounds();
});
$('bg-cancel').onclick = run(async () => { await api('/api/backgrounds/cancel', {}); await loadBackgrounds(); });
$('bg-open').onclick = run(() => api('/api/backgrounds/open', {folder: state.folder}));
$('bg-all').onchange = () => {
  bg.picked = new Set($('bg-all').checked ? bg.images.map(i => i.fp) : []);
  renderBackgrounds();
};
$('manual-folder').onclick = run(() => api('/api/rotation/folder', {platform: manualSite()}));
followTask();  // pick up copying that was already running when the window opened
$('chart').addEventListener('mousemove', e => {
  const tip = $('tooltip');
  const text = e.target.dataset?.tip;
  tip.hidden = !text;
  if (text) Object.assign(tip.style, {left: `${e.clientX + 12}px`, top: `${e.clientY - 30}px`}), tip.textContent = text;
});
$('chart').addEventListener('mouseleave', () => { $('tooltip').hidden = true; });
window.addEventListener('hashchange', run(view));
setInterval(run(refreshState), 30000);
run(async () => { await refreshState(); view(); })();
