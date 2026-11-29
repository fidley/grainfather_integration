import { LitElement, css, html, nothing } from 'https://unpkg.com/lit@3.3.3/index.js?module';
import { renderFermentationGraphs, sgToBrix, sgToPlato } from './grainfather-fermentation-graphs.js';

// ---------------------------------------------------------------------------
// Grainfather Fermentation Device Card
//
// Mimics the Grainfather controller display:
//   Active session  → Current Temp | Stage X/Y | Target Temp | Gravity
//   No session      → Current Temp | Gravity
//
// Config:
//   device   – required Grainfather fermentation device
//   temperature_entity – optional override sensor for current temperature
//   gravity_entity     – optional override sensor for gravity
//   density_unit – 'sg' | 'plato' | 'brix'  (default: 'sg')
// ---------------------------------------------------------------------------

const CARD_I18N = {
  en: {
    current_temp: 'CURRENT TEMP',
    target_temp: 'TARGET TEMP',
    gravity: 'GRAVITY',
    stage: 'STAGE',
    time_left: 'TIME LEFT',
    abv: '% Alc',
    total_time_left: 'Total time left',
    fermentation_steps: 'Fermentation steps',
    next_step: 'Next Step',
    no_session: 'No active session',
    no_active_brew_session: 'No active brew session',
    not_found: 'not found.',
    editor_pick_entity: 'Choose a Grainfather fermentation device.',
    unknown: '—',
  },
  de: {
    current_temp: 'AKTUELLE TEMP.',
    target_temp: 'ZIELTEMPERATUR',
    gravity: 'DICHTE',
    stage: 'STUFE',
    time_left: 'VERBLEIBEND',
    abv: '% Alk.',
    total_time_left: 'Gesamt verbleibend',
    fermentation_steps: 'Gärschritte',
    next_step: 'Nächster Schritt',
    no_session: 'Keine aktive Charge',
    no_active_brew_session: 'Keine aktive Brausession',
    not_found: 'nicht gefunden.',
    editor_pick_entity: 'Wähle ein Grainfather-Gärgerät.',
    unknown: '—',
  },
  pl: {
    current_temp: 'TEMP AKTUALNA',
    target_temp: 'TEMP DOCELOWA',
    gravity: 'GĘŚTOŚĆ',
    stage: 'ETAP',
    time_left: 'POZOSTAŁO',
    abv: '% Alk',
    total_time_left: 'Do końca',
    fermentation_steps: 'Kroki fermentacji',
    next_step: 'Następny krok',
    no_session: 'Brak aktywnej sesji',
    no_active_brew_session: 'Brak aktywnej sesji warzenia',
    not_found: 'nie znaleziono.',
    editor_pick_entity: 'Wybierz urządzenie fermentacyjne Grainfather.',
    unknown: '—',
  },
};

function _t(lang, key) {
  const map = CARD_I18N[lang] || CARD_I18N.en;
  return map[key] ?? CARD_I18N.en[key] ?? key;
}

// ---------------------------------------------------------------------------
// Gravity conversion helpers
// ---------------------------------------------------------------------------
function _brixToSg(brix) {
  // Standard approximation used in brewing calculators.
  return 1 + (brix / (258.6 - ((brix / 258.2) * 227.1)));
}
function _toSg(raw) {
  if (!_isValidNumber(raw)) return null;
  const v = Number(raw);
  // Values >2 are almost certainly Plato/Brix, not SG.
  if (v > 2) return _brixToSg(v);
  return v;
}
function _normUnit(u) {
  const n = String(u || 'sg').toLowerCase();
  return n === 'plato' || n === 'brix' ? n : 'sg';
}
function _resolveDensityUnit(configuredUnit, attrs) {
  const explicit = String(configuredUnit || '').toLowerCase();
  if (explicit === 'sg' || explicit === 'plato' || explicit === 'brix') {
    return explicit;
  }

  const fromIntegration = String(attrs?.default_density_unit || 'sg').toLowerCase();
  return _normUnit(fromIntegration);
}
function _fmtGravity(raw, unit) {
  if (raw == null || raw === '' || raw === 'unavailable' || raw === 'unknown') return '—';
  const sg = parseFloat(raw);
  if (!isFinite(sg)) return '—';
  const u = _normUnit(unit);
  if (u === 'plato') return `${sgToPlato(sg).toFixed(1)} °P`;
  if (u === 'brix')  return `${sgToBrix(sg).toFixed(1)} °Bx`;
  return sg.toFixed(4);
}
function _fmtTemp(raw) {
  if (raw == null || raw === 'unavailable' || raw === 'unknown') return '—';
  const v = parseFloat(raw);
  return isFinite(v) ? `${v.toFixed(1)} °C` : '—';
}

function _isValidNumber(raw) {
  if (raw == null || raw === '' || raw === 'unavailable' || raw === 'unknown') return false;
  return isFinite(Number(raw));
}

function _latestFromHistory(points) {
  if (!Array.isArray(points) || points.length === 0) {
    return { temperature: null, specific_gravity: null };
  }

  let latestTemperature = null;
  let latestGravity = null;

  for (let i = points.length - 1; i >= 0; i--) {
    const point = points[i] || {};

    if (latestTemperature == null && _isValidNumber(point.temperature)) {
      latestTemperature = Number(point.temperature);
    }

    if (
      latestGravity == null
      && _isValidNumber(point.specific_gravity)
      && Number(point.specific_gravity) > 0.5
    ) {
      latestGravity = Number(point.specific_gravity);
    }

    if (latestTemperature != null && latestGravity != null) {
      break;
    }
  }

  return {
    temperature: latestTemperature,
    specific_gravity: latestGravity,
  };
}

// Get original gravity (first valid reading) and current gravity (latest valid reading)
function _getOriginalAndCurrentGravity(points, options = {}) {
  if (!Array.isArray(points) || points.length === 0) {
    return { og: null, fg: null };
  }

  const { sessionId = null, deviceId = null } = options;
  const filteredPoints = points.filter((point) => {
    const p = point || {};

    if (sessionId != null && p.brew_session_id != null && String(p.brew_session_id) !== String(sessionId)) {
      return false;
    }

    if (deviceId != null && p.device_id != null && String(p.device_id) !== String(deviceId)) {
      return false;
    }

    return true;
  });

  const sourcePoints = filteredPoints.length > 0 ? filteredPoints : points;

  let og = null;
  let fg = null;

  // OG: first valid gravity reading
  for (let i = 0; i < sourcePoints.length; i++) {
    const point = sourcePoints[i] || {};
    const sg = _toSg(point.specific_gravity);
    if (sg != null && sg > 0.5) {
      og = sg;
      break;
    }
  }

  // FG: latest valid gravity reading
  for (let i = sourcePoints.length - 1; i >= 0; i--) {
    const point = sourcePoints[i] || {};
    const sg = _toSg(point.specific_gravity);
    if (sg != null && sg > 0.5) {
      fg = sg;
      break;
    }
  }

  return { og, fg };
}

