/* ap700-schedule-card: see and edit the Kessil AP700 light day (kessil_ap700 integration's schedule entry).
 * Reads and writes the schedule through the entry's options flow (menu -> points -> preview -> save; settings).
 * Model semantics mirror protocol/schedule.py: a point is reached AT its time; fade null = ramp the whole gap,
 * 0 = snap, N = hold then ramp over the last N minutes; the day wraps at midnight.
 */
const ASC_VERSION = '1.0.0';

const ASC_BLUES = ['Sky Blue', 'Ocean Blue 7', 'Ocean Blue 6', 'Ocean Blue 5', 'Ocean Blue 4', 'Ocean Blue 3',
  'Ocean Blue 2', 'Ocean Blue 1', 'Deep Ocean Blue'];
const ASC_WARMS = ['Indigo', 'Purple', 'Red', 'Orange', 'Yellow', 'Green', 'Blue'];
const ASC_MOONS = ['Moonlight Blue', 'Moonlight Red'];
const ASC_OFF = 'Off';
const ASC_TARGETS = [...ASC_BLUES, ...ASC_WARMS, ...ASC_MOONS, ASC_OFF];
// Approximate on-screen colours (not the lamp's spectrum): the blues form an ordered cyan-white -> royal scale.
const ASC_COLOR = {
  'Sky Blue': '#c9f1ff', 'Ocean Blue 7': '#9fe0ff', 'Ocean Blue 6': '#74ccff', 'Ocean Blue 5': '#52b3ff',
  'Ocean Blue 4': '#3f98ff', 'Ocean Blue 3': '#3a7dff', 'Ocean Blue 2': '#3b64fa', 'Ocean Blue 1': '#3f4cee',
  'Deep Ocean Blue': '#4b38e0', 'Indigo': '#6a3cff', 'Purple': '#a24cff', 'Red': '#ff4a4a', 'Orange': '#ff8f3a',
  'Yellow': '#ffd447', 'Green': '#45d98b', 'Blue': '#3a86ff', 'Moonlight Blue': '#8ea4ff', 'Moonlight Red': '#ff6f86',
  'Off': '#0b1024',
};
const ASC_SHORT = {
  'Sky Blue': 'Sky', 'Ocean Blue 7': 'OB 7', 'Ocean Blue 6': 'OB 6', 'Ocean Blue 5': 'OB 5', 'Ocean Blue 4': 'OB 4',
  'Ocean Blue 3': 'OB 3', 'Ocean Blue 2': 'OB 2', 'Ocean Blue 1': 'OB 1', 'Deep Ocean Blue': 'Deep',
  'Moonlight Blue': 'Moon blue', 'Moonlight Red': 'Moon red', 'Off': 'Off',
};
const ASC_REASON = {
  turned_off_in_ha: 'turned off in HA', changed_in_ha: 'changed in HA',
  changed_outside_ha: 'changed in the Kessil app', manual: 'manual change',
};
const ASC_PHASE = {
  new_moon: 'New moon', waxing_crescent: 'Waxing crescent', first_quarter: 'First quarter',
  waxing_gibbous: 'Waxing gibbous', full_moon: 'Full moon', waning_gibbous: 'Waning gibbous',
  last_quarter: 'Last quarter', waning_crescent: 'Waning crescent',
};

const ascIsMoon = (t) => ASC_MOONS.includes(t);
const ascIsColor = (t) => t !== ASC_OFF && !ascIsMoon(t);
const ascPad = (n) => String(n).padStart(2, '0');
const ascFmt = (m) => { m = ((Math.round(m) % 1440) + 1440) % 1440; return `${ascPad(Math.floor(m / 60))}:${ascPad(m % 60)}`; };
const ascParse = (s) => { const [h, m] = String(s).split(':'); return (+h) * 60 + (+m); };
const ascEsc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ascHex = (h) => { h = h.replace('#', ''); return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)); };
const ascMix = (a, b, f) => { const x = ascHex(a), y = ascHex(b); return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * f).toString(16).padStart(2, '0')).join(''); };
const ascDur = (min) => { min = Math.max(0, Math.round(min)); const h = Math.floor(min / 60), m = min % 60; return h ? (m ? `${h} h ${m} m` : `${h} h`) : `${m} m`; };
let ascKey = 1;

/* ------------------------------------------------------------------ model */
function ascNormalize(raw) {
  return (raw || []).map((d) => ({
    k: ascKey++, min: ascParse(d.at), target: String(d.target),
    level: Math.round(Number(d.level ?? 100)), fade: d.fade === '' || d.fade == null ? null : Math.round(Number(d.fade)),
  })).sort((a, b) => a.min - b.min);
}
const ascClone = (pts) => pts.map((p) => ({ ...p }));
const ascSig = (pts, s) => JSON.stringify([(pts || []).map((p) => [p.min, p.target, p.level, p.fade]), s || null]);

function ascValidate(pts) {
  if (pts.length < 2) return { msg: 'A schedule needs at least 2 points.' };
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    const lo = ascIsColor(p.target) ? 1 : 0;
    if (!(p.level >= lo && p.level <= 100)) return { msg: `${ascFmt(p.min)}: level must be ${lo}–100 %.`, k: p.k };
    if (i && pts[i - 1].min === p.min) return { msg: `Two points at ${ascFmt(p.min)}.`, k: p.k };
  }
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i], prev = pts[(i - 1 + pts.length) % pts.length];
    const gap = ((p.min - prev.min) % 1440 + 1440) % 1440 || 1440;
    if (p.fade != null && p.fade > gap) return { msg: `${ascFmt(p.min)}: the ${p.fade} min fade is longer than the ${gap} min since ${ascFmt(prev.min)}.`, k: p.k };
  }
  return null;
}

/** Where the schedule is at minute-of-day t (float). */
function ascSegment(pts, t) {
  const n = pts.length;
  let i = -1;
  for (let j = 0; j < n; j++) if (pts[j].min <= t) i = j;
  if (i < 0) i = n - 1;
  const a = pts[i], b = pts[(i + 1) % n];
  const gap = ((b.min - a.min) % 1440 + 1440) % 1440 || 1440;
  const el = ((t - a.min) % 1440 + 1440) % 1440;
  const ramp = b.fade == null ? gap : Math.min(b.fade, gap);
  const start = gap - ramp;
  const f = el < start ? 0 : ramp <= 0 ? 0 : Math.min(1, (el - start) / ramp);
  return { a, b, f, gap, startMin: (a.min + start) % 1440, ia: i };
}
const ascColorLevel = (p) => (ascIsColor(p.target) ? p.level : 0);
const ascMoonGlow = (p, moon) => (ascIsMoon(p.target) ? (0.35 + 0.65 * moon) * (0.55 + 0.45 * p.level / 100) : 0);
/** What shows at minute t: colour level (%), display colour, moonlight glow 0-1, moon colour. */
function ascSample(pts, t, moon) {
  const s = ascSegment(pts, t);
  const la = ascColorLevel(s.a), lb = ascColorLevel(s.b);
  const level = la + (lb - la) * s.f;
  const ca = ASC_COLOR[s.a.target], cb = ASC_COLOR[s.b.target];
  let color;
  if (!ascIsColor(s.a.target) && ascIsColor(s.b.target)) color = cb;
  else if (ascIsColor(s.a.target) && !ascIsColor(s.b.target)) color = ca;
  else color = ascMix(ca, cb, s.f);
  const ga = ascMoonGlow(s.a, moon), gb = ascMoonGlow(s.b, moon);
  const glow = ga + (gb - ga) * s.f;
  const mc = ascIsMoon(s.b.target) && (s.f > 0.5 || !ascIsMoon(s.a.target)) ? ASC_COLOR[s.b.target]
    : ascIsMoon(s.a.target) ? ASC_COLOR[s.a.target] : ASC_COLOR['Moonlight Blue'];
  return { level, color, glow, mc, s };
}
function ascMoonIllum(date) {
  const S = 29.530588853, age = (((date - Date.UTC(2000, 0, 6, 18, 14)) / 86400000) % S + S) % S;
  return { illum: (1 - Math.cos(2 * Math.PI * age / S)) / 2, waxing: age < S / 2, age };
}
function ascNightRef(now) {
  const d = new Date(now); d.setHours(0, 0, 0, 0); if (now.getHours() >= 12) d.setDate(d.getDate() + 1); return d;
}

