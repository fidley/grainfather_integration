import { LitElement, css, html, nothing } from 'https://unpkg.com/lit@3.3.3/index.js?module';
import { ensureTranslations, t } from './grainfather-i18n.js';

// Strings live in translations/*.json under selector.gf30_card.options.
const gf30T = (hass, key, values) => t(hass, `gf30_card.${key}`, values);

const DEFAULT_MIN = 0;
const DEFAULT_MAX = 40;
const DEFAULT_STEP = 0.5;

function _number(value) {
  if (value == null || value === '' || value === 'unknown' || value === 'unavailable') {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function _diagnosticValue(value, hass) {
  if (value == null || value === '' || value === 'unknown' || value === 'unavailable') {
    return '—';
  }
  if (typeof value === 'boolean') return gf30T(hass, value ? 'yes' : 'no');
  return String(value);
}

function _fmtTemp(value) {
  const parsed = _number(value);
  return parsed == null ? '—' : `${parsed.toFixed(1)} °C`;
}

// Build controller groups from stable backend device IDs and HA registry links.
// Never infer device ownership from entity names, list order or friendly labels.
function _gf30Discover(hass, registry) {
  const states = hass?.states || {};
  const rows = Object.entries(states);
  const registryEntities = Array.isArray(registry?.entities) ? registry.entities : [];
  const registryDevices = Array.isArray(registry?.devices) ? registry.devices : [];
  const byEntityId = new Map(registryEntities.map((entity) => [entity.entity_id, entity]));
  const byDeviceId = new Map(registryDevices.map((device) => [device.id, device]));
  const temperatureRows = rows.filter(([id, state]) => (
    id.startsWith('sensor.')
    && state.attributes?.grainfather_entity_type === 'fermentation_device'
    && state.attributes?.grainfather_measurement === 'temperature'
    && (state.attributes?.controller_transport === 'esp_mqtt'
      || Boolean(state.attributes?.esp_chip_id))
    && Number.isInteger(_number(state.attributes?.device_id))
  ));

  return temperatureRows.map(([temperature_entity, temp]) => {
    const id = _number(temp.attributes.device_id);
    const tempRegistry = byEntityId.get(temperature_entity);
    const haDeviceId = tempRegistry?.device_id || null;
    const belongsToController = ([candidateId, candidate]) => {
      if (_number(candidate.attributes?.device_id) !== id) return false;
      const linked = byEntityId.get(candidateId);
      // If the HA registry identifies both entities, enforce the exact same device.
      if (haDeviceId && linked?.device_id && linked.device_id !== haDeviceId) return false;
      // Refuse ambiguous attribute-only matches if another temperature sensor
      // exposes the same Grainfather ID without a registry-backed association.
      return true;
    };
    const conflicts = temperatureRows.filter(([, entry]) => (
      _number(entry.attributes.device_id) === id
    ));
    const targets = rows.filter(([candidateId, candidate]) => (
      candidateId.startsWith('sensor.')
      && candidate.attributes?.grainfather_entity_type === 'fermentation_device'
      && candidate.attributes?.grainfather_measurement === 'target_temperature'
      && belongsToController([candidateId, candidate])
    ));
    const flags = {};
    for (const key of ['controller_online', 'heating', 'cooling', 'control_active']) {
      const candidates = rows.filter(([candidateId, candidate]) => (
        candidateId.startsWith('binary_sensor.')
        && candidate.attributes?.grainfather_entity_type === 'fermentation_device'
        && candidate.attributes?.grainfather_measurement === key
        && belongsToController([candidateId, candidate])
      ));
      // Pre-b2 binary sensors lack device attributes; HA registry can still link
      // them through the stable backend unique_id and HA device registry entry.
      if (!candidates.length && haDeviceId) {
        const suffix = `_fermdevice_${id}_${key}`;
        for (const entry of registryEntities) {
          if (entry.device_id === haDeviceId
            && entry.platform === 'grainfather'
            && entry.unique_id?.endsWith(suffix)
            && states[entry.entity_id]) {
            candidates.push([entry.entity_id, states[entry.entity_id]]);
          }
        }
      }
      flags[key] = candidates.length === 1 ? candidates[0][0] : undefined;
    }
    const issues = [];
    if (conflicts.length > 1) issues.push(gf30T(hass, 'mapping_duplicate'));
    if (targets.length !== 1) issues.push(gf30T(hass,
      targets.length ? 'mapping_ambiguous_target' : 'mapping_missing_target',
    ));
    const nameFromHa = byDeviceId.get(haDeviceId)?.name_by_user
      || byDeviceId.get(haDeviceId)?.name;
    const nameFromState = (temp.attributes?.friendly_name || '')
      .replace(/\s+Temperature$/i, '').trim();
    return {
      id,
      key: temperature_entity,
      name: nameFromHa || nameFromState || `GF30 #${id}`,
      temperature_entity,
      target_entity: targets.length === 1 ? targets[0][0] : undefined,
      online_entity: flags.controller_online,
      heating_entity: flags.heating,
      cooling_entity: flags.cooling,
      control_active_entity: flags.control_active,
      ha_device_id: haDeviceId,
      issues,
    };
  }).sort((a, b) => a.name.localeCompare(b.name) || a.id - b.id);
}

function _gf30DeviceConfig(device) {
  return {
    name: device.name,
    device_id: device.id,
    temperature_entity: device.temperature_entity,
    target_entity: device.target_entity,
    online_entity: device.online_entity,
    heating_entity: device.heating_entity,
    cooling_entity: device.cooling_entity,
    control_active_entity: device.control_active_entity,
    ...(device.issues.length ? { mapping_issues: device.issues } : {}),
  };
}

// Registry data is for ownership validation, not a way to control hardware.
// If unavailable, backend-stamped device IDs still allow safe read-only views.
async function _gf30ReadRegistry(hass) {
  if (typeof hass?.callWS !== 'function') return null;
  try {
    const [entities, devices] = await Promise.all([
      hass.callWS({ type: 'config/entity_registry/list' }),
      hass.callWS({ type: 'config/device_registry/list' }),
    ]);
    if (!Array.isArray(entities) || !Array.isArray(devices)) return null;
    return { entities, devices };
  } catch {
    return null;
  }
}

class GrainfatherGf30ControlCard extends LitElement {
  static properties = {
    hass: { attribute: false },
    _config: { state: true },
    _draft: { state: true },
    _armed: { state: true },
    _busy: { state: true },
    _error: { state: true },
  };

  static styles = css`
    :host { display: block; }

    ha-card {
      padding: 16px;
      border-radius: 16px;
      overflow: hidden;
    }

    .header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      margin-bottom: 14px;
    }

    .title {
      font-size: 1.2rem;
      font-weight: 700;
      line-height: 1.2;
    }

    .subtitle {
      margin-top: 3px;
      color: var(--secondary-text-color);
      font-size: .9rem;
    }

    .badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 9px;
      border-radius: 999px;
      font-size: .78rem;
      font-weight: 700;
      white-space: nowrap;
      background: color-mix(in srgb, var(--secondary-text-color) 12%, transparent);
    }

    .badge.online {
      color: var(--success-color, #43a047);
      background: color-mix(in srgb, var(--success-color, #43a047) 14%, transparent);
    }

    .badge.offline {
      color: var(--error-color, #db4437);
      background: color-mix(in srgb, var(--error-color, #db4437) 14%, transparent);
    }

    .badge.warning {
      color: var(--warning-color, #ff9800);
      background: color-mix(in srgb, var(--warning-color, #ff9800) 14%, transparent);
    }

    .badges {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: 6px;
      max-width: 62%;
    }

    .notice {
      margin: 10px 0;
      color: var(--secondary-text-color);
      font-size: .82rem;
      line-height: 1.5;
    }

    .diagnostics {
      margin-top: 12px;
      border-top: 1px solid var(--divider-color);
      padding-top: 12px;
    }

    .diagnostics summary {
      cursor: pointer;
      font-size: .85rem;
      font-weight: 700;
    }

    .diag-grid {
      display: grid;
      gap: 7px;
      margin-top: 10px;
      font-size: .78rem;
    }

    .diag-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);
      gap: 8px;
      border-bottom: 1px solid var(--divider-color);
      padding-bottom: 5px;
    }

    .diag-row span:first-child { color: var(--secondary-text-color); }

    .diag-row span:last-child {
      overflow-wrap: anywhere;
      text-align: right;
    }

    .entity-help {
      margin-top: 12px;
      font-size: .78rem;
      line-height: 1.6;
      overflow-wrap: anywhere;
    }

    .entity-help ul { margin: 5px 0 0; padding-left: 20px; }

    .temperatures {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-bottom: 14px;
    }

    .metric {
      border: 1px solid var(--divider-color);
      border-radius: 14px;
      padding: 12px;
      text-align: center;
      background: color-mix(in srgb, var(--card-background-color) 94%, var(--primary-color));
    }

    .metric-label {
      font-size: .75rem;
      color: var(--secondary-text-color);
      text-transform: uppercase;
      letter-spacing: .04em;
    }

    .metric-value {
      margin-top: 4px;
      font-size: 1.35rem;
      font-weight: 800;
    }

    .metric-value.current { color: var(--success-color, #43a047); }
    .metric-value.target { color: var(--primary-color); }

    .status-row {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
      margin-bottom: 16px;
    }

    .status {
      border-radius: 10px;
      padding: 7px 8px;
      text-align: center;
      font-size: .78rem;
      font-weight: 700;
      background: color-mix(in srgb, var(--secondary-text-color) 9%, transparent);
      color: var(--secondary-text-color);
    }

    .status.heat {
      color: var(--warning-color, #ff9800);
      background: color-mix(in srgb, var(--warning-color, #ff9800) 14%, transparent);
    }

    .status.cool {
      color: #2196f3;
      background: color-mix(in srgb, #2196f3 14%, transparent);
    }

    .status.active {
      color: var(--success-color, #43a047);
      background: color-mix(in srgb, var(--success-color, #43a047) 14%, transparent);
    }

    .control {
      border-top: 1px solid var(--divider-color);
      padding-top: 14px;
    }

    .control-label {
      font-size: .82rem;
      font-weight: 700;
      margin-bottom: 8px;
    }

    .target-editor {
      display: grid;
      grid-template-columns: 44px 1fr 44px;
      gap: 8px;
      align-items: stretch;
    }

    button {
      font: inherit;
      cursor: pointer;
    }

    .step-btn {
      border: 1px solid var(--divider-color);
      border-radius: 10px;
      background: var(--card-background-color);
      color: var(--primary-text-color);
      font-size: 1.3rem;
      font-weight: 700;
    }

    .step-btn:disabled,
    .action-btn:disabled {
      opacity: .45;
      cursor: not-allowed;
    }

    input {
      min-width: 0;
      width: 100%;
      box-sizing: border-box;
      border: 1px solid var(--divider-color);
      border-radius: 10px;
      padding: 10px 12px;
      background: var(--card-background-color);
      color: var(--primary-text-color);
      font: inherit;
      font-size: 1.05rem;
      font-weight: 700;
      text-align: center;
      outline: none;
    }

    input:focus {
      border-color: var(--primary-color);
      box-shadow: 0 0 0 1px var(--primary-color);
    }

    .delta {
      margin: 7px 0 12px;
      color: var(--secondary-text-color);
      font-size: .8rem;
      text-align: center;
    }

    .action-btn {
      width: 100%;
      border: 0;
      border-radius: 12px;
      padding: 11px 12px;
      font-weight: 800;
      background: var(--primary-color);
      color: var(--text-primary-color, white);
    }

    .action-btn.confirm {
      background: var(--warning-color, #ff9800);
      color: #111;
    }

    .confirm-box {
      margin-top: 10px;
      padding: 12px;
      border-radius: 12px;
      background: color-mix(in srgb, var(--warning-color, #ff9800) 12%, transparent);
      border: 1px solid color-mix(in srgb, var(--warning-color, #ff9800) 45%, transparent);
    }

    .confirm-title {
      font-weight: 800;
      margin-bottom: 4px;
    }

    .confirm-copy {
      font-size: .84rem;
      color: var(--secondary-text-color);
      margin-bottom: 10px;
    }

    .confirm-actions {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }

    .cancel-btn {
      border: 1px solid var(--divider-color);
      border-radius: 12px;
      padding: 10px;
      background: transparent;
      color: var(--primary-text-color);
      font-weight: 700;
    }

    .result {
      margin-top: 12px;
      border-radius: 11px;
      padding: 10px 11px;
      font-size: .84rem;
      font-weight: 700;
    }

    .result.pending {
      color: var(--warning-color, #ff9800);
      background: color-mix(in srgb, var(--warning-color, #ff9800) 12%, transparent);
    }

    .result.verified {
      color: var(--success-color, #43a047);
      background: color-mix(in srgb, var(--success-color, #43a047) 12%, transparent);
    }

    .result.mismatch,
    .result.timeout,
    .result.error {
      color: var(--error-color, #db4437);
      background: color-mix(in srgb, var(--error-color, #db4437) 12%, transparent);
    }

    .fineprint {
      margin-top: 10px;
      color: var(--secondary-text-color);
      font-size: .72rem;
      line-height: 1.35;
    }
  `;

  constructor() {
    super();
    this.hass = undefined;
    this._config = {};
    this._draft = null;
    this._armed = false;
    this._armedTarget = null;
    this._armedDeviceId = null;
    this._busy = false;
    this._error = null;
    this._registry = null;
    this._registryRequested = false;
  }

  updated(changed) {
    if (changed.has('hass') && !this._registryRequested) {
      this._registryRequested = true;
      _gf30ReadRegistry(this.hass).then((registry) => {
        this._registry = registry;
        this.requestUpdate();
      });
    }
    // A previous confirmation must not survive disconnects or identity changes.
    if (changed.has('hass') && this._armed && !this._canWrite()) {
      this._armed = false;
      this._armedTarget = null;
      this._armedDeviceId = null;
      this._error = this._t('arm_disconnected');
    }
  }

  setConfig(config) {
    this._config = {
      name: 'Grainfather GF30',
      min: DEFAULT_MIN,
      max: DEFAULT_MAX,
      step: DEFAULT_STEP,
      ...config,
    };
    this._draft = null;
    this._armed = false;
    this._armedTarget = null;
    this._armedDeviceId = null;
    this._busy = false;
    this._error = null;
  }

  getCardSize() {
    return 5;
  }

  _t(key, values) {
    return gf30T(this.hass, key, values);
  }

  _state(entityId) {
    return entityId ? this.hass?.states?.[entityId] : undefined;
  }

  _temperatureState() {
    return this._state(this._config.temperature_entity);
  }

  _targetState() {
    return this._state(this._config.target_entity);
  }

  _currentTarget() {
    return _number(this._targetState()?.state);
  }

  _draftValue() {
    if (this._draft != null) return this._draft;
    return this._currentTarget();
  }

  _deviceId() {
    const configured = _number(this._config.device_id);
    if (configured != null) return configured;
    return _number(this._temperatureState()?.attributes?.device_id);
  }

  _entityBelongsToDevice(entityId) {
    if (!entityId) return false;
    const entity = this._state(entityId);
    const temperature = this._temperatureState();
    const id = _number(temperature?.attributes?.device_id);
    if (!entity || id == null) return false;
    const linkedId = _number(entity.attributes?.device_id);
    const registry = this._registry;
    if (registry?.entities) {
      const byId = new Map(registry.entities.map((entry) => [entry.entity_id, entry]));
      const tempDevice = byId.get(this._config.temperature_entity)?.device_id;
      const linkedDevice = byId.get(entityId)?.device_id;
      if (tempDevice && linkedDevice && tempDevice !== linkedDevice) return false;
    }
    return linkedId === id;
  }

  _binaryState(entityId) {
    if (!this._entityBelongsToDevice(entityId)) return null;
    const value = this._state(entityId)?.state;
    return value === 'on' ? true : value === 'off' ? false : null;
  }

  _controllerStatus() {
    const configured = this._config.online_entity;
    if (configured) {
      const entity = this._entityBelongsToDevice(configured)
        ? this._state(configured) : undefined;
      if (!entity) {
        return { key: 'unknown', label: this._t('controller_unknown'), icon: 'mdi:help-network' };
      }
      if (entity.state === 'on') {
        return { key: 'online', label: this._t('controller_online'), icon: 'mdi:lan-connect' };
      }
      if (entity.state === 'off') {
        return { key: 'offline', label: this._t('controller_offline'), icon: 'mdi:lan-disconnect' };
      }
      return { key: 'unknown', label: this._t('controller_unknown'), icon: 'mdi:help-network' };
    }

    const online = this._temperatureState()?.attributes?.controller_online;
    if (online === true) {
      return { key: 'online', label: this._t('controller_online'), icon: 'mdi:lan-connect' };
    }
    if (online === false) {
      return { key: 'offline', label: this._t('controller_offline'), icon: 'mdi:lan-disconnect' };
    }
    return { key: 'unknown', label: this._t('controller_unknown'), icon: 'mdi:help-network' };
  }

  _mqttStatus() {
    const attrs = this._temperatureState()?.attributes || {};
    const connected = attrs.live_mqtt_transport_connected;
    const subscribed = attrs.live_mqtt_subscribed;
    const fresh = attrs.live_mqtt_event_fresh;

    if (connected === false) {
      return { key: 'offline', label: this._t('mqtt_disconnected'), icon: 'mdi:cloud-off-outline' };
    }
    if (connected !== true) {
      return { key: 'unknown', label: this._t('mqtt_unknown'), icon: 'mdi:help-network' };
    }
    if (subscribed === false) {
      return { key: 'warning', label: this._t('mqtt_not_subscribed'), icon: 'mdi:cloud-alert' };
    }
    if (subscribed !== true) {
      return { key: 'unknown', label: this._t('mqtt_unknown'), icon: 'mdi:help-network' };
    }
    if (fresh === false) {
      return { key: 'warning', label: this._t('mqtt_stale'), icon: 'mdi:clock-alert-outline' };
    }
    if (fresh !== true) {
      return { key: 'unknown', label: this._t('mqtt_freshness_unknown'), icon: 'mdi:help-network' };
    }
    return { key: 'online', label: this._t('mqtt_live'), icon: 'mdi:cloud-check-outline' };
  }

  _entityIssues() {
    const required = [
      ['temperature_entity', this._t('field_temperature')],
      ['target_entity', this._t('field_target')],
      ['online_entity', this._t('field_online')],
    ];
    const issues = [...(this._config.mapping_issues || [])];
    issues.push(...required.flatMap(([key, label]) => {
      const id = this._config[key];
      if (!id) return key === 'online_entity' ? [] :
        [this._t('mapping_not_configured', { label })];
      const entity = this._state(id);
      if (!entity) return [this._t('mapping_not_found', { label, entity: id })];
      if (entity.state === 'unknown' || entity.state === 'unavailable') {
        return [this._t('mapping_unknown', { label, entity: id, state: entity.state })];
      }
      return [];
    }));
    const tempId = _number(this._temperatureState()?.attributes?.device_id);
    const targetId = _number(this._targetState()?.attributes?.device_id);
    if (this._targetState() && targetId == null) {
      issues.push(this._t('mapping_no_id_target'));
    }
    if (tempId == null && this._temperatureState()) {
      issues.push(this._t('mapping_no_id_temp'));
    }
    if (tempId != null && targetId != null && tempId !== targetId) {
      issues.push(this._t('mapping_temp_target_mismatch', { temp: tempId, target: targetId }));
    }
    for (const [field, label] of [
      ['online_entity', this._t('field_online')],
      ['heating_entity', this._t('field_heating')],
      ['cooling_entity', this._t('field_cooling')],
      ['control_active_entity', this._t('field_active')],
    ]) {
      const entityId = this._config[field];
      if (entityId && this._state(entityId)
        && !this._entityBelongsToDevice(entityId)) {
        issues.push(this._t('mapping_wrong_owner', { label }));
      }
    }
    const configuredId = _number(this._config.device_id);
    if (configuredId != null && tempId != null && configuredId !== tempId) {
      issues.push(this._t('mapping_config_mismatch', { configured: configuredId, actual: tempId }));
    }
    return issues;
  }

  _suggestedEntities() {
    if (!this.hass?.states) return [];
    return Object.entries(this.hass.states)
      .filter(([id, entity]) => (
        entity.attributes?.grainfather_entity_type === 'fermentation_device'
        && ['temperature', 'target_temperature'].includes(
          entity.attributes?.grainfather_measurement,
        )
      ) || (
        id.startsWith('binary_sensor.grainfather_')
        && id.includes('controller_online')
      ))
      .slice(0, 12)
      .map(([id, entity]) => `${id} (${entity.state})`);
  }

  _canWrite() {
    const deviceId = this._deviceId();
    return (
      this._controllerStatus().key === 'online'
      && this._mqttStatus().key === 'online'
      && this._entityIssues().length === 0
      && this._currentTarget() != null
      && _number(this._temperatureState()?.state) != null
      && deviceId != null
      && Number.isInteger(deviceId)
      && deviceId > 0
    );
  }

  _setDraft(value) {
    const min = Number(this._config.min ?? DEFAULT_MIN);
    const max = Number(this._config.max ?? DEFAULT_MAX);
    const step = Number(this._config.step ?? DEFAULT_STEP);
    const parsed = _number(value);
    if (parsed == null) return;

    const rounded = Math.round(parsed / step) * step;
    this._draft = Math.max(min, Math.min(max, Number(rounded.toFixed(2))));
    this._armed = false;
    this._armedTarget = null;
    this._armedDeviceId = null;
    this._error = null;
  }

  _nudge(delta) {
    const current = this._draftValue();
    if (current == null) return;
    this._setDraft(current + delta);
  }

  _arm() {
    if (!this._canWrite() || this._busy) return;
    const draft = this._draftValue();
    const current = this._currentTarget();
    if (draft == null || current == null || Math.abs(draft - current) < 0.001) return;
    this._armed = true;
    this._armedTarget = current;
    this._armedDeviceId = this._deviceId();
    this._error = null;
  }

  _cancel() {
    this._armed = false;
    this._armedTarget = null;
    this._armedDeviceId = null;
    this._draft = this._currentTarget();
    this._error = null;
  }

  async _apply() {
    const target = this._draftValue();
    const deviceId = this._deviceId();
    if (!this.hass || target == null || !this._canWrite()) return;
    if (!this._armed || this._armedTarget !== this._currentTarget()
      || this._armedDeviceId !== deviceId) {
      this._armed = false;
      this._armedTarget = null;
      this._armedDeviceId = null;
      this._error = this._t('arm_changed');
      return;
    }

    this._busy = true;
    this._armed = false;
    this._armedTarget = null;
    this._armedDeviceId = null;
    this._error = null;

    try {
      await this.hass.callService(
        'grainfather',
        'set_controller_target_temperature',
        {
          device_id: deviceId,
          temperature: target,
          confirm: true,
        },
      );
    } catch (err) {
      this._error = err?.message || String(err);
    } finally {
      this._busy = false;
    }
  }

  _result() {
    const attrs = this._temperatureState()?.attributes || {};
    if (this._error) return { state: 'error', text: this._error };
    const result = attrs.target_write_last_result;
    if (!result) return null;
    const requested = _fmtTemp(attrs.target_write_last_requested_value);
    const readback = _fmtTemp(attrs.target_write_last_readback_value);
    if (result === 'pending') {
      return { state: 'pending', text: this._t('pending_readback', { target: requested }) };
    }
    if (result === 'verified') {
      return { state: 'verified', text: this._t('verified_readback', { target: readback }) };
    }
    if (result === 'mismatch') {
      return {
        state: 'mismatch',
        text: this._t('mismatch_readback', { requested, received: readback }),
      };
    }
    if (result === 'timeout') {
      return { state: 'timeout', text: this._t('timeout_readback', { target: requested }) };
    }
    return { state: String(result), text: String(result) };
  }

  _diagnosticRows() {
    const attrs = this._temperatureState()?.attributes || {};
    const controller = this._controllerStatus();
    const mqtt = this._mqttStatus();
    return [
      [this._t('diag_controller'), controller.label],
      [this._t('diag_mqtt'), mqtt.label],
      [this._t('diag_broker'), attrs.live_mqtt_broker],
      [this._t('diag_broker_connected'), attrs.live_mqtt_transport_connected],
      [this._t('diag_subscribed'), attrs.live_mqtt_subscribed],
      [this._t('diag_codes'), attrs.live_mqtt_subscription_codes?.join(', ')],
      [this._t('diag_event_fresh'), attrs.live_mqtt_event_fresh],
      [this._t('diag_event_age'), attrs.live_mqtt_event_age_seconds],
      [this._t('diag_last_event'), attrs.live_mqtt_event_last_received_at],
      [this._t('diag_last_topic'), attrs.live_mqtt_last_topic],
      [this._t('diag_temp_source'), attrs.effective_temperature_source],
      [this._t('diag_target_source'), this._targetState()?.attributes?.effective_target_temperature_source],
      [this._t('diag_last_error'), attrs.live_mqtt_last_error],
      [this._t('diag_last_request'), attrs.target_write_last_requested_at],
      [this._t('diag_requested'), attrs.target_write_last_requested_value],
      [this._t('diag_result'), attrs.target_write_last_result],
      [this._t('diag_readback'), attrs.target_write_last_readback_value],
      [this._t('diag_readback_time'), attrs.target_write_last_readback_at],
      [this._t('diag_device_id'), this._deviceId()],
    ];
  }

  render() {
    if (!this.hass) return nothing;
    if (!ensureTranslations(this.hass, () => this.requestUpdate())) return nothing;

    const tempState = this._temperatureState();
    const targetState = this._targetState();
    const currentTemp = _number(tempState?.state);
    const currentTarget = this._currentTarget();
    const draft = this._draftValue();
    const deviceId = this._deviceId();
    const controller = this._controllerStatus();
    const mqtt = this._mqttStatus();
    const issues = this._entityIssues();
    const canWrite = this._canWrite();
    const result = this._result();

    const heating = this._binaryState(this._config.heating_entity);
    const cooling = this._binaryState(this._config.cooling_entity);
    const controlActive = this._binaryState(this._config.control_active_entity);
    const telemetryLive = mqtt.key === 'online';

    const changed = (
      draft != null
      && currentTarget != null
      && Math.abs(draft - currentTarget) >= 0.001
    );
    const delta = (
      draft != null && currentTarget != null
        ? draft - currentTarget
        : null
    );
    const step = Number(this._config.step ?? DEFAULT_STEP);

    return html`
      <ha-card>
        <div class="header">
          <div>
            <div class="title">${this._config.name}</div>
            <div class="subtitle">${this._t('supervised')}</div>
          </div>
          <div class="badges">
            ${[controller, mqtt].map((status) => html`
              <div class="badge ${status.key}">
                <ha-icon icon="${status.icon}"></ha-icon>
                ${status.label}
              </div>
            `)}
          </div>
        </div>

        ${issues.length ? html`
          <div class="result error">
            ${this._t('entity_error')}
          </div>
        ` : nothing}

        ${tempState && targetState && controller.key === 'online' ? html`
          <div class="temperatures">
            <div class="metric">
              <div class="metric-label">${this._t('current')}</div>
              <div class="metric-value current">${_fmtTemp(currentTemp)}</div>
            </div>
            <div class="metric">
              <div class="metric-label">${this._t('target')}</div>
              <div class="metric-value target">${_fmtTemp(currentTarget)}</div>
            </div>
          </div>

          ${!telemetryLive ? html`
            <p class="notice">
              ${this._t('mqtt_fallback')}
            </p>
          ` : nothing}

          <div class="status-row">
            <div class="status ${telemetryLive && heating === true ? 'heat' : ''}">
              ${!telemetryLive || heating == null
                ? this._t('heat_unknown') : heating ? this._t('heating') : this._t('heat_off')}
            </div>
            <div class="status ${telemetryLive && cooling === true ? 'cool' : ''}">
              ${!telemetryLive || cooling == null
                ? this._t('cool_unknown') : cooling ? this._t('cooling') : this._t('cool_off')}
            </div>
            <div class="status ${telemetryLive && controlActive === true ? 'active' : ''}">
              ${!telemetryLive || controlActive == null
                ? this._t('control_unknown') : controlActive ? this._t('control_active') : this._t('control_off')}
            </div>
          </div>

          <div class="control">
            <div class="control-label">${this._t('new_target')}</div>
            <div class="target-editor">
              <button
                class="step-btn"
                ?disabled=${this._busy || draft == null || !canWrite}
                @click=${() => this._nudge(-step)}
                aria-label="${this._t('decrease_target')}"
              >−</button>
              <input
                type="number"
                .value=${draft == null ? '' : String(draft)}
                min=${this._config.min}
                max=${this._config.max}
                step=${step}
                ?disabled=${this._busy || !canWrite}
                @input=${(event) => this._setDraft(event.target.value)}
              />
              <button
                class="step-btn"
                ?disabled=${this._busy || draft == null || !canWrite}
                @click=${() => this._nudge(step)}
                aria-label="${this._t('increase_target')}"
              >+</button>
            </div>
            <div class="delta">
              ${delta == null
                ? nothing
                : Math.abs(delta) < 0.001
                  ? this._t('unchanged')
                  : this._t('target_delta', { delta: `${delta > 0 ? '+' : ''}${delta.toFixed(1)}` })}
            </div>

            ${!this._armed ? html`
              <button
                class="action-btn"
                ?disabled=${this._busy || !canWrite || !changed}
                @click=${this._arm}
              >
                ${this._busy ? this._t('waiting') : this._t('arm')}
              </button>
            ` : html`
              <div class="confirm-box">
                <div class="confirm-title">${this._t('confirm_target', { target: _fmtTemp(draft) })}</div>
                <div class="confirm-copy">
                  ${this._t('confirm_info')}
                </div>
                <div class="confirm-actions">
                  <button class="cancel-btn" @click=${this._cancel}>${this._t('cancel')}</button>
                  <button
                    class="action-btn confirm"
                    ?disabled=${this._busy || !canWrite}
                    @click=${this._apply}
                  >
                    ${this._t('apply', { target: _fmtTemp(draft) })}
                  </button>
                </div>
              </div>
            `}
            ${!canWrite ? html`
              <p class="notice">
                ${this._t('unavailable_controls')}
              </p>
            ` : nothing}
            <div class="fineprint">
              ${this._t('bounds', {
                id: deviceId ?? '—',
                min: Number(this._config.min).toFixed(1),
                max: Number(this._config.max).toFixed(1),
              })}
            </div>
          </div>
        ` : html`
          <p class="notice">
            ${this._t('missing_controller')}
          </p>
        `}

        ${result
          ? html`<div class="result ${result.state}">${this._t('last_write')} ${result.text}</div>`
          : nothing}

        <details class="diagnostics">
          <summary>${this._t('diagnostics')}</summary>
          <div class="diag-grid">
            ${this._diagnosticRows().map(([name, value]) => html`
              <div class="diag-row">
                <span>${name}</span><span>${_diagnosticValue(value, this.hass)}</span>
              </div>
            `)}
          </div>
          ${issues.length ? html`
            <div class="entity-help">
              <strong>${this._t('needs_attention')}</strong>
              <ul>${issues.map((issue) => html`<li>${issue}</li>`)}</ul>
            </div>
          ` : nothing}
          <div class="entity-help">
            <strong>${this._t('available_entities')}</strong>
            ${this._suggestedEntities().length ? html`
              <ul>${this._suggestedEntities().map((id) => html`<li>${id}</li>`)}</ul>
            ` : html`
              <p>${this._t('none_found')}</p>
            `}
            ${this._t('yaml_hint')}
          </div>
        </details>
      </ha-card>
    `;
  }

  static getConfigElement() {
    return document.createElement('grainfather-gf30-control-card-editor');
  }

  static getStubConfig() {
    // No implicit first-device selection: the visual editor binds one GF30.
    return { type: 'custom:grainfather-gf30-control-card', name: 'Grainfather GF30' };
  }
}


// Home Assistant native visual editor. Select the physical device, not a random
// collection of entities, so status sensors cannot be silently cross-wired.
class GrainfatherGf30ControlCardEditor extends LitElement {
  static properties = {
    hass: { attribute: false },
    _config: { state: true },
    _registry: { state: true },
  };

  static styles = css`
    :host { display: block; }
    .field { display: grid; gap: 5px; margin: 0 0 16px; }
    label { font-size: .9rem; font-weight: 600; }
    select, input {
      width: 100%; box-sizing: border-box; padding: 11px 9px;
      border-radius: 9px; color: var(--primary-text-color);
      background: var(--card-background-color);
      border: 1px solid var(--divider-color);
      font: inherit;
    }
    .hint { margin: 4px 0 12px; color: var(--secondary-text-color); font-size: .83rem; }
    .row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
    .status { font-size: .8rem; color: var(--warning-color, #ff9800); }
  `;

  constructor() {
    super();
    this._config = {};
    this._registry = null;
    this._registryRequested = false;
  }

  setConfig(config) {
    this._config = { ...config };
  }

  updated(changed) {
    if (changed.has('hass') && !this._registryRequested) {
      this._registryRequested = true;
      _gf30ReadRegistry(this.hass).then((registry) => {
        this._registry = registry;
        this.requestUpdate();
      });
    }
  }

  _updateConfig(next) {
    this._config = next;
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: { config: next },
      bubbles: true,
      composed: true,
    }));
  }

  _selectDevice(temperatureEntity) {
    const device = _gf30Discover(this.hass, this._registry)
      .find((item) => item.temperature_entity === temperatureEntity);
    if (!device) return;
    const next = { ...this._config, ..._gf30DeviceConfig(device) };
    // Empty optional links must not retain an older controller's binary flags.
    for (const key of ['online_entity', 'heating_entity', 'cooling_entity',
      'control_active_entity', 'target_entity', 'mapping_issues']) {
      if (!next[key]) delete next[key];
    }
    this._updateConfig(next);
  }

  _field(name, value) {
    const next = { ...this._config, [name]: value };
    this._updateConfig(next);
  }

  _t(key, values) {
    return gf30T(this.hass, key, values);
  }

  render() {
    if (!ensureTranslations(this.hass, () => this.requestUpdate())) return nothing;
    const devices = _gf30Discover(this.hass, this._registry);
    return html`
      <div class="field">
        <label for="gf30-device">${this._t('editor_controller')}</label>
        <select id="gf30-device"
          .value=${this._config.temperature_entity || ''}
          @change=${(event) => this._selectDevice(event.target.value)}>
          <option value="">${this._t('editor_select')}</option>
          ${devices.map((device) => html`
            <option value=${device.temperature_entity}
              ?selected=${device.temperature_entity === this._config.temperature_entity}>
              ${device.name} — ID ${device.id}
            </option>
          `)}
        </select>
        ${!devices.length ? html`
          <p class="hint">${this._t('editor_no_devices')}</p>
        ` : nothing}
        ${devices.some((device) => device.temperature_entity ===
          this._config.temperature_entity && device.issues.length) ? html`
          <p class="status">${this._t('editor_mapping_warning')}</p>
        ` : nothing}
      </div>
      <div class="field">
        <label for="gf30-name">${this._t('editor_title')}</label>
        <input id="gf30-name" type="text" .value=${this._config.name || ''}
          @change=${(event) => this._field('name', event.target.value)}>
      </div>
      <div class="row">
        ${[['min', this._t('editor_min')], ['max', this._t('editor_max')],
          ['step', this._t('editor_step')]]
          .map(([key, label]) => html`
            <div class="field">
              <label>${label}</label>
              <input type="number" .value=${String(this._config[key] ??
                (key === 'min' ? 0 : key === 'max' ? 40 : 0.5))}
                min=${key === 'step' ? '0.1' : '0'}
                max=${key === 'step' ? '5' : '40'}
                step="0.1"
                @change=${(event) => {
                  const value = Number(event.target.value);
                  if (Number.isFinite(value)) this._field(key, value);
                }}>
            </div>
          `)}
      </div>
      <p class="hint">${this._t('editor_hint')}</p>
    `;
  }
}

