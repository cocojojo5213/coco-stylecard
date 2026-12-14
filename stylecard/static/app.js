// StyleCard web UI. All analysis happens in the Python server; this file only displays and edits.
const $ = (id) => document.getElementById(id);
const HISTORY_KEY = 'stylecard.history.v1';
const HISTORY_MAX = 30;
const SAMPLE_MAX = 1536;
const PROVIDER_LABELS = { openai: 'OpenAI 兼容', anthropic: 'Anthropic', gemini: 'Gemini' };
const SOURCE_BADGES = {
  auto: ['像素实测', ''],
  model: ['模型挑选 · 像素校验', 'model'],
  edited: ['已手动调整', 'edited'],
};
const CARD_FIELDS = ['name', 'category', 'subcategory', 'prefix', 'prefixEn', 'descriptor', 'suitableFor', 'variation'];

const state = {
  settings: null,
  id: null,
  fileName: '',
  previewUrl: '',
  sample: null,
  candidates: [],
  stats: null,
  labels: null,
  palette: [],
  source: 'auto',
  card: null,
  model: '',
  lang: 'zh',
  busy: null,
  historyId: null,
};

// ---------- helpers ----------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key === 'style') Object.assign(node.style, value);
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

let toastTimer;
function toast(message) {
  const t = $('toast');
  t.textContent = message;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2200);
}

function setStatus(text = '', kind = '') {
  const s = $('status');
  s.textContent = text;
  s.className = `status ${kind}`;
}

async function api(path, { method = 'GET', json, body, headers = {}, signal } = {}) {
  const init = { method, headers: { ...headers }, signal };
  if (json !== undefined) {
    init.body = JSON.stringify(json);
    init.headers['content-type'] = 'application/json';
  } else if (body !== undefined) {
    init.body = body;
  }
  const res = await fetch(path, init);
  const type = res.headers.get('content-type') || '';
  if (!res.ok) {
    const data = type.includes('json') ? await res.json().catch(() => ({})) : {};
    throw new Error(data.error || `请求失败（${res.status}）`);
  }
  return type.includes('json') ? res.json() : res.blob();
}

