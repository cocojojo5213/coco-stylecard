const preference = 'stylecard.uiLanguage';

function initialLanguage() {
  try {
    const saved = localStorage.getItem(preference);
    if (saved === 'en' || saved === 'zh') return saved;
  } catch {}
  return navigator.language.toLowerCase().startsWith('zh') ? 'zh' : 'en';
}

export let uiLanguage = initialLanguage();
export const tr = (zh, en) => (uiLanguage === 'en' ? en : zh);

// Bind only static labels. Never replace form controls, user text or model output.
const labels = [];
for (const [attr, property] of Object.entries({
  'data-en': 'textContent',
  'data-en-placeholder': 'placeholder',
  'data-en-title': 'title',
  'data-en-alt': 'alt',
  'data-en-label': 'ariaLabel',
})) {
  for (const element of document.querySelectorAll(`[${attr}]`)) {
    labels.push({ element, property, zh: element[property], en: element.getAttribute(attr) });
  }
}

export function applyLanguage(language) {
  if (language !== uiLanguage) {
    try {
      localStorage.setItem(preference, language);
    } catch {}
  }
  uiLanguage = language;
  document.documentElement.lang = tr('zh-CN', 'en');
  for (const { element, property, zh, en } of labels) element[property] = tr(zh, en);
}

const measurements = {
  偏暗: 'Dark', 适中: 'Mid-key', 偏亮: 'Bright',
  低反差: 'Low', 中等反差: 'Medium', 高反差: 'High',
  近黑白: 'Monochrome', 低饱和: 'Low', 中等饱和: 'Medium', 高饱和: 'High',
  近中性: 'Neutral', 偏暖: 'Warm', 偏冷: 'Cool', 冷暖均衡: 'Balanced',
};

export function measurement(value) {
  return tr(value, measurements[value] || value);
}