/* ------------------------------------------------------------------ card */
class Ap700ScheduleCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._cfg = null; this._hass = null;
    this._stored = null; this._settings = null; // from the options flow
    this._draft = null; this._dSettings = null; this._undo = [];
    this._sel = null; this._mode = 'loading'; this._err = ''; this._busy = ''; this._toast = '';
    this._stale = false; this._confirm = null; this._drag = null; this._lastKey = '';
    this._W = 900;
  }

  static getStubConfig() { return { entry_id: '' }; }
  getCardSize() { return 12; }
  getGridOptions() { return { columns: 'full', rows: 'auto', min_columns: 6 }; }

  setConfig(c) {
    c = c || {};
    const pre = c.prefix;  // optional: entity ids are found from the integration's entities otherwise
    this._raw = c;
    this._cfg = {
      entry_id: c.entry_id || '',
      title: c.title || 'Light day',
      switch: c.switch_entity || (pre && `switch.${pre}`) || '',
      status: c.status_entity || (pre && `sensor.${pre}_status`) || '',
      next: c.next_entity || (pre && `sensor.${pre}_next_change`) || '',
      moon: c.moon_entity || (pre && `sensor.${pre}_moonlight_tonight`) || '',
      resume: c.resume_entity || (pre && `button.${pre}_resume`) || '',
      lights: c.lights || null,
      old_automation: c.old_automation || null,  // optional: an older automation that would fight the schedule
    };
    this._resolved = false;
    if (this._hass) this._resolve(this._hass);
    if (this._hass && this._mode === 'loading' && !this._loading) this._load();
    this._render();
  }

  /* Fill in what the config leaves out from the kessil_ap700 entities (registry: platform + translation_key). */
  _resolve(h) {
    if (this._resolved || !h.entities) return;
    const c = this._cfg, ents = Object.values(h.entities).filter((e) => e.platform === 'kessil_ap700');
    const byKey = (k, dev) => ents.find((e) => e.translation_key === k && (!dev || e.device_id === dev));
    const statusE = c.status ? h.entities[c.status] : byKey('schedule_status');
    const dev = statusE && statusE.device_id;
    const fill = (f, k) => { if (!c[f]) { const e = byKey(k, dev); if (e) c[f] = e.entity_id; } };
    if (!c.status && statusE) c.status = statusE.entity_id;
    fill('switch', 'schedule'); fill('next', 'schedule_next_change'); fill('moon', 'moonlight_tonight'); fill('resume', 'resume');
    if (!c.lights) {
      const devName = (id) => { const d = h.devices && h.devices[id]; return d ? (d.name_by_user || d.name || '') : ''; };
      const st = c.status && h.states[c.status];
      const mine = st && st.attributes.lamps ? Object.values(st.attributes.lamps).map((l) => l.name) : null;
      let lights = ents.filter((e) => e.entity_id.startsWith('light.') && !e.hidden);
      if (mine && lights.some((e) => mine.includes(devName(e.device_id)))) lights = lights.filter((e) => mine.includes(devName(e.device_id)));
      c.lights = lights.map((e) => {
        const n = devName(e.device_id).replace(/^Kessil\s+(AP700\s+)?/i, '') || e.entity_id;
        const m = byKey('mode', e.device_id);
        return { entity: e.entity_id, name: n, mode: m ? m.entity_id : '' };
      }).sort((a, b) => a.name.localeCompare(b.name));
    }
    this._resolved = !!(c.status && c.switch && c.lights.length);
  }

  set hass(h) {
    this._hass = h;
    try {
      if (!this._cfg) return;
      if (!this._resolved) this._resolve(h);
      if (this._mode === 'loading' && !this._loading) this._load();
      const st = h.states[this._cfg.status];
      const sig = st ? JSON.stringify(st.attributes.points || []) : '';
      if (this._ptsSig !== undefined && sig !== this._ptsSig && this._mode === 'edit' && !this._busy) {
        if (this._draft) this._stale = true; else this._load(true);
      }
      this._ptsSig = sig;
      const key = this._stateKey();
      if (key !== this._lastKey && !this._drag) { this._lastKey = key; this._render(); }
    } catch (e) { console.error('ap700-schedule-card', e); }
  }

  connectedCallback() {
    this._tick = setInterval(() => { if (!this._drag) this._render(); }, 30000);
    this._ro = new ResizeObserver((en) => {
      const w = Math.round(en[0].contentRect.width);
      if (w && Math.abs(w - this._W) > 4) { this._W = w; if (!this._drag) this._render(); }
    });
    this._ro.observe(this);
  }
  disconnectedCallback() { clearInterval(this._tick); this._ro && this._ro.disconnect(); }

  _stateKey() {
    const c = this._cfg, h = this._hass; if (!h) return '';
    const ids = [c.switch, c.status, c.next, c.moon, c.old_automation, ...(c.lights || []).flatMap((l) => [l.entity, l.mode])];
    return ids.map((i) => { const s = h.states[i]; return s ? s.state + JSON.stringify(s.attributes) : '-'; }).join('|');
  }

  /* ---------------------------------------------------------------- options flow I/O */
  async _entryId() {
    if (this._cfg.entry_id) return this._cfg.entry_id;
    const es = await this._hass.callWS({ type: 'config_entries/get', domain: 'kessil_ap700' });
    const e = es.find((x) => !x.unique_id) || es.find((x) => !/^Kessil AP700/.test(x.title));
    if (!e) throw new Error('No kessil_ap700 schedule entry');
    this._cfg.entry_id = e.entry_id; return e.entry_id;
  }
  async _flowStep(step) {
    const id = await this._entryId(), api = this._hass.callApi.bind(this._hass);
    const f = await api('POST', 'config/config_entries/options/flow', { handler: id, show_advanced_options: false });
    const s = await api('POST', `config/config_entries/options/flow/${f.flow_id}`, { next_step_id: step });
    return { s, flow: f.flow_id, api };
  }
  async _read(step) {
    const { s, flow, api } = await this._flowStep(step);
    try { await api('DELETE', `config/config_entries/options/flow/${flow}`); } catch (e) { /* already gone */ }
    const out = {}; for (const f of s.data_schema || []) out[f.name] = f.default !== undefined ? f.default : f.description?.suggested_value;
    return out;
  }
  async _load(quiet) {
    this._loading = true;
    try {
      if (!this._hass.user || !this._hass.user.is_admin) throw new Error('not admin');
      const p = await this._read('points');
      const st = await this._read('settings');
      this._stored = ascNormalize(p.points);
      this._settings = { follow_moon: !!st.follow_moon, moon_floor: Number(st.moon_floor ?? 10), resume_fade: Number(st.resume_fade ?? 60) };
      this._mode = 'edit'; this._stale = false;
      if (!quiet) this._err = '';
    } catch (e) {
      const st = this._hass.states[this._cfg.status];
      const lab = (st && st.attributes.points) || [];
      const re = /^(\d\d:\d\d)\s+(.+?)(?:\s+·\s+(\d+)\s*%)?$/;
      this._stored = ascNormalize(lab.map((l) => { const m = re.exec(l) || []; return { at: m[1] || '00:00', target: m[2] || 'Off', level: m[3] || 0 }; }));
      const ms = this._hass.states[this._cfg.moon];
      this._settings = { follow_moon: ms ? ms.attributes.follow_moon !== false : true, moon_floor: 10, resume_fade: 60 };
      this._mode = this._stored.length >= 2 ? 'readonly' : 'error';
      this._err = this._mode === 'error' ? `Couldn't read the schedule (${e.message || e}).` : '';
    }
    this._loading = false;
    this._render();
  }
  async _save() {
    const pts = this._draft || this._stored, set = this._dSettings;
    const bad = ascValidate(pts); if (bad) { this._err = bad.msg; this._sel = bad.k || this._sel; this._render(); return; }
    this._busy = 'Saving…'; this._err = ''; this._render();
    try {
      if (this._draft) {
        const { s, flow, api } = await this._flowStep('points');
        const body = { points: pts.map((p) => { const o = { at: `${ascFmt(p.min)}:00`, target: p.target, level: p.level }; if (p.fade != null) o.fade = p.fade; return o; }) };
        let r = await api('POST', `config/config_entries/options/flow/${flow}`, body);
        if (r.type === 'form' && r.step_id === 'points') {
          try { await api('DELETE', `config/config_entries/options/flow/${flow}`); } catch (e) { /* */ }
          throw new Error((r.description_placeholders && r.description_placeholders.problem) || 'The integration rejected the schedule');
        }
        if (r.type === 'form' && r.step_id === 'preview') r = await api('POST', `config/config_entries/options/flow/${flow}`, {});
        if (r.type !== 'create_entry') throw new Error(`Unexpected flow result: ${r.type}`);
        void s;
      }
      if (set) {
        if (this._draft) await new Promise((res) => setTimeout(res, 1500)); // let the reload finish
        const { flow, api } = await this._flowStep('settings');
        const r = await api('POST', `config/config_entries/options/flow/${flow}`, set);
        if (r.type !== 'create_entry') throw new Error('Moon settings were not saved');
      }
      this._draft = null; this._dSettings = null; this._undo = [];
      this._busy = ''; this._toast = 'Saved. The lamps follow the new day from now.';
      setTimeout(() => { this._toast = ''; this._render(); }, 4500);
      await new Promise((res) => setTimeout(res, 1200));
      await this._load(true);
    } catch (e) {
      this._busy = ''; this._err = `Not saved: ${e.message || e}`; this._render();
    }
  }

  /* ---------------------------------------------------------------- draft editing */
  get _pts() { return this._draft || this._stored || []; }
  get _set() { return this._dSettings || this._settings || { follow_moon: true, moon_floor: 10, resume_fade: 60 }; }
  _edit(fn, keepUndo) {
    if (this._mode !== 'edit') return;
    if (!keepUndo) this._undo.push([this._draft ? ascClone(this._draft) : null, this._dSettings ? { ...this._dSettings } : null]);
    if (this._undo.length > 50) this._undo.shift();
    const d = ascClone(this._pts); fn(d);
    d.sort((a, b) => a.min - b.min);
    this._draft = ascSig(d) === ascSig(this._stored) ? null : d;
    this._err = '';
  }
  _editSettings(ch) {
    if (this._mode !== 'edit') return;
    this._undo.push([this._draft ? ascClone(this._draft) : null, this._dSettings ? { ...this._dSettings } : null]);
    const n = { ...this._set, ...ch };
    this._dSettings = JSON.stringify(n) === JSON.stringify(this._settings) ? null : n;
  }
  _changes() {
    const a = this._stored || [], b = this._pts; let n = 0;
    const key = (p) => `${p.min}|${p.target}|${p.level}|${p.fade}`;
    const sa = new Set(a.map(key)), sb = new Set(b.map(key));
    for (const k of sb) if (!sa.has(k)) n++;
    for (const k of sa) if (!sb.has(k)) n++;
    n = Math.max(Math.ceil(n / 2), this._draft ? 1 : 0);
    if (this._dSettings) n++;
    return n;
  }

  /* ---------------------------------------------------------------- helpers */
  _st(id) { return this._hass && id ? this._hass.states[id] : undefined; }
  /** Moonlight now, as the integration computes it: the point's level x tonight's moon factor (0-100 % of full). */
  _moonEff(smp) {
    const s = smp && smp.s; const p = s && (ascIsMoon(s.a.target) ? s.a : ascIsMoon(s.b.target) ? s.b : null);
    return p ? Math.round(p.level * this._liveMoon()) : Math.round(this._liveMoon() * 100);
  }
  _liveMoon() { const s = this._settings; return !s || !s.follow_moon ? 1 : Math.max(s.moon_floor / 100, ascMoonIllum(ascNightRef(new Date())).illum); }
  _moonFactor() {
    const s = this._set;
    if (!s.follow_moon) return 1;
    const ill = ascMoonIllum(ascNightRef(new Date())).illum;
    return Math.max(s.moon_floor / 100, ill);
  }
  _nowMin() { const d = new Date(); return d.getHours() * 60 + d.getMinutes() + d.getSeconds() / 60; }
  _fire(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true })); }
  _moreInfo(id) { this._fire('hass-more-info', { entityId: id }); }
  _call(d, s, data) { return this._hass.callService(d, s, data); }

  /* ---------------------------------------------------------------- render */
  _render() {
    if (!this._cfg) return;
    if (!this._hass) { this._setHtml('<div class="pad">Loading…</div>'); return; }
    try { this._renderInner(); } catch (e) {
      console.error('ap700-schedule-card render', e);
      this._setHtml(`<div class="pad err">Card error: ${ascEsc(e.message)}</div>`);
    }
  }

  /* The <style> and <ha-card> shell is made once and kept: re-creating ha-card on every render left it empty
     for a moment (its own shadow DOM renders a microtask later), the page got shorter at the layout _bind()
     forces, and the browser clamped the scroll to the top. Only the inside is replaced now, the card keeps its
     height until the next frame, and focus goes back to the control that was used. */
  _setHtml(inner, cls = '') {
    const root = this.shadowRoot;
    if (!this._card || !this._card.isConnected) {
      root.innerHTML = `<style>${ASC_CSS}</style><ha-card></ha-card>`;
      this._card = root.querySelector('ha-card');
    }
    const card = this._card;
    const a = root.activeElement;
    const key = a && a.dataset ? ['act', 'sel', 'target', 'fade', 'more'].map((k) => a.dataset[k] != null ? `[data-${k}="${CSS.escape(a.dataset[k])}"]` : '').join('') : '';
    const h = card.offsetHeight;
    if (h) card.style.minHeight = `${h}px`;
    card.className = cls;
    card.innerHTML = inner;
    if (h) requestAnimationFrame(() => requestAnimationFrame(() => { card.style.minHeight = ''; }));
    if (key) { const el = card.querySelector(key); if (el && !el.disabled) el.focus({ preventScroll: true }); }
  }

  _renderInner() {
    if (!this._cfg.lights || !this._cfg.status) {
      this._setHtml('<div class="pad">No Kessil AP700 schedule found. Add one under Settings → Devices &amp; services → Kessil AP700 → Add entry → A light schedule.</div>');
      return;
    }
    const c = this._cfg, pts = this._pts, W = this._W || 900, narrow = W < 560;
    const status = this._st(c.status), sw = this._st(c.switch);
    const on = sw ? sw.state === 'on' : false;
    const sState = status ? status.state : 'unavailable';
    const moon = this._moonFactor();
    const nowM = this._nowMin();
    const valid = pts.length >= 2;
    // the hero shows what the lamps run now: the saved schedule, never the draft
    const live = this._stored && this._stored.length >= 2 ? this._stored : pts;
    const smp = valid ? ascSample(live, nowM, this._settings && this._dSettings ? this._liveMoon() : moon) : null;
    const sel = pts.find((p) => p.k === this._sel) || null;
    const bad = valid ? ascValidate(pts) : null;
    const old = c.old_automation ? this._st(c.old_automation) : null;

    const statusTxt = {
      running: 'Running', paused: 'Paused', partly_paused: 'Partly paused', waiting: 'Waiting for lamps', off: 'Schedule off',
    }[sState] || 'Unavailable';
    let statusSub = '';
    if (status && (sState === 'paused' || sState === 'partly_paused')) {
      const u = status.attributes.paused_until ? new Date(status.attributes.paused_until) : null;
      statusSub = `${u ? 'until ' + ascFmt(u.getHours() * 60 + u.getMinutes()) : ''}${status.attributes.reason ? ' · ' + (ASC_REASON[status.attributes.reason] || status.attributes.reason.replace(/_/g, ' ')) : ''}`;
    }
    const pillCls = { running: 'ok', paused: 'warn', partly_paused: 'warn', waiting: 'info', off: 'mute' }[sState] || 'bad';

    // Now / next readout (from the model, so it matches a draft too)
    // nowName is HTML (colour dots); nowLvl a number, 'moon', or ''
    let nowName = '', nowLvl = '', nextTxt = '';
    const dot = (t) => `<i class="cdot" style="--pc:${ASC_COLOR[t] || '#888'}"></i>${ascEsc(t)}`;
    const following = sState === 'running' || !status;
    if (smp) {
      const { s } = smp;
      if (!following) {
        // paused / off / waiting: tell what the lamps really show
        const ls = c.lights.map((l) => this._st(l.entity)).filter((x) => x && x.state === 'on');
        if (!ls.length) { nowName = sState === 'off' ? 'Schedule off · lights off' : 'Lights off'; nowLvl = ''; }
        else {
          const eff = ls[0].attributes.effect;
          if (ascIsMoon(eff)) { nowName = dot(eff); nowLvl = 'moon'; }
          else { nowName = eff && ASC_COLOR[eff] ? dot(eff) : 'Custom colour'; const b = ls.reduce((a, x) => a + (x.attributes.brightness || 0), 0) / ls.length; nowLvl = Math.max(1, Math.round(b * 100 / 255)); }
        }
      } else if (smp.level > 0.05) {
        nowName = s.f > 0 && s.f < 1 && s.a.target !== s.b.target && ascIsColor(s.a.target) && ascIsColor(s.b.target) ? `${dot(s.a.target)}<span class="arr">→</span>${dot(s.b.target)}` : dot(s.f >= 0.5 ? s.b.target : s.a.target);
        nowLvl = smp.level < 10 ? smp.level.toFixed(1) : Math.round(smp.level);
      } else if (smp.glow > 0.01) { nowName = dot(ascIsMoon(s.a.target) ? s.a.target : s.b.target); nowLvl = 'moon'; }
      else { nowName = 'Lights off'; }
      const ramping = s.f > 0 && s.f < 1;
      const lab = s.b.target === ASC_OFF ? 'lights off' : `${s.b.target}${ascIsColor(s.b.target) ? ' ' + s.b.level + ' %' : ''}`;
      const pu = status && status.attributes.paused_until ? new Date(status.attributes.paused_until) : null;
      const tgt = !following && pu ? pu.getHours() * 60 + pu.getMinutes() : s.b.min;
      const left = ascDur(((tgt - nowM) % 1440 + 1440) % 1440);
      nextTxt = !following && sState === 'off' ? 'The schedule is off: the lamps keep whatever was set last.'
        : !following ? `The schedule takes over again at <b>${ascFmt(tgt)}</b> · in ${left}`
          : ramping ? `Fading to <b>${ascEsc(lab)}</b> · reached at ${ascFmt(s.b.min)} (${left})`
            : `Next <b>${ascEsc(lab)}</b> at ${ascFmt(s.b.min)} · in ${left}`;
    }

    const conflict = old && old.state === 'on' && on;
    const ro = this._mode !== 'edit';
    const n = this._changes();

    const html = `
  ${this._heroHtml(smp, nowName, nowLvl, nextTxt, statusTxt, statusSub, pillCls, on, sState, narrow)}
  ${conflict ? `<div class="banner warn"><ha-icon icon="mdi:alert-outline"></ha-icon><div><b>Two schedules are running.</b> ${narrow ? 'The old light automation will pause this one.' : `The old Jinja automation (<code>${ascEsc(c.old_automation)}</code>) is still on. At its next point it sends <code>light.turn_on</code>, which this schedule treats as a manual change and pauses itself.`}</div>
    <button class="btn ${this._confirm === 'old' ? 'danger' : ''}" data-act="old-off">${this._confirm === 'old' ? 'Tap again to turn it off' : 'Turn off old automation'}</button></div>` : ''}
  ${this._mode === 'loading' ? '<div class="pad mute">Reading the schedule…</div>' : ''}
  ${this._mode === 'error' ? `<div class="banner bad"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><div>${ascEsc(this._err)}</div><button class="btn" data-act="reload">Retry</button></div>` : ''}
  ${valid ? `<div class="chart" id="chart">${this._chartSvg(pts, moon, nowM, sel, status, sState)}</div>` : ''}
  ${valid ? this._stripHtml(pts, sel, ro, bad) : ''}
  ${sel && !ro ? this._editorHtml(sel, pts) : ''}
  ${valid ? this._toolsHtml(ro, moon) : ''}
  ${ro && this._mode === 'readonly' ? '<div class="foot mute"><ha-icon icon="mdi:lock-outline"></ha-icon> View only: editing needs an admin user (the schedule is saved through the integration\'s options).</div>' : ''}
  ${this._stale ? '<div class="banner info"><ha-icon icon="mdi:sync-alert"></ha-icon><div>The schedule was changed somewhere else while you were editing.</div><button class="btn" data-act="discard">Load theirs</button></div>' : ''}
  ${this._toast ? `<div class="toast"><ha-icon icon="mdi:check-circle"></ha-icon>${ascEsc(this._toast)}</div>` : ''}
  ${(n || this._busy || (this._err && this._mode === 'edit')) ? `<div class="bar ${this._err ? 'has-err' : ''}">
      <div class="bar-txt">${this._busy ? `<span class="spin"></span>${ascEsc(this._busy)}` : this._err ? `<ha-icon icon="mdi:alert-circle"></ha-icon>${ascEsc(this._err)}` : bad ? `<ha-icon icon="mdi:alert-circle"></ha-icon>${ascEsc(bad.msg)}` : `<b>${n}</b> unsaved change${n === 1 ? '' : 's'}`}</div>
      <button class="btn ghost" data-act="undo" ${this._undo.length && !this._busy ? '' : 'disabled'}><ha-icon icon="mdi:undo"></ha-icon><span>Undo</span></button>
      <button class="btn ghost" data-act="discard" ${n && !this._busy ? '' : 'disabled'}>Discard</button>
      <button class="btn primary" data-act="save" ${n && !this._busy && !bad ? '' : 'disabled'}><ha-icon icon="mdi:content-save-outline"></ha-icon>Save schedule</button>
    </div>` : ''}`;
    this._setHtml(html, narrow ? 'narrow' : '');
    this._bind();
  }

  _heroHtml(smp, nowName, nowLvl, nextTxt, statusTxt, statusSub, pillCls, on, sState, narrow) {
    const c = this._cfg;
    const col = smp ? (smp.level > 0.05 ? smp.color : smp.glow > 0.01 ? smp.mc : '#3a4266') : '#3a4266';
    const lamps = c.lights.map((l, i) => {
      const s = this._st(l.entity), m = this._st(l.mode);
      const isOn = s && s.state === 'on';
      const eff = s && s.attributes.effect;
      let lc = eff && ASC_COLOR[eff] ? ASC_COLOR[eff] : null;
      if (!lc && s && s.attributes.hs_color) lc = `hsl(${s.attributes.hs_color[0]} ${Math.max(40, s.attributes.hs_color[1])}% 62%)`;
      lc = lc || col;
      const bri = isOn ? (ascIsMoon(eff) ? 0.28 : 0.32 + 0.68 * Math.sqrt((s.attributes.brightness || 3) / 255)) : 0;
      const pct = isOn ? (ascIsMoon(eff) ? '' : `${Math.max(1, Math.round((s.attributes.brightness || 0) * 100 / 255))} %`) : 'off';
      const unav = !s || s.state === 'unavailable';
      return `<button class="lamp ${isOn ? 'on' : ''} ${unav ? 'unav' : ''}" data-more="${ascEsc(l.entity)}" style="--lc:${lc};--lb:${bri.toFixed(2)};--d:${i * 1.7}s" title="${ascEsc(l.entity)}">
        <span class="puck"><span class="lens"></span></span><span class="cone"></span>
        <span class="lname">${ascEsc(l.name)}</span><span class="lval">${unav ? 'unavailable' : `${ascEsc(eff && isOn ? (ASC_SHORT[eff] || eff) : '')} ${pct}`}${m && m.state !== 'manual' && isOn ? ` · ${ascEsc(m.state)}` : ''}</span></button>`;
    }).join('');
    return `<div class="hero" style="--now:${col}">
      <div class="hero-top">
        <div class="title"><ha-icon icon="mdi:lightbulb-on-outline"></ha-icon><span>${ascEsc(c.title)}</span><span class="sub">Kessil AP700 ×${c.lights.length}</span></div>
        <div class="ctrl">
          <span class="pill ${pillCls}"><span class="dot"></span>${ascEsc(statusTxt)}${statusSub ? `<span class="psub">${ascEsc(statusSub)}</span>` : ''}</span>
          ${(sState === 'paused' || sState === 'partly_paused') ? '<button class="btn resume" data-act="resume"><ha-icon icon="mdi:play"></ha-icon>Resume</button>' : ''}
          <button class="tog ${on ? 'on' : ''}" data-act="toggle" title="Schedule on/off" aria-label="Schedule on/off"><span></span></button>
        </div>
      </div>
      <div class="hero-main">
        <div class="readout">
          <div class="now-lbl">Now</div>
          <div class="now-name">${nowName || '—'}</div>
          ${nowLvl === 'moon' ? `<div class="now-lvl moon">${this._moonSvg(30)}<span>${this._moonEff(smp) ? `${this._moonEff(smp)}<small>% of full moon</small>` : '<small>app level</small>'}</span></div>`
    : nowLvl !== '' ? `<div class="now-lvl">${nowLvl}<small>%</small></div>` : ''}
          <div class="next">${nextTxt}</div>
        </div>
        <div class="lamps">${lamps}</div>
      </div>
    </div>`;
  }

  _moonSvg(r) {
    const { illum, waxing } = ascMoonIllum(ascNightRef(new Date()));
    const R = r / 2, k = illum, rx = Math.abs(1 - 2 * k) * R;
    const sweepOuter = waxing ? 1 : 0; // lit limb on the right while waxing (northern hemisphere)
    const sweepTerm = (k > 0.5) === waxing ? 1 : 0;
    const d = `M ${R} 0 A ${R} ${R} 0 0 ${sweepOuter} ${R} ${2 * R} A ${rx} ${R} 0 0 ${sweepTerm} ${R} 0 Z`;
    return `<svg class="moon" width="${r}" height="${r}" viewBox="-1 -1 ${r + 2} ${r + 2}"><circle cx="${R}" cy="${R}" r="${R}" fill="#1b2140" stroke="rgba(255,255,255,.12)"/><path d="${d}" fill="#f1ecd8"/></svg>`;
  }

  /* --- the day chart */
  _geom() {
    const W = Math.max(300, this._W || 900), narrow = W < 560;
    const H = Math.round(narrow ? 280 : Math.min(340, Math.max(240, W * 0.32)));
    const L = narrow ? 30 : 40, R = narrow ? 10 : 18, T = 34, B = 46;
    const pts = this._pts;
    const maxL = Math.max(1, ...pts.filter((p) => ascIsColor(p.target)).map((p) => p.level));
    const top = [10, 25, 50, 75, 100].find((v) => v >= maxL * 1.12) || 100;
    return { W, H, L, R, T, B, pw: W - L - R, ph: H - T - B, top, narrow };
  }
  _x(g, m) { return g.L + (m / 1440) * g.pw; }
  _y(g, lvl) { return g.T + g.ph - Math.sqrt(Math.max(0, lvl) / g.top) * g.ph; }

  _chartSvg(pts, moon, nowM, sel, status, sState) {
    const g = this._geom(), { W, H, L, T, ph, pw } = g;
    const base = T + ph;
    const N = 288, samples = [];
    for (let i = 0; i <= N; i++) { const m = i * 1440 / N; samples.push({ m, ...ascSample(pts, Math.min(m, 1439.99), moon) }); }
    let area = `M ${L} ${base}`, line = '';
    samples.forEach((s, i) => { const x = this._x(g, s.m).toFixed(1), y = this._y(g, s.level).toFixed(1); area += ` L ${x} ${y}`; line += `${i ? ' L' : 'M'} ${x} ${y}`; });
    area += ` L ${L + pw} ${base} Z`;
    const stops = samples.filter((_, i) => i % 2 === 0).map((s) => `<stop offset="${(s.m / 1440).toFixed(4)}" stop-color="${s.color}"/>`).join('');
    const mstops = samples.filter((_, i) => i % 2 === 0).map((s) => `<stop offset="${(s.m / 1440).toFixed(4)}" stop-color="${s.mc}" stop-opacity="${(s.glow * 0.9).toFixed(3)}"/>`).join('');
    const dark = samples.filter((_, i) => i % 3 === 0).map((s) => `<stop offset="${(s.m / 1440).toFixed(4)}" stop-color="#fff" stop-opacity="${Math.max(0, 1 - s.level / 1.6).toFixed(2)}"/>`).join('');
    // stars (seeded)
    let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    let stars = '';
    for (let i = 0; i < (g.narrow ? 34 : 70); i++) {
      const x = L + rnd() * pw, y = T + rnd() * ph * 0.8, r = 0.5 + rnd() * 1.1;
      stars += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r.toFixed(2)}" class="star" style="animation-delay:${(rnd() * 4).toFixed(2)}s"/>`;
    }
    // grid
    const ticks = [1, 5, 10, 25, 50, 75, 100].filter((v) => v <= g.top && (g.top <= 25 || v !== 75));
    const grid = ticks.map((v) => `<line x1="${L}" x2="${L + pw}" y1="${this._y(g, v)}" y2="${this._y(g, v)}" class="gl"/><text x="${L - 6}" y="${this._y(g, v) + 3.5}" class="yl">${v}%</text>`).join('');
    const hstep = g.narrow ? 6 : 3;
    let hours = '';
    for (let h = 0; h <= 24; h += hstep) {
      const x = this._x(g, h * 60);
      hours += `<line x1="${x}" x2="${x}" y1="${T}" y2="${base}" class="gv"/><text x="${x}" y="${H - 8}" class="xl" text-anchor="${h === 0 ? 'start' : h === 24 ? 'end' : 'middle'}">${ascPad(h % 24 === 0 && h ? 0 : h)}:00</text>`;
    }
    // paused hatch
    let paused = '';
    if (status && (sState === 'paused' || sState === 'partly_paused') && status.attributes.paused_until) {
      const u = new Date(status.attributes.paused_until), um = u.getHours() * 60 + u.getMinutes();
      const segs = um >= nowM ? [[nowM, um]] : [[nowM, 1440], [0, um]];
      paused = segs.map(([a, b]) => `<rect x="${this._x(g, a)}" y="${T}" width="${Math.max(0, this._x(g, b) - this._x(g, a))}" height="${ph}" fill="url(#hatch)"/>`).join('')
        + `<g transform="translate(${Math.min(this._x(g, segs[0][0]) + 6, L + pw - 112)} ${base - 26})"><rect width="104" height="18" rx="9" class="pbg"/><text x="52" y="12.5" class="plabel">paused until ${ascFmt(um)}</text></g>`;
    }
    // now
    const sn = ascSample(pts, nowM, moon), nx = this._x(g, nowM), ny = this._y(g, sn.level);
    const nowCol = sn.level > 0.05 ? sn.color : sn.glow > 0.01 ? sn.mc : '#8892c8';
    const nowLbl = (this._draft ? 'draft ' : '') + (sn.level > 0.05 ? `${sn.level < 10 ? sn.level.toFixed(1) : Math.round(sn.level)}%` : sn.glow > 0.01 ? 'moon' : 'off');
    const pillW = this._draft ? 72 : 50;
    // moonlight ribbon: runs of the night where moonlight shows. Moonlight is on from the moon point's time until
    // the ramp out of it to a colour starts (not while a colour is still fading into or out of it).
    let ribbon = '', run = null, best = null;
    const mp = pts.find((p) => ascIsMoon(p.target));
    const pick = (r) => (mp && r.a <= mp.min && mp.min <= r.b ? 1e6 : 0) + (r.b - r.a);  // prefer the moon point's run
    samples.forEach((s, i) => {
      const lit = s.glow > 0.01 && (s.s.f <= 0 || !ascIsColor(s.s.b.target)) && (s.s.f >= 1 || !ascIsColor(s.s.a.target));
      if (lit && !run) run = { a: s.m, mc: s.mc };
      if (run && (!lit || i === samples.length - 1)) { run.b = lit ? s.m : samples[i - 1].m; if (!best || pick(run) > pick(best)) best = run; ribbon += `<line x1="${this._x(g, run.a)}" x2="${this._x(g, run.b)}" y1="${base - 3}" y2="${base - 3}" class="rib"/>`; run = null; }
    });
    if (best && best.b - best.a > 120) {
      const cx = this._x(g, (best.a + best.b) / 2);
      const eff = mp ? Math.round(mp.level * moon) : Math.round(moon * 100);
      const lvl = eff ? `tonight ${eff} % of full moon` : 'app level tonight';  // 0 = the Kessil app's own moonlight
      ribbon += `<text x="${cx}" y="${base - 12}" class="ribl" fill="${best.mc}">☾ ${mp ? ascEsc(mp.target) : 'Moonlight'}${g.narrow ? '' : ` · ${lvl}`}</text>`;
    }
    // handles (a label moves below its knob when it would collide with the previous one)
    let lastX = -999;
    const handles = pts.map((p) => {
      const x = this._x(g, p.min), isC = ascIsColor(p.target);
      const y = isC ? this._y(g, p.level) : base - 3;
      const s = sel && sel.k === p.k;
      const below = x - lastX < (g.narrow ? 40 : 44) && isC && y < base - 40; lastX = x;
      const icon = ascIsMoon(p.target) ? `<path d="M -3.2 -5 A 5.4 5.4 0 1 0 4.6 2.6 A 4.2 4.2 0 1 1 -3.2 -5 Z" fill="${ASC_COLOR[p.target]}"/>`
        : p.target === ASC_OFF ? '<path d="M 0 -4.6 V 0 M -3.2 -2.8 A 4.4 4.4 0 1 0 3.2 -2.8" stroke="#cfd6ff" stroke-width="1.6" fill="none" stroke-linecap="round"/>' : '';
      const lbl = `${ascFmt(p.min)}`;
      const sub = isC ? `${p.level}%` : ascIsMoon(p.target) ? `${p.level}%` : 'off';
      const showSub = isC && (!g.narrow || s);
      const showLbl = !g.narrow || s;
      const ty = below ? 26 : isC ? -15 : -16;
      return `<g class="h ${s ? 'sel' : ''} ${isC ? '' : 'nb'}" data-k="${p.k}" transform="translate(${x.toFixed(1)} ${y.toFixed(1)})">
        <circle r="22" class="hit"/>
        ${p.fade != null && p.fade > 0 ? `<line x1="${(-p.fade / 1440 * pw).toFixed(1)}" x2="0" y1="${(base + 5 - y).toFixed(1)}" y2="${(base + 5 - y).toFixed(1)}" class="fadeln"><title>Ramps over the last ${p.fade} min</title></line>` : ''}
        ${s ? '<circle r="13" class="ring"/>' : ''}
        <circle r="${s ? 9 : g.narrow ? 8 : 7}" class="knob" style="--pc:${ASC_COLOR[p.target]}"/>${icon}
        ${showLbl ? `<text y="${ty}" class="hl">${lbl}</text>` : ''}
        ${showSub ? `<text y="${below ? ty + 12 : ty - 11}" class="hs">${sub}</text>` : ''}
      </g>`;
    }).join('');
    const dragTip = this._drag && this._drag.moved ? (() => {
      const p = pts.find((q) => q.k === this._drag.k); if (!p) return '';
      const x = Math.min(Math.max(this._x(g, p.min), L + 70), L + pw - 70);
      const t = `${ascFmt(p.min)} · ${p.target}${ascIsColor(p.target) ? ' · ' + p.level + ' %' : ''}`;
      return `<g class="tip" transform="translate(${x} ${T - 18})"><rect x="-74" y="-12" width="148" height="22" rx="11"/><text y="3">${ascEsc(t)}</text></g>`;
    })() : '';
    const intro = !this._introDone; this._introDone = true;
    let ghost = '';
    if (this._draft && this._stored && this._stored.length >= 2) {
      let d = '';
      for (let i = 0; i <= 288; i++) { const m = i * 5; const s = ascSample(this._stored, Math.min(m, 1439.99), moon); d += `${i ? ' L' : 'M'} ${this._x(g, m).toFixed(1)} ${this._y(g, s.level).toFixed(1)}`; }
      ghost = `<path d="${d}" class="ghost"/>`;
    }
    return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" class="day ${intro ? 'intro' : ''}">
      <defs>
        <linearGradient id="gc" x1="${L}" x2="${L + pw}" y1="0" y2="0" gradientUnits="userSpaceOnUse">${stops}</linearGradient>
        <linearGradient id="gm" x1="${L}" x2="${L + pw}" y1="0" y2="0" gradientUnits="userSpaceOnUse">${mstops}</linearGradient>
        <linearGradient id="gmr" x1="${L}" x2="${L + pw}" y1="0" y2="0" gradientUnits="userSpaceOnUse">${samples.filter((_, i) => i % 2 === 0).map((s) => `<stop offset="${(s.m / 1440).toFixed(4)}" stop-color="${s.mc}" stop-opacity="${Math.min(1, 0.35 + s.glow).toFixed(2)}"/>`).join('')}</linearGradient>
        <linearGradient id="gd" x1="${L}" x2="${L + pw}" y1="0" y2="0" gradientUnits="userSpaceOnUse">${dark}</linearGradient>
        <linearGradient id="fadev" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".95"/><stop offset=".55" stop-color="#fff" stop-opacity=".45"/><stop offset="1" stop-color="#fff" stop-opacity=".06"/></linearGradient>
        <mask id="mv"><rect x="0" y="${T}" width="${W}" height="${ph}" fill="url(#fadev)"/></mask>
        <mask id="md"><rect x="0" y="0" width="${W}" height="${H}" fill="url(#gd)"/></mask>
        <linearGradient id="mglow" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff" stop-opacity="1"/></linearGradient>
        <mask id="mg"><rect x="0" y="${base - ph * 0.42}" width="${W}" height="${ph * 0.42}" fill="url(#mglow)"/></mask>
        <filter id="bloom" x="-10%" y="-40%" width="120%" height="180%"><feGaussianBlur stdDeviation="16"/></filter>
        <filter id="glow" x="-20%" y="-50%" width="140%" height="200%"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
        <pattern id="hatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="8" height="8" fill="rgba(255,180,60,.05)"/><line x1="0" y1="0" x2="0" y2="8" stroke="rgba(255,190,80,.22)" stroke-width="2"/></pattern>
        <clipPath id="plot"><rect x="${L}" y="${T - 2}" width="${pw}" height="${ph + 2}"/></clipPath>
      </defs>
      <rect x="${L}" y="${T}" width="${pw}" height="${ph}" rx="10" class="sky"/>
      <rect x="${L}" y="${T}" width="${pw}" height="${ph}" rx="10" fill="url(#gc)" opacity=".07"/>
      <g mask="url(#md)" clip-path="url(#plot)">${stars}</g>
      ${grid}${hours}
      <g clip-path="url(#plot)">
        <path d="${area}" fill="url(#gc)" filter="url(#bloom)" class="ar bl"/>
        <path d="${area}" fill="url(#gc)" mask="url(#mv)" class="ar"/>
        ${ghost}
        <path d="${line}" fill="none" stroke="url(#gc)" stroke-width="2.6" filter="url(#glow)" stroke-linejoin="round" pathLength="1" class="ln"/>
        <g class="ribs" style="--mc:${ASC_COLOR['Moonlight Red']}">${ribbon.replace(/class="rib"/g, `class="rib" stroke="url(#gmr)"`)}</g>
        ${paused}
      </g>
      <g class="now"><line x1="${nx}" x2="${nx}" y1="${T}" y2="${base}" /><circle cx="${nx}" cy="${ny}" r="5.5" fill="${nowCol}" class="nd"/><circle cx="${nx}" cy="${ny}" r="5.5" fill="none" stroke="${nowCol}" class="pulse"/>
        <g transform="translate(${Math.min(Math.max(nx, L + pillW / 2 + 1), L + pw - pillW / 2 - 1)} ${base + 15})"><rect x="${-pillW / 2}" y="-9" width="${pillW}" height="18" rx="9" fill="${this._draft ? 'rgba(255,190,80,.15)' : nowCol}" ${this._draft ? 'stroke="#ffc35c" stroke-dasharray="3 2"' : ''}/><text y="4" class="nl" ${this._draft ? 'style="fill:#ffd48a"' : ''}>${nowLbl}</text></g></g>
      <g class="handles">${handles}</g>
      ${dragTip}
    </svg>`;
  }

  /* --- point chips */
  _stripHtml(pts, sel, ro, bad) {
    const chips = pts.map((p) => {
      const s = sel && sel.k === p.k, err = bad && bad.k === p.k;
      const fade = p.fade == null ? '<ha-icon icon="mdi:chart-line-variant" title="Gradual from the previous point"></ha-icon>'
        : p.fade === 0 ? '<ha-icon icon="mdi:stairs-up" title="Snap"></ha-icon>' : `<span class="fd" title="Ramp over the last ${p.fade} min">ramp ${p.fade} m</span>`;
      const lvl = p.target === ASC_OFF ? '' : `${p.level}%`;
      return `<button class="chip ${s ? 'sel' : ''} ${err ? 'err' : ''}" data-sel="${p.k}" style="--pc:${ASC_COLOR[p.target]}">
        <span class="ct">${ascFmt(p.min)}</span><span class="sw ${ascIsMoon(p.target) ? 'moonsw' : ''} ${p.target === ASC_OFF ? 'offsw' : ''}"></span>
        <span class="cn">${ascEsc(ASC_SHORT[p.target] || p.target)}</span><span class="cl">${lvl}</span>${fade}</button>`;
    }).join('');
    return `<div class="strip">${chips}${ro ? '' : '<button class="chip add" data-act="add" title="Add a point in the longest gap" aria-label="Add point"><ha-icon icon="mdi:plus"></ha-icon><span>Add point</span></button>'}</div>`;
  }

  _editorHtml(p, pts) {
    const i = pts.findIndex((q) => q.k === p.k), prev = pts[(i - 1 + pts.length) % pts.length];
    const gap = ((p.min - prev.min) % 1440 + 1440) % 1440 || 1440;
    const isC = ascIsColor(p.target), isM = ascIsMoon(p.target);
    const sw = (list) => list.map((t) => `<button class="swatch ${p.target === t ? 'on' : ''} ${ascIsMoon(t) ? 'm' : ''} ${t === ASC_OFF ? 'o' : ''}" data-target="${ascEsc(t)}" style="--pc:${ASC_COLOR[t]}" title="${ascEsc(t)}"><span></span><em>${ascEsc(ASC_SHORT[t] || t)}</em></button>`).join('');
    const fadeMode = p.fade == null ? 'g' : p.fade === 0 ? 's' : 'n';
    const lvlLabel = isM ? 'Moon level' : 'Intensity';
    const lvlHelp = isM ? `0 % = the app's moonlight, 100 % = full-moon brightness${this._set.follow_moon ? ', then scaled by tonight\'s moon' : ''}` : 'Same % as the Kessil app · on-screen colours are approximate';
    return `<div class="editor" style="--pc:${ASC_COLOR[p.target]}">
      <div class="ed-head">
        <button class="ib" data-act="prev" title="Previous point"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
        <div class="ed-time">
          <button class="ib sm" data-act="t-15">−15</button><button class="ib sm" data-act="t-5">−5</button>
          <input type="text" inputmode="numeric" maxlength="5" value="${ascFmt(p.min)}" class="tin" aria-label="Point time (24 h, HH:MM)">
          <button class="ib sm" data-act="t+5">+5</button><button class="ib sm" data-act="t+15">+15</button>
        </div>
        <button class="ib" data-act="next" title="Next point"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
        <span class="grow"></span>
        <button class="ib del ${this._confirm === 'del' ? 'danger' : ''}" data-act="delete" ${pts.length <= 2 ? 'disabled title="A schedule needs 2 points"' : 'title="Delete point"'}><ha-icon icon="mdi:trash-can-outline"></ha-icon><span>${this._confirm === 'del' ? 'Tap again' : ''}</span></button>
        <button class="ib" data-act="close" title="Close"><ha-icon icon="mdi:close"></ha-icon></button>
      </div>
      <div class="ed-grid">
        <div class="ed-col">
          <div class="lbl">Colour <b class="cname">${ascEsc(p.target)}</b></div>
          <div class="sws blues">${sw(ASC_BLUES)}</div>
          <div class="sws">${sw(ASC_WARMS)}${sw(ASC_MOONS)}${sw([ASC_OFF])}</div>
        </div>
        <div class="ed-col">
          ${p.target === ASC_OFF ? '<div class="lbl">Off</div><div class="mute small">The lamps fade to dark and switch off at this time.</div>' : `
          <div class="lbl">${lvlLabel} <b class="lv">${p.level} %</b></div>
          <div class="lvrow"><button class="ib sm" data-act="l-1">−</button>
            <div class="slw"><input type="range" min="0" max="1000" step="1" value="${isC ? Math.round(Math.sqrt(p.level / 100) * 1000) : p.level * 10}" class="lin" data-sqrt="${isC ? 1 : 0}" style="--v:${isC ? Math.sqrt(p.level / 100) * 100 : p.level}%">
            ${isC ? `<div class="ticks">${[1, 5, 10, 25, 50, 100].map((v) => `<span style="left:${Math.sqrt(v / 100) * 100}%">${v}</span>`).join('')}</div>` : ''}</div>
            <button class="ib sm" data-act="l+1">+</button></div>
          <div class="mute small">${lvlHelp}</div>`}
          <div class="lbl" style="margin-top:14px">Getting there</div>
          <div class="seg">
            <button class="${fadeMode === 'g' ? 'on' : ''}" data-fade="g"><ha-icon icon="mdi:chart-line-variant"></ha-icon>Gradual<small>${ascDur(gap)} from ${ascFmt(prev.min)}</small></button>
            <button class="${fadeMode === 'n' ? 'on' : ''}" data-fade="n"><ha-icon icon="mdi:timer-sand"></ha-icon>Last ${fadeMode === 'n' ? p.fade : Math.min(30, gap)} min<small>hold, then ramp</small></button>
            <button class="${fadeMode === 's' ? 'on' : ''}" data-fade="s"><ha-icon icon="mdi:stairs-up"></ha-icon>Snap<small>at ${ascFmt(p.min)}</small></button>
          </div>
          ${fadeMode === 'n' ? `<div class="lvrow fdrow"><span class="mute small">Ramp</span><button class="ib sm" data-act="f-5">−5</button><b>${p.fade} min</b><button class="ib sm" data-act="f+5">+5</button><span class="mute small">of ${gap}</span></div>` : ''}
        </div>
      </div>
    </div>`;
  }

  _toolsHtml(ro, moon) {
    const s = this._set, { illum } = ascMoonIllum(ascNightRef(new Date()));
    const ms = this._st(this._cfg.moon);
    const phase = ms && ms.attributes.phase ? (ASC_PHASE[ms.attributes.phase] || ms.attributes.phase) : '';
    const pts = this._pts, colours = pts.filter((p) => ascIsColor(p.target));
    const first = colours[0], peak = Math.max(0, ...colours.map((p) => p.level));
    const on = pts.find((p) => ascIsColor(p.target)), lastC = [...pts].reverse().find((p) => ascIsColor(p.target));
    const photo = on && lastC ? (() => { const i = pts.indexOf(lastC), nx = pts[(i + 1) % pts.length]; return ((nx.min - on.min) % 1440 + 1440) % 1440; })() : 0;
    void first;
    return `<div class="tools">
      <div class="tile">
        <div class="lbl">Whole day</div>
        <div class="stats"><div><b>${ascDur(photo)}</b><span>photoperiod</span></div><div><b>${peak}%</b><span>peak</span></div><div><b>${pts.length}</b><span>points</span></div></div>
        ${ro ? '' : `<div class="trow"><span>Shift</span><button class="ib sm" data-act="shift-15">−15 min</button><button class="ib sm" data-act="shift+15">+15 min</button></div>
        <div class="trow"><span>Intensity</span><button class="ib sm" data-act="scale-10">Dimmer 10 %</button><button class="ib sm" data-act="scale+10">Brighter 10 %</button></div>`}
      </div>
      <div class="tile moon-tile">
        <div class="lbl">Tonight's moon</div>
        <div class="moonrow">${this._moonSvg(54)}<div><b>${ascEsc(phase || '')}</b><span>${Math.round(illum * 100)} % lit · moonlight at <b>${Math.round(moon * 100)} %</b> of full</span></div></div>
        ${ro ? '' : `<label class="trow sw-row"><span>Follow the moon</span><button class="tog sm ${s.follow_moon ? 'on' : ''}" data-act="follow"><span></span></button></label>
        <div class="trow ${s.follow_moon ? '' : 'dis'}"><span>New-moon floor</span><input type="range" min="0" max="100" step="5" value="${s.moon_floor}" class="fin" ${s.follow_moon ? '' : 'disabled'} style="--v:${s.moon_floor}%"><b class="fv">${s.moon_floor} %</b></div>`}
      </div>
    </div>`;
  }

  /* ---------------------------------------------------------------- events */
  _bind() {
    const r = this.shadowRoot;
    r.querySelectorAll('[data-act]').forEach((el) => el.addEventListener('click', (e) => { e.stopPropagation(); this._act(el.dataset.act, el); }));
    r.querySelectorAll('[data-more]').forEach((el) => el.addEventListener('click', () => this._moreInfo(el.dataset.more)));
    r.querySelectorAll('[data-sel]').forEach((el) => el.addEventListener('click', () => { const k = +el.dataset.sel; this._sel = this._sel === k ? null : k; this._confirm = null; this._render(); }));
    r.querySelectorAll('[data-target]').forEach((el) => el.addEventListener('click', () => this._setSel((p) => {
      const t = el.dataset.target, wasC = ascIsColor(p.target);
      p.target = t;
      if (ascIsColor(t) && !wasC) p.level = Math.max(1, p.level || 5);
      if (t === ASC_OFF) p.level = 0;
    })));
    r.querySelectorAll('[data-fade]').forEach((el) => el.addEventListener('click', () => this._setSel((p, gap) => {
      const m = el.dataset.fade; p.fade = m === 'g' ? null : m === 's' ? 0 : (p.fade > 0 ? p.fade : Math.min(30, gap));
    })));
    const tin = r.querySelector('.tin');
    if (tin) {
      const commit = () => {
        const m = /^(\d{1,2}):?(\d{2})$/.exec(tin.value.trim());
        if (!m || +m[1] > 23 || +m[2] > 59) { this._err = 'Type a 24-hour time, e.g. 13:30.'; this._render(); return; }
        this._moveSel(+m[1] * 60 + +m[2], true);
      };
      tin.addEventListener('change', commit);
      tin.addEventListener('keydown', (e) => { if (e.key === 'Enter') tin.blur(); });
      tin.addEventListener('focus', () => tin.select());
    }
    const lin = r.querySelector('.lin');
    if (lin) {
      lin.addEventListener('pointerdown', () => { this._sliding = true; this._undoMark(); });
      lin.addEventListener('input', () => {
        const sq = lin.dataset.sqrt === '1', v = +lin.value / 1000;
        const lvl = sq ? Math.max(1, Math.min(100, Math.round(v * v * 100))) : Math.round(v * 100);
        lin.style.setProperty('--v', `${v * 100}%`);
        r.querySelector('.lv').textContent = `${lvl} %`;
        this._setSel((p) => { p.level = lvl; }, true, true);
        this._redrawChart();
      });
      lin.addEventListener('change', () => { this._sliding = false; this._render(); });
    }
    const fin = r.querySelector('.fin');
    if (fin) {
      fin.addEventListener('input', () => { fin.style.setProperty('--v', `${fin.value}%`); r.querySelector('.fv').textContent = `${fin.value} %`; });
      fin.addEventListener('change', () => { this._editSettings({ moon_floor: +fin.value }); this._render(); });
    }
    const strip = r.querySelector('.strip'), selChip = r.querySelector('.chip.sel');
    if (strip && selChip && strip.scrollWidth > strip.clientWidth) {
      strip.scrollLeft = Math.max(0, selChip.offsetLeft - (strip.clientWidth - selChip.offsetWidth) / 2);
    }
    const chart = r.getElementById('chart');
    if (chart && this._mode === 'edit') this._bindDrag(chart);
    else if (chart) chart.querySelectorAll('.h').forEach((h) => h.addEventListener('click', () => { this._sel = +h.dataset.k; this._render(); }));
  }
  _undoMark() { this._undo.push([this._draft ? ascClone(this._draft) : null, this._dSettings ? { ...this._dSettings } : null]); }
  _redrawChart() {
    const ch = this.shadowRoot.getElementById('chart'); if (!ch) return;
    const st = this._st(this._cfg.status);
    ch.innerHTML = this._chartSvg(this._pts, this._moonFactor(), this._nowMin(), this._pts.find((p) => p.k === this._sel), st, st ? st.state : '');
    if (this._mode === 'edit') this._bindDrag(ch, true);
  }
  _setSel(fn, noRender, noUndo) {
    if (this._sel == null) return;
    this._edit((d) => {
      const i = d.findIndex((p) => p.k === this._sel); if (i < 0) return;
      const prev = d[(i - 1 + d.length) % d.length];
      const gap = ((d[i].min - prev.min) % 1440 + 1440) % 1440 || 1440;
      fn(d[i], gap);
      if (d[i].fade != null) d[i].fade = Math.max(0, Math.min(d[i].fade, gap));
    }, noUndo);
    if (!noRender) this._render();
  }
  _moveSel(min, render) {
    min = ((Math.round(min) % 1440) + 1440) % 1440;
    if (this._pts.some((p) => p.k !== this._sel && p.min === min)) { this._err = `There's already a point at ${ascFmt(min)}.`; this._render(); return; }
    this._setSel((p) => { p.min = min; }, !render);
  }

  _act(a) {
    const c = this._cfg;
    if (a !== 'delete' && a !== 'old-off') this._confirm = null;
    switch (a) {
      case 'toggle': this._call('switch', 'toggle', { entity_id: c.switch }); return;
      case 'resume': this._call('button', 'press', { entity_id: c.resume }); this._toast = 'Resuming: the lamps fade back to the schedule.'; setTimeout(() => { this._toast = ''; this._render(); }, 4000); break;
      case 'reload': this._mode = 'loading'; this._load(); break;
      case 'old-off':
        if (this._confirm !== 'old') { this._confirm = 'old'; break; }
        this._confirm = null; this._call('automation', 'turn_off', { entity_id: c.old_automation, stop_actions: true }); break;
      case 'save': this._save(); return;
      case 'discard': this._draft = null; this._dSettings = null; this._undo = []; this._err = ''; if (this._stale) { this._stale = false; this._load(true); } break;
      case 'undo': { const u = this._undo.pop(); if (u) { this._draft = u[0]; this._dSettings = u[1]; } this._err = ''; break; }
      case 'close': this._sel = null; break;
      case 'prev': case 'next': {
        const p = this._pts, i = p.findIndex((q) => q.k === this._sel);
        this._sel = p[(i + (a === 'next' ? 1 : -1) + p.length) % p.length].k; break;
      }
      case 't-15': case 't-5': case 't+5': case 't+15': {
        const p = this._pts.find((q) => q.k === this._sel); if (p) this._moveSel(p.min + parseInt(a.slice(1), 10), false); break;
      }
      case 'l-1': case 'l+1': this._setSel((p) => { p.level = Math.max(ascIsColor(p.target) ? 1 : 0, Math.min(100, p.level + (a === 'l+1' ? 1 : -1))); }, true); break;
      case 'f-5': case 'f+5': this._setSel((p, gap) => { p.fade = Math.max(1, Math.min(gap, (p.fade || 0) + (a === 'f+5' ? 5 : -5))); }, true); break;
      case 'delete':
        if (this._pts.length <= 2) break;
        if (this._confirm !== 'del') { this._confirm = 'del'; break; }
        this._confirm = null; this._edit((d) => { const i = d.findIndex((p) => p.k === this._sel); if (i >= 0) d.splice(i, 1); }); this._sel = null; break;
      case 'add': {
        const p = this._pts; let best = 0, bi = 0;
        p.forEach((q, i) => { const nx = p[(i + 1) % p.length]; const g = ((nx.min - q.min) % 1440 + 1440) % 1440 || 1440; if (g > best) { best = g; bi = i; } });
        const at = Math.round((p[bi].min + best / 2) / 5) * 5 % 1440;
        const s = ascSample(p, at, this._moonFactor());
        const src = s.s.f < 0.5 ? s.s.a : s.s.b;
        const np = { k: ascKey++, min: at, target: src.target, level: ascIsColor(src.target) ? Math.max(1, Math.round(s.level)) : src.level, fade: null };
        this._edit((d) => d.push(np)); this._sel = np.k; break;
      }
      case 'shift-15': case 'shift+15': {
        const dm = a === 'shift+15' ? 15 : -15;
        this._edit((d) => d.forEach((p) => { p.min = ((p.min + dm) % 1440 + 1440) % 1440; })); break;
      }
      case 'scale-10': case 'scale+10': {
        const f = a === 'scale+10' ? 1.1 : 0.9;
        this._edit((d) => d.forEach((p) => { if (ascIsColor(p.target)) { let v = Math.round(p.level * f); if (v === p.level) v += f > 1 ? 1 : -1; p.level = Math.max(1, Math.min(100, v)); } })); break;
      }
      case 'follow': this._editSettings({ follow_moon: !this._set.follow_moon }); break;
      default: break;
    }
    this._render();
  }

  _bindDrag(chart, keep) {
    const svg = chart.querySelector('svg'); if (!svg) return;
    void keep;
    svg.querySelectorAll('.h').forEach((h) => {
      h.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        const k = +h.dataset.k, p = this._pts.find((q) => q.k === k); if (!p) return;
        this._drag = { k, x0: e.clientX, y0: e.clientY, min0: p.min, lvl0: p.level, moved: false, marked: false, id: e.pointerId };
        try { svg.setPointerCapture(e.pointerId); } catch (_) { /* */ }
      });
    });
    svg.addEventListener('pointermove', (e) => {
      const d = this._drag; if (!d || e.pointerId !== d.id) return;
      const dx = e.clientX - d.x0, dy = e.clientY - d.y0;
      if (!d.moved && Math.hypot(dx, dy) < 5) return;
      if (!d.moved) { d.moved = true; this._sel = d.k; }
      if (!d.marked) { this._undoMark(); d.marked = true; }
      const g = this._geom(), rect = svg.getBoundingClientRect(), sx = g.W / rect.width, sy = g.H / rect.height;
      const pts = this._pts, i = pts.findIndex((q) => q.k === d.k), p = pts[i];
      const lo = i > 0 ? pts[i - 1].min + 5 : 0, hi = i < pts.length - 1 ? pts[i + 1].min - 5 : 1435;
      let min = Math.round((d.min0 + dx * sx / g.pw * 1440) / 5) * 5;
      min = Math.max(lo, Math.min(hi, min));
      let lvl = p.level;
      if (ascIsColor(p.target)) {
        const y0 = this._y(g, d.lvl0) + dy * sy;
        const fr = Math.max(0, Math.min(1, (g.T + g.ph - y0) / g.ph));
        lvl = Math.max(1, Math.min(100, Math.round(fr * fr * g.top)));
      }
      this._edit((dd) => { const q = dd.find((x) => x.k === d.k); q.min = min; q.level = lvl; if (q.fade != null) { const j = dd.indexOf(q), pv = dd[(j - 1 + dd.length) % dd.length]; const gap = ((q.min - pv.min) % 1440 + 1440) % 1440 || 1440; q.fade = Math.min(q.fade, gap); } }, true);
      this._redrawChart();
    });
    const end = (e) => {
      const d = this._drag; if (!d || e.pointerId !== d.id) return;
      this._drag = null;
      if (!d.moved) { this._sel = this._sel === d.k ? null : d.k; this._confirm = null; }
      this._render();
    };
    svg.addEventListener('pointerup', end);
    svg.addEventListener('pointercancel', end);
  }
}

