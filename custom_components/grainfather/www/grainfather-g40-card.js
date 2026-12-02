// Grainfather G40 card: live controller panel like the Grainfather app.
// Data comes from the G40 "MQTT Status" entity (latest event); buttons call
// grainfather.g40_command, which only works while Remote Control is on.
import { LitElement, css, html, nothing } from 'https://unpkg.com/lit@3.3.3/index.js?module';
import { ensureTranslations, t, tEditor } from './grainfather-i18n.js';

const TARGET_STEP = 0.5;
const POWER_STEP = 5;
const SEND_DELAY_MS = 700;
const PENDING_HOLD_MS = 15000;
const MATCH_HOLD_MS = 3000;
const HEAT_ARM_MS = 4000;

const _t = (hass, key, values) => t(hass, `g40_card.${key}`, values);

// Pending ▲/▼ values per device, kept outside the element: dashboards may
// re-create the card on state changes, which would otherwise drop them and
// cancel the delayed send.
const PENDING = new Map();

function _pendingFor(device) {
  let state = PENDING.get(device);
  if (!state) {
    state = { target: null, power: null, until: 0, sendTimer: null, card: null };
    PENDING.set(device, state);
  }
  return state;
}

// Every part except the controller panel can be hidden in the card editor.
const SECTIONS = ['header', 'controls', 'session', 'settings', 'alerts', 'about'];
const DEFAULT_SECTIONS = Object.fromEntries(SECTIONS.map((name) => [`show_${name}`, true]));