// One overview works for one or many controllers; the detail card is a normal
// supervised control card configured for the selected controller only.
class GrainfatherGf30OverviewCard extends LitElement {
  static properties = {
    hass: { attribute: false },
    _config: { state: true },
    _registry: { state: true },
    _selectedKey: { state: true },
  };

  static styles = css`
    :host { display: block; }
    ha-card { padding: 16px; border-radius: 16px; }
    .heading { font-size: 1.15rem; font-weight: 700; margin-bottom: 12px; }
    .tiles { display: grid; grid-template-columns:
      repeat(var(--gf-cols, 2), minmax(0, 1fr)); gap: 12px; }
    .tile {
      appearance: none; border: 1px solid var(--divider-color);
      border-radius: 14px; padding: 13px; text-align: left;
      background: var(--card-background-color); color: var(--primary-text-color);
      cursor: pointer; min-width: 0; font: inherit; overflow-wrap: anywhere;
    }
    .tile:focus-visible { outline: 2px solid var(--primary-color); }
    .tile.selected { border: 2px solid var(--primary-color); padding: 12px; }
    .name { font-weight: 700; margin-bottom: 6px; }
    .tag { font-size: .75rem; color: var(--secondary-text-color); }
    .tag.live { color: var(--success-color, #43a047); }
    .tag.problem { color: var(--warning-color, #ff9800); }
    .temp { font-size: 1.4rem; font-weight: 800; margin: 6px 0; }
    .target { font-size: .82rem; color: var(--secondary-text-color); }
    .detail { margin-top: 16px; border-top: 1px solid var(--divider-color);
      padding-top: 14px; }
    .hint { color: var(--secondary-text-color); font-size: .83rem; }
    @media (max-width: 540px) {
      .tiles { grid-template-columns: 1fr; }
    }
  `;