function _calcABV(og, fg) {
  if (og == null || fg == null || !isFinite(og) || !isFinite(fg)) return null;
  const abv = (og - fg) * 131.25;
  return Math.max(0, abv);
}

function _fmtABV(abv) {
  if (abv == null || !isFinite(abv)) return '—';
  return `${abv.toFixed(1)}%`;
}

// ---------------------------------------------------------------------------
// Current fermentation step derivation
// Mirrors the logic we will later add server-side; for now computed client-side
// so the card is self-contained.
// ---------------------------------------------------------------------------
function _computeCurrentStep(steps, fermentationStartDate) {
  if (!steps || steps.length === 0 || !fermentationStartDate) return null;

  const start = new Date(fermentationStartDate);
  if (isNaN(start.getTime())) return null;

  const elapsedMinutes = (Date.now() - start.getTime()) / 60000;
  let cursor = 0;

  for (let i = 0; i < steps.length; i++) {
    const step = steps[i];
    const duration = step.duration_minutes ?? step.time ?? 0;
    cursor += duration;
    if (elapsedMinutes < cursor || i === steps.length - 1) {
      const stepStart = cursor - duration;
      const minutesElapsed = Math.max(0, elapsedMinutes - stepStart);
      const minutesRemaining = Math.max(0, cursor - elapsedMinutes);
      return {
        index: i,
        total: steps.length,
        name: step.name || `Step ${i + 1}`,
        temperature: step.temperature,
        duration_minutes: duration,
        minutes_elapsed: minutesElapsed,
        minutes_remaining: minutesRemaining,
        days_remaining: minutesRemaining / 1440,
      };
    }
  }
  return null;
}

function _fmtTimeLeft(minutes) {
  if (minutes == null || !isFinite(minutes)) return '—';
  const totalMinutes = Math.max(0, Math.round(minutes));
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  return `${days}d ${hours}h`;
}

function _fmtStepMeta(step) {
  const parts = [];
  if (step?.temperature != null && isFinite(Number(step.temperature))) {
    parts.push(`${Number(step.temperature).toFixed(1)} °C`);
  }
  const duration = step?.duration_minutes ?? step?.time;
  if (duration != null && isFinite(Number(duration))) {
    parts.push(_fmtTimeLeft(duration));
  }
  if (step?.is_ramp_step) {
    parts.push('ramp');
  }
  return parts.join(' · ');
}

// ---------------------------------------------------------------------------
// SVG icons
// ---------------------------------------------------------------------------
const _iconThermometer = () => html`
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
       stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M14 14.76V5a2 2 0 0 0-4 0v9.76a4 4 0 1 0 4 0z"/>
  </svg>`;

const _iconTarget = () => html`
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
       stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>
  </svg>`;

const _iconDrop = () => html`
  <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true">
    <path d="M12 2.7c-.2.24-5.82 6.95-5.82 10.86A5.82 5.82 0 0 0 12 19.38
             a5.82 5.82 0 0 0 5.82-5.82C17.82 9.65 12.2 2.94 12 2.7z"/>
  </svg>`;

const _iconStages = () => html`
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
       stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>
  </svg>`;

const _iconClock = () => html`
  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor"
       stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <circle cx="12" cy="12" r="10"/>
    <polyline points="12 6 12 12 16 14"/>
  </svg>`;

// ---------------------------------------------------------------------------
// Card
// ---------------------------------------------------------------------------
class GrainfatherFermentationDeviceCard extends LitElement {
  static properties = {
    hass: { attribute: false },
    _config: { state: true },
    _tick: { state: true },
    _optimistic: { state: true },
  };