async function copy(text, label = '已复制') {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = el('textarea', { style: { position: 'fixed', opacity: '0' } });
    area.value = text;
    document.body.append(area);
    area.select();
    document.execCommand('copy');
    area.remove();
  }
  toast(label);
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  el('a', { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const pct = (v) => (v >= 0.1 ? `${Math.round(v * 100)}%` : v >= 0.001 ? `${(v * 100).toFixed(1)}%` : '');
const safeName = (s) => (s || 'stylecard').replace(/[\\/:*?"<>|\s]+/g, '-').slice(0, 60);

function lightness(hex) {
  const n = parseInt(hex.slice(1), 16);
  const lin = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

function isLocalUrl(url) {
  return /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(\/|$)/i.test(url || '');
}

function modelReady() {
  const s = state.settings;
  return Boolean(s?.model && (s.hasKey || isLocalUrl(s.baseUrl)));
}

// ---------- prompt & exports (plain formatting) ----------
function paletteLine(palette, lang) {
  if (!palette.length) return '';
  if (lang === 'en') {
    return 'Color palette: ' + palette.map((p) => (/^[\x20-\x7e]+$/.test(p.role) ? `${p.role} ${p.hex}` : p.hex)).join(', ');
  }
  return '色卡：' + palette.map((p) => `${p.role} ${p.hex}`).join('、');
}

function promptText(lang = state.lang) {
  const prefix = lang === 'en' ? state.card?.prefixEn || state.card?.prefix : state.card?.prefix;
  return [prefix, paletteLine(state.palette, lang)].filter(Boolean).join('\n');
}

function cardDocument() {
  const doc = {};
  if (state.card) {
    for (const key of ['name', 'category', 'subcategory', 'descriptor', 'suitableFor', 'variation', 'prefix']) {
      if (state.card[key]) doc[key] = state.card[key];
    }
    if (state.card.prefixEn) doc.prefix_en = state.card.prefixEn;
  }
  doc.palette = state.palette.map(({ role, hex, share }) => ({ role, hex, share }));
  return doc;
}

function cssVariables() {
  const body = state.palette.map((p, i) => `  --color-${i + 1}: ${p.hex}; /* ${p.role.replace(/\*\//g, '')} */`).join('\n');
  return `:root {\n${body}\n}`;
}

// ---------- rendering ----------
function renderAll() {
  const has = Boolean(state.id);
  $('emptyResult').hidden = has;
  $('resultBody').hidden = !has;
  if (!has) return;
  renderPalette();
  renderCandidates();
  renderStats();
  renderCard();
  renderPrompt();
}

function renderPalette() {
  const [text, kind] = SOURCE_BADGES[state.source];
  const badge = $('paletteSource');
  badge.textContent = text;
  badge.className = `badge ${kind}`;
  const list = $('palette');
  list.replaceChildren(
    ...state.palette.map((p, index) => {
      const dark = lightness(p.hex) > 0.45;
      const picker = el('input', {
        type: 'color',
        value: p.hex.toLowerCase(),
        'aria-label': `修改 ${p.role} 的颜色`,
        onchange: (e) => recolor(index, e.target.value.toUpperCase()),
      });
      return el(
        'li',
        { class: 'swatch' },
        el(
          'button',
          {
            class: 'sw-color',
            type: 'button',
            title: `点击复制 ${p.hex}`,
            style: { background: p.hex, color: dark ? 'rgba(0,0,0,.65)' : 'rgba(255,255,255,.9)' },
            onclick: () => copy(p.hex, `已复制 ${p.hex}`),
          },
          el('span', { class: 'sw-share' }, pct(p.share || 0)),
        ),
        el(
          'div',
          { class: 'sw-tools' },
          el('label', { class: 'sw-tool', title: '修改颜色' }, '✎', picker),
          el('button', { class: 'sw-tool', type: 'button', title: '移除', onclick: () => removeColor(index) }, '×'),
        ),
        el('input', {
          class: 'sw-role',
          value: p.role,
          maxlength: 20,
          'aria-label': '颜色用途',
          oninput: (e) => {
            p.role = e.target.value.trim() || '颜色';
            markEdited(false);
          },
        }),
        el('button', { class: 'sw-hex', type: 'button', title: '复制色值', onclick: () => copy(p.hex, `已复制 ${p.hex}`) }, p.hex),
      );
    }),
  );
}

function renderCandidates() {
  const used = new Set(state.palette.map((p) => p.hex));
  $('candidateList').replaceChildren(
    ...state.candidates.map((c) =>
      el('button', {
        class: `cand${used.has(c.hex) ? ' used' : ''}`,
        type: 'button',
        title: `${c.id} ${c.hex} · 面积 ${pct(c.share)}${used.has(c.hex) ? '（点击移出色卡）' : '（点击加入色卡）'}`,
        style: { background: c.hex },
        onclick: () => toggleCandidate(c),
      }),
    ),
  );
}

function statCard(name, value, detail) {
  return el('div', { class: 'stat' }, el('div', { class: 'stat-name' }, name), el('div', { class: 'stat-value' }, value), el('div', { class: 'stat-detail' }, detail));
}

function renderStats() {
  const s = state.stats;
  const l = state.labels;
  $('stats').replaceChildren(
    statCard('明度', l.brightness, `L ${s.mean_l.toFixed(2)}`),
    statCard('反差', l.contrast, `${s.p5.toFixed(2)} – ${s.p95.toFixed(2)}`),
    statCard('饱和度', l.saturation, `C ${s.mean_c.toFixed(3)}`),
    statCard('冷暖', l.temperature, `暖 ${pct(s.warm_share) || '0%'} · 冷 ${pct(s.cool_share) || '0%'}`),
  );
  $('areaBar').replaceChildren(
    ...state.candidates.map((c) => el('span', { title: `${c.hex} ${pct(c.share)}`, style: { background: c.hex, flex: `${c.share} 0 0` } })),
  );
  const tone = [
    ['tone-shadow', '暗部', s.shadow_share],
    ['tone-mid', '中间调', s.mid_share],
    ['tone-high', '亮部', s.highlight_share],
  ];
  $('toneBar').replaceChildren(
    ...tone
      .filter(([, , v]) => v > 0)
      .map(([cls, name, v]) => el('span', { class: cls, title: `${name} ${pct(v)}`, style: { flex: `${v} 0 0` } }, v > 0.08 ? `${name} ${pct(v)}` : '')),
  );
}

function renderCard() {
  const block = $('cardBlock');
  block.hidden = !state.card;
  if (!state.card) return;
  for (const key of CARD_FIELDS) {
    const input = $(`f-${key}`);
    if (document.activeElement !== input) input.value = state.card[key] || '';
  }
  $('prefixEnField').hidden = !state.card.prefixEn;
  $('modelBadge').textContent = state.model || '模型';
  $('modelBadge').className = 'badge model';
}

function renderPrompt() {
  for (const button of $('promptLang').querySelectorAll('button')) {
    button.classList.toggle('active', button.dataset.lang === state.lang);
  }
  $('promptOut').textContent = promptText() || '（色卡为空）';
}

function renderModelChip() {
  const chip = $('modelChip');
  const s = state.settings;
  if (modelReady()) {
    chip.textContent = `${s.model} · ${PROVIDER_LABELS[s.provider]}`;
    chip.classList.remove('warn');
  } else {
    chip.textContent = s?.model ? `${s.model} · 未填 API Key` : '未配置模型';
    chip.classList.add('warn');
  }
}

// ---------- palette editing ----------
function markEdited(rerender = true) {
  state.source = 'edited';
  const [text, kind] = SOURCE_BADGES.edited;
  $('paletteSource').textContent = text;
  $('paletteSource').className = `badge ${kind}`;
  if (rerender) {
    renderPalette();
    renderCandidates();
  }
  renderPrompt();
  scheduleHistorySave();
}

async function shareOf(hex) {
  try {
    return (await api('/api/locate', { method: 'POST', json: { id: state.id, hex } })).share;
  } catch {
    return 0;
  }
}

async function addColor(hex, role) {
  if (state.palette.some((p) => p.hex === hex)) return toast(`${hex} 已在色卡里`);
  if (state.palette.length >= 12) return toast('色卡最多 12 个颜色');
  state.palette.push({ id: '', role, hex, share: await shareOf(hex) });
  markEdited();
  toast(`已加入 ${hex}`);
}

function removeColor(index) {
  state.palette.splice(index, 1);
  markEdited();
}

async function recolor(index, hex) {
  const p = state.palette[index];
  if (!p) return;
  p.hex = hex;
  p.id = '';
  p.share = await shareOf(hex);
  markEdited();
}

function toggleCandidate(c) {
  const index = state.palette.findIndex((p) => p.hex === c.hex);
  if (index >= 0) return removeColor(index);
  if (state.palette.length >= 12) return toast('色卡最多 12 个颜色');
  state.palette.push({ id: c.id, role: c.L < 0.3 ? '暗部' : c.L > 0.85 ? '高光' : '辅助色', hex: c.hex, share: c.share });
  markEdited();
}

async function resetPalette() {
  if (!state.id) return;
  const { palette } = await api('/api/palette', { method: 'POST', json: { id: state.id, count: $('countSelect').value } });
  state.palette = palette;
  state.source = 'auto';
  renderPalette();
  renderCandidates();
  renderPrompt();
  scheduleHistorySave();
}

// ---------- image loading ----------
async function makeSample(blob) {
  try {
    const bitmap = await createImageBitmap(blob);
    const scale = Math.min(1, SAMPLE_MAX / Math.max(bitmap.width, bitmap.height));
    const canvas = el('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    return { canvas, data: ctx.getImageData(0, 0, canvas.width, canvas.height) };
  } catch {
    return null;
  }
}

function showPreview(url) {
  const img = $('preview');
  img.src = url;
  $('dropzone').classList.add('has-image');
  document.querySelector('.dz-empty').hidden = true;
  document.querySelector('.dz-preview').hidden = false;
  $('replaceBtn').hidden = false;
}

async function loadFile(file, restore = null) {
  if (!file || !(file.type || '').startsWith('image/')) return toast('请选择图片文件');
  if (state.busy) state.busy.abort();
  setStatus('正在分析像素…', 'busy');
  try {
    const count = $('countSelect').value;
    const result = await api(`/api/analyze?count=${encodeURIComponent(count)}`, {
      method: 'POST',
      body: file,
      headers: { 'content-type': file.type || 'application/octet-stream' },
    });
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = URL.createObjectURL(file);
    state.sample = await makeSample(file);
    showPreview(state.previewUrl);
    $('pickHint').hidden = !state.sample;
    Object.assign(state, {
      id: result.id,
      fileName: restore?.fileName || file.name || 'image',
      candidates: restore?.candidates || result.candidates,
      stats: restore?.stats || result.stats,
      labels: restore?.labels || result.labels,
      palette: restore?.palette || result.palette,
      source: restore?.source || 'auto',
      card: restore?.card || null,
      model: restore?.model || '',
      lang: restore?.lang || ($('langSelect').value === 'en' ? 'en' : 'zh'),
      historyId: restore?.id || null,
    });
    $('extractBtn').disabled = false;
    renderAll();
    setStatus(restore ? '已从历史记录恢复（使用缩略图）' : `像素分析完成：${result.width}×${result.height}，${result.candidates.length} 个候选色`);
  } catch (err) {
    setStatus(err.message, 'error');
  }
}

// ---------- eyedropper ----------
function samplePoint(event) {
  const img = $('preview');
  const { sample } = state;
  if (!sample) return null;
  const rect = img.getBoundingClientRect();
  const x = Math.floor(((event.clientX - rect.left) / rect.width) * sample.data.width);
  const y = Math.floor(((event.clientY - rect.top) / rect.height) * sample.data.height);
  if (x < 0 || y < 0 || x >= sample.data.width || y >= sample.data.height) return null;
  let r = 0, g = 0, b = 0, n = 0;
  for (let dy = -2; dy <= 2; dy++) {
    for (let dx = -2; dx <= 2; dx++) {
      const px = Math.min(sample.data.width - 1, Math.max(0, x + dx));
      const py = Math.min(sample.data.height - 1, Math.max(0, y + dy));
      const i = (py * sample.data.width + px) * 4;
      r += sample.data.data[i];
      g += sample.data.data[i + 1];
      b += sample.data.data[i + 2];
      n++;
    }
  }
  return '#' + [r, g, b].map((v) => Math.round(v / n).toString(16).padStart(2, '0')).join('').toUpperCase();
}

let loupeFrame = 0;
function onPreviewMove(event) {
  cancelAnimationFrame(loupeFrame);
  loupeFrame = requestAnimationFrame(() => {
    const hex = samplePoint(event);
    const loupe = $('loupe');
    if (!hex) return (loupe.hidden = true);
    loupe.hidden = false;
    loupe.style.left = `${event.clientX}px`;
    loupe.style.top = `${event.clientY}px`;
    loupe.querySelector('.loupe-swatch').style.background = hex;
    loupe.querySelector('.loupe-hex').textContent = hex;
  });
}

// ---------- model extraction ----------
async function extractStyle() {
  if (!state.id || state.busy) return;
  if (!modelReady()) {
    openSettings('请先配置支持图片输入的视觉模型');
    return;
  }
  const controller = new AbortController();
  state.busy = controller;
  $('extractBtn').disabled = true;
  $('cancelBtn').hidden = false;
  const started = Date.now();
  const tick = () => setStatus(`${state.settings.model} 正在分析画面… ${Math.round((Date.now() - started) / 1000)} 秒`, 'busy');
  tick();
  const timer = setInterval(tick, 1000);
  try {
    const result = await api('/api/extract', {
      method: 'POST',
      signal: controller.signal,
      json: {
        id: state.id,
        count: $('countSelect').value,
        language: $('langSelect').value,
        description: $('description').value,
      },
    });
    Object.assign(state, {
      card: result.card,
      palette: result.palette,
      source: 'model',
      model: result.model,
      lang: $('langSelect').value === 'en' ? 'en' : 'zh',
      historyId: null,
    });
    renderAll();
    saveHistory();
    const retry = result.attempts > 1 ? '（模型修正过一次格式）' : '';
    setStatus(`完成，用时 ${result.seconds} 秒${retry}`);
  } catch (err) {
    setStatus(controller.signal.aborted ? '已取消' : err.message, controller.signal.aborted ? '' : 'error');
  } finally {
    clearInterval(timer);
    state.busy = null;
    $('extractBtn').disabled = false;
    $('cancelBtn').hidden = true;
  }
}

// ---------- history ----------
function readHistory() {
  try {
    const items = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]');
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

function writeHistory(items) {
  let list = items.slice(0, HISTORY_MAX);
  while (list.length) {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(list));
      return true;
    } catch {
      list = list.slice(0, -1);
    }
  }
  localStorage.removeItem(HISTORY_KEY);
  return false;
}

function thumbnail() {
  if (!state.sample) return '';
  const { canvas } = state.sample;
  const scale = Math.min(1, 480 / Math.max(canvas.width, canvas.height));
  const thumb = el('canvas');
  thumb.width = Math.round(canvas.width * scale);
  thumb.height = Math.round(canvas.height * scale);
  const ctx = thumb.getContext('2d');
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(canvas, 0, 0, thumb.width, thumb.height);
  return thumb.toDataURL('image/jpeg', 0.82);
}

function saveHistory() {
  const items = readHistory();
  const entry = {
    id: state.historyId || `h${Date.now().toString(36)}`,
    time: Date.now(),
    fileName: state.fileName,
    thumb: items.find((i) => i.id === state.historyId)?.thumb || thumbnail(),
    card: state.card,
    palette: state.palette,
    candidates: state.candidates,
    stats: state.stats,
    labels: state.labels,
    source: state.source,
    model: state.model,
    lang: state.lang,
  };
  state.historyId = entry.id;
  writeHistory([entry, ...items.filter((i) => i.id !== entry.id)]);
}

let historyTimer;
function scheduleHistorySave() {
  if (!state.historyId) return;
  clearTimeout(historyTimer);
  historyTimer = setTimeout(saveHistory, 800);
}

function renderHistory() {
  const items = readHistory();
  $('historyEmpty').hidden = items.length > 0;
  $('historyList').replaceChildren(
    ...items.map((item) =>
      el(
        'li',
        { class: 'history-item' },
        el(
          'button',
          { class: 'history-open', type: 'button', onclick: () => restoreHistory(item) },
          item.thumb ? el('img', { src: item.thumb, alt: '' }) : null,
          el('div', { class: 'history-strip' }, ...item.palette.map((p) => el('i', { style: { background: p.hex } }))),
          el(
            'div',
            { class: 'history-meta' },
            el('div', { class: 'history-name' }, item.card?.name || item.fileName || '未命名'),
            el('div', { class: 'history-time' }, new Date(item.time).toLocaleString()),
          ),
        ),
        el(
          'button',
          {
            class: 'history-del',
            type: 'button',
            onclick: () => {
              writeHistory(readHistory().filter((i) => i.id !== item.id));
              if (state.historyId === item.id) state.historyId = null;
              renderHistory();
            },
          },
          '删除',
        ),
      ),
    ),
  );
}

function dataUrlToBlob(url) {
  const [head, data] = url.split(',', 2);
  const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
  return new Blob([bytes], { type: /data:([^;]+)/.exec(head)?.[1] || 'image/jpeg' });
}

async function restoreHistory(item) {
  $('historyDialog').close();
  if (!item.thumb) return toast('这条记录没有缩略图');
  try {
    const blob = dataUrlToBlob(item.thumb);
    await loadFile(new File([blob], item.fileName || 'history.jpg', { type: blob.type }), item);
  } catch (err) {
    toast(`无法恢复：${err.message}`);
  }
}

// ---------- settings ----------
function fillSettingsForm() {
  const form = $('settingsForm');
  const s = state.settings;
  form.provider.value = s.provider;
  form.baseUrl.value = s.baseUrl;
  form.baseUrl.placeholder = `默认：${s.defaultBaseUrls[s.provider]}`;
  form.apiKey.value = '';
  form.apiKey.placeholder = s.hasKey ? `已保存（${s.keyHint}），留空则不修改` : '粘贴 API Key（本地模型可留空）';
  form.model.value = s.model;
  form.temperature.value = s.temperature === '' ? '' : s.temperature;
  $('settingsError').textContent = '';
  $('configPath').textContent = `配置文件：${s.configPath}`;
}

function openSettings(message = '') {
  fillSettingsForm();
  $('settingsError').textContent = message;
  $('settingsDialog').showModal();
}

function settingsPayload() {
  const form = $('settingsForm');
  return {
    provider: form.provider.value,
    baseUrl: form.baseUrl.value.trim(),
    apiKey: form.apiKey.value.trim(),
    model: form.model.value.trim(),
    temperature: form.temperature.value.trim(),
  };
}

async function saveSettings() {
  state.settings = await api('/api/settings', { method: 'POST', json: settingsPayload() });
  renderModelChip();
}

// ---------- wiring ----------
function bindEvents() {
  const dropzone = $('dropzone');
  const fileInput = $('fileInput');
  dropzone.addEventListener('click', (e) => {
    if (!state.id) fileInput.click();
    else if (e.target === $('preview') && state.sample) {
      const hex = samplePoint(e);
      if (hex) addColor(hex, '取色');
    }
  });
  dropzone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener('change', () => {
    const [file] = fileInput.files;
    fileInput.value = '';
    if (file) loadFile(file);
  });
  $('replaceBtn').addEventListener('click', () => fileInput.click());
  for (const type of ['dragenter', 'dragover']) {
    window.addEventListener(type, (e) => {
      e.preventDefault();
      dropzone.classList.add('dragging');
    });
  }
  for (const type of ['dragleave', 'drop']) {
    window.addEventListener(type, (e) => {
      e.preventDefault();
      if (type === 'drop' || e.relatedTarget === null) dropzone.classList.remove('dragging');
    });
  }
  window.addEventListener('drop', (e) => {
    const file = [...(e.dataTransfer?.files || [])].find((f) => f.type.startsWith('image/'));
    if (file) loadFile(file);
  });
  window.addEventListener('paste', (e) => {
    const item = [...(e.clipboardData?.items || [])].find((i) => i.type.startsWith('image/'));
    if (item) loadFile(item.getAsFile());
  });

  const preview = $('preview');
  preview.addEventListener('mousemove', onPreviewMove);
  preview.addEventListener('mouseleave', () => ($('loupe').hidden = true));

  $('countSelect').addEventListener('change', () => {
    if (state.id && state.source === 'auto') resetPalette();
    else if (state.id) toast('新的色卡数量会在下次提取时生效，也可以点「恢复自动色卡」');
  });
  $('extractBtn').addEventListener('click', extractStyle);
  $('cancelBtn').addEventListener('click', () => state.busy?.abort());
  $('resetPaletteBtn').addEventListener('click', resetPalette);

  for (const key of CARD_FIELDS) {
    $(`f-${key}`).addEventListener('input', (e) => {
      if (!state.card) return;
      state.card[key] = e.target.value;
      renderPrompt();
      scheduleHistorySave();
    });
  }
  $('promptLang').addEventListener('click', (e) => {
    const lang = e.target.dataset?.lang;
    if (!lang) return;
    state.lang = lang;
    renderPrompt();
  });
  $('copyPromptBtn').addEventListener('click', () => copy(promptText(), '提示词已复制'));
  $('copyJsonBtn').addEventListener('click', () => copy(JSON.stringify(cardDocument(), null, 2), 'JSON 已复制'));
  $('downloadJsonBtn').addEventListener('click', () =>
    download(new Blob([JSON.stringify(cardDocument(), null, 2)], { type: 'application/json' }), `${safeName(state.card?.name || state.fileName)}.stylecard.json`),
  );
  $('copyCssBtn').addEventListener('click', () => copy(cssVariables(), 'CSS 变量已复制'));
  $('downloadPngBtn').addEventListener('click', async () => {
    if (!state.palette.length) return toast('色卡是空的');
    try {
      const blob = await api('/api/card', { method: 'POST', json: { id: state.id, card: state.card, palette: state.palette } });
      download(blob, `${safeName(state.card?.name || state.fileName)}.stylecard.png`);
    } catch (err) {
      toast(err.message);
    }
  });

  $('settingsBtn').addEventListener('click', () => openSettings());
  $('modelChip').addEventListener('click', () => openSettings());
  $('closeSettingsBtn').addEventListener('click', () => $('settingsDialog').close());
  $('settingsForm').provider.addEventListener('change', (e) => {
    $('settingsForm').baseUrl.placeholder = `默认：${state.settings.defaultBaseUrls[e.target.value]}`;
  });
  $('settingsForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await saveSettings();
      $('settingsDialog').close();
      toast('设置已保存');
    } catch (err) {
      $('settingsError').textContent = err.message;
    }
  });
  $('loadModelsBtn').addEventListener('click', async () => {
    const button = $('loadModelsBtn');
    button.disabled = true;
    $('settingsError').textContent = '';
    try {
      await saveSettings();
      const { models } = await api('/api/models');
      $('modelList').replaceChildren(...models.map((m) => el('option', { value: m })));
      toast(`获取到 ${models.length} 个模型，在「模型」输入框里选择`);
      fillSettingsForm();
      $('settingsForm').model.focus();
    } catch (err) {
      $('settingsError').textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });

  $('historyBtn').addEventListener('click', () => {
    renderHistory();
    $('historyDialog').showModal();
  });
  $('closeHistoryBtn').addEventListener('click', () => $('historyDialog').close());
  $('clearHistoryBtn').addEventListener('click', () => {
    if (!confirm('清空全部历史记录？')) return;
    localStorage.removeItem(HISTORY_KEY);
    state.historyId = null;
    renderHistory();
  });
}

async function init() {
  bindEvents();
  try {
    state.settings = await api('/api/settings');
    renderModelChip();
  } catch (err) {
    setStatus(`无法连接本地服务：${err.message}`, 'error');
  }
}

init();
