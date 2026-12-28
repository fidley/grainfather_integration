// Card strings live in translations/*.json under selector.<group>.options (hassfest-valid category).
const DOMAIN = 'grainfather';
const CATEGORY = 'selector';

const _resources = new Map();
const _pending = new Map();
const _listeners = new Set();
let _activeLanguage = null;

function _language(hass) {
  return String(hass?.language || hass?.locale?.language || 'en');
}

export function ensureTranslations(hass, onReady) {
  if (!hass?.callWS) return false;
  const language = _language(hass);
  if (_resources.has(language)) {
    _activeLanguage = language;
    return true;
  }
  if (onReady) _listeners.add(onReady);
  if (!_pending.has(language)) {
    const request = hass.callWS({
      type: 'frontend/get_translations',
      language,
      category: CATEGORY,
      integration: [DOMAIN],
    })
      .then((result) => result?.resources || {})
      .catch(() => ({}))
      .then((resources) => {
        _resources.set(language, resources);
        _pending.delete(language);
        _activeLanguage = language;
        const listeners = [..._listeners];
        _listeners.clear();
        listeners.forEach((listener) => listener());
      });
    _pending.set(language, request);
  }
  return false;
}

function _lookup(language, key) {
  const resources = _resources.get(language);
  if (!resources) return undefined;
  const [group, ...rest] = key.split('.');
  return resources[`component.${DOMAIN}.${CATEGORY}.${group}.options.${rest.join('.')}`];
}

function _format(text, placeholders) {
  if (!placeholders) return text;
  return text.replace(/\{(\w+)\}/g, (match, name) =>
    placeholders[name] != null ? String(placeholders[name]) : match);
}

export function t(hass, key, placeholders) {
  const language = hass ? _language(hass) : _activeLanguage;
  const text = _lookup(language, key);
  return _format(text ?? key.split('.').pop(), placeholders);
}

// For editor callbacks without hass; undefined lets HA fall back to the field name.
export function tEditor(key) {
  const text = _activeLanguage ? _lookup(_activeLanguage, key) : undefined;
  return text ?? undefined;
}

export function statusLabel(hass, status) {
  const normalized = String(status || 'unknown').toLowerCase();
  const text = _lookup(hass ? _language(hass) : _activeLanguage, `card_common.status_${normalized}`);
  return text ?? normalized;
}

export function densityUnitOptions(platoLabel = 'Plato', brixLabel = 'Brix', includeNone = false) {
  const options = [
    { value: 'default', label: tEditor('card_common.density_default') ?? 'default' },
    { value: 'sg', label: 'SG' },
    { value: 'plato', label: platoLabel },
    { value: 'brix', label: brixLabel },
  ];
  if (includeNone) {
    options.push({ value: 'none', label: tEditor('card_common.density_none') ?? 'Do not show' });
  }
  return options;
}