  static styles = css`
    :host { display: block; }

    ha-card {
      overflow: hidden;
      border-radius: 14px;
      background: #3a3f4a;
      box-shadow: 0 2px 10px rgba(0,0,0,.45);
      color: #e8ebef;
      font-family: inherit;
    }

    /* ---- header ---- */
    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 10px 14px 6px;
      border-bottom: 1px solid rgba(255,255,255,.08);
    }
    .device-name {
      font-size: 0.95rem;
      font-weight: 700;
      color: #c6ccd6;
      letter-spacing: .04em;
      text-transform: uppercase;
    }
    .session-badge {
      font-size: 0.78rem;
      font-weight: 600;
      color: #c6ccd6;
      background: rgba(255,255,255,.08);
      padding: 2px 8px;
      border-radius: 8px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 55%;
      text-align: right;
    }

    /* ---- grid of metrics ---- */
    .metrics {
      display: grid;
      padding: 6px 8px 10px;
      gap: 4px;
    }

    /* active: 4 columns row 1, 3 columns row 2 */
    .metrics.active {
      grid-template-columns: 1fr 1fr 1fr 1fr;
    }
    /* passive: 1×2 */
    .metrics.passive {
      grid-template-columns: 1fr 1fr;
    }

    .metric {
      background: rgba(0,0,0,.22);
      border-radius: 10px;
      padding: 8px 10px 6px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .metric.accent {
      background: rgba(0,0,0,.30);
    }
    .metric.span-2 {
      grid-column: span 2;
    }
    .metric.span-4 {
      grid-column: span 4;
    }

    .metric-label {
      font-size: 0.68rem;
      font-weight: 600;
      color: #8fa0b4;
      letter-spacing: .06em;
      display: flex;
      align-items: center;
      gap: 5px;
      line-height: 1.15;
      min-height: 2.35em;
      text-transform: uppercase;
    }
    .metric-label svg { color: #8fa0b4; flex-shrink: 0; }

    .metric-value {
      font-size: clamp(1.1rem, 2.2vw, 1.5rem);
      font-weight: 800;
      line-height: 1;
      color: #d9c44a;
      letter-spacing: -.01em;
    }
    .metric-value.white {
      color: #e8ebef;
    }

    .metric.stage-main {
      grid-column: span 2;
    }

    .stage-fraction {
      font-size: clamp(1.1rem, 2.2vw, 1.5rem);
      font-weight: 800;
      line-height: 1;
      letter-spacing: -.01em;
    }
    .stage-current {
      color: #d9c44a;
    }
    .stage-sep,
    .stage-total {
      color: #e8ebef;
    }

    .stage-name-inline {
      color: #c6ccd6;
      font-size: 0.9rem;
      font-weight: 600;
      margin-left: 6px;
      letter-spacing: 0;
      vertical-align: middle;
    }

    .metric.stage-sub {
      padding-top: 6px;
    }

    .stage-step-inline {
      color: #c6ccd6;
      text-transform: none;
      letter-spacing: .01em;
      margin-left: 4px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      flex: 1 1 auto;
      min-width: 0;
    }

    /* Stage metric sub-info */
    .metric-sub {
      font-size: 0.72rem;
      color: #8fa0b4;
      font-weight: 600;
      margin-top: 2px;
      line-height: 1.2;
    }
    .metric-sub.name {
      color: #c6ccd6;
    }

    /* Time left sub-section */
    .metric-sub-time {
      margin-top: 4px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .metric-sub-time-label {
      font-size: 0.65rem;
      font-weight: 600;
      color: #8fa0b4;
      letter-spacing: .05em;
      text-transform: uppercase;
    }
    .metric-sub-time-value {
      font-size: 0.95rem;
      font-weight: 800;
      color: #d9c44a;
      line-height: 1;
    }

    .steps-section {
      margin: 0 8px 8px;
      padding: 8px 10px;
      background: rgba(0,0,0,.20);
      border-radius: 10px;
      border: 1px solid rgba(255,255,255,.06);
    }

    .steps-title {
      font-size: 0.68rem;
      text-transform: uppercase;
      letter-spacing: 0.6px;
      color: #8fa0b4;
      margin-bottom: 6px;
    }

    .step-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.8rem;
      padding: 4px 0;
      border-bottom: 1px solid rgba(255,255,255,.08);
      gap: 12px;
    }

    .step-row.current {
      background: rgba(217, 196, 74, 0.12);
      border-radius: 6px;
      padding: 6px 8px;
      margin: 2px -8px;
      border-bottom-color: transparent;
    }

    .step-row:last-child {
      border-bottom: none;
    }

    .step-name {
      color: #e8ebef;
      font-weight: 500;
    }

    .step-meta {
      color: #8fa0b4;
      font-size: 0.75rem;
      text-align: right;
    }

    /* no-session message */
    .no-session-strip {
      text-align: center;
      padding: 4px 0 8px;
      font-size: 0.8rem;
      color: #586070;
      letter-spacing: .03em;
    }

    /* Action buttons */
    /* Action buttons */
    .actions-bar {
      display: flex;
      flex-direction: column;
      gap: 5px;
      padding: 8px 10px 10px;
      border-top: 1px solid rgba(255,255,255,.08);
    }

    .actions-group {
      display: flex;
      align-items: center;
      gap: 4px;
    }

    .actions-group-label {
      font-size: 0.68rem;
      font-weight: 600;
      color: #8fa0b4;
      letter-spacing: .05em;
      text-transform: uppercase;
      width: 28px;
      flex-shrink: 0;
      display: flex;
      justify-content: center;
      align-items: center;
    }
    .actions-group-label svg { color: #8fa0b4; }

    .action-btn {
      padding: 4px 8px;
      border: 1px solid rgba(255,255,255,.12);
      border-radius: 7px;
      background: rgba(217, 196, 74, 0.1);
      color: #d9c44a;
      font-size: 0.75rem;
      font-weight: 700;
      cursor: pointer;
      transition: all 0.2s;
      letter-spacing: 0.03em;
      white-space: nowrap;
      flex: 1;
    }
    .action-btn.wide {
      flex: 2;
    }
    .action-btn:hover {
      background: rgba(217, 196, 74, 0.2);
      border-color: rgba(217, 196, 74, 0.3);
    }
    .action-btn:active {
      transform: scale(0.97);
    }

    .error {
      padding: 14px;
      color: var(--error-color, #ff6b6b);
      font-size: 0.9rem;
    }

    grainfather-fermentation-graphs { margin: 0 8px 10px; }
  `;

  constructor() {
    super();
    this.hass = undefined;
    this._config = {};
    this._tick = 0;
    this._optimistic = null;
    this._lastRenderSnapshot = null;
    this._pendingBySession = new Map();
    this._flushTimers = new Map();
    this._timerId = null;
  }

  connectedCallback() {
    super.connectedCallback();
    this._startTimer();
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    clearInterval(this._timerId);
    this._timerId = null;
    for (const timerId of this._flushTimers.values()) {
      clearTimeout(timerId);
    }
    this._flushTimers.clear();
  }

  _startTimer() {
    if (this._timerId !== null) return;
    // Refresh every 30 s so time counters move smoothly and linked entities stay fresh.
    this._timerId = setInterval(() => {
      this._requestFermentationRefresh();
      this._tick += 1;
    }, 30000);
  }

  _requestFermentationRefresh() {
    const entityId = this._resolveTemperatureEntityId();
    if (!entityId || !this.hass) return;
    const batchEntityId = this._resolveLinkedBatchEntity();
    const entityIds = this._getLinkedEntityIds(entityId, batchEntityId);
    this._refreshEntityList(entityIds);
  }

  setConfig(config) {
    this._config = {
      density_unit: 'default',
      show_controls: true,
      show_fermentation_steps: true,
      show_graphs: true,
      ...(config || {}),
    };

    // Backward compatibility: legacy "entity" acts as temperature override.
    if (!this._config.temperature_entity && this._config.entity) {
      this._config.temperature_entity = this._config.entity;
    }
  }

  set config(c) { this.setConfig(c); }

  getCardSize() { return this._config?.show_graphs === false ? 2 : 6; }

  static getStubConfig(hass) {
    return {
      density_unit: 'default',
      show_controls: true,
      show_fermentation_steps: true,
      show_graphs: true,
    };
  }

  static getConfigForm() {
    return {
      schema: [
        {
          name: 'device',
          required: true,
          selector: {
            device: {
              filter: [
                {
                  integration: 'grainfather',
                  model: 'Fermentation Device',
                },
              ],
            },
          },
        },
        {
          name: 'temperature_entity',
          required: false,
          selector: {
            entity: {
              domain: 'sensor',
              device_class: 'temperature',
            },
          },
        },
        {
          name: 'gravity_entity',
          required: false,
          selector: {
            entity: {
              domain: 'sensor',
            },
          },
        },
        {
          name: 'density_unit',
          default: 'default',
          selector: {
            select: {
              mode: 'dropdown',
              options: [
                { value: 'default', label: 'Integration default' },
                { value: 'sg',    label: 'SG' },
                { value: 'plato', label: 'Plato (°P)' },
                { value: 'brix',  label: 'Brix (°Bx)' },
              ],
            },
          },
        },
        {
          name: 'show_controls',
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'show_fermentation_steps',
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'show_graphs',
          default: true,
          selector: { boolean: {} },
        },
      ],
      computeLabel: (s) => {
        if (s.name === 'device')       return 'Fermentation device';
        if (s.name === 'temperature_entity') return 'Optional: temperature sensor override';
        if (s.name === 'gravity_entity') return 'Optional: gravity sensor override';
        if (s.name === 'density_unit') return 'Density unit';
        if (s.name === 'show_controls') return 'Show control panel';
        if (s.name === 'show_fermentation_steps') return 'Show fermentation steps';
        if (s.name === 'show_graphs') return 'Show temperature and Plato graphs';
        return undefined;
      },
      computeHelper: (s) => {
        if (s.name === 'device') return 'Required. Card resolves session/stage from this Grainfather device.';
        if (s.name === 'temperature_entity') return 'If set, current temperature is read from this entity.';
        if (s.name === 'gravity_entity') return 'If set, gravity is read from this entity (generic sensor; no dedicated gravity device class in HA).';
        if (s.name === 'density_unit') return 'Display gravity values as Integration default, SG, Plato, or Brix.';
        if (s.name === 'show_controls') return 'Show or hide the temperature, duration, and next-step controls.';
        if (s.name === 'show_fermentation_steps') return 'Show or hide the fermentation steps section.';
        if (s.name === 'show_graphs') return 'Show hourly current-batch history graphs.';
        return undefined;
      },
      assertConfig: (config) => {
        if (config?.device !== undefined && typeof config.device !== 'string') {
          throw new Error('Device must be a string.');
        }
      },
    };
  }

