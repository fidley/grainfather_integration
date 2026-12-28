import { densityUnitOptions, ensureTranslations, statusLabel, t, tEditor } from './grainfather-i18n.js';

class GrainfatherOnTapCard extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._config = {
      density_unit: 'default',
      font: 'chalkboard',
      tap_to_set_status: false,
      show_batch_number: false,
      max_items: 12,
      show_on_tap: true,
      show_coming_soon: true,
      show_notes: false,
      coming_soon_show_brewing: true,
      coming_soon_show_fermenting: true,
      coming_soon_show_conditioning: true,
    };
    this._menu = null;
    this._busy = false;
    this._error = '';
    this.attachShadow({ mode: 'open' });
    this.shadowRoot.addEventListener('click', (event) => this._onClick(event));
  }

  set hass(value) {
    this._hass = value;
    try {
      this._render();
    } catch (error) {
      console.error('Grainfather On Tap Card render error:', error);
      this._renderError(error);
    }
  }

  setConfig(config) {
    try {
      const merged = Object.assign({
        density_unit: 'default',
        font: 'chalkboard',
        tap_to_set_status: false,
        show_batch_number: false,
        max_items: 12,
        show_on_tap: true,
        show_coming_soon: true,
        show_notes: false,
        coming_soon_show_brewing: true,
        coming_soon_show_fermenting: true,
        coming_soon_show_conditioning: true,
      }, config || {});

      merged.show_on_tap = merged.show_on_tap !== false;
      merged.show_coming_soon = merged.show_coming_soon !== false;
      merged.show_notes = merged.show_notes === true;
      merged.tap_to_set_status = merged.tap_to_set_status === true;
      merged.show_batch_number = merged.show_batch_number === true;
      merged.coming_soon_show_brewing = merged.coming_soon_show_brewing !== false;
      merged.coming_soon_show_fermenting = merged.coming_soon_show_fermenting !== false;
      merged.coming_soon_show_conditioning = merged.coming_soon_show_conditioning !== false;
      const normalizedConfiguredUnit = String(merged.density_unit || 'default').toLowerCase();
      merged.density_unit = ['default', 'sg', 'plato', 'brix', 'none'].includes(normalizedConfiguredUnit)
        ? normalizedConfiguredUnit
        : 'default';
      const normalizedFont = String(merged.font || 'chalkboard').toLowerCase();
      merged.font = ['chalkboard', 'kalam', 'system'].includes(normalizedFont)
        ? normalizedFont
        : 'chalkboard';

      if (merged.max_items !== undefined) {
        const n = Number(merged.max_items);
        if (!Number.isFinite(n) || n < 1) {
          throw new Error(tEditor('card_on_tap.max_items_invalid') ?? 'max_items_invalid');
        }
        merged.max_items = Math.floor(n);
      }
      this._config = merged;
      this._render();
    } catch (error) {
      console.error('Grainfather On Tap Card config error:', error);
      this._renderError(error);
    }
  }

  static getStubConfig() {
    return {
      density_unit: 'default',
      font: 'chalkboard',
      tap_to_set_status: false,
      show_batch_number: false,
      max_items: 12,
      show_on_tap: true,
      show_coming_soon: true,
      show_notes: false,
      coming_soon_show_brewing: true,
      coming_soon_show_fermenting: true,
      coming_soon_show_conditioning: true,
    };
  }

  static getConfigForm() {
    ensureTranslations(_resolveHass());
    const fields = [
      'font',
      'tap_to_set_status',
      'show_batch_number',
      'show_on_tap',
      'show_coming_soon',
      'show_notes',
      'coming_soon_show_brewing',
      'coming_soon_show_fermenting',
      'coming_soon_show_conditioning',
      'max_items',
    ];
    return {
      schema: [
        {
          name: 'density_unit',
          required: false,
          default: 'default',
          selector: {
            select: {
              mode: 'dropdown',
              options: densityUnitOptions('Plato', 'Brix', true),
            },
          },
        },
        {
          name: 'font',
          required: false,
          default: 'chalkboard',
          selector: {
            select: {
              mode: 'dropdown',
              options: _fontOptions(),
            },
          },
        },
        {
          name: 'tap_to_set_status',
          required: false,
          default: false,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'show_batch_number',
          required: false,
          default: false,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'show_on_tap',
          required: false,
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'show_coming_soon',
          required: false,
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'show_notes',
          required: false,
          default: false,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'coming_soon_show_brewing',
          required: false,
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'coming_soon_show_fermenting',
          required: false,
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'coming_soon_show_conditioning',
          required: false,
          default: true,
          selector: {
            boolean: {},
          },
        },
        {
          name: 'max_items',
          required: false,
          selector: {
            number: {
              min: 1,
              max: 50,
              step: 1,
              mode: 'box',
            },
          },
        },
      ],
      computeLabel: (schema) => {
        if (schema.name === 'density_unit') return tEditor('card_common.density_unit');
        return fields.includes(schema.name) ? tEditor(`card_on_tap.${schema.name}`) : undefined;
      },
      computeHelper: (schema) => {
        if (schema.name === 'density_unit') return tEditor('card_common.density_unit_helper');
        return fields.includes(schema.name) ? tEditor(`card_on_tap.${schema.name}_helper`) : undefined;
      },
    };
  }

  getCardSize() {
    return 4;
  }

  getGridOptions() {
    return { columns: 'full' };
  }

  _renderError(error) {
    if (!this.shadowRoot) return;
    const errorMsg = error && error.message ? error.message : this._t('error_unknown');
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; }
        ha-card {
          border-radius: 14px;
          border: 1px solid #ff6b6b;
          background: linear-gradient(160deg, #2a1f1f 0%, #1a0f0f 100%);
          box-shadow: 0 12px 24px rgba(0, 0, 0, 0.34);
          padding: 16px;
          color: #f4efe3;
        }
        .error-content {
          text-align: center;
        }
        .error-title {
          font-size: 1.2rem;
          font-weight: bold;
          color: #ff9999;
          margin-bottom: 8px;
        }
        .error-message {
          font-size: 0.9rem;
          color: #ddd;
          margin-bottom: 12px;
          font-family: monospace;
          white-space: pre-wrap;
          word-break: break-word;
        }
        .refresh-hint {
          font-size: 0.85rem;
          color: #b0b0b0;
        }
      </style>
      <ha-card>
        <div class="error-content">
          <div class="error-title">${_escapeHtml(this._t('error_title'))}</div>
          <div class="error-message">${_escapeHtml(errorMsg)}</div>
          <div class="refresh-hint">${_escapeHtml(this._t('refresh_hint'))}</div>
        </div>
      </ha-card>
    `;
  }

  _t(key) {
    return t(this._hass, `card_on_tap.${key}`);
  }

  _formatAbv(raw) {
    if (raw == null || raw === 'unknown' || raw === 'unavailable') {
      return '-';
    }
    const parsed = Number.parseFloat(raw);
    if (!Number.isFinite(parsed)) {
      return String(raw);
    }
    return `${parsed.toFixed(1)}%`;
  }

  _normalizeBatchNumber(raw) {
    if (raw == null || raw === '' || raw === 'unknown' || raw === 'unavailable') {
      return '-';
    }
    const parsed = Number.parseInt(String(raw), 10);
    if (Number.isFinite(parsed)) {
      return String(parsed);
    }
    return String(raw);
  }

  _collectRowsByStatuses(statuses) {
    try {
      if (!this._hass || !this._hass.states || typeof this._hass.states !== 'object') {
        return [];
      }

      const allowedStatuses = new Set((statuses || []).map((value) => String(value).toLowerCase()));
      const rows = [];
      const states = this._hass.states;

      for (const entityId of Object.keys(states || {})) {
        if (!entityId.endsWith('_batch_number')) continue;

        const stateObj = states[entityId];
        if (!stateObj) continue;
        
        const attrs = stateObj && stateObj.attributes ? stateObj.attributes : {};
        if (attrs.grainfather_entity_type !== 'brew_session') continue;

        const densityUnit = _resolveDensityUnit(this._config && this._config.density_unit, attrs);

        const status = String(attrs.status || '').toLowerCase();
        if (!allowedStatuses.has(status)) continue;

        const base = entityId.slice(0, -'_batch_number'.length);
        const styleEntity = states[`${base}_style`];
        const abvEntity = states[`${base}_abv`];
        const originalGravityEntity = states[`${base}_original_gravity`];
        const batchNumber = this._normalizeBatchNumber(attrs.batch_number != null ? attrs.batch_number : stateObj.state);
        const batchName = attrs.session_name || attrs.recipe_name || this._t('batch_name_unknown');
        const style = _safeState(styleEntity) || this._t('style_unknown');
        const abv = this._formatAbv(_safeState(abvEntity));
        const originalGravity = densityUnit === 'none'
          ? ''
          : _formatGravityFromSg(_safeState(originalGravityEntity), densityUnit, true);
        const notes = attrs.notes != null ? String(attrs.notes).trim() : '';

        const brewSessionId = attrs.brew_session_id != null ? attrs.brew_session_id : null;
        const recipeId = attrs.recipe_id != null ? attrs.recipe_id : null;

        rows.push({ entityId, batchNumber, batchName, style, abv, originalGravity, notes, brewSessionId, recipeId, status });
      }

      rows.sort((a, b) => {
        const aNum = Number.parseInt(a.batchNumber, 10);
        const bNum = Number.parseInt(b.batchNumber, 10);
        if (Number.isFinite(aNum) && Number.isFinite(bNum) && aNum !== bNum) {
          return aNum - bNum;
        }
        return a.entityId.localeCompare(b.entityId);
      });

      const uniqueByBatch = [];
      const seen = new Set();
      for (const row of rows) {
        const key = `batch:${row.batchNumber}|name:${String(row.batchName).trim().toLowerCase()}`;
        if (seen.has(key)) continue;
        seen.add(key);
        uniqueByBatch.push(row);
      }

      const maxItems = Number(this._config && this._config.max_items) || 12;
      return uniqueByBatch.slice(0, maxItems);
    } catch (error) {
      console.error('Error collecting rows:', error);
      return [];
    }
  }

  _renderMenu(rows) {
    if (!this._menu) return '';
    const row = rows.find((r) => r.entityId === this._menu.entityId);
    if (!row) return '';
    const current = String(row.status || '').toLowerCase();
    const buttons = _STATUS_CHOICES.map((status) => `
      <button type="button" data-action="set-status" data-status="${status}"
        ${status === current ? 'aria-current="true"' : ''} ${this._busy ? 'disabled' : ''}>
        ${_escapeHtml(statusLabel(this._hass, status))}
      </button>`).join('');
    return `
      <div class="backdrop" data-action="close-menu">
        <div class="menu" role="dialog" aria-modal="true">
          <h3 class="menu-title">${_escapeHtml(row.batchName)}</h3>
          ${this._error ? `<p class="menu-error">${_escapeHtml(this._error)}</p>` : ''}
          ${buttons}
          <button type="button" class="cancel" data-action="close-menu">${_escapeHtml(this._t('status_cancel'))}</button>
        </div>
      </div>`;
  }

  _onClick(event) {
    const target = event.target && event.target.closest ? event.target.closest('[data-action]') : null;
    if (!target) return;
    const action = target.dataset.action;
    if (action === 'open-status') {
      this._menu = { entityId: target.dataset.entity };
      this._error = '';
      this._render();
    } else if (action === 'close-menu') {
      // Backdrop clicks close; clicks inside the menu body must not.
      if (target.classList.contains('backdrop') && event.target !== target) return;
      this._menu = null;
      this._error = '';
      this._render();
    } else if (action === 'set-status') {
      this._setStatus(target.dataset.status);
    }
  }

  async _setStatus(status) {
    if (!this._menu || this._busy || !this._hass) return;
    const rows = [
      ...this._collectRowsByStatuses(['serving']),
      ...this._collectRowsByStatuses(['brewing', 'fermenting', 'conditioning']),
    ];
    const row = rows.find((r) => r.entityId === this._menu.entityId);
    if (!row || row.brewSessionId == null) {
      this._error = this._t('status_failed');
      this._render();
      return;
    }
    if (String(row.status).toLowerCase() === status) {
      this._menu = null;
      this._render();
      return;
    }
    const data = { brew_session_id: Number(row.brewSessionId), status };
    if (row.recipeId != null) data.recipe_id = Number(row.recipeId);
    this._busy = true;
    this._error = '';
    this._render();
    try {
      await this._hass.callService('grainfather', 'set_brew_session_status', data);
      this._menu = null;
    } catch (error) {
      console.error('Grainfather On Tap Card status change failed:', error);
      this._error = `${this._t('status_failed')}${error && error.message ? ` (${error.message})` : ''}`;
    } finally {
      this._busy = false;
      this._render();
    }
  }

  _chalkClass(index) {
    const palette = ['chalk-white', 'chalk-yellow', 'chalk-blue', 'chalk-mint', 'chalk-pink', 'chalk-orange'];
    return palette[index % palette.length];
  }

  _render() {
    try {
      if (!this.shadowRoot) return;
      if (!ensureTranslations(this._hass, () => this._render())) return;

      const showOnTap = this._config && this._config.show_on_tap !== false;
      const showCommingSoon = this._config && this._config.show_coming_soon !== false;
      const showNotes = this._config && this._config.show_notes === true;

      const comingSoonStatuses = [];
      if (this._config && this._config.coming_soon_show_brewing !== false) {
        comingSoonStatuses.push('brewing');
      }
      if (this._config && this._config.coming_soon_show_fermenting !== false) {
        comingSoonStatuses.push('fermenting');
      }
      if (this._config && this._config.coming_soon_show_conditioning !== false) {
        comingSoonStatuses.push('conditioning');
      }

      const onTapRows = showOnTap ? this._collectRowsByStatuses(['serving']) : [];
      const commingSoonRows = showCommingSoon
        ? this._collectRowsByStatuses(comingSoonStatuses)
        : [];

      const tappable = this._config && this._config.tap_to_set_status === true;

      const renderRows = (rows) => rows.length
        ? rows
            .map((row, index) => {
              const no = `${index + 1}.`;
              const showBatchNumber = this._config && this._config.show_batch_number === true;
              const displayName = _nameWithBatchNumber(row.batchName, row.batchNumber, showBatchNumber);
              const styleLine = `${_escapeHtml(displayName)} (${_escapeHtml(row.style)})`;
              const metricParts = [];
              if (row.abv && row.abv !== '-') {
                metricParts.push(row.abv);
              }
              if (row.originalGravity && row.originalGravity !== '-') {
                metricParts.push(row.originalGravity);
              }
              const metrics = metricParts.length ? metricParts.join(' / ') : row.abv;
              const abv = `- ${_escapeHtml(metrics)}`;
              return `
                <div class="entry">
                  <div class="line">
                    <span class="no chalk-white">${no}</span>
                    ${tappable
                      ? `<button type="button" class="style tappable ${this._chalkClass(index)}" data-action="open-status" data-entity="${_escapeHtml(row.entityId)}">${styleLine}</button>`
                      : `<span class="style ${this._chalkClass(index)}">${styleLine}</span>`}
                    <span class="abv">${abv}</span>
                  </div>
                  ${showNotes && row.notes ? `<div class="notes ${this._chalkClass(index)}">"${_escapeHtml(row.notes)}"</div>` : ''}
                </div>
              `;
            })
            .join('')
        : '';

      let sectionsHtml = '';

      if (showOnTap) {
        const onTapList = onTapRows.length
          ? renderRows(onTapRows)
          : `<div class="empty">${_escapeHtml(this._t('empty'))}</div>`;
        sectionsHtml += `
          <section class="group">
            <h2 class="title">${_escapeHtml(this._t('title'))}</h2>
            <div class="list">${onTapList}</div>
          </section>
        `;
      }

      if (showCommingSoon) {
        const commingSoonList = comingSoonStatuses.length === 0
          ? `<div class="empty">${_escapeHtml(this._t('no_coming_soon_statuses_enabled'))}</div>`
          : commingSoonRows.length
            ? renderRows(commingSoonRows)
            : `<div class="empty">${_escapeHtml(this._t('empty_coming_soon'))}</div>`;
        sectionsHtml += `
          <section class="group">
            <h2 class="title">${_escapeHtml(this._t('coming_soon_title'))}</h2>
            <div class="list">${commingSoonList}</div>
          </section>
        `;
      }

      if (!sectionsHtml) {
        sectionsHtml = `<div class="empty">${_escapeHtml(this._t('no_sections_enabled'))}</div>`;
      }

      const menuHtml = tappable ? this._renderMenu([...onTapRows, ...commingSoonRows]) : '';

      const fontSetting = this._config && this._config.font;
      if (fontSetting !== 'system') _ensureKalamFont();
      const fontStack = _fontStack(fontSetting);

      this.shadowRoot.innerHTML = `
        <style>
          :host { display: block; --gf-font: ${fontStack}; }
          ha-card {
            overflow: hidden;
            border-radius: 14px;
            border: 1px solid #6f6a57;
            background:
              radial-gradient(circle at 12% 15%, rgba(255, 255, 255, 0.05) 0 8%, transparent 9%),
              radial-gradient(circle at 88% 80%, rgba(255, 255, 255, 0.04) 0 10%, transparent 11%),
              linear-gradient(160deg, #212121 0%, #131313 45%, #1b1b1b 100%);
            box-shadow: 0 12px 24px rgba(0, 0, 0, 0.34), inset 0 0 0 2px rgba(255, 255, 255, 0.03);
            color: #f4efe3;
            position: relative;
          }
          .board {
            padding: 14px 16px 16px;
            position: relative;
            isolation: isolate;
          }
          .group + .group {
            margin-top: 18px;
          }
          .board::after {
            content: '';
            position: absolute;
            inset: 0;
            pointer-events: none;
            background: repeating-linear-gradient(
              -10deg,
              transparent 0,
              transparent 22px,
              rgba(255, 255, 255, 0.012) 22px,
              rgba(255, 255, 255, 0.012) 23px
            );
            z-index: -1;
          }
          .title {
            margin: 0 0 10px;
            font-size: clamp(1.22rem, 2.6vw, 1.9rem);
            line-height: 1.1;
            letter-spacing: 0.05em;
            text-transform: uppercase;
            font-family: var(--gf-font);
            color: #f2f0df;
            text-shadow: 0 1px 0 rgba(255, 255, 255, 0.11), 0 0 6px rgba(255, 255, 255, 0.2);
          }
          .list {
            display: grid;
            gap: 5px;
          }
          .entry {
            border-bottom: 1px dashed rgba(255, 255, 255, 0.11);
            padding-bottom: 4px;
          }
          .entry:last-child {
            border-bottom: none;
            padding-bottom: 0;
          }
          .line {
            display: grid;
            grid-template-columns: auto 1fr auto;
            align-items: baseline;
            gap: 8px;
            min-height: 30px;
          }
          .no {
            min-width: 2.2ch;
            font-family: var(--gf-font);
            font-size: clamp(1.08rem, 2vw, 1.42rem);
            color: #f6f2e8;
            font-weight: 700;
            text-shadow: 0 0 4px rgba(255, 255, 255, 0.28);
          }
          .style {
            font-family: var(--gf-font);
            font-size: clamp(1rem, 1.8vw, 1.35rem);
            line-height: 1.2;
            letter-spacing: 0.01em;
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
            text-shadow: 0 0 3px rgba(255, 255, 255, 0.18);
          }
          button.tappable {
            appearance: none;
            background: none;
            border: 0;
            margin: 0;
            padding: 0;
            text-align: left;
            cursor: pointer;
            font: inherit;
            font-family: var(--gf-font);
            font-size: clamp(1rem, 1.8vw, 1.35rem);
            -webkit-tap-highlight-color: transparent;
          }
          button.tappable:hover, button.tappable:focus-visible {
            text-decoration: underline dotted;
            text-underline-offset: 3px;
            outline: none;
          }
          .backdrop {
            position: absolute;
            inset: 0;
            z-index: 5;
            display: flex;
            align-items: center;
            justify-content: center;
            background: rgba(0, 0, 0, 0.6);
            padding: 12px;
          }
          .menu {
            width: min(320px, 100%);
            border: 1px solid #6f6a57;
            border-radius: 12px;
            background: #1b1b1b;
            padding: 12px;
            font-family: var(--gf-font);
            color: #f4efe3;
          }
          .menu-title {
            margin: 0 0 8px;
            font-size: 1.05rem;
            color: #f8dc7f;
            overflow-wrap: anywhere;
          }
          .menu-error {
            margin: 0 0 8px;
            color: #ff9999;
            font-size: 0.85rem;
          }
          .menu button {
            display: block;
            width: 100%;
            margin: 4px 0 0;
            padding: 9px 10px;
            text-align: left;
            font-family: var(--gf-font);
            font-size: 1rem;
            color: #f4efe3;
            background: rgba(255, 255, 255, 0.06);
            border: 1px solid rgba(255, 255, 255, 0.14);
            border-radius: 8px;
            cursor: pointer;
          }
          .menu button[aria-current="true"] {
            border-color: #f8dc7f;
            color: #f8dc7f;
          }
          .menu button:disabled { opacity: 0.5; cursor: default; }
          .menu button.cancel { background: transparent; text-align: center; }
          .abv {
            font-family: var(--gf-font);
            font-size: clamp(0.94rem, 1.7vw, 1.2rem);
            white-space: nowrap;
            text-shadow: 0 0 3px rgba(255, 255, 255, 0.16);
            color: #f8e8a2;
          }
          .notes {
            margin-left: calc(2.2ch + 8px + 1.4em);
            margin-top: 2px;
            font-family: var(--gf-font);
            font-size: clamp(0.74rem, 1.1vw, 0.88rem);
            line-height: 1.25;
            text-shadow: 0 0 2px rgba(255, 255, 255, 0.1);
            white-space: normal;
            word-break: break-word;
          }
          .empty {
            padding: 8px 0 4px;
            font-family: var(--gf-font);
            color: #ded8c4;
            text-shadow: 0 0 2px rgba(255, 255, 255, 0.16);
            opacity: 0.9;
          }
          .chalk-white { color: #f6f2e8; }
          .chalk-yellow { color: #f8dc7f; }
          .chalk-blue { color: #9fd2ff; }
          .chalk-mint { color: #9ce7cc; }
          .chalk-pink { color: #f7b9cd; }
          .chalk-orange { color: #ffbf8a; }
          @media (max-width: 520px) {
            .board { padding: 12px 12px 13px; }
            .line {
              gap: 6px;
              min-height: 0;
              grid-template-columns: auto 1fr auto;
              align-items: start;
            }
            .style {
              white-space: normal;
              overflow: visible;
              text-overflow: unset;
              word-break: break-word;
            }
            .abv {
              margin-top: 1px;
            }
          }
        </style>
        <ha-card>
          <div class="board">
            ${sectionsHtml}
          </div>
          ${menuHtml}
        </ha-card>
      `;
    } catch (error) {
      console.error('Grainfather On Tap Card render error:', error);
      this._renderError(error);
    }
  }
}

const _STATUS_CHOICES = ['planning', 'brewing', 'fermenting', 'conditioning', 'serving', 'completed'];

// Grainfather session names usually embed the batch ("Saison #50"). Off strips that
// "#NN" token; on keeps it, appending the batch number if the name lacks one.
function _nameWithBatchNumber(name, batchNumber, show) {
  const text = String(name == null ? '' : name);
  if (show) {
    if (/#\d+/.test(text) || !batchNumber || batchNumber === '-') return text;
    return `${text} #${batchNumber}`;
  }
  const stripped = text.replace(/\s*#\d+\b/g, '').replace(/\s{2,}/g, ' ').trim();
  return stripped || text;
}

function _fontOptions() {
  return [
    { value: 'chalkboard', label: tEditor('card_on_tap.font_chalkboard') ?? 'Chalkboard (Chalkduster, then Kalam)' },
    { value: 'kalam', label: tEditor('card_on_tap.font_kalam') ?? 'Kalam' },
    { value: 'system', label: tEditor('card_on_tap.font_system') ?? 'System default' },
  ];
}

function _fontStack(font) {
  if (font === 'system') return "var(--primary-font-family, system-ui, sans-serif)";
  if (font === 'kalam') return "'Kalam', cursive";
  return "'Chalkduster', 'Kalam', cursive";
}

// @font-face rules are ignored inside a shadow root, so register Kalam once on the document.
// The browser only downloads a face when text actually falls back to it.
function _ensureKalamFont() {
  if (document.getElementById('grainfather-kalam-font-face')) return;
  const url = (file) => new URL(`./fonts/${file}`, import.meta.url).href;
  const style = document.createElement('style');
  style.id = 'grainfather-kalam-font-face';
  style.textContent = `
    @font-face { font-family: 'Kalam'; font-style: normal; font-weight: 400; font-display: swap; src: url('${url('Kalam-Regular.ttf')}') format('truetype'); }
    @font-face { font-family: 'Kalam'; font-style: normal; font-weight: 700; font-display: swap; src: url('${url('Kalam-Bold.ttf')}') format('truetype'); }
  `;
  document.head.appendChild(style);
}

function _safeState(entity) {
  if (!entity) return undefined;
  if (entity.state === 'unknown' || entity.state === 'unavailable') return undefined;
  return entity.state;
}

function _formatGravityFromSg(value, unit = 'sg', includeUnit = false) {
  if (value == null || value === '-' || value === '—' || value === 'unknown' || value === 'unavailable') {
    return '-';
  }

  const sg = Number.parseFloat(value);
  if (!Number.isFinite(sg)) {
    return String(value);
  }

  const normalizedUnit = _normalizeDensityUnit(unit);
  if (normalizedUnit === 'plato') {
    const formatted = _convertSgToPlato(sg).toFixed(1);
    return includeUnit ? `${formatted} °P` : formatted;
  }

  if (normalizedUnit === 'brix') {
    const formatted = _convertSgToBrix(sg).toFixed(1);
    return includeUnit ? `${formatted} °Bx` : formatted;
  }

  const formatted = sg.toFixed(3);
  return includeUnit ? `${formatted} SG` : formatted;
}

function _normalizeDensityUnit(unit) {
  const normalized = String(unit || 'sg').toLowerCase();
  if (normalized === 'plato' || normalized === 'brix') {
    return normalized;
  }
  return 'sg';
}

function _resolveDensityUnit(configuredUnit, attrs) {
  const explicit = String(configuredUnit || '').toLowerCase();
  if (explicit === 'sg' || explicit === 'plato' || explicit === 'brix' || explicit === 'none') {
    return explicit;
  }

  const fromIntegration = String(attrs && attrs.default_density_unit ? attrs.default_density_unit : 'sg').toLowerCase();
  return _normalizeDensityUnit(fromIntegration);
}

function _convertSgToPlato(sg) {
  return -616.868 + (1111.14 * sg) - (630.272 * sg * sg) + (135.997 * sg * sg * sg);
}

function _convertSgToBrix(sg) {
  return (((182.4601 * sg) - 775.6821) * sg + 1262.7794) * sg - 669.5622;
}

function _resolveHass() {
  const root = document.querySelector('home-assistant');
  if (!root) return null;
  if (root.hass) return root.hass;
  const main = root.shadowRoot?.querySelector('home-assistant-main');
  return main?.hass || null;
}

function _escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

if (!customElements.get('grainfather-on-tap-card')) {
  customElements.define('grainfather-on-tap-card', GrainfatherOnTapCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: 'grainfather-on-tap-card',
  name: 'Grainfather On Tap Card',
  description: 'Pub-style blackboard card listing only serving beers.',
  preview: false,
  configurable: true,
});
