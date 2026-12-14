// StyleCard web UI. All pixel & model work runs in Python; this layer handles display and editing.
const $ = (id) => document.getElementById(id);
const HISTORY_KEY = 'stylecard.history.v1';
const HISTORY_MAX = 30;
const SAMPLE_MAX = 1536;
const PROVIDER_LABELS = { openai: 'OpenAI 兼容', anthropic: 'Anthropic', gemini: 'Gemini' };
const BASE_URL_HINTS = {
  openai: '填服务商给的 API 地址（通常以 /v1 结尾；只填域名时会自动补上 /v1，留空用 OpenAI 官方）。',
  anthropic: '留空使用 Anthropic 官方地址；使用中转站时填根地址即可（程序会自动请求 /v1/messages）。',
  gemini: '留空使用 Google Gemini 官方地址；使用代理地址时填根域名即可（自动请求 /v1beta）。',
};
const SOURCE_BADGES = {
  auto: ['像素实测', ''],
  model: ['模型挑选 · 像素校验', 'model'],
  edited: ['已手动调整', 'edited'],
};
const CARD_FIELDS = ['name', 'category', 'subcategory', 'prefix', 'prefixEn', 'descriptor', 'suitableFor', 'variation'];
const ROLE_EN = {
  主色: 'main',
  辅助色: 'secondary',
  过渡色: 'transition',
  暗部: 'shadow',
  阴影色: 'shadow',
  深暗部: 'deep shadow',
  高光: 'highlight',
  高光色: 'highlight',
  点缀色: 'accent',
  取色: 'sampled',
  自定义: 'custom',
};
const DEFAULT_SETTINGS = {
  provider: 'openai',
  baseUrl: '',
  defaultBaseUrls: {
    openai: 'https://api.openai.com/v1',
    anthropic: 'https://api.anthropic.com',
    gemini: 'https://generativelanguage.googleapis.com',
  },
  model: '',
  temperature: 0.3,
  hasKey: false,
  keyHint: '',
  configPath: '',
};

const state = {
  settings: null,
  id: null,
  file: null,
  fileName: '',
  width: 0,
  height: 0,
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
  fetchedModels: [],
  pendingClearKey: false,
};

let loadSeq = 0;
let dragIndex = -1;
let clearConfirmTimer = 0;

// ---------- helpers ----------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key === 'style') Object.assign(node.style, value);
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) {
      node.setAttribute(key, value === true ? '' : value);
    }
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

let toastTimer = 0;
let toastHideTimer = 0;
function toast(message) {
  const t = $('toast');
  t.textContent = message;
  clearTimeout(toastTimer);
  clearTimeout(toastHideTimer);
  try {
    if (t.matches?.(':popover-open')) t.hidePopover();
    t.showPopover?.();
  } catch {}
  t.classList.add('show');
  toastTimer = setTimeout(() => {
    t.classList.remove('show');
    toastHideTimer = setTimeout(() => {
      if (!t.classList.contains('show')) {
        try {
          t.hidePopover?.();
        } catch {}
      }
    }, 200);
  }, 2300);
}

function setStatus(text = '', kind = '') {
  const s = $('status');
  s.textContent = text;
  s.className = kind ? `status ${kind}` : 'status';
}

function setSettingsFeedback(text = '', kind = 'error') {
  const box = $('settingsError');
  box.hidden = !text;
  box.textContent = text;
  box.className = text ? `form-feedback ${kind}` : 'form-feedback';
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
    const err = new Error(data.error || `请求失败（${res.status}）`);
    err.status = res.status;
    throw err;
  }
  return type.includes('json') ? res.json() : res.blob();
}

/** Re-uploads `state.file` transparently if the server lost the in-memory image id (404). */
async function callWithImage(fn) {
  try {
    return await fn(state.id);
  } catch (err) {
    if (err.status !== 404 || !state.file) throw err;
    const count = $('countSelect').value;
    const refreshed = await api(`/api/analyze?count=${encodeURIComponent(count)}`, {
      method: 'POST',
      body: state.file,
      headers: { 'content-type': state.file.type || 'application/octet-stream' },
    });
    state.id = refreshed.id;
    return fn(state.id);
  }
}