  _getConfiguredTemperatureOverrideState() {
    const entityId = this._config?.temperature_entity;
    if (!entityId || !this.hass) {
      return null;
    }
    const stateObj = this.hass.states[entityId];
    if (!stateObj) {
      return null;
    }
    return stateObj.state;
  }

  _getConfiguredGravityOverrideState() {
    const entityId = this._config?.gravity_entity;
    if (!entityId || !this.hass) {
      return null;
    }
    const stateObj = this.hass.states[entityId];
    if (!stateObj) {
      return null;
    }
    return stateObj.state;
  }

  _lang() {
    const raw = String(this.hass?.language || 'en').toLowerCase();
    const s = raw.split('-')[0];
    return CARD_I18N[s] ? s : 'en';
  }

  _resolveTemperatureEntityId() {
    const temperatureOverride = this._config?.temperature_entity;
    if (temperatureOverride) {
      return temperatureOverride;
    }

    const legacyEntity = this._config?.entity;
    if (legacyEntity) {
      return legacyEntity;
    }

    const configuredDevice = this._config?.device;
    if (!configuredDevice || !this.hass) {
      return null;
    }

    const byNumericDeviceId = Object.keys(this.hass.states).find((id) => {
      const attrs = this.hass.states[id]?.attributes || {};
      return id.endsWith('_temperature')
        && attrs.grainfather_entity_type === 'fermentation_device'
        && String(attrs.device_id) === String(configuredDevice);
    });
    if (byNumericDeviceId) {
      return byNumericDeviceId;
    }

    // Try HA entity registry metadata when device selector returns HA device registry ID.
    const entities = this.hass.entities;
    if (entities && typeof entities === 'object') {
      const byRegistryDevice = Object.entries(entities).find(([entityId, entry]) => {
        const attrs = this.hass.states[entityId]?.attributes || {};
        return entityId.endsWith('_temperature')
          && attrs.grainfather_entity_type === 'fermentation_device'
          && entry?.device_id === configuredDevice;
      });
      if (byRegistryDevice) {
        return byRegistryDevice[0];
      }
    }

    return null;
  }

  _resolveLinkedBatchEntity() {
    const temperatureId = this._resolveTemperatureEntityId();
    const tempAttrs = this.hass?.states[temperatureId]?.attributes || {};
    const linkedSessionId = tempAttrs.linked_brew_session_id;

    const batchEntries = Object.entries(this.hass?.states || {}).filter(([, state]) => {
      const attrs = state?.attributes || {};
      return attrs.grainfather_entity_type === 'brew_session';
    });

    if (linkedSessionId != null) {
      const matched = batchEntries.find(([, state]) =>
        String(state.attributes.brew_session_id) === String(linkedSessionId)
      );
      if (matched) return matched[0];
    }

    const deviceId = tempAttrs.device_id;
    if (deviceId != null) {
      const matched = batchEntries.find(([, state]) => {
        const attrs = state.attributes || {};
        return (attrs.fermentation_device_ids || []).some((id) =>
          String(id) === String(deviceId)
        ) || (attrs.fermentation_devices || []).some((device) =>
          String(device.device_id) === String(deviceId)
        );
      });
      if (matched) return matched[0];
    }

    return null;
  }

  // Resolve the best available gravity reading for this device.
  // Priority:
  //   1. last_specific_gravity attribute (live sensor value)
  //   2. Most recent valid specific_gravity in history_points (sorted by timestamp)
  //   3. Sibling gravity entity state
  _getGravityRaw(tempAttrs) {
    // 1. Direct live attribute
    const live = tempAttrs.last_specific_gravity;
    if (live != null && live !== '' && live !== 'unavailable' && live !== 'unknown') {
      return String(live);
    }

    // 2. Latest history point with a gravity reading
    const historyLatest = _latestFromHistory(tempAttrs.history_points);
    if (historyLatest.specific_gravity != null) {
      return String(historyLatest.specific_gravity);
    }

    // 3. Sibling gravity entity fallback
    const deviceId = tempAttrs.device_id;
    if (deviceId != null && this.hass) {
      const collaboratorIds = (tempAttrs.collaborating_devices || [])
        .map((device) => device.device_id)
        .filter((id) => id != null);

      const gravEntities = Object.values(this.hass.states).filter((s) =>
        s.entity_id.endsWith('_gravity') &&
        (String(s.attributes?.device_id) === String(deviceId) ||
          collaboratorIds.some((id) => String(id) === String(s.attributes?.device_id)))
      );

      const gravEntity = gravEntities.find((s) =>
        s.state !== 'unavailable' && s.state !== 'unknown'
      );
      if (gravEntity) {
        return gravEntity.state;
      }

      const linkedBatchEntityId = this._resolveLinkedBatchEntity();
      const linkedBatchAttrs = this.hass.states[linkedBatchEntityId]?.attributes;
      const batchDeviceIds = (linkedBatchAttrs?.fermentation_devices || [])
        .map((device) => device.device_id)
        .filter((id) => id != null);

      const batchGravityEntity = Object.values(this.hass.states).find((s) =>
        s.entity_id.endsWith('_gravity') &&
        batchDeviceIds.some((id) => String(id) === String(s.attributes?.device_id)) &&
        s.state !== 'unavailable' && s.state !== 'unknown'
      );
      if (batchGravityEntity) {
        return batchGravityEntity.state;
      }
    }

    return null;
  }

  _pushOptimisticUpdate(sessionId, patch) {
    if (sessionId == null) return;

    const now = Date.now();
    const snapshot = this._lastRenderSnapshot;
    const sameSession = this._optimistic && String(this._optimistic.sessionId) === String(sessionId);
    const base = sameSession
      ? this._optimistic
      : {
          sessionId,
          temperatureDelta: 0,
          durationDeltaMinutes: 0,
          advanceSteps: 0,
          baseStepIndex:
            snapshot && String(snapshot.sessionId) === String(sessionId)
              ? snapshot.stepIndex
              : null,
          baseTargetTemperature:
            snapshot && String(snapshot.sessionId) === String(sessionId)
              ? snapshot.targetTemperature
              : null,
          baseTotalMinutesRemaining:
            snapshot && String(snapshot.sessionId) === String(sessionId)
              ? snapshot.totalMinutesRemaining
              : null,
          expiresAt: now + 60000,
        };

    this._optimistic = {
      ...base,
      temperatureDelta: base.temperatureDelta + (patch.temperatureDelta || 0),
      durationDeltaMinutes: base.durationDeltaMinutes + (patch.durationDeltaMinutes || 0),
      advanceSteps: base.advanceSteps + (patch.advanceSteps || 0),
      expiresAt: now + 60000,
    };

    this._tick += 1;
  }