  constructor() {
    super();
    this._config = { name: 'Grainfather GF30', columns: 2, show_offline: true };
    this._registry = null;
    this._registryRequested = false;
    this._selectedKey = null;
    this._detailCard = null;
    this._detailConfigSignature = null;
  }

  setConfig(config) {
    this._config = { name: 'Grainfather GF30', columns: 2, show_offline: true, ...config };
  }

  static getCardSize() {
    return 7;
  }

  static getConfigElement() {
    return document.createElement('grainfather-gf30-overview-card-editor');
  }

  static getStubConfig() {
    return { type: 'custom:grainfather-gf30-overview-card',
      name: 'Grainfather GF30', columns: 2, show_offline: true };
  }

  _devices() {
    return _gf30Discover(this.hass, this._registry);
  }

  _selectedDevice() {
    return this._devices().find((device) =>
      device.key === this._selectedKey) || null;
  }

  _select(key) {
    // Switching/closing a device panel must never retain an armed draft.
    this._selectedKey = this._selectedKey === key ? null : key;
    this._detailCard = null;
    this._detailConfigSignature = null;
  }

  updated(changed) {
    if (changed.has('hass') && !this._registryRequested) {
      this._registryRequested = true;
      _gf30ReadRegistry(this.hass).then((registry) => {
        this._registry = registry;
        this.requestUpdate();
      });
    }
    const selected = this._selectedDevice();
    const slot = this.renderRoot?.querySelector('#gf30-detail-slot');
    if (!selected || !slot) return;
    const detailConfig = _gf30DeviceConfig(selected);
    const signature = JSON.stringify(detailConfig);
    if (!this._detailCard) {
      this._detailCard = document.createElement('grainfather-gf30-control-card');
    }
    if (signature !== this._detailConfigSignature) {
      this._detailCard.setConfig(detailConfig);
      this._detailConfigSignature = signature;
    }
    this._detailCard.hass = this.hass;
    if (slot.firstChild !== this._detailCard) {
      slot.replaceChildren(this._detailCard);
    }
  }