const ASC_CSS = `
:host{--txt:var(--primary-text-color,#e8ecff);--mut:var(--secondary-text-color,#98a0c0);--bg:#0a0f22;--line:rgba(160,175,255,.10);--acc:#5b7cff;display:block}
ha-card{overflow:clip;position:relative;background:linear-gradient(180deg,#0b1130 0%,#080c1d 60%,#070a18 100%);color:var(--txt);border-radius:var(--ha-card-border-radius,16px);border:1px solid rgba(120,140,255,.14);font-family:var(--ha-font-family-body,Roboto,'Segoe UI',sans-serif)}
.pad{padding:18px}.err,.bad{color:#ff8a8a}.mute{color:var(--mut)}.small{font-size:12px;line-height:1.4}
ha-icon{--mdc-icon-size:18px;display:inline-flex}
button{font:inherit;color:inherit;cursor:pointer;-webkit-tap-highlight-color:transparent}
button:disabled{opacity:.4;cursor:default}
code{font-size:12px;background:rgba(255,255,255,.06);padding:1px 5px;border-radius:5px}
/* hero */
.hero{position:relative;padding:16px 18px 6px;overflow:hidden;isolation:isolate}
.hero:before{content:"";position:absolute;inset:-40% -10% 10% -10%;background:radial-gradient(60% 70% at 70% 0%,color-mix(in srgb,var(--now) 38%,transparent),transparent 70%);z-index:-2;transition:background 1s}
.water{position:absolute;inset:auto 0 0 0;height:70%;z-index:-1;opacity:.45;pointer-events:none;mask:linear-gradient(180deg,transparent,#000 60%)}
.caustic{position:absolute;inset:0;background:repeating-radial-gradient(circle at 30% 40%,transparent 0 18px,color-mix(in srgb,var(--now) 22%,transparent) 19px 21px,transparent 22px 44px);filter:blur(1.5px);animation:drift 18s linear infinite}
.caustic.c2{background:repeating-radial-gradient(circle at 70% 60%,transparent 0 26px,color-mix(in srgb,var(--now) 16%,transparent) 27px 29px,transparent 30px 58px);animation-duration:26s;animation-direction:reverse}
@keyframes drift{from{transform:translate(0,0) scale(1)}50%{transform:translate(-30px,8px) scale(1.06)}to{transform:translate(0,0) scale(1)}}
.hero-top{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.title{display:flex;align-items:center;gap:8px;font-size:17px;font-weight:600;letter-spacing:.2px;flex:1;min-width:160px}
.title ha-icon{color:var(--now);filter:drop-shadow(0 0 6px var(--now))}
.title .sub{font-size:12px;font-weight:400;color:var(--mut);margin-left:4px}
.ctrl{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.pill{display:inline-flex;align-items:center;gap:7px;padding:6px 12px;border-radius:999px;font-size:13px;font-weight:600;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.08)}
.pill .dot{width:8px;height:8px;border-radius:50%;background:currentColor;box-shadow:0 0 8px currentColor}
.pill.ok{color:#5ee6a0}.pill.ok .dot{animation:beat 2.4s ease-in-out infinite}
.pill.warn{color:#ffc35c;background:rgba(255,190,80,.10);border-color:rgba(255,190,80,.25)}.pill.info{color:#7fb4ff}.pill.mute{color:var(--mut)}.pill.bad{color:#ff7a7a}
.psub{font-weight:400;opacity:.85;margin-left:2px}
@keyframes beat{0%,100%{opacity:1}50%{opacity:.35}}
.tog{width:46px;height:26px;border-radius:13px;border:0;background:rgba(255,255,255,.14);position:relative;padding:0;transition:background .25s}
.tog span{position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;background:#fff;transition:transform .25s;box-shadow:0 1px 4px rgba(0,0,0,.4)}
.tog.on{background:linear-gradient(90deg,#3d5cff,#6f8cff)}.tog.on span{transform:translateX(20px)}
.tog.sm{width:38px;height:22px}.tog.sm span{width:16px;height:16px}.tog.sm.on span{transform:translateX(16px)}
.btn{display:inline-flex;align-items:center;gap:6px;border:1px solid rgba(255,255,255,.14);background:rgba(255,255,255,.06);border-radius:10px;padding:7px 12px;font-size:13px;font-weight:500;white-space:nowrap}
.btn:hover:not(:disabled){background:rgba(255,255,255,.12)}
.btn.primary{background:linear-gradient(90deg,#3d5cff,#6a5cff);border-color:transparent;color:#fff;box-shadow:0 4px 18px rgba(80,100,255,.35)}
.btn.ghost{background:transparent;border-color:transparent}
.btn.danger{background:#d9443f;border-color:transparent;color:#fff}
.btn.resume{background:rgba(255,190,80,.16);border-color:rgba(255,190,80,.35);color:#ffd48a}
.hero-main{display:flex;align-items:flex-end;justify-content:space-between;gap:18px;margin-top:26px}
.lamp:not(.on) .cone{height:12px}.lamp:not(.on) .lname{margin-top:4px}
.chip{white-space:nowrap}.chip .sw{flex:none}
.strip{grid-template-columns:repeat(auto-fill,minmax(182px,1fr))!important}
.swatch em{max-width:100%;white-space:normal!important;text-align:center;line-height:1.1}
.lamps{padding-right:18px!important}.narrow .lamps{padding-right:0!important}
.narrow .hero-main{margin-top:14px}
.strip{display:grid!important;grid-template-columns:repeat(auto-fill,minmax(158px,1fr))}
.narrow .strip{display:flex!important}
.readout{min-width:0}
.now-lbl{font-size:11px;text-transform:uppercase;letter-spacing:1.6px;color:var(--mut)}
.now-name{font-size:19px;font-weight:600;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#fff;display:flex;align-items:center;gap:7px}
.cdot{display:inline-block;width:11px;height:11px;border-radius:50%;background:var(--pc);box-shadow:0 0 10px var(--pc);flex:none;margin-right:1px}
.arr{color:var(--mut);margin:0 3px;font-weight:400}
.now-lvl.moon span{display:flex;align-items:baseline;gap:6px;font-size:40px;font-weight:300}
.now-lvl{font-size:54px;font-weight:300;line-height:1;margin-top:4px;letter-spacing:-1px;font-variant-numeric:tabular-nums;display:flex;align-items:baseline;gap:6px}
.now-lvl small{font-size:18px;color:var(--mut);font-weight:400;letter-spacing:0}
.now-lvl.moon{align-items:center;font-size:20px;gap:10px;margin:10px 0 6px}.now-lvl.dim{color:var(--mut)}
.next{font-size:13px;color:var(--mut);margin-top:6px}.next b{color:var(--txt);font-weight:600}
.lamps{display:flex;gap:16px;padding-right:4px}
.lamp{position:relative;display:flex;flex-direction:column;align-items:center;border:0;background:none;padding:0 2px;width:150px}
.puck{width:112px;height:30px;border-radius:12px 12px 16px 16px;background:linear-gradient(180deg,#3a3f52,#1c1f2b);box-shadow:inset 0 1px 0 rgba(255,255,255,.18),0 4px 10px rgba(0,0,0,.5);position:relative;display:block}
.puck:before{content:"";position:absolute;left:50%;top:-14px;width:2px;height:14px;background:rgba(255,255,255,.2)}
.lens{position:absolute;left:50%;bottom:-4px;transform:translateX(-50%);width:52px;height:10px;border-radius:50%;background:#2a2f40}
.lamp.on .lens{background:var(--lc);box-shadow:0 0 calc(18px * var(--lb)) calc(4px * var(--lb)) var(--lc),0 0 3px #fff}
.cone{display:block;width:180px;height:92px;margin-top:-1px;clip-path:polygon(34% 0,66% 0,100% 100%,0 100%);background:linear-gradient(180deg,color-mix(in srgb,var(--lc) 70%,transparent),transparent);opacity:0;transition:opacity .8s}
.lamp.on .cone{opacity:calc(var(--lb) * .9);animation:shim 5s ease-in-out infinite;animation-delay:var(--d)}
@keyframes shim{0%,100%{filter:brightness(1)}50%{filter:brightness(1.25)}}
.lname{font-size:13px;font-weight:600;margin-top:-30px}
.narrow .lamp{width:120px}.narrow .puck{width:92px;height:26px}.narrow .cone{width:150px;height:70px}.lval{font-size:11px;color:var(--mut);white-space:nowrap}
.lamp.unav{opacity:.45}
/* chart */
.chart{padding:4px 0 0;touch-action:pan-y;user-select:none;-webkit-user-select:none}
svg.day{display:block;overflow:visible}
.sky{fill:#070b1c;stroke:rgba(140,160,255,.08)}
.star{fill:#dfe6ff;animation:tw 4s ease-in-out infinite}
@keyframes tw{0%,100%{opacity:.85}50%{opacity:.25}}
.gl{stroke:var(--line);stroke-dasharray:2 4}.gv{stroke:rgba(160,175,255,.06)}
.yl{fill:var(--mut);font-size:10px;text-anchor:end;font-variant-numeric:tabular-nums}
.xl{fill:var(--mut);font-size:11px;font-variant-numeric:tabular-nums}
.plabel{fill:#ffcf80;font-size:10.5px;font-weight:600;text-anchor:middle}.pbg{fill:rgba(40,28,8,.85);stroke:rgba(255,190,80,.4)}
.bl{opacity:.55}
.ghost{fill:none;stroke:rgba(255,255,255,.55);stroke-width:1.5;stroke-dasharray:5 4}
.strip>.chip{flex:1 1 auto;justify-content:center}.narrow .strip>.chip{flex:none}
.rib{stroke-width:4;stroke-linecap:round;filter:drop-shadow(0 0 5px rgba(255,120,150,.8))}
.ribl{font-size:11px;font-weight:600;text-anchor:middle;paint-order:stroke;stroke:#070b1c;stroke-width:3px;letter-spacing:.3px}
.intro .ln{stroke-dasharray:1;stroke-dashoffset:1;animation:draw 1.8s cubic-bezier(.5,0,.2,1) .15s forwards}
.intro .ar{animation:rise 1.4s ease-out .5s both}
.intro .h{animation:rise .5s ease-out both;animation-delay:1.2s}
@keyframes draw{to{stroke-dashoffset:0}}
@keyframes rise{from{opacity:0}}
.now line{stroke:rgba(255,255,255,.55);stroke-dasharray:3 3}
.now .nd{filter:drop-shadow(0 0 6px currentColor)}
.now .pulse{stroke-width:2;transform-box:fill-box;transform-origin:center;animation:ring 2s ease-out infinite}
@keyframes ring{from{transform:scale(1);opacity:.9}to{transform:scale(3.2);opacity:0}}
.nl{fill:#0a0f22;font-size:11px;font-weight:700;text-anchor:middle}
.h{cursor:grab;touch-action:none}.h:active{cursor:grabbing}
.h .hit{fill:transparent}
.h .ring{fill:none;stroke:#fff;stroke-opacity:.35;stroke-width:1.5;animation:breathe 2.4s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
@keyframes breathe{50%{transform:scale(1.18);stroke-opacity:.12}}
.h .knob{fill:#0b1030;stroke:var(--pc);stroke-width:3;filter:drop-shadow(0 0 5px var(--pc));transition:r .15s}
.h.nb .knob{stroke-width:2}
.h:hover .knob{stroke-width:4}
.h.sel .knob{fill:var(--pc);stroke:#fff;stroke-width:2.5}
.h .hl{fill:var(--txt);font-size:11px;font-weight:600;text-anchor:middle;paint-order:stroke;stroke:#070b1c;stroke-width:3px}
.h .hs{fill:var(--mut);font-size:10px;text-anchor:middle;paint-order:stroke;stroke:#070b1c;stroke-width:3px}
.h.sel .hl{fill:#fff}
.fadeln{stroke:rgba(255,255,255,.35);stroke-width:2;stroke-dasharray:1 4;stroke-linecap:round}
.tip rect{fill:rgba(10,14,34,.92);stroke:rgba(255,255,255,.18)}.tip text{fill:#fff;font-size:11px;text-anchor:middle;font-weight:600}
/* strip */
.strip{display:flex;flex-wrap:wrap;gap:8px;padding:10px 18px 4px}
.narrow .strip{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}
.strip::-webkit-scrollbar{display:none}
.chip{display:flex;align-items:center;gap:7px;flex:none;border:1px solid rgba(255,255,255,.09);background:rgba(255,255,255,.04);border-radius:12px;padding:8px 11px;font-size:13px;transition:all .2s}
.chip:hover{background:rgba(255,255,255,.08)}
.chip.sel{border-color:var(--pc);background:color-mix(in srgb,var(--pc) 16%,transparent);box-shadow:0 0 0 1px var(--pc) inset,0 4px 16px color-mix(in srgb,var(--pc) 25%,transparent)}
.chip.err{border-color:#ff6b6b}
.ct{font-weight:700;font-variant-numeric:tabular-nums}
.sw{width:14px;height:14px;border-radius:50%;background:var(--pc);box-shadow:0 0 8px var(--pc)}
.sw.moonsw{background:radial-gradient(circle at 65% 35%,transparent 45%,var(--pc) 47%);box-shadow:none}
.sw.offsw{background:#1a1f38;border:1.5px solid #5a6390;box-shadow:none}
.cn{color:var(--mut)}.cl{font-variant-numeric:tabular-nums}
.chip ha-icon{--mdc-icon-size:15px;color:var(--mut)}.fd{font-size:11px;color:var(--mut)}
.chip.add{border-style:dashed;color:var(--mut)}
/* editor */
.editor{margin:10px 18px 4px;padding:12px 14px 14px;border-radius:14px;background:linear-gradient(180deg,color-mix(in srgb,var(--pc) 10%,rgba(255,255,255,.03)),rgba(255,255,255,.02));border:1px solid color-mix(in srgb,var(--pc) 35%,rgba(255,255,255,.08));animation:pop .18s ease-out}
@keyframes pop{from{opacity:0;transform:translateY(-4px)}to{opacity:1;transform:none}}
.ed-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.ed-time{display:flex;align-items:center;gap:4px}
.tin{font:inherit;font-size:20px;font-weight:600;color:var(--txt);background:rgba(0,0,0,.25);border:1px solid rgba(255,255,255,.12);border-radius:10px;padding:4px 8px;color-scheme:dark;font-variant-numeric:tabular-nums}
.grow{flex:1}
.tin{width:5.2ch;text-align:center}
.narrow .ed-head{display:grid;grid-template-columns:auto auto 1fr auto auto;row-gap:10px}
.narrow .ed-time{grid-row:2;grid-column:1/-1;justify-content:center}
.chip.add{padding:8px 12px}
.ib{display:inline-flex;align-items:center;justify-content:center;gap:4px;min-width:34px;height:34px;border-radius:10px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.05);padding:0 8px;font-size:13px}
.ib:hover:not(:disabled){background:rgba(255,255,255,.12)}
.ib.sm{height:30px;min-width:30px;font-size:12px;font-weight:600}
.ib.danger{background:#d9443f;color:#fff;border-color:transparent}
.ed-grid{display:grid;grid-template-columns:1.25fr 1fr;gap:18px;margin-top:12px}
.lbl{font-size:11px;text-transform:uppercase;letter-spacing:1.2px;color:var(--mut);margin-bottom:8px;display:flex;align-items:baseline;gap:8px}
.lbl .mute{text-transform:none;letter-spacing:0}
.lbl b.lv{font-size:15px;color:var(--txt);letter-spacing:0;margin-left:auto}
.sws{display:grid;grid-template-columns:repeat(10,minmax(0,1fr));gap:4px;margin-bottom:8px;max-width:520px}
.sws.blues{grid-template-columns:repeat(9,minmax(0,1fr));max-width:470px}
.swatch{display:flex;flex-direction:column;align-items:center;gap:3px;border:0;background:none;padding:2px 0;min-width:0}
.swatch span{width:30px;height:30px;border-radius:50%;background:radial-gradient(circle at 35% 30%,#fff8 0,transparent 40%),var(--pc);box-shadow:0 0 0 2px rgba(255,255,255,.06),0 2px 10px color-mix(in srgb,var(--pc) 45%,transparent);transition:transform .15s}
.swatch.m span{background:radial-gradient(circle at 68% 32%,#0b1030 38%,var(--pc) 40%);box-shadow:0 0 0 2px rgba(255,255,255,.06)}
.swatch.o span{background:#141933;box-shadow:inset 0 0 0 2px #4a5380}
.swatch em{font-style:normal;font-size:10px;color:var(--mut);white-space:nowrap}
.swatch:hover span{transform:scale(1.08)}
.swatch.on span{box-shadow:0 0 0 2px #0b1030,0 0 0 4px #fff,0 0 16px var(--pc)}.swatch.on em{color:var(--txt);font-weight:600}
.lvrow{display:flex;align-items:center;gap:8px}
input[type=range]{-webkit-appearance:none;appearance:none;flex:1;height:8px;border-radius:4px;background:linear-gradient(90deg,var(--pc,#5b7cff) var(--v),rgba(255,255,255,.12) var(--v));outline:none;min-width:80px}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:22px;height:22px;border-radius:50%;background:#fff;box-shadow:0 0 0 4px color-mix(in srgb,var(--pc,#5b7cff) 45%,transparent),0 2px 6px rgba(0,0,0,.5);cursor:pointer}
input[type=range]::-moz-range-thumb{width:22px;height:22px;border-radius:50%;background:#fff;border:0}
.seg{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
.seg button{display:flex;flex-direction:column;align-items:center;gap:2px;padding:8px 4px;border-radius:10px;border:1px solid rgba(255,255,255,.1);background:rgba(255,255,255,.04);font-size:12px;font-weight:600}
.seg button small{font-weight:400;color:var(--mut);font-size:10px}
.seg button.on{background:color-mix(in srgb,var(--pc) 22%,transparent);border-color:var(--pc)}
.fdrow{margin-top:8px}
.slw{flex:1;position:relative;padding-bottom:14px;display:flex}
.ticks{position:absolute;left:11px;right:11px;bottom:0;height:12px}
.ticks span{position:absolute;transform:translateX(-50%);font-size:9.5px;color:var(--mut)}
.lbl b.cname{font-size:13px;color:var(--txt);letter-spacing:0;text-transform:none;font-weight:600}
.narrow .banner>div{flex-basis:calc(100% - 40px)}.narrow .banner .btn{width:100%;justify-content:center}
/* tools */
.tools{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:12px 18px 16px}
.tile{border-radius:14px;background:rgba(255,255,255,.035);border:1px solid rgba(255,255,255,.07);padding:12px 14px}
.stats{display:flex;gap:18px;margin-bottom:8px}.stats div{display:flex;flex-direction:column}.stats b{font-size:18px;font-weight:600}.stats span{font-size:11px;color:var(--mut)}
.trow{display:flex;align-items:center;gap:8px;margin-top:8px;font-size:13px}.trow>span:first-child{min-width:92px;color:var(--mut)}
.trow.dis{opacity:.45}.trow b.fv{min-width:38px;text-align:right;font-variant-numeric:tabular-nums}
.moonrow{display:flex;align-items:center;gap:14px}.moonrow div{display:flex;flex-direction:column;gap:2px}.moonrow span{font-size:12px;color:var(--mut)}.moonrow span b{color:var(--txt)}
svg.moon{filter:drop-shadow(0 0 10px rgba(241,236,216,.35));flex:none}
.sw-row{cursor:pointer}
/* banners / bar */
.banner{display:flex;align-items:center;gap:12px;margin:10px 18px 0;padding:10px 12px;border-radius:12px;font-size:13px;line-height:1.4}
.banner>div{flex:1}.banner ha-icon{--mdc-icon-size:22px;flex:none}
.banner.warn{background:rgba(255,180,60,.09);border:1px solid rgba(255,180,60,.3)}.banner.warn ha-icon{color:#ffc35c}
.banner.bad{background:rgba(255,90,90,.08);border:1px solid rgba(255,90,90,.3)}
.banner.info{background:rgba(110,150,255,.08);border:1px solid rgba(110,150,255,.3)}
.foot{display:flex;align-items:center;gap:6px;padding:0 18px 14px;font-size:12px}
.toast{display:flex;align-items:center;gap:8px;margin:0 18px 12px;padding:9px 12px;border-radius:12px;background:rgba(80,220,150,.1);border:1px solid rgba(80,220,150,.3);color:#8ff0bf;font-size:13px}
.bar{position:sticky;bottom:0;display:flex;align-items:center;gap:8px;padding:10px 14px 10px 18px;background:rgba(14,19,46,.94);backdrop-filter:blur(10px);border-top:1px solid rgba(120,140,255,.2);animation:up .2s ease-out}
@keyframes up{from{transform:translateY(100%)}to{transform:none}}
.bar-txt{flex:1;font-size:13px;display:flex;align-items:center;gap:8px;min-width:0}.bar.has-err .bar-txt{color:#ff9a9a}
.spin{width:14px;height:14px;border-radius:50%;border:2px solid rgba(255,255,255,.25);border-top-color:#fff;animation:sp 0.8s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
/* narrow */
.narrow .hero{padding:14px 14px 4px}
.narrow .hero-main{flex-direction:column;align-items:stretch;gap:8px}
.narrow .lamps{justify-content:space-around}
.narrow .now-lvl{font-size:44px}
.narrow .strip{padding:10px 14px 4px}
.narrow .editor{margin:10px 12px 4px;padding:12px}
.narrow .ed-grid{grid-template-columns:1fr;gap:14px}
.narrow .tools{grid-template-columns:1fr;padding:12px 12px 14px}
.narrow .banner{margin:10px 12px 0;flex-wrap:wrap}
.narrow .bar{padding:10px 12px;flex-wrap:wrap}.narrow .bar .btn.ghost span{display:none}
.narrow .tin{font-size:17px}
.narrow .swatch span{width:26px;height:26px}.narrow .swatch em{font-size:9px}
.narrow .sws{grid-template-columns:repeat(7,minmax(0,1fr))}.narrow .sws.blues{grid-template-columns:repeat(9,minmax(0,1fr))}
.narrow .sws.blues em{display:none}.narrow .sws.blues .swatch.on em{display:block}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
`;

if (!customElements.get('ap700-schedule-card')) customElements.define('ap700-schedule-card', Ap700ScheduleCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === 'ap700-schedule-card')) {
  window.customCards.push({ type: 'ap700-schedule-card', name: 'AP700 schedule', description: 'See and edit the Kessil AP700 light day (kessil_ap700 schedule).', preview: false });
}
console.info(`%c AP700-SCHEDULE-CARD %c ${ASC_VERSION} `, 'background:#3d5cff;color:#fff;border-radius:3px 0 0 3px', 'background:#222;color:#fff;border-radius:0 3px 3px 0');