function _num(value) {
  if (value === null || value === undefined || value === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function _section(event, name) {
  const value = event?.[name];
  return value && typeof value === 'object' ? value : {};
}

function _fmt(value, digits = 1) {
  const number = _num(value);
  return number === null ? '--' : number.toFixed(digits);
}

function _clock(seconds) {
  const total = Math.max(0, Math.round(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return hours ? `${hours}:${pad(minutes)}:${pad(secs)}` : `${pad(minutes)}:${pad(secs)}`;
}

function _age(rawSeconds) {
  const seconds = Math.max(0, rawSeconds);
  if (seconds < 60) return `${Math.round(seconds)} s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}

class GrainfatherG40Card extends LitElement {
  static properties = {
    hass: { attribute: false },
    _config: { state: true },
    _heatArmed: { state: true },
    _timerMinutes: { state: true },
    _delayTime: { state: true },
    _delayArmed: { state: true },
    _error: { state: true },
    _now: { state: true },
  };

  constructor() {
    super();
    this._heatArmed = false;
    this._timerMinutes = 60;
    // Default to the next full hour.
    const nextHour = new Date(Date.now() + 3600000);
    this._delayTime = `${String(nextHour.getHours()).padStart(2, '0')}:00`;
    this._delayArmed = false;
    this._delayArmTimer = null;
    this._error = null;
    this._now = Date.now();
    this._clockTimer = null;
    this._armTimer = null;
  }

  setConfig(config) {
    this._config = { ...DEFAULT_SECTIONS, ...(config || {}) };
  }

  getCardSize() { return 8; }

  static getStubConfig() {
    return { ...DEFAULT_SECTIONS };
  }

  static getConfigForm() {
    ensureTranslations(document.querySelector('home-assistant')?.hass);
    return {
      schema: [
        {
          name: 'device',
          required: true,
          selector: {
            device: { filter: [{ integration: 'grainfather', model: 'Brewing Equipment' }] },
          },
        },
        ...SECTIONS.map((name) => ({
          name: `show_${name}`,
          default: true,
          selector: { boolean: {} },
        })),
      ],
      computeLabel: (schema) => tEditor(`g40_card.editor_${schema.name}`),
      computeHelper: (schema) => tEditor(`g40_card.editor_${schema.name}_helper`),
    };
  }

  connectedCallback() {
    super.connectedCallback();
    this._clockTimer = setInterval(() => { this._now = Date.now(); }, 1000);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    clearInterval(this._clockTimer);
    clearTimeout(this._armTimer);
    clearTimeout(this._delayArmTimer);
    this._clockTimer = null;
  }

  // Map this device's entities by their fixed "grainfather_measurement" key.
  _entities() {
    const device = this._config?.device;
    const registry = this.hass?.entities || {};
    const byKey = {};
    for (const [entityId, entry] of Object.entries(registry)) {
      if (entry?.device_id !== device) continue;
      const state = this.hass.states[entityId];
      const key = state?.attributes?.grainfather_measurement;
      if (state?.attributes?.grainfather_entity_type === 'brewing_equipment' && key) {
        byKey[key] = state;
      }
    }
    return byKey;
  }

  async _call(action, value) {
    this._error = null;
    const data = { equipment_id: this._equipmentId, action };
    if (value !== undefined) data.value = value;
    try {
      await this.hass.callService('grainfather', 'g40_command', data);
    } catch (err) {
      if (action === 'set_power' || action === 'set_target_temperature') {
        const pending = this._pending();
        pending.target = null;
        pending.power = null;
      }
      this._error = _t(this.hass, 'command_failed', { error: err?.message || err });
    }
  }

  _pending() {
    return _pendingFor(this._config?.device);
  }

  async _toggle(entityId, on) {
    this._error = null;
    try {
      await this.hass.callService('switch', on ? 'turn_on' : 'turn_off', { entity_id: entityId });
    } catch (err) {
      this._error = _t(this.hass, 'command_failed', { error: err?.message || err });
    }
  }

  // Group rapid arrow presses into one command, like the fermentation card.
  _nudge(direction) {
    const pending = this._pending();
    pending.until = Infinity;
    if (this._mode === 'power') {
      const base = pending.power ?? this._power ?? 0;
      pending.power = Math.max(0, Math.min(100, base + direction * POWER_STEP));
    } else {
      const base = pending.target ?? this._target ?? 0;
      pending.target = Math.max(0, Math.min(105, base + direction * TARGET_STEP));
    }
    clearTimeout(pending.sendTimer);
    // The newest card instance for this device sends the command.
    pending.sendTimer = setTimeout(() => (pending.card || this)._flushNudge(), SEND_DELAY_MS);
    this.requestUpdate();
  }

  async _flushNudge() {
    const pending = this._pending();
    pending.sendTimer = null;
    // Keep showing the new value until the controller reports it or the hold expires.
    pending.until = Date.now() + PENDING_HOLD_MS;
    if (this._mode === 'power') {
      if (pending.power !== null) await this._call('set_power', pending.power);
    } else if (pending.target !== null) {
      await this._call('set_target_temperature', pending.target);
    }
    this.requestUpdate();
  }

  _pressHeat() {
    if (this._heating) {
      this._call('heat_off');
      return;
    }
    if (!this._heatArmed) {
      this._heatArmed = true;
      clearTimeout(this._armTimer);
      this._armTimer = setTimeout(() => { this._heatArmed = false; }, HEAT_ARM_MS);
      return;
    }
    this._heatArmed = false;
    clearTimeout(this._armTimer);
    this._call('heat_on');
  }

  // Only a session the G40 itself reports (event session.sId / iId) counts as
  // linked; a brewing session elsewhere in the account is never shown here.
  _session(controllerSession) {
    const ids = [controllerSession.sId, controllerSession.iId]
      .map((value) => String(value ?? '').trim())
      .filter((value) => value && value !== '0' && value !== '--');
    if (!ids.length) return null;
    return Object.values(this.hass.states).find((state) =>
      state.attributes?.grainfather_entity_type === 'brew_session'
      && ids.includes(String(state.attributes.brew_session_id))) || null;
  }

  // Session the G40 runs right now ("sId" not 0). The name comes from the
  // brew session entity, or else from the app's "R…" start command.
  _activeSession(controllerSession, lastCommand) {
    const id = String(controllerSession.sId ?? '').trim();
    if (!id || id === '0' || id === '--') return null;
    const attrs = this._session({ sId: id })?.attributes || {};
    const started = lastCommand?.attributes?.session;
    const fromCommand = started && String(started.brew_session_id) === id ? started : {};
    return {
      id,
      name: attrs.session_name || null,
      recipe: attrs.recipe_name || fromCommand.recipe_name || null,
    };
  }

  _sessionDetails(session) {
    const registry = this.hass.entities || {};
    const deviceId = registry[session.entity_id]?.device_id;
    let recipe = null;
    let boilMinutes = null;
    for (const [entityId, entry] of Object.entries(registry)) {
      if (!deviceId || entry?.device_id !== deviceId) continue;
      const state = this.hass.states[entityId];
      if (state?.attributes?.grainfather_entity_type === 'recipe') recipe = state;
      if (entityId.endsWith('_boil_time')) boilMinutes = _num(state?.state);
    }
    const steps = [...(recipe?.attributes?.mash_steps || [])]
      .sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
    return { steps, boilMinutes };
  }

  render() {
    if (!this.hass || !this._config) return nothing;
    if (!ensureTranslations(this.hass, () => this.requestUpdate())) return nothing;
    if (!this._config.device) {
      return html`<ha-card><div class="message">${_t(this.hass, 'pick_device')}</div></ha-card>`;
    }
    const entities = this._entities();
    const status = entities.mqtt_status;
    const profile = entities.profile;
    if (!status || !profile) {
      return html`<ha-card><div class="message">${_t(this.hass, 'not_found')}</div></ha-card>`;
    }

    this._equipmentId = status.attributes.equipment_id;
    const mqttSwitch = entities.mqtt;
    const controlSwitch = entities.control;
    const mqttOn = mqttSwitch?.state === 'on';
    const controlOn = controlSwitch?.state === 'on';
    const connected = status.state === 'subscribed';
    // The backend marks the controller offline ("status" false or no event
    // for offline_after_seconds); re-check here so the card does not wait
    // for the next state write.
    const attrs = status.attributes;
    const lastSeen = attrs.controller_last_seen_at ? Date.parse(attrs.controller_last_seen_at) : null;
    const offlineAfter = _num(attrs.offline_after_seconds) ?? 600;
    const offline = connected && (attrs.controller_online === false
      || (lastSeen !== null && (this._now - lastSeen) / 1000 > offlineAfter));
    // Never show the last known values of an offline controller.
    const event = offline ? null : (attrs.last_event || null);
    const data = _section(event, 'data');
    const settings = _section(event, 'settings');
    const meta = _section(event, 'metaData');
    const session = _section(event, 'session');
    const unit = _num(settings.u) === 0 ? '°F' : '°C';

    this._mode = _num(data.cM) === 2 ? 'power' : 'temperature';
    this._target = _num(data.tT);
    this._power = _num(data.cP);
    this._heating = _num(data.hS) === 1;
    const pumpOn = _num(data.pS) === 1;
    // After a command the controller keeps reporting the old value for a few
    // events, sometimes alternating with the new one. Keep showing the sent
    // value until the hold expires; once it is reported, shorten the hold.
    const pendingState = this._pending();
    pendingState.card = this;
    const pending = this._mode === 'power' ? pendingState.power : pendingState.target;
    const reported = this._mode === 'power' ? this._power : this._target;
    const nowMs = Date.now();
    if (pending !== null && pending === reported && pendingState.until !== Infinity) {
      pendingState.until = Math.min(pendingState.until, nowMs + MATCH_HOLD_MS);
    }
    if (nowMs > pendingState.until) {
      pendingState.target = null;
      pendingState.power = null;
    }

    const canControl = connected && controlOn && event !== null;
    const eventAt = attrs.last_event_at ? Date.parse(attrs.last_event_at) : null;
    const ageSeconds = eventAt ? (this._now - eventAt) / 1000 : null;

    const timerKind = _num(data.tS);
    const timerEnd = _num(data.tET);
    const timerRunning = timerKind === 1 && timerEnd;
    // Paused ("tS" 3): the event has no remaining time; the integration keeps
    // the value from the moment of the pause.
    const timerPaused = timerKind === 3;
    const pausedRemaining = timerPaused ? _num(attrs.timer_paused_remaining) : null;
    // Delayed heat ("tS" 2): "tST" is when heating starts.
    const delayedStart = timerKind === 2 ? _num(data.tST) : null;
    const nowSeconds = this._now / 1000;
    const remaining = timerRunning ? timerEnd - nowSeconds
      : timerPaused ? pausedRemaining
        : delayedStart ? delayedStart - nowSeconds : null;
    const heatPercent = this._mode === 'power' ? _num(data.cP) : _num(data.hO);
    const stageCode = session.sS && session.sS !== '--' ? String(session.sS) : null;
    const stage = stageCode && /^A\d+$/.test(stageCode) ? _t(this.hass, 'stage_prepare') : stageCode;
    const activeSession = this._activeSession(session, entities.g40_last_command);

    const shownTarget = this._mode === 'power'
      ? `${pendingState.power ?? this._power ?? '--'}`
      : _fmt(pendingState.target ?? this._target);

    return html`
      <ha-card>
        ${this._config.show_header ? html`
          <div class="header">
            <div class="title">${profile.attributes.name || profile.state}</div>
            ${offline
              ? html`<span class="chip offline">${_t(this.hass, 'offline')}</span>`
              : connected
                ? html`<span class="chip ok">${_t(this.hass, 'wifi_connected', { ssid: meta.s || '—' })}</span>`
                : html`<span class="chip">${_t(this.hass, mqttOn ? 'mqtt_connecting' : 'mqtt_off')}</span>`}
          </div>` : nothing}

        ${activeSession ? html`
          <div class="active-session">
            <ha-icon icon="mdi:kettle-steam"></ha-icon>
            <span class="session-name">${activeSession.name || _t(this.hass, 'brew_session')}</span>
            ${activeSession.recipe && activeSession.recipe !== activeSession.name
              ? html`<span class="muted">${activeSession.recipe}</span>` : nothing}
            <span class="muted session-id">#${activeSession.id}</span>
          </div>` : nothing}

        ${!mqttOn && mqttSwitch ? html`
          <button class="wide" @click=${() => this._toggle(mqttSwitch.entity_id, true)}>
            ${_t(this.hass, 'enable_mqtt')}
          </button>` : nothing}

        <div class="controller">
          <div class="screen">
            <div class="top">
              <div class="current">
                <span class="big">${_fmt(data.t)}</span><span class="unit">${unit}</span>
                <div class="label">${_t(this.hass, 'current_temp')}</div>
              </div>
              <div class="side">
                ${stage ? html`<div class="badge">${stage}</div>` : nothing}
                <div class="heat-label ${this._heating ? 'on' : ''}">
                  ${this._heating ? _t(this.hass, 'heat') : _t(this.hass, 'heat_off')}
                </div>
                <div class="bar"><div style="height:${Math.max(0, Math.min(100, heatPercent ?? 0))}%"></div></div>
                <div class="percent">${heatPercent ?? 0}%</div>
              </div>
            </div>
            <div class="bottom">
              <div class="target">
                <span class="mid">${shownTarget}</span><span class="unit">${this._mode === 'power' ? '%' : unit}</span>
                <div class="label">${_t(this.hass, this._mode === 'power' ? 'power' : 'target_temp')}</div>
              </div>
              <div class="timer ${timerPaused ? 'paused' : ''}">
                <span class="mid">${remaining !== null ? _clock(remaining) : timerPaused ? '⏸' : '- -'}</span>
                <div class="label">${_t(this.hass, delayedStart ? 'delayed_heat' : timerPaused ? 'timer_paused' : 'timer')}</div>
              </div>
            </div>
          </div>
          <div class="buttons">
            <button class="round pump ${pumpOn ? 'on' : ''}" ?disabled=${!canControl}
              @click=${() => this._call(pumpOn ? 'pump_off' : 'pump_on')}>${_t(this.hass, 'pump')}</button>
            <button class="round small" ?disabled=${!canControl} @click=${() => this._nudge(1)}>▲</button>
            <button class="round small" ?disabled=${!canControl} @click=${() => this._call('confirm')}>${_t(this.hass, 'set')}</button>
            <button class="round small" ?disabled=${!canControl} @click=${() => this._nudge(-1)}>▼</button>
            <button class="round heat ${this._heating ? 'on' : ''} ${this._heatArmed ? 'armed' : ''}"
              ?disabled=${!canControl} @click=${() => this._pressHeat()}>${_t(this.hass, 'heat')}</button>
          </div>
          ${this._heatArmed && !offline ? html`<div class="hint warn">${_t(this.hass, 'confirm_heat')}</div>` : nothing}
          ${timerPaused && remaining === null && !offline
            ? html`<div class="hint">${_t(this.hass, 'timer_paused_unknown')}</div>` : nothing}
          ${offline
            ? html`<div class="hint warn">${lastSeen !== null
              ? _t(this.hass, 'offline_since', { age: _age((this._now - lastSeen) / 1000) })
              : _t(this.hass, 'offline_never_seen')}</div>`
            : ageSeconds !== null
              ? html`<div class="hint">${_t(this.hass, 'updated', { age: _age(ageSeconds) })}</div>`
              : connected ? html`<div class="hint">${_t(this.hass, 'mqtt_waiting')}</div>` : nothing}
        </div>

        ${mqttOn && mqttSwitch ? html`
          <button class="link" @click=${() => this._toggle(mqttSwitch.entity_id, false)}>
            ${_t(this.hass, 'disable_mqtt')}
          </button>` : nothing}

        ${this._config.show_controls
          ? this._renderControls(controlSwitch, controlOn, canControl, timerRunning || timerPaused, timerPaused, delayedStart)
          : nothing}
        ${this._error ? html`<div class="hint error">${this._error}</div>` : nothing}
        ${this._config.show_session ? this._renderSession(session, unit, settings) : nothing}
        ${this._config.show_settings && event ? this._renderSettings(settings, unit) : nothing}
        ${this._config.show_alerts && event ? this._renderAlerts(settings) : nothing}
        ${this._config.show_about && event ? this._renderAbout(profile, meta) : nothing}
      </ha-card>
    `;
  }

  _renderControls(controlSwitch, controlOn, canControl, timerRunning, timerPaused, delayedStart) {
    if (!controlSwitch) return nothing;
    if (!controlOn) {
      return html`
        <div class="section">
          <div class="hint">${_t(this.hass, 'control_off_hint')}</div>
          <button class="wide" @click=${() => this._toggle(controlSwitch.entity_id, true)}>
            ${_t(this.hass, 'enable_control')}
          </button>
        </div>`;
    }
    return html`
      <div class="section controls">
        <div class="row">
          <span>${_t(this.hass, 'mode')}</span>
          <div class="segmented">
            <button class=${this._mode === 'temperature' ? 'active' : ''} ?disabled=${!canControl}
              @click=${() => this._call('set_control_mode', 'temperature')}>${_t(this.hass, 'mode_temperature')}</button>
            <button class=${this._mode === 'power' ? 'active' : ''} ?disabled=${!canControl}
              @click=${() => this._call('set_control_mode', 'power')}>${_t(this.hass, 'mode_power')}</button>
          </div>
        </div>
        <div class="row">
          <span>${_t(this.hass, 'timer')}</span>
          <div class="timer-controls">
            ${timerRunning ? html`
              ${timerPaused
                ? html`<button ?disabled=${!canControl} @click=${() => this._call('timer_resume')}>${_t(this.hass, 'timer_resume')}</button>`
                : html`<button ?disabled=${!canControl} @click=${() => this._call('timer_pause')}>${_t(this.hass, 'timer_pause')}</button>`}
              <button ?disabled=${!canControl} @click=${() => this._call('timer_cancel')}>${_t(this.hass, 'timer_cancel')}</button>
            ` : html`
              <input type="number" min="1" max="999" .value=${String(this._timerMinutes)}
                aria-label=${_t(this.hass, 'timer_minutes')}
                @change=${(ev) => { this._timerMinutes = Number(ev.target.value); }} />
              <span>min</span>
              <button ?disabled=${!canControl || delayedStart} @click=${() => this._call('set_timer', this._timerMinutes)}>${_t(this.hass, 'timer_start')}</button>
            `}
          </div>
        </div>
        <div class="row">
          <span>${_t(this.hass, 'delayed_heat')}</span>
          <div class="timer-controls">
            ${delayedStart ? html`
              <span>${_t(this.hass, 'delayed_heat_at', { time: this._clockTime(delayedStart * 1000) })}</span>
              <button ?disabled=${!canControl} @click=${() => this._call('timer_cancel')}>${_t(this.hass, 'delayed_heat_cancel')}</button>
            ` : html`
              <input type="time" .value=${this._delayTime}
                aria-label=${_t(this.hass, 'delayed_heat_time')}
                @change=${(ev) => { this._delayTime = ev.target.value; this._delayArmed = false; }} />
              <button class=${this._delayArmed ? 'armed' : ''} ?disabled=${!canControl || timerRunning || !this._delayTime}
                @click=${() => this._pressDelayedHeat()}>${_t(this.hass, 'delayed_heat_set')}</button>
            `}
          </div>
        </div>
        ${this._delayArmed && !delayedStart ? html`<div class="hint warn">${_t(this.hass, 'delayed_heat_confirm', {
          time: this._clockTime(this._delayStartMs()),
        })}</div>` : nothing}
        <button class="link" @click=${() => this._toggle(controlSwitch.entity_id, false)}>${_t(this.hass, 'disable_control')}</button>
      </div>`;
  }

  _clockTime(ms) {
    return new Date(ms).toLocaleTimeString(this.hass.locale?.language, { hour: '2-digit', minute: '2-digit' });
  }

  // Next occurrence of the picked HH:MM in the browser's local time.
  _delayStartMs() {
    const [hours, minutes] = (this._delayTime || '').split(':').map(Number);
    if (!Number.isFinite(hours) || !Number.isFinite(minutes)) return null;
    const start = new Date(this._now);
    start.setHours(hours, minutes, 0, 0);
    if (start.getTime() <= this._now) start.setDate(start.getDate() + 1);
    return start.getTime();
  }

  // Scheduling heating needs a second press, like the HEAT button.
  _pressDelayedHeat() {
    const startMs = this._delayStartMs();
    if (startMs === null) return;
    if (!this._delayArmed) {
      this._delayArmed = true;
      clearTimeout(this._delayArmTimer);
      this._delayArmTimer = setTimeout(() => { this._delayArmed = false; }, HEAT_ARM_MS);
      return;
    }
    this._delayArmed = false;
    clearTimeout(this._delayArmTimer);
    this._call('set_delayed_heat', Math.floor(startMs / 1000));
  }

  // The G40 reports only the prepare stage reliably so far ("sS" A…); for the
  // rest, estimate the current step from the controller target: at boil
  // temperature it is the boil, otherwise the first mash step with the same
  // temperature.
  _currentStep(steps, boilMinutes, settings) {
    const target = this._target;
    if (target === null || target === undefined) return null;
    const boilTemp = _num(settings.bT) ?? 100;
    if (boilMinutes !== null && target >= boilTemp - 1) return 'boil';
    const index = steps.findIndex((step) => {
      const temp = _num(step.temperature);
      return temp !== null && Math.abs(temp - target) <= 0.5;
    });
    return index >= 0 ? index : null;
  }

  _stepRow(label, name, detail, state) {
    const marker = state === 'current' ? '▶' : state === 'done' ? '✓' : '○';
    return html`
      <div class="item step ${state}">
        <span><span class="marker">${marker}</span><span class="muted">${label}:</span> ${name}</span>
        <span class="muted">${detail}</span>
      </div>`;
  }

  _renderSession(controllerSession, unit, settings) {
    const session = this._session(controllerSession);
    if (!session) {
      return html`<div class="section"><div class="heading">${_t(this.hass, 'brew_session')}</div>
        <div class="hint">${_t(this.hass, 'no_session')}</div></div>`;
    }
    const { steps, boilMinutes } = this._sessionDetails(session);
    // "sS" stage "A" (prepare: heating strike water) is reported by the G40
    // itself; other stages are still estimated from the target.
    const preparing = /^A\d+$/.test(String(controllerSession.sS ?? ''));
    const current = preparing ? null : this._currentStep(steps, boilMinutes, settings);
    const stateOf = (index) => {
      if (current === null) return '';
      if (current === 'boil' || index < current) return 'done';
      return index === current ? 'current' : '';
    };
    const attrs = session.attributes;
    return html`
      <div class="section">
        <div class="heading">${_t(this.hass, 'brew_session')}</div>
        <div class="item strong">${attrs.session_name || attrs.recipe_name} <span class="muted">#${attrs.brew_session_id}</span></div>
        ${preparing ? this._stepRow(
          '0',
          _t(this.hass, 'stage_prepare'),
          _t(this.hass, 'prepare_detail', { temp: `${_fmt(this._target)} ${unit}` }),
          'current',
        ) : nothing}
        ${steps.map((step, index) => this._stepRow(
          `1.${index + 1}`,
          step.name || '—',
          _t(this.hass, 'mash_step_detail', {
            temp: `${_fmt(step.temperature, 0)} ${unit}`,
            minutes: step.time ?? '--',
          }),
          stateOf(index),
        ))}
        ${boilMinutes !== null ? this._stepRow(
          '3',
          _t(this.hass, 'boil'),
          _t(this.hass, 'boil_detail', { minutes: boilMinutes }),
          current === 'boil' ? 'current' : '',
        ) : nothing}
        ${current !== null ? html`<div class="hint">${_t(this.hass, 'current_step_estimated')}</div>` : nothing}
      </div>`;
  }

  _renderSettings(settings, unit) {
    const onOff = (value) => _t(this.hass, _num(value) === 1 ? 'on' : 'off');
    const offset = _num(settings.oST);
    const rows = [
      [_t(this.hass, 'mode'), _t(this.hass, this._mode === 'power' ? 'mode_power' : 'mode_temperature')],
      [_t(this.hass, 'units'), _t(this.hass, unit === '°F' ? 'units_fahrenheit' : 'units_celsius')],
      [_t(this.hass, 'calibration'), offset === null ? '--' : `${offset >= 0 ? '+' : ''}${offset.toFixed(1)}${unit}`],
      [_t(this.hass, 'boil_temperature'), `${_fmt(settings.bT)}${unit}`],
      [_t(this.hass, 'buzzer'), _t(this.hass, _num(settings.bS) === 1 ? 'buzzer_on' : 'buzzer_off')],
    ];
    return html`
      <div class="section">
        <div class="heading">${_t(this.hass, 'device_settings')}</div>
        ${rows.map(([label, value]) => html`<div class="item"><span>${label}</span><span class="muted">${value}</span></div>`)}
      </div>`;
  }

  _renderAlerts(settings) {
    const onOff = (value) => _t(this.hass, _num(value) === 1 ? 'on' : 'off');
    const alerts = [
      ['alert_manual_timer', settings.mTA],
      ['alert_delayed_heat', settings.mDA],
      ['alert_boil', settings.mBA],
      ['alert_session', settings.sA],
    ];
    return html`
      <div class="section">
        <div class="heading">${_t(this.hass, 'alerts')}</div>
        ${alerts.map(([key, value]) => html`<div class="item"><span>${_t(this.hass, key)}</span><span class="muted">${onOff(value)}</span></div>`)}
      </div>`;
  }

  _renderAbout(profile, meta) {
    const signal = _num(meta.r);
    const quality = signal === null ? null
      : signal >= -50 ? 'signal_excellent'
        : signal >= -60 ? 'signal_good'
          : signal >= -70 ? 'signal_fair' : 'signal_weak';
    const fields = [
      ['firmware', meta.v != null ? `v${meta.v}` : '--'],
      ['ip_address', meta.ip || '--'],
      ['wifi_signal', signal === null ? '--' : `${signal} dBm · ${_t(this.hass, quality)}`],
      ['mac_address', meta.ma || '--'],
      ['wifi_network', meta.s || '--'],
    ];
    return html`
      <div class="section">
        <div class="heading">${_t(this.hass, 'about')}</div>
        <div class="item strong">${profile.attributes.name || profile.state}
          <span class="muted">${profile.attributes.system_equipment_profile_name || ''}</span></div>
        <div class="grid">
          ${fields.map(([key, value]) => html`<div><div class="label">${_t(this.hass, key)}</div><div>${value}</div></div>`)}
        </div>
      </div>`;
  }

  static styles = css`
    ha-card { padding: 16px; display: flex; flex-direction: column; gap: 12px; }
    .message { padding: 8px; color: var(--secondary-text-color); }
    .header { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
    .title { font-size: 1.3em; font-weight: 600; }
    .chip { border-radius: 999px; padding: 4px 10px; font-size: 0.8em; background: var(--secondary-background-color); }
    .chip.ok { color: #8fd18f; background: rgba(76, 175, 80, 0.2); }
    .chip.offline { color: #ff8a80; background: rgba(219, 68, 55, 0.2); }
    .active-session { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; border-radius: 10px; background: rgba(255, 112, 67, 0.15); }
    .active-session ha-icon { color: #ff7043; --mdc-icon-size: 20px; }
    .session-name { font-weight: 600; }
    .session-id { margin-left: auto; }
    .controller { background: #45474b; border-radius: 18px; padding: 12px; }
    .screen { background: #050608; border-radius: 8px; padding: 10px 14px; color: #fff; }
    .top { display: flex; justify-content: space-between; border-bottom: 1px solid #333; padding-bottom: 6px; }
    .current { text-align: center; flex: 1; }
    .big { font-size: 3.2em; font-weight: 800; color: #b8f03c; }
    .mid { font-size: 2.2em; font-weight: 800; }
    .target .mid { color: #8fc3ff; }
    .unit { font-size: 1.1em; margin-left: 2px; }
    .target .unit { color: #8fc3ff; }
    .current .unit { color: #b8f03c; }
    .label { font-size: 0.7em; letter-spacing: 0.15em; text-transform: uppercase; color: #ccc; }
    .side { display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 70px; }
    .badge { border: 1px solid #777; border-radius: 6px; padding: 2px 6px; font-size: 0.7em; text-transform: uppercase; }
    .heat-label { font-size: 0.7em; color: #aaa; font-weight: 700; }
    .heat-label.on { color: #ff5a4f; }
    .bar { width: 12px; height: 60px; border: 2px solid #c0392b; border-radius: 8px; display: flex; align-items: flex-end; overflow: hidden; }
    .bar div { width: 100%; background: #ff5a4f; }
    .percent { font-size: 0.75em; color: #ff5a4f; }
    .bottom { display: flex; justify-content: space-around; padding-top: 6px; text-align: center; }
    .timer { border-left: 1px solid #333; padding-left: 16px; }
    .timer.paused .mid { color: #ffb020; }
    .buttons { display: flex; justify-content: space-between; align-items: center; padding: 12px 4px 4px; }
    button { font: inherit; cursor: pointer; border: none; color: #fff; background: #2b2d30; }
    button:disabled { opacity: 0.4; cursor: default; }
    .round { width: 64px; height: 64px; border-radius: 50%; font-weight: 700; letter-spacing: 0.1em; border: 3px solid #8c8f94; }
    .round.small { width: 44px; height: 44px; border: none; }
    .pump.on { border-color: #36a3ff; }
    .heat.on { border-color: #ff5a4f; }
    .heat.armed { border-color: #ffb020; }
    .hint { font-size: 0.85em; color: var(--secondary-text-color); text-align: center; padding-top: 4px; }
    .hint.warn { color: #ffb020; }
    .hint.error { color: var(--error-color, #db4437); }
    .wide { width: 100%; padding: 10px; border-radius: 10px; background: rgba(54, 163, 255, 0.2); color: #6cbcff; font-weight: 600; }
    .link { background: none; color: var(--secondary-text-color); font-size: 0.85em; align-self: center; }
    .section { display: flex; flex-direction: column; gap: 6px; }
    .controls .row { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
    .segmented { display: flex; border-radius: 999px; overflow: hidden; }
    .segmented button { padding: 6px 12px; }
    .segmented button.active { background: #36a3ff; }
    .timer-controls { display: flex; align-items: center; gap: 6px; }
    .timer-controls button { padding: 6px 10px; border-radius: 8px; }
    .timer-controls button.armed { box-shadow: inset 0 0 0 2px #ffb020; }
    .timer-controls input { width: 64px; padding: 4px; border-radius: 6px; border: 1px solid var(--divider-color); background: transparent; color: inherit; }
    .timer-controls input[type="time"] { width: auto; min-width: 7em; color-scheme: light dark; }
    .heading { font-size: 0.8em; letter-spacing: 0.15em; color: var(--secondary-text-color); padding-top: 6px; }
    .item { display: flex; justify-content: space-between; gap: 8px; background: var(--secondary-background-color); border-radius: 10px; padding: 10px 12px; }
    .item.strong { font-weight: 600; }
    .step .marker { display: inline-block; width: 1.4em; color: var(--secondary-text-color); }
    .step.done .marker { color: #4caf50; }
    .step.current { background: #050608; color: #fff; font-weight: 600; }
    .step.current .marker { color: #ff7043; }
    .muted { color: var(--secondary-text-color); font-weight: normal; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; padding: 4px 2px; }
    .grid .label { color: var(--secondary-text-color); }
  `;
}

if (!customElements.get('grainfather-g40-card')) {
  customElements.define('grainfather-g40-card', GrainfatherG40Card);
  console.info('%c grainfather-g40-card %c pending-store ', 'background:#ff7043;color:#fff', '');
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: 'grainfather-g40-card',
  name: 'Grainfather G40 Card',
  description: 'Live G40 controller panel with pump, heat, target, timer and mode controls.',
  preview: false,
  configurable: true,
});