  _t(key, values) {
    return gf30T(this.hass, key, values);
  }

  render() {
    if (!this.hass) return nothing;
    if (!ensureTranslations(this.hass, () => this.requestUpdate())) return nothing;
    const devices = this._devices().filter((device) =>
      this._config.show_offline !== false
      || this.hass.states[device.temperature_entity]?.attributes?.controller_online !== false);
    const selected = this._selectedDevice();
    const columns = Math.max(1, Math.min(3, _number(this._config.columns) || 2));
    return html`
      <ha-card>
        <div class="heading">${this._config.name}</div>
        ${devices.length ? html`
          <div class="tiles" style=${`--gf-cols: ${columns}`}>
            ${devices.map((device) => {
              const temp = this.hass.states[device.temperature_entity];
              const target = this.hass.states[device.target_entity];
              const attrs = temp?.attributes || {};
              const live = attrs.live_mqtt_transport_connected === true
                && attrs.live_mqtt_subscribed === true
                && attrs.live_mqtt_event_fresh === true;
              const controller = attrs.controller_online;
              return html`
                <button class="tile ${device.key === this._selectedKey ? 'selected' : ''}"
                  data-device-id=${device.id} @click=${() => this._select(device.key)}
                  aria-pressed=${device.key === this._selectedKey ? 'true' : 'false'}>
                  <div class="name">${device.name}</div>
                  <div class="tag ${live ? 'live' : 'problem'}">
                    ${controller === false ? this._t('overview_offline') :
                      controller == null ? this._t('overview_unknown') :
                      live ? this._t('overview_live') : this._t('overview_not_live')}
                  </div>
                  <div class="temp">${_fmtTemp(temp?.state)}</div>
                  <div class="target">${this._t('overview_target', { target: _fmtTemp(target?.state) })}</div>
                  <div class="tag">${live ? this._t('overview_live_data') : this._t('overview_history')}</div>
                  ${device.issues.length ? html`
                    <div class="tag problem">${this._t('overview_mapping', { issues: device.issues.join(', ') })}</div>
                  ` : nothing}
                </button>
              `;
            })}
          </div>
        ` : html`
          <p class="hint">${this._t('overview_empty')}</p>
        `}
        ${selected ? html`
          <div class="detail">
            <div class="hint">${this._t('overview_selected', { name: selected.name, id: selected.id })}</div>
            <div id="gf30-detail-slot"></div>
          </div>
        ` : html`
          ${devices.length ? html`
            <p class="hint">${this._t('overview_pick')}</p>
          ` : nothing}
        `}
      </ha-card>
    `;
  }
}

