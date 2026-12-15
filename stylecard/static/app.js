// Coco StyleCard web UI. Pixel analysis and model calls run in Python.
import { applyLanguage, measurement, tr, uiLanguage } from './i18n.js';

const $ = (id) => document.getElementById(id);
const HISTORY_KEY = 'stylecard.history.v1';
const HISTORY_MAX = 30;
// Hold original Files only in this tab. Never put their contents in localStorage.
const ORIGINAL_BUDGET = 64 * 1024 * 1024;
const originals = new Map();
const PROVIDER_LABELS = { anthropic: 'Anthropic', gemini: 'Gemini' };
const BASE_URL_HINTS = {
  openai: [
    '填服务商给的 API 地址（通常以 /v1 结尾；只填域名时会自动补上 /v1，留空用 OpenAI 官方）。',
    'Leave blank for OpenAI. A bare host gets /v1 automatically. Custom paths are preserved.',
  ],
  anthropic: [
    '留空使用 Anthropic 官方地址；使用中转站时填根地址即可（程序会自动请求 /v1/messages）。',
    'Leave blank for Anthropic or enter the proxy root. Requests use /v1/messages.',
  ],
  gemini: [
    '留空使用 Google Gemini 官方地址；使用代理地址时填根域名即可（自动请求 /v1beta）。',
    'Leave blank for Google Gemini or enter the proxy root. Requests use /v1beta.',
  ],
};
const SOURCE_BADGES = {
  auto: ['像素实测', 'From pixels'],
  model: ['模型挑选 · 像素校验', 'Model picks · Pixel checked'],
  edited: ['已手动调整', 'Edited'],
};
const STYLE_FIELDS = ['composition', 'lighting', 'texture', 'technique', 'perspective', 'transfer', 'differences', 'zones', 'artifacts', 'colorStrategy', 'preserve', 'replace'];
const CARD_FIELDS = [...STYLE_FIELDS, 'name', 'category', 'subcategory', 'prefix', 'prefixEn', 'descriptor', 'suitableFor', 'variation'];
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
  纸面留白: 'paper white',
  肤色: 'skin tone',
  天空: 'sky',
  焦点色: 'focal',
  取色: 'sampled',
  自定义: 'custom',
  颜色: 'color',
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
  previewUrl: '',
  sample: null,
  analysis: null,
  thumbnailOnly: false,
  palette: [],
  source: 'auto',
  card: null,
  model: '',
  lang: uiLanguage,
  busy: null,
  historyId: null,
  fetchedModels: [],
  pendingClearKey: false,
};

let imageController = new AbortController();
let loading = false;
let resetSeq = 0;
let exporting = false;
let modelRequest = null;
let dragIndex = -1;
let clearConfirmTimer = 0;
let outputChosen = false;
let statusText = ['', ''];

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

function setStatus(text = '', kind = '', english = text) {
  statusText = [text, english];
  const s = $('status');
  s.textContent = tr(...statusText);
  s.className = kind ? `status ${kind}` : 'status';
}

function setSettingsFeedback(text = '', kind = 'error') {
  const box = $('settingsError');
  box.hidden = !text;
  box.textContent = text;
  box.className = text ? `form-feedback ${kind}` : 'form-feedback';
}

async function api(path, { method = 'GET', json, body, headers = {}, signal } = {}) {
  const init = { method, headers: { 'Accept-Language': uiLanguage, ...headers }, signal };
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
    const err = new Error(data.error || tr(`请求失败（${res.status}）`, `Request failed (${res.status})`));
    err.status = res.status;
    throw err;
  }
  return type.includes('json') ? res.json() : res.blob();
}

function analyzeFile(file, signal, detail = state.analysis?.detail || false, joint = state.analysis?.joint || 1) {
  const count = encodeURIComponent($('countSelect').value);
  return api(`/api/analyze?count=${count}&detail=${detail}&joint=${joint}`, {
    method: 'POST',
    body: file,
    headers: { 'content-type': file.type || 'application/octet-stream' },
    signal,
  }).then((result) => ({ ...result, detail }));
}

// All work for an image, including a retry after server eviction, ends when the image changes.
async function callWithImage(path, data, signal = imageController.signal) {
  const { id, file } = state;
  const post = (id) => api(path, { method: 'POST', json: { id, ...data }, signal });
  let result;
  try {
    // A thumbnail-only restore has no server session until a PNG is requested.
    if (id) result = await post(id);
  } catch (err) {
    if (err.status !== 404 || !file) throw err;
  }
  if (!result) {
    signal.throwIfAborted();
    if (id === state.id) {
      const refreshed = await analyzeFile(file, signal);
      signal.throwIfAborted();
      if (id === state.id) state.id = refreshed.id;
    }
    result = await post(state.id);
  }
  signal.throwIfAborted();
  return result;
}