  _clearOptimistic(sessionId = null) {
    if (!this._optimistic) return;
    if (sessionId == null || String(this._optimistic.sessionId) === String(sessionId)) {
      this._optimistic = null;
      this._tick += 1;
    }
  }

  _applyOptimisticView(linkedSessionId, derivedSteps, currentStep, targetTemperature, totalMinutesRemaining) {
    const optimistic = this._optimistic;
    if (!optimistic) {
      return { currentStep, targetTemperature, totalMinutesRemaining };
    }
    if (optimistic.expiresAt < Date.now()) {
      this._clearOptimistic();
      return { currentStep, targetTemperature, totalMinutesRemaining };
    }
    if (String(optimistic.sessionId) !== String(linkedSessionId)) {
      return { currentStep, targetTemperature, totalMinutesRemaining };
    }

    let nextStep = currentStep ? { ...currentStep } : null;
    let nextTargetTemperature = targetTemperature;
    let nextTotalMinutesRemaining = totalMinutesRemaining;
    let effectiveAdvanceSteps = Number(optimistic.advanceSteps || 0);
    let effectiveTemperatureDelta = Number(optimistic.temperatureDelta || 0);
    let effectiveDurationDelta = Number(optimistic.durationDeltaMinutes || 0);

    if (
      optimistic.baseTargetTemperature != null
      && nextTargetTemperature != null
      && Number.isFinite(Number(optimistic.baseTargetTemperature))
      && Number.isFinite(Number(nextTargetTemperature))
      && effectiveTemperatureDelta !== 0
    ) {
      const observedTargetDelta = Number(nextTargetTemperature) - Number(optimistic.baseTargetTemperature);
      const expectedSign = Math.sign(effectiveTemperatureDelta);
      if (Math.sign(observedTargetDelta) === expectedSign) {
        const consumed = Math.min(Math.abs(observedTargetDelta), Math.abs(effectiveTemperatureDelta));
        effectiveTemperatureDelta -= consumed * expectedSign;
      }
    }

    if (
      optimistic.baseTotalMinutesRemaining != null
      && nextTotalMinutesRemaining != null
      && Number.isFinite(Number(optimistic.baseTotalMinutesRemaining))
      && Number.isFinite(Number(nextTotalMinutesRemaining))
      && effectiveDurationDelta !== 0
    ) {
      const observedDurationDelta = Number(nextTotalMinutesRemaining) - Number(optimistic.baseTotalMinutesRemaining);
      const expectedSign = Math.sign(effectiveDurationDelta);
      if (Math.sign(observedDurationDelta) === expectedSign) {
        const consumed = Math.min(Math.abs(observedDurationDelta), Math.abs(effectiveDurationDelta));
        effectiveDurationDelta -= consumed * expectedSign;
      }
    }

    if (
      optimistic.baseStepIndex != null
      && nextStep
      && Number.isFinite(Number(optimistic.baseStepIndex))
      && Number.isFinite(Number(nextStep.index))
      && effectiveAdvanceSteps > 0
    ) {
      const observedAdvance = Math.max(0, Number(nextStep.index) - Number(optimistic.baseStepIndex));
      effectiveAdvanceSteps = Math.max(0, effectiveAdvanceSteps - observedAdvance);
    }

    if (effectiveAdvanceSteps > 0 && nextStep && Array.isArray(derivedSteps) && derivedSteps.length > 0) {
      let advanceCount = effectiveAdvanceSteps;
      while (advanceCount > 0 && nextStep.index < (nextStep.total - 1)) {
        const nextIndex = nextStep.index + 1;
        const rawNext = derivedSteps[nextIndex] || {};
        const nextDuration = Number(rawNext.duration_minutes ?? rawNext.time ?? 0);
        nextStep = {
          ...nextStep,
          index: nextIndex,
          name: rawNext.name || `Step ${nextIndex + 1}`,
          temperature: rawNext.temperature,
          duration_minutes: nextDuration,
          minutes_elapsed: 0,
          minutes_remaining: Math.max(0, nextDuration),
        };
        if (rawNext.temperature != null) {
          nextTargetTemperature = Number(rawNext.temperature);
        }
        advanceCount -= 1;
      }
    }

    if (effectiveTemperatureDelta !== 0 && nextTargetTemperature != null) {
      nextTargetTemperature = Number(nextTargetTemperature) + Number(effectiveTemperatureDelta);
    }

    if (effectiveDurationDelta !== 0) {
      if (nextStep) {
        nextStep.minutes_remaining = Math.max(
          0,
          Number(nextStep.minutes_remaining || 0) + Number(effectiveDurationDelta),
        );
      }
      if (nextTotalMinutesRemaining != null) {
        nextTotalMinutesRemaining = Math.max(
          0,
          Number(nextTotalMinutesRemaining) + Number(effectiveDurationDelta),
        );
      }
    }

    if (effectiveTemperatureDelta === 0 && effectiveDurationDelta === 0 && effectiveAdvanceSteps === 0) {
      this._clearOptimistic(linkedSessionId);
    }

    return {
      currentStep: nextStep,
      targetTemperature: nextTargetTemperature,
      totalMinutesRemaining: nextTotalMinutesRemaining,
    };
  }