async function copy(text, label = '已复制') {
  if (!text) return toast('没有可复制的内容');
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
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

const pct = (v) => (v >= 0.1 ? `${Math.round(v * 100)}%` : v >= 0.001 ? `${(v * 100).toFixed(1)}%` : '');
const safeName = (s) => (s || 'stylecard').replace(/[\\/:*?"<>|\s]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'stylecard';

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

function fitTextarea(area) {
  if (!area || area.offsetParent === null) return;
  area.style.height = 'auto';
  area.style.height = `${Math.min(260, Math.max(52, area.scrollHeight + 2))}px`;
}

// ---------- prompt & exports ----------
function englishRole(role) {
  const r = (role || '').trim();
  if (/^[\x20-\x7e]+$/.test(r)) return r;
  const numbered = /^(辅助色|取色)\s*(\d+)$/.exec(r);
  if (numbered) return `${numbered[1] === '辅助色' ? 'secondary' : 'sampled'} ${numbered[2]}`;
  const head = r.split(/[·・/：:\s]+/, 1)[0];
  return ROLE_EN[r] || ROLE_EN[head] || '';
}

function paletteLine(palette, lang) {
  if (!palette.length) return '';
  if (lang === 'en') {
    return (
      'Color palette: ' +
      palette
        .map((p) => {
          const r = englishRole(p.role);
          return r ? `${r} ${p.hex}` : p.hex;
        })
        .join(', ')
    );
  }
  return '色卡：' + palette.map((p) => `${p.role} ${p.hex}`).join('、');
}

function promptText(lang = state.lang) {
  const prefix = (lang === 'en' ? state.card?.prefixEn || state.card?.prefix : state.card?.prefix)?.trim();
  return [prefix, paletteLine(state.palette, lang)].filter(Boolean).join('\n');
}

function cardDocument() {
  const doc = {};
  if (state.card) {
    for (const key of ['name', 'category', 'subcategory', 'descriptor', 'suitableFor', 'variation', 'prefix']) {
      if (state.card[key]?.trim()) doc[key] = state.card[key].trim();
    }
    if (state.card.prefixEn?.trim()) doc.prefix_en = state.card.prefixEn.trim();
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
  badge.className = kind ? `badge ${kind}` : 'badge';
  const list = $('palette');
  if (!state.palette.length) {
    list.replaceChildren(
      el('li', { class: 'palette-empty' }, '色卡已清空，点击下方候选色、「+ 添加颜色」或「恢复自动色卡」'),
    );
    return;
  }
  list.replaceChildren(
    ...state.palette.map((p, index) => {
      const dark = lightness(p.hex) > 0.45;
      const shareSpan = el('span', { class: 'sw-share' }, pct(p.share || 0));
      const hexBtn = el(
        'button',
        { class: 'sw-hex', type: 'button', title: '点击复制色值', onclick: () => copy(p.hex, `已复制 ${p.hex}`) },
        p.hex,
      );
      const colorBtn = el(
        'button',
        {
          class: 'sw-color',
          type: 'button',
          draggable: 'true',
          title: `点击复制 ${p.hex} · 按住拖动可调整顺序`,
          style: { background: p.hex, color: dark ? 'rgba(0,0,0,.68)' : 'rgba(255,255,255,.92)' },
          onclick: () => copy(p.hex, `已复制 ${p.hex}`),
          ondragstart: (e) => {
            dragIndex = index;
            e.dataTransfer.effectAllowed = 'move';
            try {
              e.dataTransfer.setData('text/plain', String(index));
            } catch {}
            item.classList.add('is-dragging');
          },
          ondragend: () => {
            dragIndex = -1;
            for (const node of list.children) node.classList.remove('is-dragging', 'drag-over');
          },
        },
        shareSpan,
      );
      const picker = el('input', {
        type: 'color',
        value: p.hex.toLowerCase(),
        'aria-label': `修改 ${p.role} 的颜色`,
        oninput: (e) => {
          const hex = e.target.value.toUpperCase();
          p.hex = hex;
          p.id = '';
          const isLight = lightness(hex) > 0.45;
          colorBtn.style.background = hex;
          colorBtn.style.color = isLight ? 'rgba(0,0,0,.68)' : 'rgba(255,255,255,.92)';
          hexBtn.textContent = hex;
          markEdited(false);
          renderCandidates();
        },
        onchange: (e) => recolor(index, e.target.value.toUpperCase()),
      });
      const item = el(
        'li',
        {
          class: 'swatch',
          ondragover: (e) => {
            if (dragIndex < 0 || dragIndex === index) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            item.classList.add('drag-over');
          },
          ondragleave: () => item.classList.remove('drag-over'),
          ondrop: (e) => {
            if (dragIndex < 0) return;
            e.preventDefault();
            e.stopPropagation();
            item.classList.remove('drag-over');
            reorderSwatch(dragIndex, index);
          },
        },
        colorBtn,
        el(
          'div',
          { class: 'sw-tools' },
          el('label', { class: 'sw-tool', title: '调色' }, '✎', picker),
          el('button', { class: 'sw-tool', type: 'button', title: '移除此颜色', onclick: () => removeColor(index) }, '×'),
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
          onblur: (e) => {
            if (!e.target.value.trim()) e.target.value = p.role;
          },
        }),
        hexBtn,
      );
      return item;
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
  return el(
    'div',
    { class: 'stat' },
    el('div', { class: 'stat-name' }, name),
    el('div', { class: 'stat-value' }, value),
    el('div', { class: 'stat-detail' }, detail),
  );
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
    ...state.candidates.map((c) =>
      el('span', { title: `${c.hex} ${pct(c.share)}`, style: { background: c.hex, flex: `${c.share} 0 0` } }),
    ),
  );
  const tone = [
    ['tone-shadow', '暗部', s.shadow_share],
    ['tone-mid', '中间调', s.mid_share],
    ['tone-high', '亮部', s.highlight_share],
  ];
  $('toneBar').replaceChildren(
    ...tone
      .filter(([, , v]) => v > 0)
      .map(([cls, name, v]) =>
        el('span', { class: cls, title: `${name} ${pct(v)}`, style: { flex: `${v} 0 0` } }, v > 0.08 ? `${name} ${pct(v)}` : ''),
      ),
  );
}

function renderCard() {
  const block = $('cardBlock');
  const hasCard = Boolean(state.card);
  block.hidden = !hasCard;
  $('manualCardBtn').hidden = hasCard;
  if (!hasCard) return;
  for (const key of CARD_FIELDS) {
    const input = $(`f-${key}`);
    if (document.activeElement !== input) input.value = state.card[key] || '';
  }
  const showEn = Boolean(state.card.prefixEn) || $('langSelect').value === 'bilingual';
  $('prefixEnField').hidden = !showEn;
  const badge = $('modelBadge');
  badge.textContent = state.model || '手动编辑';
  badge.className = state.model ? 'badge model' : 'badge edited';
  requestAnimationFrame(() => {
    for (const key of ['prefix', 'prefixEn', 'descriptor', 'suitableFor', 'variation']) {
      fitTextarea($(`f-${key}`));
    }
  });
}

function renderPrompt() {
  for (const button of $('promptLang').querySelectorAll('button')) {
    button.classList.toggle('active', button.dataset.lang === state.lang);
  }
  const text = promptText();
  $('promptOut').textContent = text || '（色卡和风格前缀都为空）';
  $('copyPromptBtn').disabled = !text;
  const hasColors = state.palette.length > 0;
  $('downloadPngBtn').disabled = !hasColors;
  $('copyCssBtn').disabled = !hasColors;
}

function renderModelChip() {
  const chip = $('modelChip');
  const text = $('modelChipText');
  const s = state.settings;
  if (modelReady()) {
    text.textContent = `${s.model} · ${PROVIDER_LABELS[s.provider]}`;
    chip.classList.remove('warn');
  } else {
    text.textContent = s?.model ? `${s.model} · 未填 API Key` : '未配置模型';
    chip.classList.add('warn');
  }
}

function updateHistoryCount() {
  const n = readHistory().length;
  const pill = $('historyCount');
  pill.hidden = n === 0;
  pill.textContent = String(n);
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
    return (await callWithImage((id) => api('/api/locate', { method: 'POST', json: { id, hex } }))).share;
  } catch {
    return 0;
  }
}

function nextRoleName(base) {
  const used = new Set(state.palette.map((p) => p.role));
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(`${base} ${n}`)) n++;
  return `${base} ${n}`;
}

async function addColor(hex, baseRole) {
  if (state.palette.some((p) => p.hex === hex)) return toast(`${hex} 已在色卡里`);
  if (state.palette.length >= 12) return toast('色卡最多 12 个颜色');
  state.palette.push({ id: '', role: nextRoleName(baseRole), hex, share: await shareOf(hex) });
  markEdited();
  toast(`已加入 ${hex}`);
}

function removeColor(index) {
  state.palette.splice(index, 1);
  markEdited();
}

function reorderSwatch(from, to) {
  if (from === to || from < 0 || to < 0 || from >= state.palette.length || to >= state.palette.length) return;
  const [moved] = state.palette.splice(from, 1);
  state.palette.splice(to, 0, moved);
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
  const base = c.L < 0.3 ? '暗部' : c.L > 0.85 ? '高光' : '辅助色';
  state.palette.push({ id: c.id, role: nextRoleName(base), hex: c.hex, share: c.share });
  markEdited();
}

async function resetPalette() {
  if (!state.id) return;
  try {
    const count = $('countSelect').value;
    const { palette } = await callWithImage((id) => api('/api/palette', { method: 'POST', json: { id, count } }));
    state.palette = palette;
    state.source = 'auto';
    renderPalette();
    renderCandidates();
    renderPrompt();
    scheduleHistorySave();
  } catch (err) {
    toast(err.message);
  }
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
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    return { canvas, data: ctx.getImageData(0, 0, canvas.width, canvas.height) };
  } catch {
    return null;
  }
}

function showPreview(url) {
  const dz = $('dropzone');
  $('preview').src = url;
  dz.classList.add('has-image');
  dz.removeAttribute('role');
  dz.removeAttribute('tabindex');
  dz.removeAttribute('aria-label');
  document.querySelector('.dz-empty').hidden = true;
  document.querySelector('.dz-preview').hidden = false;
  $('replaceBtn').hidden = false;
  $('loupe').hidden = true;
}

async function loadFile(file, restore = null) {
  if (!file || !(file.type || '').startsWith('image/')) return toast('请选择图片文件');
  const seq = ++loadSeq;
  if (state.busy) {
    const prev = state.busy;
    state.busy = null;
    prev.abort();
    $('cancelBtn').hidden = true;
  }
  setStatus('正在分析像素…', 'busy');
  try {
    const count = $('countSelect').value;
    const [result, sample] = await Promise.all([
      api(`/api/analyze?count=${encodeURIComponent(count)}`, {
        method: 'POST',
        body: file,
        headers: { 'content-type': file.type || 'application/octet-stream' },
      }),
      makeSample(file),
    ]);
    if (seq !== loadSeq) return;
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = URL.createObjectURL(file);
    state.sample = sample;
    showPreview(state.previewUrl);
    $('sourceMeta').hidden = false;
    $('pickHint').hidden = !sample;
    $('imgMeta').textContent = `${result.width} × ${result.height}`;
    Object.assign(state, {
      id: result.id,
      file,
      fileName: restore?.fileName || file.name || 'image',
      width: result.width,
      height: result.height,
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
    setStatus(
      restore
        ? '已从历史记录恢复（使用缩略图）'
        : `像素分析完成：${result.width}×${result.height}，识别出 ${result.candidates.length} 个候选色`,
    );
  } catch (err) {
    if (seq !== loadSeq) return;
    setStatus(err.message, 'error');
  }
}

// ---------- eyedropper ----------
function samplePoint(event) {
  const img = $('preview');
  const { sample } = state;
  if (!sample) return null;
  const rect = img.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const x = Math.floor(((event.clientX - rect.left) / rect.width) * sample.data.width);
  const y = Math.floor(((event.clientY - rect.top) / rect.height) * sample.data.height);
  if (x < 0 || y < 0 || x >= sample.data.width || y >= sample.data.height) return null;
  let r = 0, g = 0, b = 0, n = 0;
  for (let dy = -2; dy <= 2; dy++) {
    for (let dx = -2; dx <= 2; dx++) {
      const px = Math.min(sample.data.width - 1, Math.max(0, x + dx));
      const py = Math.min(sample.data.height - 1, Math.max(0, y + dy));
      const i = (py * sample.data.width + px) * 4;
      if (sample.data.data[i + 3] < 128) continue;
      r += sample.data.data[i];
      g += sample.data.data[i + 1];
      b += sample.data.data[i + 2];
      n++;
    }
  }
  if (!n) return null;
  return '#' + [r, g, b].map((v) => Math.round(v / n).toString(16).padStart(2, '0')).join('').toUpperCase();
}

let loupeFrame = 0;
function onPreviewMove(event) {
  cancelAnimationFrame(loupeFrame);
  loupeFrame = requestAnimationFrame(() => {
    const hex = samplePoint(event);
    const loupe = $('loupe');
    if (!hex) {
      loupe.hidden = true;
      return;
    }
    loupe.hidden = false;
    const left = Math.min(window.innerWidth - 116, event.clientX + 14);
    const top = Math.min(window.innerHeight - 40, event.clientY + 14);
    loupe.style.left = `${Math.max(8, left)}px`;
    loupe.style.top = `${Math.max(8, top)}px`;
    loupe.querySelector('.loupe-swatch').style.background = hex;
    loupe.querySelector('.loupe-hex').textContent = hex;
  });
}

// ---------- model extraction ----------
async function extractStyle() {
  if (!state.id || state.busy) return;
  if (!modelReady()) {
    await openSettings('请先配置支持图片输入的视觉模型');
    return;
  }
  const controller = new AbortController();
  state.busy = controller;
  $('extractBtn').disabled = true;
  $('cancelBtn').hidden = false;
  const started = Date.now();
  const tick = () =>
    setStatus(`${state.settings.model} 正在分析画面… ${Math.round((Date.now() - started) / 1000)} 秒`, 'busy');
  tick();
  const timer = setInterval(tick, 1000);
  try {
    const count = $('countSelect').value;
    const language = $('langSelect').value;
    const description = $('description').value;
    const result = await callWithImage((id) =>
      api('/api/extract', {
        method: 'POST',
        signal: controller.signal,
        json: { id, count, language, description },
      }),
    );
    if (state.busy !== controller) return;
    Object.assign(state, {
      card: result.card,
      palette: result.palette,
      source: 'model',
      model: result.model,
      lang: language === 'en' ? 'en' : 'zh',
      historyId: null,
    });
    renderAll();
    saveHistory();
    const retry = result.attempts > 1 ? '（模型修正过一次格式）' : '';
    setStatus(`提取完成，用时 ${result.seconds} 秒${retry}`);
  } catch (err) {
    if (state.busy !== controller) return;
    setStatus(controller.signal.aborted ? '已取消' : err.message, controller.signal.aborted ? '' : 'error');
  } finally {
    clearInterval(timer);
    if (state.busy === controller) {
      state.busy = null;
      $('extractBtn').disabled = !state.id;
      $('cancelBtn').hidden = true;
    }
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
      updateHistoryCount();
      return true;
    } catch {
      list = list.slice(0, -1);
    }
  }
  localStorage.removeItem(HISTORY_KEY);
  updateHistoryCount();
  return false;
}

function thumbnail() {
  if (!state.sample) return '';
  const { canvas } = state.sample;
  const scale = Math.min(1, 480 / Math.max(canvas.width, canvas.height));
  const thumb = el('canvas');
  thumb.width = Math.max(1, Math.round(canvas.width * scale));
  thumb.height = Math.max(1, Math.round(canvas.height * scale));
  const ctx = thumb.getContext('2d');
  ctx.fillStyle = '#FAF9F6';
  ctx.fillRect(0, 0, thumb.width, thumb.height);
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(canvas, 0, 0, thumb.width, thumb.height);
  return thumb.toDataURL('image/jpeg', 0.82);
}

function saveHistory() {
  if (!state.id) return;
  const items = readHistory();
  const entry = {
    id: state.historyId || `h${Date.now().toString(36)}`,
    time: Date.now(),
    fileName: state.fileName,
    thumb: items.find((i) => i.id === state.historyId)?.thumb || thumbnail(),
    card: state.card ? structuredClone(state.card) : null,
    palette: structuredClone(state.palette),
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

let historyTimer = 0;
function scheduleHistorySave() {
  if (!state.historyId) return;
  clearTimeout(historyTimer);
  historyTimer = setTimeout(saveHistory, 800);
}

function resetClearConfirm() {
  clearTimeout(clearConfirmTimer);
  clearConfirmTimer = 0;
  $('clearHistoryBtn').textContent = '清空';
}

function renderHistory() {
  resetClearConfirm();
  const items = readHistory();
  $('historyEmpty').hidden = items.length > 0;
  $('clearHistoryBtn').hidden = items.length === 0;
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
            el('div', { class: 'history-name' }, item.card?.name || item.fileName || '未命名色卡'),
            el(
              'div',
              { class: 'history-sub' },
              el('span', {}, item.card?.category || `${item.palette.length} 色`),
              el('span', {}, new Date(item.time).toLocaleDateString()),
            ),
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
function updateProviderHints(provider) {
  const s = state.settings || DEFAULT_SETTINGS;
  const form = $('settingsForm');
  form.baseUrl.placeholder = `默认：${s.defaultBaseUrls[provider] || ''}`;
  $('baseUrlHint').textContent = BASE_URL_HINTS[provider] || BASE_URL_HINTS.openai;
}

function updateKeyUi() {
  const s = state.settings || DEFAULT_SETTINGS;
  const input = $('apiKeyInput');
  const clearBtn = $('clearKeyBtn');
  clearBtn.hidden = !s.hasKey;
  if (state.pendingClearKey) {
    input.placeholder = '保存后将清除已保存的 API Key（也可直接粘贴新 Key）';
    clearBtn.textContent = '撤销清除';
  } else {
    input.placeholder = s.hasKey ? `已保存（${s.keyHint}），留空则不修改` : '粘贴 API Key（本地模型可留空）';
    clearBtn.textContent = '清除已保存 Key';
  }
}

function renderModelPicker(filter = '') {
  const picker = $('modelPicker');
  const models = state.fetchedModels;
  if (!models.length) {
    picker.hidden = true;
    return;
  }
  const q = filter.trim().toLowerCase();
  const visible = q ? models.filter((m) => m.toLowerCase().includes(q)) : models;
  const list = visible.length ? visible : models;
  const current = $('modelInput').value.trim();
  $('modelPickerTitle').textContent =
    q && visible.length && visible.length < models.length
      ? `匹配 ${visible.length} / ${models.length} 个模型（点击选用）`
      : `共 ${models.length} 个可用模型（点击选用）`;
  $('modelChips').replaceChildren(
    ...list.map((name) =>
      el(
        'button',
        {
          type: 'button',
          class: `model-chip${name === current ? ' active' : ''}`,
          onclick: () => {
            $('modelInput').value = name;
            renderModelPicker();
          },
        },
        name,
      ),
    ),
  );
  picker.hidden = false;
}

function fillSettingsForm() {
  const form = $('settingsForm');
  const s = state.settings || DEFAULT_SETTINGS;
  state.pendingClearKey = false;
  form.provider.value = s.provider;
  form.baseUrl.value = s.baseUrl;
  form.apiKey.value = '';
  form.apiKey.type = 'password';
  $('toggleKeyBtn').textContent = '显示';
  form.model.value = s.model;
  form.temperature.value = s.temperature === '' ? '' : s.temperature;
  $('configPath').textContent = s.configPath ? `配置文件：${s.configPath}` : '';
  updateProviderHints(s.provider);
  updateKeyUi();
  setSettingsFeedback('');
  renderModelPicker();
}

async function openSettings(message = '') {
  if (!state.settings) {
    try {
      state.settings = await api('/api/settings');
    } catch {
      state.settings = { ...DEFAULT_SETTINGS };
    }
  }
  fillSettingsForm();
  if (message) setSettingsFeedback(message, 'error');
  $('settingsDialog').showModal();
}

function settingsPayload() {
  const form = $('settingsForm');
  const apiKey = form.apiKey.value.trim();
  const payload = {
    provider: form.provider.value,
    baseUrl: form.baseUrl.value.trim(),
    apiKey,
    model: form.model.value.trim(),
    temperature: form.temperature.value.trim(),
  };
  if (state.pendingClearKey && !apiKey) payload.clearKey = true;
  return payload;
}

async function saveSettings() {
  state.settings = await api('/api/settings', { method: 'POST', json: settingsPayload() });
  state.pendingClearKey = false;
  renderModelChip();
}

// ---------- wiring ----------
function hasFilePayload(event) {
  return dragIndex < 0 && [...(event.dataTransfer?.types || [])].includes('Files');
}

function closeOnBackdrop(dialog) {
  dialog.addEventListener('mousedown', (e) => {
    if (e.target === dialog) dialog.close();
  });
}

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
    if (!state.id && (e.key === 'Enter' || e.key === ' ')) {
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
      if (!hasFilePayload(e)) return;
      e.preventDefault();
      dropzone.classList.add('dragging');
    });
  }
  for (const type of ['dragleave', 'drop']) {
    window.addEventListener(type, (e) => {
      if (dragIndex >= 0) return;
      if (type === 'drop' && hasFilePayload(e)) {
        e.preventDefault();
        dropzone.classList.remove('dragging');
        const file = [...(e.dataTransfer?.files || [])].find((f) => f.type.startsWith('image/'));
        if (file) loadFile(file);
      } else if (e.relatedTarget === null) {
        dropzone.classList.remove('dragging');
      }
    });
  }
  window.addEventListener('paste', (e) => {
    if ($('settingsDialog').open) return;
    const item = [...(e.clipboardData?.items || [])].find((i) => i.type.startsWith('image/'));
    if (!item) return;
    e.preventDefault();
    if ($('historyDialog').open) $('historyDialog').close();
    loadFile(item.getAsFile());
  });
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !$('settingsDialog').open && !$('historyDialog').open) {
      if (state.id && !state.busy) {
        e.preventDefault();
        extractStyle();
      }
    }
  });

  const preview = $('preview');
  const hideLoupe = () => ($('loupe').hidden = true);
  preview.addEventListener('mousemove', onPreviewMove);
  preview.addEventListener('mouseleave', hideLoupe);
  window.addEventListener('scroll', hideLoupe, { passive: true });
  window.addEventListener('blur', hideLoupe);

  $('countSelect').addEventListener('change', () => {
    if (state.id && state.source === 'auto') resetPalette();
    else if (state.id) toast('新的色卡数量会在下次提取时生效，也可点「恢复自动色卡」');
  });
  $('langSelect').addEventListener('change', () => {
    if (state.card) renderCard();
  });
  $('extractBtn').addEventListener('click', extractStyle);
  $('cancelBtn').addEventListener('click', () => state.busy?.abort());
  $('resetPaletteBtn').addEventListener('click', resetPalette);
  $('addColorInput').addEventListener('change', (e) => addColor(e.target.value.toUpperCase(), '自定义'));

  $('manualCardBtn').addEventListener('click', () => {
    state.card = {
      name: '',
      category: '真人摄影',
      subcategory: '',
      prefix: '',
      prefixEn: '',
      descriptor: '',
      suitableFor: '',
      variation: '',
    };
    state.model = '';
    renderCard();
    renderPrompt();
    $('f-name').focus();
  });
  $('clearCardBtn').addEventListener('click', () => {
    state.card = null;
    state.model = '';
    renderCard();
    renderPrompt();
    scheduleHistorySave();
  });

  for (const key of CARD_FIELDS) {
    const input = $(`f-${key}`);
    input.addEventListener('input', (e) => {
      if (!state.card) return;
      state.card[key] = e.target.value;
      if (input.tagName === 'TEXTAREA') fitTextarea(input);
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
    download(
      new Blob([JSON.stringify(cardDocument(), null, 2) + '\n'], { type: 'application/json' }),
      `${safeName(state.card?.name || state.fileName)}.stylecard.json`,
    ),
  );
  $('copyCssBtn').addEventListener('click', () => copy(cssVariables(), 'CSS 变量已复制'));
  $('saveHistoryBtn').addEventListener('click', () => {
    if (!state.id) return;
    saveHistory();
    toast('已存入历史记录');
  });
  $('downloadPngBtn').addEventListener('click', async () => {
    if (!state.palette.length) return toast('色卡是空的');
    const btn = $('downloadPngBtn');
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = '生成中…';
    try {
      const blob = await callWithImage((id) =>
        api('/api/card', { method: 'POST', json: { id, card: state.card, palette: state.palette } }),
      );
      download(blob, `${safeName(state.card?.name || state.fileName)}.stylecard.png`);
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = !state.palette.length;
      btn.textContent = original;
    }
  });

  // Settings dialog
  const settingsDialog = $('settingsDialog');
  closeOnBackdrop(settingsDialog);
  $('settingsBtn').addEventListener('click', () => openSettings());
  $('modelChip').addEventListener('click', () => openSettings());
  $('closeSettingsBtn').addEventListener('click', () => settingsDialog.close());
  $('closeSettingsIconBtn').addEventListener('click', () => settingsDialog.close());
  $('settingsForm').provider.addEventListener('change', (e) => {
    state.fetchedModels = [];
    renderModelPicker();
    updateProviderHints(e.target.value);
    setSettingsFeedback('');
  });
  $('toggleKeyBtn').addEventListener('click', () => {
    const input = $('apiKeyInput');
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    $('toggleKeyBtn').textContent = show ? '隐藏' : '显示';
  });
  $('clearKeyBtn').addEventListener('click', () => {
    state.pendingClearKey = !state.pendingClearKey;
    if (state.pendingClearKey) $('apiKeyInput').value = '';
    updateKeyUi();
  });
  $('apiKeyInput').addEventListener('input', () => {
    if ($('apiKeyInput').value.trim() && state.pendingClearKey) {
      state.pendingClearKey = false;
      updateKeyUi();
    }
  });
  $('modelInput').addEventListener('input', (e) => {
    if (state.fetchedModels.length) renderModelPicker(e.target.value);
  });
  $('closeModelPickerBtn').addEventListener('click', () => ($('modelPicker').hidden = true));
  $('loadModelsBtn').addEventListener('click', async () => {
    const button = $('loadModelsBtn');
    button.disabled = true;
    button.textContent = '获取中…';
    setSettingsFeedback('');
    try {
      const { models } = await api('/api/models', { method: 'POST', json: settingsPayload() });
      state.fetchedModels = models;
      if (!models.length) {
        setSettingsFeedback('连接成功，但接口没有返回模型列表，请手动填写模型名。', 'ok');
      } else {
        if (!$('modelInput').value.trim()) $('modelInput').value = models[0];
        renderModelPicker();
        $('modelPicker').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        document.querySelector('#modelChips .active')?.scrollIntoView({ block: 'nearest' });
        setSettingsFeedback(`连接成功，获取到 ${models.length} 个模型，点击上方标签即可选用。`, 'ok');
      }
    } catch (err) {
      setSettingsFeedback(err.message, 'error');
    } finally {
      button.disabled = false;
      button.textContent = '获取列表';
    }
  });
  $('settingsForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const saveBtn = $('saveSettingsBtn');
    saveBtn.disabled = true;
    setSettingsFeedback('');
    try {
      await saveSettings();
      settingsDialog.close();
      toast('设置已保存');
    } catch (err) {
      setSettingsFeedback(err.message, 'error');
    } finally {
      saveBtn.disabled = false;
    }
  });

  // History dialog
  const historyDialog = $('historyDialog');
  closeOnBackdrop(historyDialog);
  $('historyBtn').addEventListener('click', () => {
    renderHistory();
    historyDialog.showModal();
  });
  $('closeHistoryBtn').addEventListener('click', () => historyDialog.close());
  $('clearHistoryBtn').addEventListener('click', () => {
    if (!clearConfirmTimer) {
      $('clearHistoryBtn').textContent = '确定清空？';
      clearConfirmTimer = setTimeout(resetClearConfirm, 3000);
      return;
    }
    resetClearConfirm();
    localStorage.removeItem(HISTORY_KEY);
    state.historyId = null;
    updateHistoryCount();
    renderHistory();
    toast('历史记录已清空');
  });
}

async function init() {
  bindEvents();
  updateHistoryCount();
  try {
    state.settings = await api('/api/settings');
    renderModelChip();
  } catch (err) {
    setStatus(`无法连接本地服务：${err.message}`, 'error');
  }
}

init();