async function copy(text, label = tr('已复制', 'Copied')) {
  if (!text) return toast(tr('没有可复制的内容', 'Nothing to copy.'));
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = el('textarea', { style: { position: 'fixed', opacity: '0' } });
    area.value = text;
    (document.querySelector('dialog[open]') || document.body).append(area);
    area.select();
    try {
      if (!document.execCommand('copy')) throw new Error();
    } catch {
      return toast(tr('复制失败，请检查剪贴板权限', 'Copy failed. Check clipboard permissions.'));
    } finally {
      area.remove();
    }
  }
  toast(label);
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  el('a', { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

const pct = (v) => (v >= 0.1 ? `${Math.round(v * 100)}%` : v >= 0.001 ? `${(v * 100).toFixed(1)}%` : v > 0 ? `${(v * 100).toFixed(2)}%` : '');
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
  if (s?.hosted) return s.modelReady;
  return Boolean(s?.model && (s.hasKey || isLocalUrl(s.baseUrl)));
}

function fitTextarea(area) {
  if (!area || area.offsetParent === null) return;
  area.style.height = 'auto';
  area.style.height = `${Math.min(260, Math.max(52, area.scrollHeight + 2))}px`;
}

// ---------- prompt & exports ----------
function categoryLabel(value, language = uiLanguage) {
  const option = [...$('f-category').options].find((o) => o.value === value || o.dataset.en === value);
  return option ? (language === 'en' ? option.dataset.en : option.value) : value;
}

function builtInRole(role) {
  const [, name, number] = /^(.+?)(?:\s*(\d+))?$/.exec(role) || [];
  if (!Object.hasOwn(ROLE_EN, name)) return '';
  return number ? `${ROLE_EN[name]} ${number}` : ROLE_EN[name];
}

function roleLabel(swatch, language = uiLanguage) {
  if (language !== 'en' || swatch.userRole) return swatch.role;
  return builtInRole(swatch.role) || swatch.role;
}

function englishRole(role) {
  const r = (role || '').trim();
  if (/^[\x20-\x7e]+$/.test(r)) return r;
  const head = r.split(/[·・/：:\s]+/, 1)[0];
  return builtInRole(r) || builtInRole(head);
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

function promptPrefix() {
  const english = state.lang === 'en' && state.card?.prefixEn?.trim();
  return english || state.card?.prefix?.trim() || '';
}

function promptText() {
  const mode = $('promptMode').value;
  const parts = [promptPrefix()];
  if (mode === 'full' && state.card) {
    for (const key of STYLE_FIELDS) {
      if (!['differences', 'artifacts', 'zones', 'replace', 'transfer'].includes(key) && state.card[key]?.trim()) parts.push(state.card[key].trim());
    }
  }
  if (mode !== 'short') parts.push(paletteLine(state.palette, state.lang));
  return parts.filter(Boolean).join('\n');
}

function outputPalette() {
  return state.palette.map((p) => ({ role: roleLabel(p, state.lang), hex: p.hex, share: p.share }));
}

function cardDocument() {
  const doc = {};
  if (state.card) {
    for (const key of ['name', 'category', 'subcategory', 'descriptor', 'suitableFor', 'variation', 'prefix', ...STYLE_FIELDS]) {
      if (state.card[key]?.trim()) doc[key] = state.card[key].trim();
    }
    if (doc.category) doc.category = categoryLabel(doc.category, state.lang);
    if (state.card.prefixEn?.trim()) doc.prefix_en = state.card.prefixEn.trim();
  }
  doc.styleEvidence = state.analysis.styleEvidence;
  doc.visual = state.analysis.visual;
  doc.palette = outputPalette();
  return doc;
}

function cssVariables() {
  const body = outputPalette().map((p, i) => `  --color-${i + 1}: ${p.hex}; /* ${p.role.replace(/\*\//g, '')} */`).join('\n');
  return `:root {\n${body}\n}`;
}

// ---------- rendering ----------
function renderLanguage(language) {
  applyLanguage(language);
  if (!outputChosen && !state.card && !state.historyId && !state.busy) {
    $('langSelect').value = language;
    state.lang = language;
  }
  if (state.file) $('dropzone').removeAttribute('aria-label');
  if (state.settings) renderModelChip();
  if (exporting) $('downloadPngBtn').textContent = tr('生成中…', 'Rendering…');
  $('status').textContent = tr(...statusText);
  renderAll();
}

function renderAll() {
  const has = Boolean(state.file);
  $('emptyResult').hidden = has;
  $('resultBody').hidden = !has;
  if (!has) return;
  renderPalette();
  renderCandidates();
  renderStats();
  renderCard();
  renderPrompt();
}

function renderSource() {
  const badge = $('paletteSource');
  badge.textContent = tr(...SOURCE_BADGES[state.source]);
  badge.className = `badge ${state.source}`;
}

function swatchLabel(hex, share) {
  const percent = pct(share);
  return tr(`复制 ${hex}，占比 ${percent || '未测得'}`, `Copy ${hex}, coverage ${percent || 'unknown'}`);
}

function renderPalette() {
  dragIndex = -1;
  renderSource();
  const list = $('palette');
  if (!state.palette.length) {
    list.replaceChildren(
      el('li', { class: 'palette-empty' }, tr('色卡已清空，点击下方候选色、「+ 添加颜色」或「恢复自动色卡」',
        'Choose a candidate, add a color or reset the palette.')),
    );
    return;
  }
  list.replaceChildren(
    ...state.palette.map((p, index) => {
      const copyHex = () => copy(p.hex, tr(`已复制 ${p.hex}`, `Copied ${p.hex}`));
      const shareSpan = el('span', { class: 'sw-share' }, pct(p.share || 0));
      const hexBtn = el(
        'button',
        { class: 'sw-hex', type: 'button', title: tr('点击复制色值', 'Copy HEX'), onclick: copyHex },
        p.hex,
      );
      const colorBtn = el(
        'button',
        {
          class: 'sw-color',
          type: 'button',
          draggable: 'true',
          title: tr(`点击复制 ${p.hex} · 按住拖动可调整顺序`, `Click to copy ${p.hex} · Drag to reorder`),
          'aria-label': swatchLabel(p.hex, p.share),
          style: { background: p.hex, color: lightness(p.hex) > 0.18 ? '#101214' : '#fff' },
          onclick: copyHex,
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
        'aria-label': tr(`修改 ${p.role} 的颜色`, `Edit ${roleLabel(p)} color`),
        oninput: (e) => {
          const hex = e.target.value.toUpperCase();
          colorBtn.style.background = hex;
          colorBtn.style.color = lightness(hex) > 0.18 ? '#101214' : '#fff';
          hexBtn.textContent = hex;
          shareSpan.textContent = hex === p.hex ? pct(p.share) : '';
        },
        onchange: (e) => recolor(p, e.target.value.toUpperCase()),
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
            const from = dragIndex;
            dragIndex = -1;
            reorderSwatch(from, index);
          },
        },
        colorBtn,
        el(
          'div',
          { class: 'sw-tools' },
          el('label', { class: 'sw-tool', title: tr('调色', 'Edit color') }, '✎', picker),
          el('button', { class: 'sw-tool', type: 'button', title: tr('移除此颜色', 'Remove color'), onclick: () => removeColor(index) }, '×'),
        ),
        el('input', {
          class: 'sw-role',
          value: roleLabel(p),
          maxlength: 20,
          'aria-label': tr('颜色用途', 'Color role'),
          oninput: (e) => {
            p.userRole = Boolean(e.target.value.trim());
            p.role = e.target.value.trim() || '颜色';
            markEdited(false);
          },
          onblur: (e) => {
            if (!e.target.value.trim()) e.target.value = roleLabel(p);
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
  const { candidates } = state.analysis;
  $('candidateList').replaceChildren(
    ...candidates.map((c) =>
      el('button', {
        class: `cand${used.has(c.hex) ? ' used' : ''}`,
        type: 'button',
        'aria-pressed': String(used.has(c.hex)),
        title: `${c.id} ${c.hex} · ${tr('面积', 'Coverage')} ${pct(c.share)} ` +
          (used.has(c.hex) ? tr('（点击移出色卡）', '(remove from palette)') : tr('（点击加入色卡）', '(add to palette)')),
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

function attentionImage(v) {
  if (!v.sheetBox) return el('img', {src:state.previewUrl, alt:''});
  const [x, y, right, bottom] = v.sheetBox;
  const width = right - x, height = bottom - y;
  const tile = el('canvas', {width, height});
  if (state.sample) {
    const k = state.sample.naturalWidth / 1536;
    tile.getContext('2d').drawImage(state.sample, x*k, y*k, width*k, height*k, 0, 0, width, height);
  }
  return tile;
}

function renderVisual(profiles = []) {
  const percent = v => v == null ? '—' : (100 * v).toFixed(1) + '%';
  const position = point => {
    if (!point) return '—';
    const [x, y] = point;
    const names = tr(['左上','上方','右上','左侧','中央','右侧','左下','下方','右下'],
      ['Top left','Top','Top right','Left','Center','Right','Bottom left','Bottom','Bottom right']);
    return names[Math.floor(y * 3) * 3 + Math.floor(x * 3)];
  };
  const metric = (label, value) => el('div', {}, el('dt', {}, label), el('dd', {}, value));
  $('visual').replaceChildren(...profiles.map((v, index) => {
    const title = tr('构图与细节', 'Composition and detail') + (profiles.length > 1 ? ' · ' + (index + 1) : '');
    if (!v.grid) return el('p', {class:'hint'}, title + tr(' · 可见像素不足',' · Too few visible pixels'));
    const cells = v.grid.map(cell => {
      const g = Math.round(cell.luma * 255);
      const style = cell.luma == null ? {} : {background: 'rgb(' + [g,g,g].join(',') + ')', color:g > 121 ? '#111' : '#fff'};
      return el('div', {style}, el('strong', {}, percent(cell.luma)), el('span', {}, percent(cell.detail)));
    });
    const items = [
      metric(tr('反差重心','Contrast center'), position(v.activityCenter)),
      metric(tr('低反差区域','Quiet area'), percent(v.quietFraction)),
      metric(tr('亮部重心','Bright center'), position(v.brightCenter)),
      metric(tr('暗部重心','Dark center'), position(v.darkCenter)),
      metric(tr('边缘密度','Edge density'), percent(v.edges.edgeDensity)),
      metric(tr('强边占比','Strong edges'), percent(v.edges.strongFraction)),
      metric(tr('水平边占比','Horizontal edges'), percent(v.edges.horizontalFraction)),
      metric(tr('高彩重心','Chroma center'), position(v.chromaCenter)),
    ];
    if (v.personRegions) {
      const names = {background:tr('背景','Background'), hair:tr('头发','Hair'),
        faceSkin:tr('面部皮肤','Face skin'), bodySkin:tr('身体皮肤','Body skin'), clothes:tr('服装','Clothing')};
      for (const [key, name] of Object.entries(names)) {
        const region = v.personRegions[key];
        if (region) items.push(metric(name + ' · ' + percent(region.share), region.tones.join(' / ')));
      }
    }
    const study = v.study;
    if (study) {
      const pair = (a,b) => [a,b].map(percent).join(' / ');
      const cloth = study.wardrobe;
      const light = study.light;
      if (study.primaryRegions) items.push(metric(tr('主角候选 · 服装中调','Main subject · clothing midtone'),
        study.primaryRegions.clothes?.tones[1] || '—'));
      if (cloth?.upper) items.push(metric(tr('衣物上 / 下','Clothing top / bottom'), cloth.upper.hex+' / '+cloth.lower.hex));
      if (cloth?.outerPanel) items.push(metric(tr('衣物中央 / 两侧','Clothing center / sides'),
        cloth.centerPanel.hex+' / '+cloth.outerPanel.hex));
      if (cloth?.patches) items.push(metric(tr('衣物色块','Clothing patches'), cloth.patches.map(p=>p.hex).join(' / ')));
      if (study.accents) {
        const names = {mouth:tr('嘴部','Mouth'),eye1:tr('眼周一','Eye 1'),eye2:tr('眼周二','Eye 2'),
          wristA:tr('手腕一','Wrist A'),wristB:tr('手腕二','Wrist B'),hair:tr('头发','Hair'),
          clothes:tr('服装','Clothing'),background:tr('背景','Background'),face:tr('脸区','Face')};
        for (const [key, label] of Object.entries(names)) {
          if (study.accents[key]) items.push(metric(label+tr('点色',' accent'), study.accents[key].hex));
        }
      }
      if (light) {
        items.push(metric(tr('主体减背景亮度','Subject minus background'),percent(light.subjectMinusBackground)),
          metric(tr('边缘减内部亮度','Rim minus core'),percent(light.rimMinusCore)),
          metric(tr('主体左减右亮度','Subject left minus right'),percent(light.leftMinusRight)));
        if (light.sharedTintRGB) items.push(metric(tr('共同偏色 RGB 偏差','Shared RGB tint offset'),light.sharedTintRGB.join(' / ')));
      }
      if (study.faceLight) items.push(metric(tr('脸部明暗跨度','Face tonal range'),percent(study.faceLight.range)));
      if (study.pose?.leanDeg != null) items.push(metric(tr('躯干倾角','Torso lean'),study.pose.leanDeg+'°'));
      if (study.convergence) items.push(metric(tr('汇聚点 X / Y','Convergence X / Y'),study.convergence.map(percent).join(' / ')));
      if (study.frame) items.push(metric(tr('平坦区 / 暗细线','Flat areas / dark strokes'),pair(study.frame.flatShare,study.frame.inkShare)),
        metric(tr('细纹残差 / 硬边','Fine residual / hard edges'),pair(study.frame.fineResidual,study.frame.hardEdgeShare)));
      if (study.subject && study.background) items.push(metric(tr('锐度 · 主体 / 背景','Sharpness · subject / background'),
        pair(study.subject.sharpness,study.background.sharpness)));
      const caveats = {faceMaskOnly:tr('仅有面部分区','Face mask only'),faceMaskConflict:tr('脸框与分区冲突','Face and mask disagree'),
        unseparated:tr('未分离主角','Subject not isolated'),partialOverlap:tr('主角遮罩可能不完整','Partial subject overlap'),
        noSegmentation:tr('无人物分区','No person mask')};
      if (study.warnings?.length) items.push(metric(tr('需复核','Review'),study.warnings.map(k=>caveats[k] || k).join(' · ')));
    }
    const face = v.portrait;
    const faceMarks = [];
    if (face) {
      const [x,y,r,b] = face.box;
      const pair = (samples, format) => samples.map(s => s ? format(s) : '—').join(' / ');
      items.push(metric(tr('脸框占幅','Face box area'), percent((r-x)*(b-y))),
        metric(tr('脸区暗 / 中 / 亮','Face dark / mid / light'), face.faceTones?.join(' / ') || '—'),
        metric(tr('面颊采样（左 / 右）','Cheek samples (L / R)'), pair(face.cheeks, s => s.hex)),
        metric(tr('面颊亮度','Cheek luma'), pair(face.cheeks, s => percent(s.luma))),
        metric(tr('眼周反差','Eye contrast'), pair(face.eyeRegions, s => percent(s.contrast))),
        metric(tr('嘴部区域','Mouth region'), face.mouthRegion?.hex || '—'),
        metric(tr('脸部下方','Below face'), face.belowFace?.hex || '—'),
        metric(tr('两侧环境','Side regions'), pair(face.sideRegions, s => s.hex)));
      faceMarks.push(el('i', {class:'face-box', style:{left:x*100+'%', top:y*100+'%',
        width:(r-x)*100+'%', height:(b-y)*100+'%'}}));
      for (const point of face.eyeLine.filter(Boolean)) {
        faceMarks.push(el('i', {class:'eye-point', style:{left:point[0]*100+'%', top:point[1]*100+'%'}}));
      }
    }
    const attention = v.attention;
    if (attention) {
      items.push(metric(tr('左右镜像相关','Mirror correlation'), attention.mirrorX ?? '—'),
        metric(tr('长线方向','Line angles'), attention.axes.map(a => a.angle + '°').join(' / ') || '—'),
        metric(tr('局部亮斑','Bright spots'), percent(attention.brightGlints)),
        metric(tr('细纹反差','Microcontrast'), percent(attention.microContrast)));
    }
    const locations = Object.entries(v.colorCells || {}).map(([hex, shares]) => {
      const peak = Math.max(...shares);
      const i = shares.indexOf(peak);
      const zone = peak >= .5 ? position([(i % 3 + .5) / 3, (Math.floor(i / 3) + .5) / 3]) : tr('多区', 'Spread');
      return el('span', {}, el('i', {style:{background:hex}}), hex + ' · ' + zone);
    });
    return el('details', {class:'visual-report'},
      el('summary', {}, title),
      el('div', {class:'visual-layout'}, el('div', {class:'visual-grid'}, ...cells), el('dl', {}, ...items)),
      el('p', {class:'hint'}, tr('九宫格上行为亮度，下行为相邻像素的平均亮度差。— 表示数据不足。',
        'Each cell shows luma above mean neighbor contrast. A dash means insufficient data.')),
      face || attention?.peaks.length ? el('div', {class:'attention-map'},
        attentionImage(v), ...faceMarks,
        ...(attention?.peaks || []).map(({xy}, i) => el('span', {
          title: position(xy), style:{left:xy[0]*100+'%', top:xy[1]*100+'%'}
        }, String(i+1)))) : null,
      study ? el('p', {class:'hint'}, tr('衣物分区和点色是位置采样，阴影、遮挡或邻近物体都可能影响结果。','Clothing zones and accents are spatial samples. Shadows, occlusion or nearby objects can affect them.')) : null,
      v.personRegions ? el('p', {class:'hint'}, tr('分区色按暗、中、亮排列。占比仅统计高置信像素，遮挡可能导致误分。','Region tones run dark to light. Shares include confident pixels only. Occlusion can affect estimates.')) : null,
      face ? el('p', {class:'hint'}, tr('青框和圆点为估计脸框和眼位。按画面左右采样，可能包含遮挡物。','Cyan marks estimate face and eye positions. Samples follow image left and right and may include occlusions.')) : null,
      attention?.peaks.length ? el('p', {class:'hint'}, tr('按局部反差排列的显著点，可能位于物体边缘。','Local contrast peaks in rank order. Some fall on edges.')) : null,
      el('div', {class:'color-locations'}, ...locations),
      el('p', {class:'hint'}, tr('细节尺度（1 / 4 / 16 像素）','Contrast at 1 / 4 / 16 px') + ' · ' +
        v.texture.map(percent).join(' / ') + '   (' + v.size.join(' × ') + ')'));
  }));
}

function renderEvidence() {
  const report = $('evidence');
  const data = state.analysis.styleEvidence;
  report.replaceChildren();
  if (!data) return;
  const kinds = tr({neutral:'含中性色', analogous:'邻近色', opposing:'对向色', distinct:'异色相'},
                   {neutral:'Neutral pair', analogous:'Analogous', opposing:'Opposing', distinct:'Distinct'});
  const signed = n => (n > 0 ? '+' : '') + n.toFixed(2);
  const chip = hex => el('span', {}, el('i', {style:{background:hex}}), hex);
  const direction = data.portraitDirection;
  if (direction?.zh && direction?.en) {
    const {expression, figure, avoid} = tr(direction.zh, direction.en);
    const positive = [expression, figure].join(' ');
    report.append(el('details', {class:'visual-report portrait-direction'},
      el('summary', {}, tr('成年女性人像 · 自然神态与体态','Adult portrait · natural expression and posture')),
      el('p', {class:'hint'}, tr('可选创作偏好。仅用于明确成年的女性人像，按可见部位取用。','Optional direction for adult women only. Use visible features only.')),
      el('p', {}, expression), el('p', {}, figure),
      el('button', {type:'button',class:'small',onclick:()=>copy(positive)},tr('复制正向引导','Copy direction')),
      el('p', {}, tr('避免：','Avoid: ') + avoid),
      el('button', {type:'button',class:'small',onclick:()=>copy(avoid)},tr('复制避免项','Copy exclusions'))));
  }
  const marks = [...data.suspectedMarks, ...(data.modelExcluded || [])];
  if (marks.length) {
    report.append(el('p', {}, tr('疑似附加标记 · ', 'Possible overlays · ') + marks.join(' ')),
      el('button', {class:'small', type:'button', onclick:() => {
        state.palette = structuredClone(data.palette);
        markEdited();
      }}, tr('采用过滤后的建议色卡', 'Apply filtered palette')));
  }
  report.append(el('details', {class:'visual-report'},
    el('summary', {}, tr('配色关系 · 基准 ', 'Color relationships · base ') + data.base),
    el('p', {class:'hint'}, tr('相对基准色的明度差、彩度差和面积比。手动改色不会改变原图测量。',
      'Lightness, chroma and area relative to the base. Measurements describe the reference.')),
    ...data.pairs.map(pair => el('div', {class:'color-locations'}, chip(pair.hex),
      kinds[pair.relation] + ' · ΔL ' + signed(pair.lightnessDelta) + ' · ΔC ' + signed(pair.chromaDelta)
      + ' · ×' + Number(pair.areaRatio.toPrecision(3))))));
}

function renderStats() {
  renderEvidence();
  renderVisual(state.analysis.visual);
  const { stats: s, labels: l, candidates } = state.analysis;
  const regions = state.analysis.regions;
  $('regions').replaceChildren();
  if (regions) {
    const { center, border, horizontal, vertical } = regions;
    $('regions').append(el('p', {}, tr('中心 / 边缘', 'Center / border') + '  ' + (center || '—') + ' / ' + (border || '—')));
    for (const [axis, colors] of [['→', horizontal], ['↓', vertical]]) {
      const stops = colors.map(c => c || 'transparent').join(', ');
      const value = 'linear-gradient(' + (axis === '→' ? '90' : '180') + 'deg, ' + stops + ')';
      $('regions').append(el('button', { type:'button', title: value, onclick: () => copy(value),
        style: { width:'100%', marginBottom:'6px', background:'linear-gradient(90deg, ' + stops + ')', color:'white', textShadow:'0 1px 4px black' }
      }, axis + tr(' 复制分区渐变', ' Copy band gradient')));
    }
  }
  const warm = pct(s.warm_share) || '0%';
  const cool = pct(s.cool_share) || '0%';
  $('stats').replaceChildren(
    statCard(tr('明度', 'Brightness'), measurement(l.brightness), `L ${s.mean_l.toFixed(2)}`),
    statCard(tr('反差', 'Contrast'), measurement(l.contrast), `${s.p5.toFixed(2)} – ${s.p95.toFixed(2)}`),
    statCard(tr('饱和度', 'Saturation'), measurement(l.saturation), `C ${s.mean_c.toFixed(3)}`),
    statCard(tr('冷暖', 'Warm / cool'), measurement(l.temperature), tr(`暖 ${warm} · 冷 ${cool}`, `${warm} / ${cool}`)),
  );
  $('areaBar').replaceChildren(
    ...candidates.map((c) =>
      el('span', { title: `${c.hex} ${pct(c.share)}`, style: { background: c.hex, flex: `${c.share} 0 0` } }),
    ),
  );
  const tone = [
    ['tone-shadow', tr('暗部', 'Shadows'), s.shadow_share],
    ['tone-mid', tr('中间调', 'Midtones'), s.mid_share],
    ['tone-high', tr('亮部', 'Highlights'), s.highlight_share],
  ];
  $('toneBar').replaceChildren(
    ...tone
      .filter(([, , v]) => v > 0)
      .map(([cls, name, v]) =>
        el('span', { class: cls, title: `${name} ${pct(v)}`, style: { flex: `${v} 0 0` } },
          el('span', { class: 'tone-label' }, name), el('span', { class: 'tone-share' }, pct(v))),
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
    if (document.activeElement !== input) {
      input.value = key === 'category' ? categoryLabel(state.card[key], 'zh') : state.card[key] || '';
    }
  }
  const showEn = Boolean(state.card.prefixEn) || $('langSelect').value === 'bilingual';
  $('prefixEnField').hidden = !showEn;
  const badge = $('modelBadge');
  badge.textContent = state.model || tr('手动编辑', 'Manual');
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
    button.setAttribute('aria-pressed', String(button.dataset.lang === state.lang));
  }
  const text = promptText();
  $('promptOut').textContent = text || tr('（色卡和风格前缀都为空）', 'Add a color or write a style prefix.');
  $('copyPromptBtn').disabled = !text;
  const hasColors = state.palette.length > 0;
  $('downloadPngBtn').disabled = exporting || !hasColors;
  $('copyCssBtn').disabled = !hasColors;
}

function renderModelChip() {
  const chip = $('modelChip');
  const text = $('modelChipText');
  const s = state.settings;
  const hosted = Boolean(s?.hosted);
  $('settingsBtn').hidden = hosted;
  $('apiGuideBtn').hidden = !hosted;
  chip.disabled = hosted;
  if (hosted) {
    document.body.classList.add('hosted');
    $('brandSub').textContent = tr('个人工作台', 'Personal workspace');
    chip.title = modelReady()
      ? tr('模型由服务器统一配置', 'Model configured on the server')
      : tr('如需 AI 风格提取，请在服务器配置模型', 'Configure a model on the server to use AI style extraction.');
    $('privacyNote').textContent = tr(
      '图片上传到你的服务器取色，仅点「提取风格」时转发给模型。上限 20 MiB、2400 万像素。',
      'Your server measures the colors. Only Extract style sends the image to a model. Limit: 20 MiB, 24 MP.',
    );
  } else {
    $('privacyNote').textContent = tr(
      '取色和测量都在本机完成。只有点「提取风格」时，图片才会发给你配置的模型。',
      'Colors are measured locally. Only Extract style sends the image to your model.',
    );
  }
  if (modelReady()) {
    const provider = PROVIDER_LABELS[s.provider] || tr('OpenAI 兼容', 'OpenAI compatible');
    text.textContent = `${s.model} · ${provider}`;
    chip.classList.remove('warn');
  } else {
    text.textContent = hosted
      ? tr('取色模式', 'Palette mode')
      : s?.model ? `${s.model} · ${tr('未填 API Key', 'Missing API key')}` : tr('未配置模型', 'No model configured');
    chip.classList.toggle('warn', !hosted);
  }
}

function updateHistoryCount() {
  const items = readHistory();
  for (const id of originals.keys()) {
    if (!items.some((item) => item.id === id)) originals.delete(id);
  }
  const n = items.length;
  const pill = $('historyCount');
  pill.hidden = n === 0;
  pill.textContent = String(n);
}

// ---------- palette editing ----------
function markEdited(rerender = true) {
  resetSeq++;
  state.source = 'edited';
  renderSource();
  if (rerender) {
    renderPalette();
    renderCandidates();
  }
  renderPrompt();
  scheduleHistorySave();
}

async function updateShare(swatch) {
  const { hex } = swatch;
  try {
    const candidate = state.analysis.candidates.find((c) => c.hex === hex);
    if (!candidate && state.thumbnailOnly) return;
    const { share } = candidate || await callWithImage('/api/locate', { hex });
    const index = state.palette.indexOf(swatch);
    if (index < 0 || swatch.hex !== hex) return;
    swatch.share = share;
    const button = $('palette').children[index].querySelector('.sw-color');
    button.querySelector('.sw-share').textContent = pct(share);
    button.setAttribute('aria-label', swatchLabel(hex, share));
    scheduleHistorySave();
  } catch (err) {
    if (err.name !== 'AbortError') toast(tr('无法测量颜色占比：', 'Cannot measure coverage: ') + err.message);
  }
}

function nextRoleName(base) {
  const used = new Set(state.palette.map((p) => p.role));
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(`${base} ${n}`)) n++;
  return `${base} ${n}`;
}

function addColor(hex, baseRole) {
  if (state.palette.some((p) => p.hex === hex)) return toast(tr(`${hex} 已在色卡里`, `${hex} is already in the palette.`));
  if (state.palette.length >= 12) return toast(tr('色卡最多 12 个颜色', 'The palette holds up to 12 colors.'));
  const swatch = { id: '', role: nextRoleName(baseRole), hex, share: null };
  state.palette.push(swatch);
  markEdited();
  updateShare(swatch);
  toast(tr(`已加入 ${hex}`, `Added ${hex}`));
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

function recolor(swatch, hex) {
  if (state.palette.some((p) => p !== swatch && p.hex === hex)) {
    renderPalette();
    return toast(tr(`${hex} 已在色卡里`, `${hex} is already in the palette.`));
  }
  Object.assign(swatch, { id: '', hex, share: null });
  markEdited();
  updateShare(swatch);
}

function toggleCandidate(c) {
  const index = state.palette.findIndex((p) => p.hex === c.hex);
  if (index >= 0) return removeColor(index);
  if (state.palette.length >= 12) return toast(tr('色卡最多 12 个颜色', 'The palette holds up to 12 colors.'));
  const base = c.L < 0.3 ? '暗部' : c.L > 0.85 ? '高光' : '辅助色';
  state.palette.push({ id: c.id, role: nextRoleName(base), hex: c.hex, share: c.share });
  markEdited();
}

async function resetPalette() {
  if (!state.id || state.thumbnailOnly || state.busy || loading) return;
  const seq = ++resetSeq;
  try {
    const count = $('countSelect').value;
    const { palette, styleEvidence } = await callWithImage('/api/palette', { count });
    if (seq !== resetSeq) return;
    state.analysis.styleEvidence = styleEvidence;
    state.palette = palette;
    state.source = 'auto';
    renderPalette();
    renderCandidates();
    renderStats();
    renderPrompt();
    scheduleHistorySave();
  } catch (err) {
    if (seq === resetSeq && err.name !== 'AbortError') toast(err.message);
  }
}

// ---------- image loading ----------
function updateControls() {
  const locked = loading || Boolean(state.busy);
  $('extractBtn').disabled = !state.id || state.thumbnailOnly || locked;
  $('sampleBtn').disabled = loading;
  $('cancelBtn').hidden = !state.busy;
  $('countSelect').disabled = state.thumbnailOnly || locked;
  $('resetPaletteBtn').disabled = state.thumbnailOnly || locked;
  $('langSelect').disabled = locked;
  $('description').disabled = locked;
  $('resultBody').inert = locked;
  $('pickHint').hidden = !state.sample || state.thumbnailOnly || locked;
  $('preview').classList.toggle('can-sample', !$('pickHint').hidden);
  $('archiveNotice').hidden = !state.thumbnailOnly;
  $('attachBtn').disabled = locked;
  $('saveSource').disabled = state.thumbnailOnly || locked;
  $('detail').disabled = locked;
  $('jointBtn').disabled = locked;
  $('excludeBtn').disabled = $('pickHint').hidden;
  $('cropBtn').disabled = $('pickHint').hidden;
  $('fullBtn').disabled = locked;
  if (locked) stopCrop();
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

async function loadFile(file, restore = null, thumbnailOnly = false, joint = 1) {
  if (!file || !(file.type || '').startsWith('image/')) return toast(tr('请选择图片文件', 'Choose an image file.'));
  flushHistorySave();
  imageController.abort();
  imageController = new AbortController();
  const { signal } = imageController;
  state.busy?.abort();
  state.busy = null;
  loading = true;
  updateControls();
  hideLoupe();
  if (thumbnailOnly) setStatus('正在恢复记录…', 'busy', 'Restoring card…');
  else setStatus('正在分析像素…', 'busy', 'Analyzing pixels…');
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    const archived = thumbnailOnly && Boolean(restore?.candidates && restore.stats && restore.labels);
    const [result, sample] = await Promise.all([
      archived ? restore : analyzeFile(file, signal, restore ? Boolean(restore.detail) : $('detail').checked, thumbnailOnly ? 1 : restore?.joint || joint),
      image.decode().then(() => image, () => null),
    ]);
    if (signal.aborted) return;
    if (restore && !thumbnailOnly && !matchesOriginal(restore, result)) {
      setStatus('这张图片与历史记录不符，请选择原始文件。', 'error',
        'This image does not match the saved card. Choose the original file.');
      return;
    }
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    $('fullBtn').hidden = file !== cropped;
    if (file !== cropped) original = cropped = null;
    state.previewUrl = url;
    state.sample = sample;
    showPreview(state.previewUrl);
    $('sourceMeta').hidden = false;
    $('imgMeta').textContent = result.width && result.height ? `${result.width} × ${result.height}` : '';
    Object.assign(state, {
      id: archived ? null : result.id,
      file,
      fileName: restore?.fileName || file.name || 'image',
      analysis: { ...result, joint: restore?.joint || joint },
      thumbnailOnly,
      palette: restore?.palette || result.palette,
      source: restore?.source || 'auto',
      card: restore?.card || null,
      model: restore?.model || '',
      lang: restore?.lang || ($('langSelect').value === 'en' ? 'en' : 'zh'),
      historyId: restore?.id || null,
    });
    renderAll();
    if (thumbnailOnly) {
      setStatus('已恢复存档色卡和测量值。', '', 'Restored the saved palette and measurements.');
    } else if (restore) {
      if (state.historyId) rememberOriginal(state.historyId, file);
      for (const p of state.palette) {
        if (p.share == null) updateShare(p);
      }
      if (!restore.sha256) scheduleHistorySave();
      setStatus('已关联原图，保留了色卡和编辑内容。', '', 'Original attached. Your palette and edits are preserved.');
    } else {
      const n = result.candidates.length;
      setStatus(`像素分析完成：${result.width}×${result.height}，识别出 ${n} 个候选色`, '',
        `Analysis complete · ${n} candidate color${n === 1 ? '' : 's'} found`);
    }
  } catch (err) {
    if (!signal.aborted && restore && originals.get(restore.id) === file) {
      // A File can become unreadable if the source was moved or edited on disk.
      originals.delete(restore.id);
      return restoreHistory(restore);
    }
    if (!signal.aborted) setStatus(err.message, 'error');
  } finally {
    if (url !== state.previewUrl) URL.revokeObjectURL(url);
    if (!signal.aborted) {
      loading = false;
      updateControls();
    }
  }
}

// Crop in source pixels so sampling, export and model input use the same region.
let selecting = false, anchor = null, original = null, cropped = null, originalCount = 1;

function stopCrop() {
  selecting = false;
  anchor = null;
  $('selection').hidden = true;
  $('preview').classList.remove('selecting');
  $('excludeBtn').setAttribute('aria-pressed', 'false');
  $('cropBtn').setAttribute('aria-pressed', 'false');
}

function bindCrop() {
  const img = $('preview');
  const point = (event) => {
    const r = img.getBoundingClientRect();
    return [Math.max(0, Math.min(1, (event.clientX - r.left) / r.width)),
            Math.max(0, Math.min(1, (event.clientY - r.top) / r.height))];
  };
  $('fullBtn').onclick = () => loadFile(original, null, false, originalCount);
  $('cropBtn').onclick = $('excludeBtn').onclick = e => {
    const mode = e.currentTarget.id;
    if (selecting === mode) return stopCrop();
    stopCrop();
    selecting = mode;
    hideLoupe();
    img.classList.add('selecting');
    $(mode).setAttribute('aria-pressed', 'true');
    if (mode === 'excludeBtn') return toast(tr('拖动排除干扰区域，按 Esc 取消。', 'Drag to exclude an area. Esc cancels.'));
    toast(tr('拖动选择区域，松开后分析。按 Esc 取消。', 'Drag to analyze an area. Esc cancels.'));
  };
  window.addEventListener('keydown', e => { if (e.key === 'Escape') stopCrop(); });
  img.onpointerdown = e => {
    if (!selecting || !e.isPrimary) return;
    img.setPointerCapture(e.pointerId);
    anchor = point(e);
  };
  img.onpointercancel = stopCrop;
  img.onpointermove = e => {
    if (!anchor || !e.isPrimary) return;
    const [x, y] = point(e);
    const [a, b] = anchor;
    const r = img.getBoundingClientRect();
    $('selection').hidden = false;
    Object.assign($('selection').style, {
      left: img.offsetLeft + Math.min(a, x) * r.width + 'px',
      top: img.offsetTop + Math.min(b, y) * r.height + 'px',
      width: Math.abs(a-x) * r.width + 'px', height: Math.abs(b-y) * r.height + 'px',
    });
  };
  img.onpointerup = e => {
    if (!anchor || !e.isPrimary) return;
    const [a,b] = anchor, [x,y] = point(e);
    anchor = null;
    const { naturalWidth: w, naturalHeight: h } = state.sample;
    const left = Math.floor(Math.min(a,x)*w), top = Math.floor(Math.min(b,y)*h);
    const width = Math.ceil(Math.max(a,x)*w)-left, height = Math.ceil(Math.max(b,y)*h)-top;
    if (width < 2 || height < 2) return;
    const mode = selecting;
    const mask = mode === 'excludeBtn';
    const canvas = el('canvas', mask ? {width:w, height:h} : {width, height});
    const ctx = canvas.getContext('2d');
    if (!ctx) return stopCrop();
    if (mask) {
      ctx.drawImage(state.sample, 0, 0);
      ctx.clearRect(left, top, width, height);
    } else ctx.drawImage(state.sample, left, top, width, height, 0, 0, width, height);
    const signal = imageController.signal;
    canvas.toBlob(blob => {
      if (signal.aborted || selecting !== mode) return;
      stopCrop();
      if (!blob) return toast(tr('无法生成选区', 'Cannot crop this area.'));
      if (!original) originalCount = state.analysis.joint;
      original ||= state.file;
      cropped = new File([blob], mask ? 'masked.png' : 'crop.png', {type: blob.type});
      loadFile(cropped, null, false, mask ? state.analysis.joint : 1);
    });
  };
}

// ---------- eyedropper ----------
const pixel = el('canvas', { width: 1, height: 1 }).getContext('2d', { willReadFrequently: true });

function samplePoint(event) {
  const img = $('preview');
  const { sample } = state;
  if (selecting || !sample || loading || state.busy || state.thumbnailOnly) return null;
  const rect = img.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const x = Math.floor(((event.clientX - rect.left) / rect.width) * sample.naturalWidth);
  const y = Math.floor(((event.clientY - rect.top) / rect.height) * sample.naturalHeight);
  if (x < 0 || y < 0 || x >= sample.naturalWidth || y >= sample.naturalHeight) return null;
  // Read one source pixel, not a mix of the two colors along an edge.
  pixel.clearRect(0, 0, 1, 1);
  pixel.drawImage(sample, x, y, 1, 1, 0, 0, 1, 1);
  const [r, g, b, a] = pixel.getImageData(0, 0, 1, 1).data;
  if (a < 128) return null;
  return '#' + [r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase();
}

let loupeFrame = 0;
function hideLoupe() {
  cancelAnimationFrame(loupeFrame);
  $('loupe').hidden = true;
}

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
  if (!state.id || state.thumbnailOnly || state.busy || loading) return;
  if (!modelReady()) {
    if (state.settings?.hosted) {
      setStatus('服务器暂未配置视觉模型，可继续取色、手动填写风格卡或导出。', 'error',
        'No server model configured. You can still sample colors, write a card and export.');
      return;
    }
    await openSettings(tr('请先配置支持图片输入的视觉模型', 'Choose a model that accepts images first.'));
    return;
  }
  const controller = new AbortController();
  resetSeq++;
  hideLoupe();
  state.busy = controller;
  updateControls();
  const started = Date.now();
  const model = state.settings.model;
  const tick = () => {
    const elapsed = Math.round((Date.now() - started) / 1000);
    if (state.busy === controller) {
      setStatus(`${model} 正在分析画面… ${elapsed} 秒`, 'busy', `${model} is analyzing the image… ${elapsed} s`);
    }
  };
  tick();
  const timer = setInterval(tick, 1000);
  try {
    const count = $('countSelect').value;
    const language = $('langSelect').value;
    const description = $('description').value;
    const result = await callWithImage('/api/extract', { count, language, description, joint:state.analysis.joint }, controller.signal);
    if (state.busy !== controller) return;
    flushHistorySave();
    resetSeq++;
    Object.assign(state, {
      analysis: { ...state.analysis, styleEvidence:result.styleEvidence || state.analysis.styleEvidence },
      card: result.card,
      palette: result.palette,
      source: 'model',
      model: result.model,
      lang: language === 'en' ? 'en' : 'zh',
      historyId: null,
    });
    renderAll();
    saveHistory();
    const retried = result.attempts > 1;
    setStatus(`提取完成，用时 ${result.seconds} 秒${retried ? '（模型修正过一次格式）' : ''}`, '',
      `Style extracted in ${result.seconds} s${retried ? ' after one format retry' : ''}.`);
  } catch (err) {
    if (state.busy !== controller) return;
    if (controller.signal.aborted) setStatus('已取消', '', 'Canceled');
    else setStatus(err.message, 'error');
  } finally {
    clearInterval(timer);
    if (state.busy === controller) {
      state.busy = null;
      updateControls();
    }
  }
}

// ---------- history ----------
function rememberOriginal(id, file) {
  originals.delete(id);
  originals.set(id, file);
  let bytes = 0;
  for (const original of originals.values()) bytes += original.size;
  while (bytes > ORIGINAL_BUDGET) {
    const oldest = originals.keys().next().value;
    bytes -= originals.get(oldest).size;
    originals.delete(oldest);
  }
}

function matchesOriginal(saved, result) {
  if (saved.sha256) return saved.sha256 === result.sha256;
  // Older entries predate fingerprints. Check their measured colors and areas.
  return saved.candidates?.length === result.candidates.length && saved.candidates.every((c, i) =>
    c.hex === result.candidates[i].hex && c.share === result.candidates[i].share);
}

function readHistory() {
  try {
    const items = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]');
    return Array.isArray(items) ? items.filter((item) => item?.id && Array.isArray(item.palette)) : [];
  } catch {
    return [];
  }
}

function writeHistory(items) {
  try {
    if (items.length) localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, HISTORY_MAX)));
    else localStorage.removeItem(HISTORY_KEY);
  } catch {
    toast(tr('无法更新历史记录，请检查浏览器存储权限或可用空间', 'Cannot save history. Check browser storage and available space.'));
    return false;
  }
  updateHistoryCount();
  return true;
}

function thumbnail() {
  const { sample } = state;
  if (!sample) return '';
  const scale = Math.min(1, 480 / Math.max(sample.naturalWidth, sample.naturalHeight));
  const thumb = el('canvas');
  thumb.width = Math.max(1, Math.round(sample.naturalWidth * scale));
  thumb.height = Math.max(1, Math.round(sample.naturalHeight * scale));
  const ctx = thumb.getContext('2d');
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(sample, 0, 0, thumb.width, thumb.height);
  // Keep flat artwork lossless and photos compact. Both formats preserve transparency.
  const png = thumb.toDataURL('image/png');
  return png.length < 120000 ? png : thumb.toDataURL('image/webp', 0.88);
}

let historyTimer = 0;
function cancelHistorySave() {
  clearTimeout(historyTimer);
  historyTimer = 0;
}

function saveHistory() {
  cancelHistorySave();
  if (!state.file) return false;
  const items = readHistory();
  const thumb = items.find((i) => i.id === state.historyId)?.thumb || thumbnail();
  if (!thumb) {
    toast(tr('浏览器无法生成缩略图，未存入历史记录', 'Could not create a thumbnail. History was not saved.'));
    return false;
  }
  const { candidates, stats, labels, sha256, width, height } = state.analysis;
  const previous = items.find(i => i.id === state.historyId);
  const entry = {
    favorite: previous?.favorite || false,
    tags: previous?.tags || '',
    id: state.historyId || `h${Date.now().toString(36)}`,
    time: Date.now(),
    fileName: state.fileName,
    styleEvidence: state.analysis.styleEvidence,
    visual: state.analysis.visual,
    regions: state.analysis.regions,
    joint: state.analysis.joint,
    detail: state.analysis.detail,
    sha256,
    width,
    height,
    thumb,
    card: state.card ? structuredClone(state.card) : null,
    palette: structuredClone(state.palette),
    candidates,
    stats,
    labels,
    source: state.source,
    model: state.model,
    lang: state.lang,
  };
  if (!writeHistory([entry, ...items.filter((i) => i.id !== entry.id)])) return false;
  state.historyId = entry.id;
  if (!state.thumbnailOnly) rememberOriginal(entry.id, state.file);
  return true;
}

function flushHistorySave() {
  if (historyTimer) saveHistory();
}

function scheduleHistorySave() {
  if (!state.historyId) return;
  cancelHistorySave();
  historyTimer = setTimeout(saveHistory, 800);
}

function resetClearConfirm() {
  clearTimeout(clearConfirmTimer);
  clearConfirmTimer = 0;
  $('clearHistoryBtn').textContent = tr('清空', 'Clear all');
}

const compared = new Set();

function libraryTools(item) {
  const update = (changes) => writeHistory(readHistory().map(i => i.id === item.id ? {...i, ...changes} : i));
  return el('div', {class:'library-actions'},
    el('button', {type:'button', class:'small', disabled:!state.file || loading || Boolean(state.busy),
      onclick:() => {
        $('historyDialog').close();
        applyStyle({ ...item.card, palette:item.palette });
      }}, tr('套用','Apply')),
    el('button', {type:'button', class:'small', 'aria-label':tr('收藏','Favorite'),
      'aria-pressed':String(Boolean(item.favorite)), onclick:() => {
        if (update({favorite:!item.favorite})) renderHistory();
      }}, item.favorite ? '★' : '☆'),
    el('input', {value:item.tags || '', maxlength:100, placeholder:tr('添加标签','Tags'),
      'aria-label':tr('标签','Tags'), onchange:e => update({tags:e.target.value.trim()})}),
    el('button', {type:'button', class:'small', 'aria-pressed':String(compared.has(item.id)), onclick:() => {
      if (compared.has(item.id)) compared.delete(item.id);
      else {
        if (compared.size === 3) compared.delete(compared.values().next().value);
        compared.add(item.id);
      }
      renderHistory();
    }}, tr('对比','Compare')));
}

function renderHistory() {
  resetClearConfirm();
  const all = readHistory();
  for (const id of compared) if (!all.some(i => i.id === id)) compared.delete(id);
  $('comparison').replaceChildren(...all.filter(i => compared.has(i.id)).map(i =>
    el('article', {}, el('strong', {}, i.card?.name || i.fileName),
      el('img', {src:i.thumb, alt:''}),
      ...i.palette.map(p => el('div', {}, el('i', {style:{background:p.hex}}), p.hex + ' ' + p.role)),
      el('p', {}, i.card?.prefix || ''))));
  const query = $('searchCards').value.trim().toLowerCase();
  const items = all.filter(i => ($('stars').getAttribute('aria-pressed') !== 'true' || i.favorite) &&
    [i.fileName, i.tags, ...Object.values(i.card || {}), ...i.palette.map(p => p.hex)].join(' ').toLowerCase().includes(query));
  $('exportSet').disabled = !items.length;
  $('exportSet').onclick = () => {
    const cards = items.map(i => {
      const { prefixEn, ...card } = i.card || {};
      return { ...card, prefix_en: prefixEn, tags:i.tags, palette:i.palette.map(({role, hex, share}) => ({role, hex, share})) };
    });
    download(new Blob([JSON.stringify({format:'coco-stylecard/1',cards}, null, 2)], {type:'application/json'}), 'styles.json');
  };
  $('historyEmpty').textContent = all.length ? tr('无匹配结果','No matching cards') : tr('还没有记录','No saved cards yet');
  $('historyEmpty').hidden = items.length > 0;
  $('clearHistoryBtn').hidden = !items.length || items.length !== all.length;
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
            el('div', { class: 'history-name' }, item.card?.name || item.fileName || tr('未命名色卡', 'Untitled palette')),
            el(
              'div',
              { class: 'history-sub' },
              el('span', {}, categoryLabel(item.card?.category) || tr(`${item.palette.length} 色`,
                `${item.palette.length} color${item.palette.length === 1 ? '' : 's'}`)),
              el('span', {}, new Date(item.time).toLocaleDateString(document.documentElement.lang)),
            ),
          ),
        ),
        libraryTools(item),
        el(
          'button',
          {
            class: 'history-del',
            type: 'button',
            onclick: () => {
              if (!writeHistory(readHistory().filter((i) => i.id !== item.id))) return;
              if (state.historyId === item.id) {
                cancelHistorySave();
                state.historyId = null;
              }
              renderHistory();
            },
          },
          tr('删除', 'Delete'),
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
  const original = originals.get(item.id);
  if (original) return loadFile(original, item);
  if (!item.thumb) return toast(tr('这条记录没有缩略图', 'This entry has no thumbnail.'));
  try {
    const blob = dataUrlToBlob(item.thumb);
    await loadFile(new File([blob], item.fileName || 'history.jpg', { type: blob.type }), item, true);
  } catch (err) {
    toast(tr('无法恢复：', 'Cannot restore: ') + err.message);
  }
}

// ---------- settings ----------
function updateProviderHints(provider) {
  const s = state.settings || DEFAULT_SETTINGS;
  const form = $('settingsForm');
  form.baseUrl.placeholder = tr('默认：', 'Default: ') + (s.defaultBaseUrls[provider] || '');
  $('baseUrlHint').textContent = tr(...(BASE_URL_HINTS[provider] || BASE_URL_HINTS.openai));
}

function updateKeyUi() {
  const s = state.settings || DEFAULT_SETTINGS;
  const input = $('apiKeyInput');
  const clearBtn = $('clearKeyBtn');
  clearBtn.hidden = !s.hasKey;
  if (state.pendingClearKey) {
    input.placeholder = tr('保存后将清除已保存的 API Key（也可直接粘贴新 Key）', 'Save to clear the key, or paste a new one');
    clearBtn.textContent = tr('撤销清除', 'Undo');
  } else {
    input.placeholder = s.hasKey
      ? tr(`已保存（${s.keyHint}），留空则不修改`, 'Leave blank to keep the saved key')
      : tr('粘贴 API Key（本地模型可留空）', 'API key (optional for local models)');
    clearBtn.textContent = tr('清除已保存 Key', 'Clear saved key');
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
  const current = $('modelInput').value.trim();
  $('modelPickerTitle').textContent =
    q && !visible.length
      ? tr('列表中无匹配项，可手动填写模型名。', 'No matches. You can enter a model ID manually.')
      : q && visible.length < models.length
      ? tr(`匹配 ${visible.length} / ${models.length} 个模型（点击选用）`, `Matching ${visible.length} of ${models.length} models`)
      : tr(`共 ${models.length} 个可用模型（点击选用）`, `Choose a model (${models.length} available)`);
  $('modelChips').replaceChildren(
    ...visible.map((name) =>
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

function resetModelList() {
  modelRequest?.abort();
  modelRequest = null;
  state.fetchedModels = [];
  $('modelPicker').hidden = true;
  $('modelChips').replaceChildren();
  $('loadModelsBtn').disabled = false;
  $('loadModelsBtn').textContent = tr('获取列表', 'List models');
  setSettingsFeedback('');
}

function fillSettingsForm() {
  const form = $('settingsForm');
  const s = state.settings || DEFAULT_SETTINGS;
  state.pendingClearKey = false;
  form.provider.value = s.provider;
  form.baseUrl.value = s.baseUrl;
  form.apiKey.value = '';
  form.apiKey.type = 'password';
  $('toggleKeyBtn').textContent = tr('显示', 'Show');
  form.model.value = s.model;
  form.temperature.value = s.temperature === '' ? '' : s.temperature;
  $('configPath').textContent = s.configPath ? tr('配置文件：', 'Config file: ') + s.configPath : '';
  updateProviderHints(s.provider);
  updateKeyUi();
  resetModelList();
}

async function openSettings(message = '') {
  if (state.settings?.hosted) return;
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
  $('settingsDialog').querySelector('.dialog-body').scrollTop = 0;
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

function renderApiExample() {
  const endpoint = `${location.origin}/v1/${$('apiMethod').value}?count=5&language=${$('langSelect').value}&format=json`;
  const secured = state.settings.apiTokenRequired;
  $('apiAccess').textContent = secured
    ? tr('此服务器的 API 需要独立令牌。在调用端设置 STYLECARD_API_TOKEN，不要填写模型 Key。',
      'Set STYLECARD_API_TOKEN on the client. Use your server token, not your model key.')
    : tr('直接发送图片即可，无需令牌。示例默认使用当前服务器。', 'Send an image directly to this server. No token is required.');
  $('apiExample').textContent = [
    'curl -H "Content-Type: image/jpeg"',
    ...(secured ? ['  -H "Authorization: Bearer $STYLECARD_API_TOKEN"'] : []),
    '  --data-binary "@reference.jpg"',
    `  "${endpoint}"`,
  ].join(' \\\n');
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

async function applyCard(file) {
  if (!file || loading || state.busy) return;
  const signal = imageController.signal;
  try {
    if (file.size > 5 * 1024 * 1024) throw new Error();
    const doc = JSON.parse(await file.text());
    if (signal.aborted || state.busy) return;
    if (doc.format === 'coco-stylecard/1' && Array.isArray(doc.cards) && doc.cards.length && doc.cards.length <= HISTORY_MAX) {
      $('packList').replaceChildren(...doc.cards.map((entry, idx) => el('button', {
        type:'button', onclick:() => {
          $('packDialog').close();
          if (!signal.aborted) applyStyle(entry);
        }
      }, [String(idx + 1), entry.name, entry.tags, entry.prefix?.slice(0,50)].filter(Boolean).join(' · '))));
      $('packDialog').showModal();
    } else applyStyle(doc);
  } catch {
    toast(tr('请选择有效的风格卡 JSON','Choose a valid style card JSON file.'));
  }
}

function applyStyle(doc) {
  if (state.busy || loading || !state.file) return;
  try {
    if (!Array.isArray(doc.palette) || doc.palette.length > 12) throw new Error();
    const palette = doc.palette.map(p => {
      if (typeof p.hex !== 'string' || !/^#[0-9a-f]{6}$/i.test(p.hex) || typeof p.role !== 'string') throw new Error();
      return {role:p.role.slice(0,20), hex:p.hex.toUpperCase(), share:null};
    });
    if (new Set(palette.map(p => p.hex)).size !== palette.length) throw new Error();
    const card = {};
    for (const key of CARD_FIELDS) {
      const value = key === 'prefixEn' ? doc.prefix_en ?? doc.prefixEn : doc[key];
      if (typeof value === 'string') card[key] = value.slice(0,2000);
    }
    if (!palette.length && !Object.keys(card).length) throw new Error();
    flushHistorySave();
    Object.assign(state, {palette, card:Object.keys(card).length ? card : null, historyId:null, model:''});
    markEdited(false);
    renderAll();
    palette.forEach(updateShare);
    toast(tr('已应用为新版本，请存入历史','Applied as a new draft. Save it to history to keep it.'));
  } catch {
    toast(tr('请选择有效的风格卡 JSON','Choose a valid style card JSON file.'));
  }
}

function bindEvents() {
  $('saveSource').onclick = () => download(state.file, state.file.name || 'reference.png');
  $('closePack').onclick = () => $('packDialog').close();
  $('promptMode').onchange = renderPrompt;
  const root = document.documentElement;
  try { root.classList.toggle('dark', localStorage.getItem('stylecard.theme') === 'dark'); } catch {}
  $('themeBtn').onclick = () => {
    const dark = root.classList.toggle('dark');
    try { localStorage.setItem('stylecard.theme', dark ? 'dark' : 'light'); } catch {}
  };
  $('copyVersion').onclick = () => {
    flushHistorySave();
    const previous = state.historyId;
    state.historyId = null;
    if (!saveHistory()) state.historyId = previous;
    else toast(tr('已另存版本','Saved a separate copy'));
  };
  $('importBtn').onclick = () => $('cardFile').click();
  $('cardFile').onchange = e => { applyCard(e.target.files[0]); e.target.value = ''; };
  $('searchCards').oninput = renderHistory;
  $('stars').onclick = e => {
    e.target.setAttribute('aria-pressed', String(e.target.getAttribute('aria-pressed') !== 'true'));
    renderHistory();
  };
  bindCrop();
  $('jointBtn').onclick = () => $('jointInput').click();
  $('jointInput').onchange = async e => {
    const files = [...e.target.files];
    e.target.value = '';
    if (files.length < 2 || files.length > 4) return toast(tr('请选择 2 至 4 张图片','Choose 2–4 images'));
    const signal = imageController.signal;
    const sheet = el('canvas', {width:1536, height:files.length === 2 ? 768 : 1536});
    const ctx = sheet.getContext('2d');
    ctx.imageSmoothingEnabled = false;
    try {
      for (const [i,file] of files.entries()) {
        const image = await createImageBitmap(file);
        const k = Math.min(1,768/image.width,768/image.height);
        const w = Math.max(1,Math.round(image.width*k)), h = Math.max(1,Math.round(image.height*k));
        ctx.drawImage(image, i%2*768+Math.floor((768-w)/2), Math.floor(i/2)*768+Math.floor((768-h)/2), w,h);
        image.close();
        if (signal.aborted) return;
      }
      const blob = await new Promise(resolve => sheet.toBlob(resolve));
      if (!blob) throw new Error();
      if (!signal.aborted && !state.busy) loadFile(new File([blob], 'joint.png', {type:blob.type}), null, false, files.length);
    } catch { toast(tr('无法读取这组图片','Could not read this image set')); }
  };
  const dropzone = $('dropzone');
  const fileInput = $('fileInput');
  $('uiLangBtn').addEventListener('click', () => renderLanguage(tr('en', 'zh')));
  $('sampleBtn').addEventListener('click', async () => {
    const image = $('sampleImage');
    const signal = imageController.signal;
    try {
      await image.decode();
      const canvas = el('canvas', { width: image.naturalWidth, height: image.naturalHeight });
      canvas.getContext('2d').drawImage(image, 0, 0);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (!blob) throw new Error();
      if (!signal.aborted && !loading) loadFile(new File([blob], 'Coco-Sunset.png', { type: blob.type }));
    } catch {
      toast(tr('示例图加载失败，请选择一张图片', 'Could not load the sample. Choose an image instead.'));
    }
  });
  dropzone.addEventListener('click', (e) => {
    if (!state.file) fileInput.click();
    else if (e.target === $('preview') && state.sample) {
      const hex = samplePoint(e);
      if (hex) addColor(hex, '取色');
    }
  });
  dropzone.addEventListener('keydown', (e) => {
    if (!state.file && (e.key === 'Enter' || e.key === ' ')) {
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
  $('attachBtn').addEventListener('click', () => $('originalInput').click());
  $('originalInput').addEventListener('change', (e) => {
    const [file] = e.target.files;
    e.target.value = '';
    if (!file || !state.thumbnailOnly || loading) return;
    const { fileName, palette, source, card, model, lang } = state;
    loadFile(file, { ...state.analysis, id: state.historyId, fileName, palette, source, card, model, lang });
  });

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
    if ($('settingsDialog').open || $('apiGuide').open || $('packDialog').open) return;
    const item = [...(e.clipboardData?.items || [])].find((i) => i.type.startsWith('image/'));
    if (!item) return;
    e.preventDefault();
    if ($('historyDialog').open) $('historyDialog').close();
    loadFile(item.getAsFile());
  });
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !document.querySelector('dialog[open]')) {
      if (!$('extractBtn').disabled) {
        e.preventDefault();
        extractStyle();
      }
    }
  });

  const preview = $('preview');
  preview.addEventListener('mousemove', onPreviewMove);
  preview.addEventListener('mouseleave', hideLoupe);
  window.addEventListener('scroll', hideLoupe, { passive: true });
  window.addEventListener('blur', hideLoupe);

  $('countSelect').addEventListener('change', () => {
    if (state.id && state.source === 'auto') resetPalette();
    else if (state.id) toast(tr('新的色卡数量会在下次提取时生效，也可点「恢复自动色卡」',
      'The new count applies on the next extraction. Choose Reset palette to apply it now.'));
  });
  $('langSelect').addEventListener('change', () => {
    outputChosen = true;
    state.lang = $('langSelect').value === 'en' ? 'en' : 'zh';
    if (state.card) renderCard();
    if (state.file) renderPrompt();
    scheduleHistorySave();
  });
  $('extractBtn').addEventListener('click', extractStyle);
  $('cancelBtn').addEventListener('click', () => state.busy?.abort());
  $('resetPaletteBtn').addEventListener('click', resetPalette);
  $('addColorBtn').addEventListener('click', () => $('addColorInput').click());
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
    scheduleHistorySave();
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
    outputChosen = true;
    state.lang = lang;
    renderPrompt();
    scheduleHistorySave();
  });
  $('copyPromptBtn').addEventListener('click', () => copy(promptText(), tr('提示词已复制', 'Prompt copied')));
  $('copyJsonBtn').addEventListener('click', () => copy(JSON.stringify(cardDocument(), null, 2), tr('JSON 已复制', 'JSON copied')));
  $('downloadJsonBtn').addEventListener('click', () =>
    download(
      new Blob([JSON.stringify(cardDocument(), null, 2) + '\n'], { type: 'application/json' }),
      `${safeName(state.card?.name || state.fileName)}.stylecard.json`,
    ),
  );
  $('copyCssBtn').addEventListener('click', () => copy(cssVariables(), tr('CSS 变量已复制', 'CSS variables copied')));
  $('saveHistoryBtn').addEventListener('click', () => {
    if (saveHistory()) toast(tr('已存入历史记录', 'Saved to history'));
  });
  $('downloadPngBtn').addEventListener('click', async () => {
    if (exporting || loading) return;
    if (!state.palette.length) return toast(tr('色卡是空的', 'The palette is empty.'));
    const btn = $('downloadPngBtn');
    const name = safeName(state.card?.name || state.fileName);
    const language = state.lang;
    const card = state.card && { ...state.card, category: categoryLabel(state.card.category, language), prefix: promptPrefix() };
    const palette = outputPalette();
    exporting = true;
    btn.disabled = true;
    btn.textContent = tr('生成中…', 'Rendering…');
    try {
      const archivedStats = state.thumbnailOnly ? state.analysis.stats : undefined;
      const blob = await callWithImage('/api/card', { card, palette, language, archivedStats });
      download(blob, `${name}.stylecard.png`);
    } catch (err) {
      if (err.name !== 'AbortError') toast(err.message);
    } finally {
      exporting = false;
      btn.disabled = !state.palette.length;
      btn.textContent = tr('下载色卡图', 'Download PNG');
    }
  });

  // Personal server controls
  const guide = $('apiGuide');
  closeOnBackdrop(guide);
  $('apiGuideBtn').addEventListener('click', () => {
    renderApiExample();
    guide.showModal();
  });
  $('apiMethod').addEventListener('change', renderApiExample);
  $('copyApiBtn').addEventListener('click', () => copy($('apiExample').textContent, tr('调用示例已复制', 'Example copied')));
  $('closeApiBtn').addEventListener('click', () => guide.close());

  // Settings dialog
  const settingsDialog = $('settingsDialog');
  closeOnBackdrop(settingsDialog);
  $('settingsBtn').addEventListener('click', () => openSettings());
  $('modelChip').addEventListener('click', () => openSettings());
  $('closeSettingsBtn').addEventListener('click', () => settingsDialog.close());
  $('closeSettingsIconBtn').addEventListener('click', () => settingsDialog.close());
  settingsDialog.addEventListener('close', () => {
    if (settingsDialog.open) return;
    resetModelList();
    $('apiKeyInput').value = '';
  });
  $('settingsForm').baseUrl.addEventListener('input', resetModelList);
  $('settingsForm').provider.addEventListener('change', (e) => {
    resetModelList();
    updateProviderHints(e.target.value);
  });
  $('toggleKeyBtn').addEventListener('click', () => {
    const input = $('apiKeyInput');
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    $('toggleKeyBtn').textContent = show ? tr('隐藏', 'Hide') : tr('显示', 'Show');
  });
  $('clearKeyBtn').addEventListener('click', () => {
    resetModelList();
    state.pendingClearKey = !state.pendingClearKey;
    if (state.pendingClearKey) $('apiKeyInput').value = '';
    updateKeyUi();
  });
  $('apiKeyInput').addEventListener('input', () => {
    resetModelList();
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
    resetModelList();
    const controller = new AbortController();
    modelRequest = controller;
    const button = $('loadModelsBtn');
    button.disabled = true;
    button.textContent = tr('获取中…', 'Loading…');
    try {
      const { models } = await api('/api/models', { method: 'POST', json: settingsPayload(), signal: controller.signal });
      if (controller.signal.aborted || !settingsDialog.open) return;
      state.fetchedModels = models;
      if (!models.length) {
        setSettingsFeedback(tr('连接成功，但接口没有返回模型列表，请手动填写模型名。',
          'Connected. The provider returned no models. Enter a model ID manually.'), 'ok');
      } else {
        if (!$('modelInput').value.trim()) $('modelInput').value = models[0];
        renderModelPicker();
        setSettingsFeedback(tr(`连接成功，获取到 ${models.length} 个模型，点击上方标签即可选用。`,
          `Connected. Select a model from the list above (${models.length} available).`), 'ok');
        $('modelPicker').scrollIntoView({ block: 'nearest' });
        document.querySelector('#modelChips .active')?.scrollIntoView({ block: 'nearest' });
      }
    } catch (err) {
      if (!controller.signal.aborted) setSettingsFeedback(err.message, 'error');
    } finally {
      if (modelRequest === controller) {
        modelRequest = null;
        button.disabled = false;
        button.textContent = tr('获取列表', 'List models');
      }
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
      toast(tr('设置已保存', 'Settings saved'));
    } catch (err) {
      setSettingsFeedback(err.message, 'error');
    } finally {
      saveBtn.disabled = false;
    }
  });

  // History dialog
  const historyDialog = $('historyDialog');
  closeOnBackdrop(historyDialog);
  window.addEventListener('pagehide', flushHistorySave);
  window.addEventListener('storage', (event) => {
    if (event.key && event.key !== HISTORY_KEY) return;
    if (state.historyId && !readHistory().some((entry) => entry.id === state.historyId)) {
      cancelHistorySave();
      state.historyId = null;
    }
    updateHistoryCount();
    if (historyDialog.open) renderHistory();
  });
  $('historyBtn').addEventListener('click', () => {
    flushHistorySave();
    renderHistory();
    historyDialog.showModal();
  });
  $('closeHistoryBtn').addEventListener('click', () => historyDialog.close());
  $('clearHistoryBtn').addEventListener('click', () => {
    if (!clearConfirmTimer) {
      $('clearHistoryBtn').textContent = tr('确定清空？', 'Clear history?');
      clearConfirmTimer = setTimeout(resetClearConfirm, 3000);
      return;
    }
    resetClearConfirm();
    if (!writeHistory([])) return;
    cancelHistorySave();
    state.historyId = null;
    renderHistory();
    toast(tr('历史记录已清空', 'History cleared'));
  });
}

async function init() {
  renderLanguage(uiLanguage);
  bindEvents();
  updateHistoryCount();
  try {
    state.settings = await api('/api/settings');
    renderModelChip();
  } catch (err) {
    $('modelChipText').textContent = tr('无法连接服务', 'Disconnected');
    setStatus(`无法连接 Coco StyleCard：${err.message}`, 'error', `Cannot reach Coco StyleCard: ${err.message}`);
  }
}

init();