  render() {
    if (!this.hass) return nothing;

    const entityId = this._resolveTemperatureEntityId();
    if (!entityId) {
      return html`<ha-card><div class="error">${_t(this._lang(), 'editor_pick_entity')}</div></ha-card>`;
    }

    const tempEntity = this.hass.states[entityId];
    if (!tempEntity) {
      return html`<ha-card><div class="error">Entity <code>${entityId}</code> ${_t(this._lang(), 'not_found')}</div></ha-card>`;
    }

    const attrs       = tempEntity.attributes;
    const lang        = this._lang();
    const unit        = _resolveDensityUnit(this._config?.density_unit, attrs);

    // Device meta (prefer explicit override, then live state, then history)
    const deviceHistoryLatest = _latestFromHistory(attrs.history_points);
    const configuredTempState = this._getConfiguredTemperatureOverrideState();
    const liveTemperature = _isValidNumber(tempEntity.state) ? Number(tempEntity.state) : null;
    let currentTempRaw = _isValidNumber(configuredTempState)
      ? configuredTempState
      : (liveTemperature != null ? liveTemperature : deviceHistoryLatest.temperature);

    // Keep temperature device-local: if live state is exactly 0.0 and local history has
    // a valid non-zero reading, prefer local history over cross-device/session fallbacks.
    if (
      !_isValidNumber(configuredTempState)
      && liveTemperature != null
      && Math.abs(liveTemperature) <= 0.05
      && deviceHistoryLatest.temperature != null
      && Number.isFinite(Number(deviceHistoryLatest.temperature))
      && Math.abs(Number(deviceHistoryLatest.temperature)) > 0.05
    ) {
      currentTempRaw = Number(deviceHistoryLatest.temperature);
    }

    // Gravity – prefer explicit sources, fallback to history
    const configuredGravityState = this._getConfiguredGravityOverrideState();
    let gravRaw = _isValidNumber(configuredGravityState)
      ? configuredGravityState
      : this._getGravityRaw(attrs);
    if (gravRaw == null && deviceHistoryLatest.specific_gravity != null) {
      gravRaw = String(deviceHistoryLatest.specific_gravity);
    }

    const linkedBatchEntityId = this._resolveLinkedBatchEntity();
    const linkedBatchState = this.hass.states[linkedBatchEntityId];
    const matchedBatchAttrs = linkedBatchState?.attributes || null;
    const matchedBatchSensorId = linkedBatchEntityId;
    const linkedSessionId = matchedBatchAttrs?.brew_session_id ?? attrs.linked_brew_session_id;
    const hasSession = linkedSessionId != null;
    const steps = matchedBatchAttrs?.fermentation_steps || [];
    const fermentationStart = matchedBatchAttrs?.fermentation_start_date;
    const sessionName = matchedBatchAttrs?.session_name || null;
    let recipeName = matchedBatchAttrs?.recipe_name || null;
    let batchVariantName = matchedBatchAttrs?.batch_variant_name || null;
    const isFermenting = String(matchedBatchAttrs?.status || '').toLowerCase() === 'fermenting';
    const derivedSteps = steps;
    const derivedStart = fermentationStart;
    let targetTemperature = null;
    const stepCount = derivedSteps.length;

    if (matchedBatchAttrs) {
      const sessionHistoryLatest = _latestFromHistory(matchedBatchAttrs.history_points);
      if ((gravRaw == null || !_isValidNumber(gravRaw)) && sessionHistoryLatest.specific_gravity != null) {
        gravRaw = String(sessionHistoryLatest.specific_gravity);
      }
    }

    const currentTemp = _fmtTemp(currentTempRaw);
    const gravity = _fmtGravity(gravRaw, unit);

    const currentStep = hasSession
      ? _computeCurrentStep(derivedSteps, derivedStart)
      : null;

    if (currentStep) {
      targetTemperature = currentStep.temperature;
    }

    // Calculate ABV from the best available source for this session/device.
    let abv = null;
    if (hasSession) {
      // 1) Prefer dedicated ABV session sensor if present.
      if (matchedBatchSensorId && this.hass) {
        const abvEntityId = matchedBatchSensorId.replace(/_batch_number$/, '_abv');
        const abvState = this.hass.states[abvEntityId]?.state;
        if (_isValidNumber(abvState)) {
          abv = Number(abvState);
        }
      }

      // 2) Fallback: OG from session sensor + current SG for this device.
      if (abv == null && matchedBatchSensorId && this.hass) {
        const ogEntityId = matchedBatchSensorId.replace(/_batch_number$/, '_original_gravity');
        const ogState = this.hass.states[ogEntityId]?.state;
        const og = _toSg(ogState);
        const currentSg = _toSg(gravRaw);
        if (og != null && currentSg != null) {
          abv = _calcABV(og, currentSg);
        }
      }

      // 3) Fallback: derive OG/FG from history.
      if (abv == null) {
        const batchHistoryPoints = Array.isArray(matchedBatchAttrs?.history_points)
        ? matchedBatchAttrs.history_points
        : [];
        const deviceHistoryPoints = Array.isArray(attrs.history_points) ? attrs.history_points : [];

        // Prefer session history only when it actually contains points; otherwise fallback to device history.
        const gravityHistoryPoints = batchHistoryPoints.length > 0 ? batchHistoryPoints : deviceHistoryPoints;

        const { og, fg } = _getOriginalAndCurrentGravity(gravityHistoryPoints, {
          sessionId: linkedSessionId,
          deviceId: attrs.device_id,
        });
        abv = _calcABV(og, fg);
      }
    }

    // Calculate total time remaining from fermentation start
    let totalMinutesRemaining = null;
    if (hasSession && derivedSteps.length > 0 && derivedStart) {
      let totalMinutes = 0;
      for (let i = 0; i < derivedSteps.length; i++) {
        totalMinutes += derivedSteps[i].duration_minutes ?? derivedSteps[i].time ?? 0;
      }
      const start = new Date(derivedStart);
      if (!isNaN(start.getTime())) {
        const elapsedMinutes = (Date.now() - start.getTime()) / 60000;
        totalMinutesRemaining = Math.max(0, totalMinutes - elapsedMinutes);
      }
    }

    this._lastRenderSnapshot = {
      sessionId: linkedSessionId,
      stepIndex: currentStep?.index ?? null,
      targetTemperature: targetTemperature != null ? Number(targetTemperature) : null,
      totalMinutesRemaining: totalMinutesRemaining != null ? Number(totalMinutesRemaining) : null,
      stepDurationMinutes: currentStep?.duration_minutes ?? null,
    };

    const optimisticView = this._applyOptimisticView(
      linkedSessionId,
      derivedSteps,
      currentStep,
      targetTemperature,
      totalMinutesRemaining,
    );
    const displayedStep = optimisticView.currentStep;
    const displayedTargetTemperature = optimisticView.targetTemperature;
    const displayedTotalMinutesRemaining = optimisticView.totalMinutesRemaining;

    // Include the linked recipe when its batch metadata is available.
    const displayName = _resolveDisplayName(attrs);
    const titleName = recipeName ? `${displayName} · ${recipeName}` : displayName;
    const graphs = this._config?.show_graphs === false
      ? nothing : renderFermentationGraphs(this.hass, linkedBatchState, unit);

    return html`
      <ha-card>
        <div class="header">
          <div class="device-name">${titleName}</div>
          ${hasSession
            ? html`<div class="session-badge">${[sessionName, batchVariantName].filter(Boolean).join(' · ') || '#' + linkedSessionId}</div>`
            : nothing}
        </div>

        ${hasSession
          ? this._renderActive(lang, currentTemp, displayedTargetTemperature, gravity, displayedStep, stepCount, unit, abv, displayedTotalMinutesRemaining, derivedSteps, isFermenting, graphs)
          : this._renderPassive(lang, currentTemp, gravity)}
      </ha-card>
    `;
  }