class GrainfatherGf30OverviewEditor extends LitElement {
  static properties = {
    hass: { attribute: false },
    _config: { state: true },
  };

  static styles = css`
    :host { display: block; }
    .field { display: grid; gap: 6px; margin-bottom: 16px; }
    label { font-weight: 600; font-size: .9rem; }
    input, select {
      width: 100%; box-sizing: border-box;
      padding: 11px 9px; border: 1px solid var(--divider-color);
      border-radius: 9px; color: var(--primary-text-color);
      background: var(--card-background-color); font: inherit;
    }
    .note { color: var(--secondary-text-color); font-size: .82rem; }
  `;

  constructor() {
    super();
    this._config = {};
  }

  setConfig(config) {
    this._config = { ...config };
  }

  _field(field, value) {
    const next = { ...this._config, [field]: value };
    this._config = next;
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: { config: next },
      bubbles: true,
      composed: true,
    }));
  }

  _t(key, values) {
    return gf30T(this.hass, key, values);
  }

  render() {
    if (!ensureTranslations(this.hass, () => this.requestUpdate())) return nothing;
    return html`
      <div class="field">
        <label for="gf30-overview-name">${this._t('editor_title')}</label>
        <input id="gf30-overview-name" type="text"
          .value=${this._config.name || 'Grainfather GF30'}
          @change=${(event) => this._field('name', event.target.value)}>
      </div>
      <div class="field">
        <label for="gf30-overview-columns">${this._t('editor_columns')}</label>
        <select id="gf30-overview-columns"
          @change=${(event) => this._field('columns', Number(event.target.value))}>
          ${[1, 2, 3].map((n) => html`
            <option value=${n} ?selected=${Number(this._config.columns ?? 2) === n}>
              ${n}
            </option>
          `)}
        </select>
      </div>
      <label class="field">
        <span>
          <input type="checkbox" style="width:auto"
            .checked=${this._config.show_offline !== false}
            @change=${(event) => this._field('show_offline', event.target.checked)}>
          ${this._t('editor_offline')}
        </span>
      </label>
      <p class="note">${this._t('editor_overview_hint')}</p>
    `;
  }
}

customElements.define('grainfather-gf30-control-card', GrainfatherGf30ControlCard);
customElements.define('grainfather-gf30-control-card-editor', GrainfatherGf30ControlCardEditor);
customElements.define('grainfather-gf30-overview-card', GrainfatherGf30OverviewCard);
customElements.define('grainfather-gf30-overview-card-editor', GrainfatherGf30OverviewEditor);

window.customCards = window.customCards || [];
window.customCards.push({
  type: 'grainfather-gf30-control-card',
  name: 'Grainfather GF30 Supervised Control',
  description: 'Supervised GF30 target control with explicit apply and MQTT readback.',
  preview: true,
});

window.customCards.push({
  type: 'grainfather-gf30-overview-card',
  name: 'Grainfather GF30 Overview',
  description: 'Auto-discovered multi-GF30 overview with independent supervised control panels.',
  preview: true,
});