  _renderActive(lang, currentTemp, targetTemperature, gravity, currentStep, stepCount, unit, abv, totalMinutesRemaining, derivedSteps = [], isFermenting = false, graphs = nothing) {
    const stageLabel = currentStep
      ? `${currentStep.index + 1}/${currentStep.total}`
      : `—/${stepCount || '?'}`;

    const stepName = currentStep?.name || '';
    const timeLeft = currentStep ? _fmtTimeLeft(currentStep.minutes_remaining) : '—';
    const targetDisplay = targetTemperature != null ? `${parseFloat(targetTemperature).toFixed(1)} °C` : '—';
    const totalTimeDisplay = totalMinutesRemaining != null ? _fmtTimeLeft(totalMinutesRemaining) : '—';
    const abvDisplay = _fmtABV(abv);
    const showControls = this._config?.show_controls !== false;
    const showFermentationSteps = this._config?.show_fermentation_steps !== false;

    return html`
      <div class="metrics active">
        <!-- Row 1: 4 columns -->
        <!-- Current Temp -->
        <div class="metric">
          <div class="metric-label">${_iconThermometer()} ${_t(lang, 'current_temp')}</div>
          <div class="metric-value">${currentTemp}</div>
        </div>

        <!-- Gravity -->
        <div class="metric">
          <div class="metric-label">${_iconDrop()} ${_t(lang, 'gravity')}</div>
          <div class="metric-value white">${gravity}</div>
        </div>

        <!-- Stage (spans 2 columns) -->
        <div class="metric stage-main">
          <div class="metric-label">
            ${_iconStages()} ${_t(lang, 'stage')}
          </div>
          <div class="stage-fraction">
            <span class="stage-current">${currentStep ? currentStep.index + 1 : '—'}</span><span class="stage-sep">/</span><span class="stage-total">${currentStep ? currentStep.total : (stepCount || '?')}</span>${stepName ? html`<span class="stage-name-inline">- ${stepName}</span>` : nothing}
          </div>
        </div>

        <!-- Row 2: target / ABV / time left / total time left -->
        <!-- Target Temp -->
        <div class="metric">
          <div class="metric-label">${_iconTarget()} ${_t(lang, 'target_temp')}</div>
          <div class="metric-value white">${targetDisplay}</div>
        </div>

        <!-- ABV -->
        <div class="metric">
          <div class="metric-label">🍺 ${_t(lang, 'abv')}</div>
          <div class="metric-value">${abvDisplay}</div>
        </div>

        <!-- Time Left -->
        <div class="metric stage-sub">
          <div class="metric-label">${_iconClock()} ${_t(lang, 'time_left')}</div>
          <div class="metric-value">${timeLeft}</div>
        </div>

        <!-- Total Time Left -->
        <div class="metric stage-sub">
          <div class="metric-label">${_t(lang, 'total_time_left')}</div>
          <div class="metric-value white">${totalTimeDisplay}</div>
        </div>
      </div>

      ${graphs}

      ${showFermentationSteps && Array.isArray(derivedSteps) && derivedSteps.length > 0
        ? html`
            <div class="steps-section">
              <div class="steps-title">${_t(lang, 'fermentation_steps')}</div>
              ${derivedSteps.map((step, index) => html`
                <div class=${`step-row ${isFermenting && currentStep && index === currentStep.index ? 'current' : ''}`}>
                  <span class="step-name">${step.name || `Step ${index + 1}`}</span>
                  <span class="step-meta">${_fmtStepMeta(step)}</span>
                </div>
              `)}
            </div>
          `
        : nothing}

      ${showControls && currentStep ? html`
        <div class="actions-bar">
          <div class="actions-group">
            <div class="actions-group-label">${_iconThermometer()}</div>
            <button class="action-btn" @click=${() => this._handleAdjustTemperature(-1)}>−1°</button>
            <button class="action-btn" @click=${() => this._handleAdjustTemperature(+1)}>+1°</button>
          </div>
          <div class="actions-group">
            <div class="actions-group-label">${_iconClock()}</div>
            <button class="action-btn" @click=${() => this._handleAdjustDuration(-1, 1440)}>−1d</button>
            <button class="action-btn" @click=${() => this._handleAdjustDuration(+1, 1440)}>+1d</button>
            <button class="action-btn" @click=${() => this._handleAdjustDuration(-1, 60)}>−1h</button>
            <button class="action-btn" @click=${() => this._handleAdjustDuration(+1, 60)}>+1h</button>
          </div>
          <div class="actions-group">
            <div class="actions-group-label"></div>
            <button class="action-btn wide" @click=${() => this._handleNextStep()}>➜ ${_t(lang, 'next_step')}</button>
          </div>
        </div>
      ` : nothing}
    `;
  }

  _renderPassive(lang, currentTemp, gravity) {
    return html`
      <div class="metrics passive">
        <div class="metric">
          <div class="metric-label">${_iconThermometer()} ${_t(lang, 'current_temp')}</div>
          <div class="metric-value">${currentTemp}</div>
        </div>
        <div class="metric">
          <div class="metric-label">${_iconDrop()} ${_t(lang, 'gravity')}</div>
          <div class="metric-value white">${gravity}</div>
        </div>
      </div>
      <div class="no-session-strip">${_t(lang, 'no_session')}</div>
    `;
  }

  _handleAdjustTemperature(delta) {
    this._queueTemperatureAdjustment(delta);
  }

  _handleAdjustDuration(direction, minutes) {
    const delta = direction > 0 ? minutes : -minutes;
    this._queueDurationAdjustment(delta);
  }

  _handleNextStep() {
    this._callAdvanceStepService();
  }

  _queueTemperatureAdjustment(delta) {
    const entityId = this._resolveTemperatureEntityId();
    if (!entityId || !this.hass) return;
    const batchEntityId = this._resolveLinkedBatchEntity();
    const attrs = this.hass.states[batchEntityId]?.attributes || {};
    const linkedSessionId = attrs.brew_session_id;
    if (linkedSessionId == null) {
      alert(_t(this._lang(), 'no_active_brew_session'));
      return;
    }

    // Clamp: temperature must stay >= 0.
    const snapshot = this._lastRenderSnapshot;
    const baseTemp = (snapshot && String(snapshot.sessionId) === String(linkedSessionId))
      ? (snapshot.targetTemperature ?? 0)
      : 0;
    const key = String(linkedSessionId);
    const pending = this._pendingBySession.get(key);
    const accumulatedDelta = pending ? pending.temperatureDelta : 0;
    if (baseTemp + accumulatedDelta + delta < 0) return;

    this._pushOptimisticUpdate(linkedSessionId, { temperatureDelta: delta });
    this._queuePendingAdjustment(linkedSessionId, entityId, { temperatureDelta: delta });
  }

  _queueDurationAdjustment(deltaMinutes) {
    const entityId = this._resolveTemperatureEntityId();
    if (!entityId || !this.hass) return;
    const batchEntityId = this._resolveLinkedBatchEntity();
    const attrs = this.hass.states[batchEntityId]?.attributes || {};
    const linkedSessionId = attrs.brew_session_id;
    if (linkedSessionId == null) {
      alert(_t(this._lang(), 'no_active_brew_session'));
      return;
    }

    // Clamp: if resulting step duration would be <= 0, fire advance step instead.
    const snapshot = this._lastRenderSnapshot;
    const baseDuration = (snapshot && String(snapshot.sessionId) === String(linkedSessionId))
      ? (snapshot.stepDurationMinutes ?? 0)
      : 0;
    const key = String(linkedSessionId);
    const pending = this._pendingBySession.get(key);
    const accumulatedDelta = pending ? pending.durationDeltaMinutes : 0;
    if (baseDuration + accumulatedDelta + deltaMinutes <= 0) {
      this._callAdvanceStepService();
      return;
    }

    this._pushOptimisticUpdate(linkedSessionId, { durationDeltaMinutes: deltaMinutes });
    this._queuePendingAdjustment(linkedSessionId, entityId, { durationDeltaMinutes: deltaMinutes });
  }

  _queuePendingAdjustment(sessionId, entityId, patch) {
    const key = String(sessionId);
    const snapshot = this._lastRenderSnapshot;
    const sameSession = snapshot && String(snapshot.sessionId) === String(sessionId);
    const existing = this._pendingBySession.get(key) || {
      entityId,
      temperatureDelta: 0,
      durationDeltaMinutes: 0,
      baseTemperature: sameSession ? snapshot.targetTemperature : null,
      baseDurationMinutes: sameSession ? snapshot.stepDurationMinutes : null,
    };

    const next = {
      entityId: entityId || existing.entityId,
      temperatureDelta: existing.temperatureDelta + Number(patch.temperatureDelta || 0),
      durationDeltaMinutes: existing.durationDeltaMinutes + Number(patch.durationDeltaMinutes || 0),
      baseTemperature: existing.baseTemperature,
      baseDurationMinutes: existing.baseDurationMinutes,
    };
    this._pendingBySession.set(key, next);

    const previousTimer = this._flushTimers.get(key);
    if (previousTimer) {
      clearTimeout(previousTimer);
    }

    const timerId = window.setTimeout(() => {
      this._flushQueuedAdjustments(key).catch((e) => {
        console.warn('Queued adjustment flush error:', e);
      });
    }, 10000);
    this._flushTimers.set(key, timerId);
  }

  async _flushQueuedAdjustments(sessionKey) {
    if (!this.hass) return;

    const pending = this._pendingBySession.get(sessionKey);
    if (!pending) return;

    this._pendingBySession.delete(sessionKey);
    const timerId = this._flushTimers.get(sessionKey);
    if (timerId) {
      clearTimeout(timerId);
      this._flushTimers.delete(sessionKey);
    }

    const linkedSessionId = Number(sessionKey);

    try {
      if (pending.temperatureDelta !== 0 && pending.baseTemperature != null) {
        const targetTemperature = Math.round((pending.baseTemperature + pending.temperatureDelta) * 10) / 10;
        await this.hass.callService('grainfather', 'adjust_current_step_temperature', {
          brew_session_id: linkedSessionId,
          temperature: targetTemperature,
        });
      }

      if (pending.durationDeltaMinutes !== 0 && pending.baseDurationMinutes != null) {
        const durationMinutes = Math.max(1, Math.round(pending.baseDurationMinutes + pending.durationDeltaMinutes));
        await this.hass.callService('grainfather', 'adjust_current_step_duration', {
          brew_session_id: linkedSessionId,
          duration_minutes: durationMinutes,
        });
      }

      if (this._optimistic && String(this._optimistic.sessionId) === String(linkedSessionId)) {
        this._optimistic = {
          ...this._optimistic,
          expiresAt: Date.now() + 120000,
        };
      }
      this._refreshLinkedEntities(pending.entityId, linkedSessionId);
    } catch (e) {
      this._clearOptimistic(linkedSessionId);
      alert(`Error: ${e.message || e}`);
    }
  }

  _callAdvanceStepService() {
    const entityId = this._resolveTemperatureEntityId();
    if (!entityId || !this.hass) return;
    const batchEntityId = this._resolveLinkedBatchEntity();
    const attrs = this.hass.states[batchEntityId]?.attributes || {};
    const linkedSessionId = attrs.brew_session_id;
    if (linkedSessionId == null) {
      alert(_t(this._lang(), 'no_active_brew_session'));
      return;
    }
    this._pushOptimisticUpdate(linkedSessionId, { advanceSteps: 1 });
    this.hass.callService('grainfather', 'advance_to_next_fermentation_step', {
      brew_session_id: linkedSessionId,
    }).then(() => {
      this._refreshLinkedEntities(entityId, linkedSessionId);
    }).catch(e => {
      this._clearOptimistic(linkedSessionId);
      alert(`Error: ${e.message || e}`);
    });
  }

  _getLinkedEntityIds(temperatureEntityId, batchEntityId) {
    if (!this.hass) return [temperatureEntityId];
    const entities = new Set([temperatureEntityId]);
    if (batchEntityId) entities.add(batchEntityId);
    return Array.from(entities);
  }

  _refreshEntityList(entityIds) {
    if (!this.hass || !Array.isArray(entityIds) || entityIds.length === 0) return;
    this.hass.callService('homeassistant', 'update_entity', {
      entity_id: entityIds,
    }).catch(e => console.warn('Entity refresh error:', e));
  }

  _refreshLinkedEntities(temperatureEntityId, linkedSessionId) {
    if (!this.hass) return;

    const entitiesToRefresh = this._getLinkedEntityIds(temperatureEntityId, linkedSessionId);

    // Immediate refresh plus short retries for APIs with eventual consistency.
    this._refreshEntityList(entitiesToRefresh);
    this._tick += 1;

    for (const delayMs of [1500, 4000, 8000]) {
      window.setTimeout(() => {
        this._refreshEntityList(entitiesToRefresh);
        this._tick += 1;
      }, delayMs);
    }
  }
}

// ---------------------------------------------------------------------------
// Helper: extract a concise display name for the device from entity attributes
// ---------------------------------------------------------------------------
function _resolveDisplayName(attrs) {
  // friendly_name on device sensors is set by HA as "<Device Name> Temperature"
  const fn = attrs.friendly_name || '';
  // Strip trailing sensor-type suffix to show just the device name
  return fn
    .replace(/\s+(Temperature|Gravity|Temperatura|Grawitacja)$/i, '')
    .trim() || 'Fermentation Device';
}

// ---------------------------------------------------------------------------
// Registration
// ---------------------------------------------------------------------------
if (!customElements.get('grainfather-fermentation-device-card')) {
  customElements.define('grainfather-fermentation-device-card', GrainfatherFermentationDeviceCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: 'grainfather-fermentation-device-card',
  name: 'Grainfather Fermentation Device Card',
  description: 'Shows current temp, stage, target temp and gravity for a fermentation device. Compact view when no session is active.',
  preview: false,
  configurable: true,
});
