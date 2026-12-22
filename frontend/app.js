'use strict';

// Copy text. Phones only allow the modern clipboard on https pages, so on the plain http address
// fall back to the older way (a hidden text box), which works there too.
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try { await navigator.clipboard.writeText(text); return true; } catch { /* try the old way */ }
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px';
  (document.querySelector('dialog[open]') || document.body).append(ta);
  ta.focus();
  ta.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  ta.remove();
  return ok;
}
// Tabi: shared trip planner. Vanilla JS, no build step, built with h() (no innerHTML).

// ---------- Helpers ----------

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) el.append(kid);
  return el;
}
function fill(el, ...kids) { el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false)); return el; }

class ApiError extends Error {}
class OfflineError extends ApiError {}
async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (opts.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
  let res;
  try { res = await fetch(path, init); } catch { throw new OfflineError('You\'re offline, so this can\'t be changed right now.'); }
  if (res.status === 401) { location.href = '/login'; throw new ApiError('Please log in'); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (res.status === 503 && data && data.offline) throw new OfflineError('You\'re offline, so this can\'t be changed right now.');
  if (!res.ok) throw new ApiError((data && data.error) || `Something went wrong (${res.status})`);
  return data;
}

let toastTimer;
function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), 2800);
}
async function run(fn, done) {
  try { const r = await fn(); if (done) toast(done); return r ?? true; } catch (e) { toast(e.message); return undefined; }
}

const sheet = document.getElementById('sheet');
let sheetOnClose = null;
function openSheet(title, ...content) {
  document.getElementById('sheet-title').textContent = title;
  fill(document.getElementById('sheet-body'), content);
  if (!sheet.open) sheet.showModal();
  sheet.querySelector('.sheet-body').scrollTop = 0;
}
function closeSheet() { if (sheet.open) sheet.close(); }
sheet.addEventListener('close', () => { const f = sheetOnClose; sheetOnClose = null; if (f) f(); });
document.getElementById('sheet-close').addEventListener('click', closeSheet);
sheet.addEventListener('click', (e) => { if (e.target === sheet) closeSheet(); });

function field(label, input) {
  const id = `f-${Math.random().toString(36).slice(2, 8)}`;
  input.id = id;
  return h('div', { class: 'field' }, h('label', { for: id }, label), input);
}
function select(options, value) {
  const el = h('select', {}, options.map((o) => (Array.isArray(o) ? h('option', { value: o[0] }, o[1]) : h('option', { value: o }, o))));
  if (value != null) el.value = String(value);
  return el;
}
function input(type, value, extra = {}) { return h('input', { type, value: value ?? '', ...extra }); }
function check(label, on) {
  const box = h('input', { type: 'checkbox' }); box.checked = !!on;
  return { box, el: h('label', { class: 'check' }, box, label) };
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const d12 = (iso) => new Date(`${iso.slice(0, 10)}T12:00:00`);
function niceDate(iso, withDay = true) {
  const d = d12(iso);
  return `${withDay ? `${DAYS[d.getDay()]} ` : ''}${d.getDate()} ${MONTHS[d.getMonth()]}${d.getFullYear() !== new Date().getFullYear() ? ` ${d.getFullYear()}` : ''}`;
}
function todayISO() { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
function money(v, cur) {
  if (v == null) return '—';
  const sym = (state.settings.symbols || {})[cur] || `${cur} `;
  // Whole amounts stay whole (¥266); anything with pence shows them (£15.90, ¥146.30).
  const pence = Math.abs(Math.round(v * 100)) % 100 !== 0;
  const n = Math.abs(v).toLocaleString('en-GB', { minimumFractionDigits: pence ? 2 : 0, maximumFractionDigits: pence ? 2 : 0 });
  return `${v < 0 ? '−' : ''}${sym}${n}`;
}

const PLACE_ICONS = { sight: '🏯', food: '🍜', activity: '🧗', stay: '🏨', other: '📍' };
const BOOKING_ICONS = { flight: '✈️', train: '🚄', stay: '🏨', ticket: '🎟️', visa: '🛂', insurance: '🛡️', other: '📄' };
const CAT_NAMES = { travel: 'Travel', stay: 'Places to stay', food: 'Food', activities: 'Things to do', shopping: 'Shopping', other: 'Other' };

// ---------- State ----------

const state = { me: null, settings: {}, trips: [], tripId: null, trip: null, tab: 'plan', placeFilter: 'all', cityFilter: null };
const view = document.getElementById('view');
const tabbar = document.getElementById('tabbar');

function saveSpot() { try { localStorage.setItem('tabi:spot', JSON.stringify({ trip: state.tripId, tab: state.tab })); } catch { /* */ } }
function nameOf(uid) { const m = state.trip && state.trip.members.find((x) => x.id === +uid); return m ? (m.id === state.me.id ? 'You' : m.display_name) : 'Someone'; }

for (const b of tabbar.querySelectorAll('button')) b.addEventListener('click', () => { state.tab = b.dataset.tab; saveSpot(); render(); window.scrollTo(0, 0); });
document.getElementById('trips-btn').addEventListener('click', () => { state.tripId = null; state.trip = null; saveSpot(); render(); });

async function openTrip(id, tab) {
  state.tripId = id; state.tab = tab || state.tab || 'plan'; saveSpot();
  await loadTrip();
  render();
}
async function loadTrip() {
  if (!state.tripId) return;
  try { state.trip = await api(`/api/trips/${state.tripId}`); } catch (e) { toast(e.message); state.tripId = null; state.trip = null; }
}
async function reload() { await loadTrip(); render(); }

function render() {
  const inTrip = !!state.trip;
  tabbar.hidden = !inTrip;
  document.getElementById('wrap').style.paddingBottom = inTrip ? '' : '40px';
  document.getElementById('trips-btn').textContent = inTrip ? '‹ 旅 Tabi · All trips' : '旅 Tabi';
  document.getElementById('title').textContent = inTrip ? `${state.trip.emoji ? `${state.trip.emoji} ` : ''}${state.trip.name}` : 'Trips';
  for (const b of tabbar.querySelectorAll('button')) {
    if (b.dataset.tab === state.tab) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  }
  view.dataset.tab = inTrip ? state.tab : 'trips';  // big screens lay each tab out differently
  if (!inTrip) return renderTrips();
  return ({ plan: renderPlan, places: renderPlaces, bookings: renderBookings, money: renderMoney }[state.tab] || renderPlan)();
}

// ---------- All trips ----------

async function renderTrips() {
  try { state.trips = await api('/api/trips'); } catch (e) { fill(view, h('p', { class: 'empty' }, e.message)); return; }
  if (state.trip) return;
  fill(view,
    state.trips.map((t) => h('button', { class: 'trip-card', onclick: () => openTrip(t.id, 'plan') },
      h('div', { class: 'row', style: 'gap:12px' }, t.emoji ? h('span', { class: 'em' }, t.emoji) : null, h('h2', {}, t.name)),
      h('div', { class: 'meta' },
        t.start_date ? h('span', {}, `${niceDate(t.start_date, false)} – ${niceDate(t.end_date, false)}`) : h('span', {}, 'No dates yet'),
        t.days_to_go > 0 ? h('span', {}, `${t.days_to_go} days to go`) : t.days_to_go != null && t.days_to_go > -t.nights - 1 ? h('span', {}, 'Happening now') : null,
        h('span', {}, t.shared ? `With ${t.members.filter((m) => m.id !== state.me.id).map((m) => m.display_name).join(', ')}` : 'Just you'),
        h('span', {}, `${t.counts.places} places · ${t.counts.bookings} bookings`)))),
    !state.trips.length ? h('p', { class: 'empty' }, 'No trips yet.') : null,
    h('button', { class: 'secondary', onclick: () => tripSheet(null) }, '+ New trip'));
}

function tripSheet(t) {
  const cur = state.settings.currencies || ['GBP'];
  const name = input('text', t ? t.name : '', { maxlength: 60, placeholder: 'e.g. China' });
  const emoji = input('text', t ? t.emoji : '', { maxlength: 8, placeholder: '🇨🇳' });
  const start = input('date', t ? t.start_date : '');
  const end = input('date', t ? t.end_date : '');
  const home = select(cur, t ? t.home_currency : 'GBP');
  const local = select(cur, t ? t.local_currency : 'GBP');
  const rate = input('number', t ? t.fx_manual : '', { step: 'any', inputmode: 'decimal', placeholder: 'Leave empty for today\'s rate' });
  const notes = h('textarea', {}, t ? t.notes || '' : '');
  const budget = input('number', t ? t.daily_budget : '', { step: 'any', inputmode: 'decimal', min: 0, placeholder: 'Leave empty for none' });
  const sav = check('Show my savings goal from Yotei (only you see it)', t ? t.link_savings : false);
  openSheet(t ? 'Trip details' : 'New trip',
    h('div', { class: 'grid2' }, field('Name', name), field('Flag or emoji', emoji)),
    h('div', { class: 'grid2' }, field('From', start), field('To', end)),
    h('div', { class: 'grid2' }, field('Your money', home), field('Money there', local)),
    field('Exchange rate: 1 of your money = ? of theirs', rate),
    field('Daily spending budget each, in the money there', budget),
    field('Notes', notes),
    state.me.is_admin ? sav.el : null,
    h('button', { class: 'primary', onclick: async () => {
      const payload = { name: name.value, emoji: emoji.value, start_date: start.value, end_date: end.value, home_currency: home.value,
        local_currency: local.value, fx_manual: rate.value, daily_budget: budget.value || null, notes: notes.value, ...(state.me.is_admin ? { link_savings: sav.box.checked } : {}) };
      const r = await run(() => api(t ? `/api/trips/${t.id}` : '/api/trips', { method: t ? 'PUT' : 'POST', body: payload }), 'Saved.');
      if (!r) return;
      closeSheet();
      if (t) reload(); else openTrip(r.id, 'plan');
    } }, t ? 'Save' : 'Make trip'),
    t && (t.created_by === state.me.id || state.me.is_admin) ? h('button', { class: 'danger', onclick: async () => {
      if (!confirm(`Delete "${t.name}" and everything in it, for everyone on it?`)) return;
      if (await run(() => api(`/api/trips/${t.id}`, { method: 'DELETE' }), 'Trip deleted.')) { closeSheet(); state.tripId = null; state.trip = null; saveSpot(); render(); }
    } }, 'Delete trip') : null);
}

// ---------- Map ----------

const CITY_COLOURS = ['#0F766E', '#C2410C', '#7C3AED', '#BE185D', '#B45309', '#1D4ED8', '#15803D', '#9F1239'];
function cityColour(city) {
  const cities = [...new Set(state.trip.days.map((d) => d.city).filter(Boolean)), ...new Set(state.trip.places.map((p) => p.city).filter(Boolean))];
  const i = [...new Set(cities)].indexOf(city);
  return i < 0 ? '#6B7280' : CITY_COLOURS[i % CITY_COLOURS.length];
}
function mapOf(places, tall = false) {
  const box = h('div', { class: `map${tall ? ' tall' : ''}`, role: 'region', 'aria-label': 'Map of places' });
  const pins = places.filter((p) => p.lat != null && p.lon != null);
  if (!window.L || !pins.length) {
    fill(box, h('p', { class: 'hint', style: 'padding:16px;text-align:center' },
      !window.L ? 'The map needs signal to load.' : 'Places with a pin show up here. Add one with "Find on map".'));
    return box;
  }
  setTimeout(() => {
    const map = L.map(box, { scrollWheelZoom: false, attributionControl: true });
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '© OpenStreetMap' }).addTo(map);
    const pts = [];
    for (const p of pins) {
      const c = cityColour(p.city);
      const m = L.circleMarker([p.lat, p.lon], { radius: p.must ? 9 : 7, color: '#fff', weight: 2, fillColor: c, fillOpacity: p.done ? 0.45 : 0.95 }).addTo(map);
      const pop = h('div', {}, h('b', {}, p.name), h('div', {}, [p.city, p.date ? niceDate(p.date) : null].filter(Boolean).join(' · ')));
      m.bindPopup(pop);
      pts.push([p.lat, p.lon]);
    }
    if (pts.length === 1) map.setView(pts[0], 12); else map.fitBounds(pts, { padding: [24, 24] });
  }, 0);
  return box;
}

// ---------- Plan ----------

async function renderPlan() {
  const t = state.trip;
  const parts = [];
  if (t.days_to_go != null) {
    const going = t.days_to_go <= 0 && t.days_to_go > -t.nights - 1;
    parts.push(h('div', { class: 'countdown' },
      h('div', {}, h('div', { class: 'big' }, going ? `Day ${1 - t.days_to_go}` : t.days_to_go > 0 ? String(t.days_to_go) : '✓'),
        h('div', { class: 'k' }, going ? `of ${t.nights + 1}` : t.days_to_go > 0 ? `day${t.days_to_go === 1 ? '' : 's'} to go` : 'Trip done')),
      h('div', { style: 'text-align:right' }, h('div', { style: 'font-weight:800' }, `${niceDate(t.start_date)} – ${niceDate(t.end_date)}`),
        h('div', { class: 'k' }, `${t.nights + 1} days · ${t.shared ? `with ${t.members.filter((m) => m.id !== state.me.id).map((m) => m.display_name).join(', ')}` : 'just you'}`))));
  } else {
    parts.push(h('div', { class: 'card' }, h('p', { class: 'hint' }, 'No dates yet. Add them in the trip details to get a day-by-day plan.'),
      h('button', { class: 'secondary', style: 'margin-top:8px', onclick: () => tripSheet(t) }, 'Add dates')));
  }
  if (t.notes) parts.push(h('p', { class: 'hint', style: 'margin:10px 2px' }, t.notes));
  if (t.link_savings) parts.push(savingsCard());
  parts.push(h('div', { class: 'section-title' }, 'Map'), mapOf(t.places));

  if (t.days.length) {
    parts.push(h('div', { class: 'row between', style: 'margin:22px 2px 0' }, h('div', { class: 'section-title', style: 'margin:0' }, 'Day by day'),
      h('div', { class: 'row' }, h('button', { class: 'link', onclick: () => diarySheet() }, 'Diary'), h('button', { class: 'link', onclick: () => citySheet() }, 'Set cities'))));
    const byDay = (iso) => [
      ...t.bookings.filter((b) => b.starts && b.starts.slice(0, 10) === iso).map((b) => ({ time: b.starts.slice(11, 16), text: `${BOOKING_ICONS[b.kind]} ${b.title}` })),
      ...t.places.filter((p) => p.date === iso).map((p) => ({ time: p.time || '', text: `${PLACE_ICONS[p.kind]} ${p.name}${p.done ? ' ✓' : ''}` })),
    ].sort((a, b) => (a.time || '99').localeCompare(b.time || '99'));
    let lastCity = undefined;
    const today = todayISO();
    for (const d of t.days) {
      if (d.city !== lastCity) { parts.push(h('div', { class: 'city-run', style: d.city ? `color:${cityColour(d.city)}` : null }, d.city || 'Somewhere')); lastCity = d.city; }
      const lines = byDay(d.date);
      parts.push(h('button', { class: `day${d.date === today ? ' today' : ''}`, onclick: () => daySheet(d) },
        h('div', { class: 'when' }, h('b', {}, niceDate(d.date)), d.city ? h('span', { class: 'city', style: `color:${cityColour(d.city)}` }, d.city) : null,
          h('span', { class: 'wx', 'data-wx': d.date })),
        lines.length ? lines.map((l) => h('div', { class: 'line' }, h('time', {}, l.time), h('span', {}, l.text))) : h('div', { class: 'empty-day' }, 'Nothing planned yet'),
        d.notes ? h('div', { class: 'hint' }, d.notes) : null));
    }
  }
  fill(view, parts);
  drawWeather(t);
}

// Forecasts for the next two weeks of the trip, kept for an hour so flicking between tabs doesn't refetch.
async function drawWeather(t) {
  const today = todayISO(), soon = new Date(Date.now() + 16 * 864e5).toISOString().slice(0, 10);
  if (!t.days.some((d) => d.city && d.date >= today && d.date <= soon)) return;
  const kept = state.weather && state.weather.trip === t.id && Date.now() - state.weather.at < 3600e3 ? state.weather.days : null;
  let days = kept;
  if (!days) {
    try { days = await api(`/api/trips/${t.id}/weather`); } catch { return; }
    state.weather = { trip: t.id, at: Date.now(), days };
  }
  for (const el of view.querySelectorAll('[data-wx]')) {
    const w = days[el.dataset.wx];
    if (!w) continue;
    el.textContent = `${w.icon} ${w.max}°/${w.min}°${w.rain >= 30 ? ` · ${w.rain}% rain` : ''}`;
    el.title = `${w.words} in ${w.city}`;
  }
}

function savingsCard() {
  const box = h('div', { class: 'card savings', style: 'margin-top:10px' }, h('p', { class: 'hint' }, 'Checking your savings in Yotei…'));
  api('/api/savings').then((s) => {
    const pct = s.target ? Math.min(100, Math.round((100 * s.saved) / s.target)) : 0;
    const bar = h('div', { class: 'bar' }, h('span', { style: `width:${pct}%` }));
    fill(box, h('div', { class: 'row between' }, h('b', {}, s.name || 'Savings goal'), h('span', { class: 'small muted' }, 'from Yotei · only you see this')),
      h('div', { style: 'font-size:22px;font-weight:800;margin-top:4px' }, `${money(s.saved, 'GBP')}${s.target ? ` of ${money(s.target, 'GBP')}` : ''}`),
      s.target ? bar : null,
      s.target ? h('p', { class: 'hint', style: 'margin-top:6px' }, s.left > 0 ? `${money(s.left, 'GBP')} to go.` : 'Goal reached 🎉') : h('p', { class: 'hint' }, 'Set a target in Yotei › Settings › Savings.'),
      state.trip.money.my_share ? h('p', { class: 'hint' }, `Your share of this trip's costs so far: ${money(state.trip.money.my_share, state.trip.home_currency)}.`) : null);
  }).catch((e) => fill(box, h('p', { class: 'hint' }, e.message)));
  return box;
}

function daySheet(d) {
  const t = state.trip;
  const cities = [...new Set(t.days.map((x) => x.city).filter(Boolean))];
  const city = input('text', d.city, { maxlength: 60, list: 'cities' });
  const notes = h('textarea', { placeholder: 'Plans, train times, where to eat…' }, d.notes || '');
  const planned = t.places.filter((p) => p.date === d.date);
  const unplanned = t.places.filter((p) => !p.date && !p.done && (!d.city || !p.city || p.city === d.city));
  openSheet(niceDate(d.date),
    h('datalist', { id: 'cities' }, cities.map((c) => h('option', { value: c }))),
    field('City', city), field('Notes', notes),
    h('button', { class: 'primary', onclick: async () => {
      if (await run(() => api(`/api/trips/${t.id}/days/${d.date}`, { method: 'PUT', body: { city: city.value, notes: notes.value } }), 'Saved.')) { closeSheet(); reload(); }
    } }, 'Save day'),
    h('div', { class: 'section-title' }, 'Planned for this day'),
    planned.length ? planned.map((p) => h('div', { class: 'row between', style: 'padding:6px 0' }, h('span', {}, `${p.time ? `${p.time} · ` : ''}${p.name}`),
      h('button', { class: 'link', onclick: async () => { if (await run(() => api(`/api/places/${p.id}`, { method: 'PUT', body: { date: null, time: null } }))) { await loadTrip(); daySheet(state.trip.days.find((x) => x.date === d.date)); } } }, 'Remove'))) : h('p', { class: 'hint' }, 'Nothing yet.'),
    unplanned.length ? [h('div', { class: 'section-title' }, d.city ? `Not planned yet in ${d.city}` : 'Not planned yet'),
      unplanned.slice(0, 12).map((p) => h('button', { class: 'secondary', style: 'margin-bottom:6px;text-align:left;justify-content:flex-start', onclick: async () => {
        if (await run(() => api(`/api/places/${p.id}`, { method: 'PUT', body: { date: d.date } }), `${p.name} added.`)) { await loadTrip(); daySheet(state.trip.days.find((x) => x.date === d.date)); render(); }
      } }, `+ ${PLACE_ICONS[p.kind]} ${p.name}${p.must ? ' ★' : ''}`))] : null,
    h('button', { class: 'link', onclick: () => placeSheet(null, { date: d.date, city: d.city }) }, '+ New place for this day'),
    diaryBox(d.date));
  sheetOnClose = () => render();
}

// ---------- Diary ----------

function photoGrid(photos, mine, after) {
  return photos.length ? h('div', { class: 'photo-grid' }, photos.map((p) => h('div', { class: 'ph' },
    h('a', { href: `/api/diary-photos/${p.id}`, target: '_blank', rel: 'noopener' }, h('img', { src: `/api/diary-photos/${p.id}`, alt: 'Diary photo', loading: 'lazy' })),
    mine ? h('button', { class: 'ph-x', 'aria-label': 'Remove photo', onclick: async () => {
      if (!confirm('Remove this photo?')) return;
      if (await run(() => api(`/api/diary-photos/${p.id}`, { method: 'DELETE' }), 'Removed.')) after();
    } }, '✕') : null))) : null;
}

// In a day's sheet: your own entry to write, with photos, and what the others wrote that day.
function diaryBox(day) {
  const t = state.trip, box = h('div', { class: 'stack' }, h('div', { class: 'section-title' }, 'Diary'), h('p', { class: 'hint' }, 'Loading…'));
  const draw = async () => {
    let all;
    try { all = await api(`/api/trips/${t.id}/diary`); } catch (e) { fill(box, h('div', { class: 'section-title' }, 'Diary'), h('p', { class: 'hint' }, e.message)); return; }
    const mine = all.find((x) => x.date === day && x.mine), others = all.filter((x) => x.date === day && !x.mine);
    const txt = h('textarea', { placeholder: 'What happened today? Food, views, funny moments…', rows: 4 }, (mine && mine.text) || '');
    const pics = h('input', { type: 'file', accept: 'image/*', multiple: true, hidden: true });
    pics.addEventListener('change', async () => {
      if (!pics.files.length) return;
      const form = new FormData(); for (const f of pics.files) form.append('photo', f);
      toast('Adding photos…');
      const r = await fetch(`/api/trips/${t.id}/diary/${day}/photos`, { method: 'POST', body: form, credentials: 'same-origin' }).catch(() => null);
      toast(r && r.ok ? 'Photos added.' : 'The photos didn\'t upload.'); draw();
    });
    fill(box, h('div', { class: 'section-title' }, t.shared ? 'Your diary' : 'Diary'), txt,
      photoGrid(mine ? mine.photos : [], true, draw),
      h('div', { class: 'btn-row' },
        h('button', { class: 'secondary', onclick: async () => { if (await run(() => api(`/api/trips/${t.id}/diary/${day}`, { method: 'PUT', body: { text: txt.value } }), 'Diary saved.')) draw(); } }, 'Save diary'),
        h('button', { class: 'secondary', onclick: () => pics.click() }, '📷 Add photos')), pics,
      others.map((o) => h('div', { class: 'card diary-entry' }, h('b', {}, o.user_name), o.text ? h('p', {}, o.text) : null, photoGrid(o.photos, false, draw))));
  };
  draw();
  return box;
}

// The whole diary, day by day, from everyone on the trip.
async function diarySheet() {
  const t = state.trip;
  openSheet('Trip diary', h('p', { class: 'hint' }, 'Loading…'));
  let all;
  try { all = await api(`/api/trips/${t.id}/diary`); } catch (e) { openSheet('Trip diary', h('p', { class: 'hint' }, e.message)); return; }
  all = all.filter((e) => e.text || e.photos.length);
  const days = [...new Set(all.map((e) => e.date))];
  openSheet('Trip diary',
    days.length ? days.map((d) => [h('div', { class: 'section-title' }, niceDate(d)),
      all.filter((e) => e.date === d).map((e) => h('div', { class: 'card diary-entry' }, t.shared ? h('b', {}, e.mine ? 'You' : e.user_name) : null,
        e.text ? h('p', {}, e.text) : null, photoGrid(e.photos, false, diarySheet)))])
      : h('p', { class: 'hint' }, 'Nothing yet. Tap a day in the plan and write a few lines about it, with photos.'));
}

function citySheet() {
  const t = state.trip;
  const from = input('date', t.start_date, { min: t.start_date, max: t.end_date });
  const to = input('date', t.start_date, { min: t.start_date, max: t.end_date });
  const city = input('text', '', { maxlength: 60, placeholder: 'e.g. Beijing' });
  openSheet('Set cities', h('p', { class: 'hint' }, 'Say where you\'ll be for a run of days, e.g. Beijing from the 10th to the 14th.'),
    h('div', { class: 'grid2' }, field('From', from), field('To', to)), field('City', city),
    h('button', { class: 'primary', onclick: async () => {
      if (await run(() => api(`/api/trips/${t.id}/cities`, { method: 'POST', body: { from: from.value, to: to.value, city: city.value } }), 'Saved.')) { closeSheet(); reload(); }
    } }, 'Save'));
}

// ---------- Places ----------

function renderPlaces() {
  const t = state.trip;
  const cities = [...new Set(t.places.map((p) => p.city).filter(Boolean))];
  const f = state.placeFilter, c = state.cityFilter;
  const shown = t.places.filter((p) => (f === 'all' || (f === 'must' && p.must) || (f === 'unplanned' && !p.date && !p.done) || (f === 'done' && p.done))
    && (!c || p.city === c));
  const chip = (k, l, on, fn) => h('button', { class: 'chip', 'aria-pressed': String(on), onclick: fn }, l);
  const others = t.members.filter((m) => m.id !== state.me.id);
  fill(view,
    h('div', { class: 'chips' }, [['all', 'All'], ['must', '★ Must-dos'], ['unplanned', 'Not planned'], ['done', 'Done']]
      .map(([k, l]) => chip(k, l, f === k, () => { state.placeFilter = k; renderPlaces(); }))),
    cities.length > 1 ? h('div', { class: 'chips' }, chip(null, 'Every city', !c, () => { state.cityFilter = null; renderPlaces(); }),
      cities.map((x) => chip(x, x, c === x, () => { state.cityFilter = x; renderPlaces(); }))) : null,
    mapOf(shown),
    h('div', { class: 'btn-row', style: 'margin:12px 0' }, h('button', { class: 'primary', onclick: () => placeSheet(null, c ? { city: c } : {}) }, '+ Add a place'),
      h('button', { class: 'secondary', onclick: () => phrasesSheet() }, '🗣️ Phrase cards')),
    shown.map((p) => {
      const voteBtn = h('button', { class: 'vote', 'aria-pressed': String(p.voted), 'aria-label': p.voted ? 'Take back your vote' : 'Vote for this',
        title: p.voters.map(nameOf).join(', ') || 'No votes yet',
        onclick: async () => { if (await run(() => api(`/api/places/${p.id}/vote`, { method: p.voted ? 'DELETE' : 'PUT' }))) reload(); } },
      `${p.voted ? '♥' : '♡'} ${p.votes || ''}`.trim());
      return h('div', { class: `place${p.done ? ' done' : ''}` },
        h('span', { class: 'k', 'aria-hidden': 'true' }, PLACE_ICONS[p.kind]),
        h('div', { class: 'txt' },
          h('button', { class: 'name', onclick: () => placeSheet(p) }, `${p.must ? '★ ' : ''}${p.name}`),
          h('div', { class: 'sub' }, [p.city, p.date ? `${niceDate(p.date)}${p.time ? ` ${p.time}` : ''}` : 'Not planned yet',
            p.cost ? money(p.cost, t.local_currency) : null].filter(Boolean).join(' · ')),
          p.notes ? h('div', { class: 'sub' }, p.notes) : null,
          others.length && p.votes ? h('div', { class: 'sub' }, `♥ ${p.voters.map(nameOf).join(', ')}`) : null,
          p.link ? h('a', { href: p.link, target: '_blank', rel: 'noopener', class: 'sub', style: 'color:var(--accent-text)' }, 'Link') : null,
          p.local_name || p.local_address ? h('button', { class: 'link', style: 'padding:0;min-height:0;font-size:13px', onclick: () => showCard(p.local_name || p.name, p.local_address, p.name) }, '🚕 Show to driver') : null),
        h('div', { class: 'side' }, others.length ? voteBtn : null,
          h('button', { class: 'tick-sm', 'aria-pressed': String(!!p.done), 'aria-label': p.done ? 'Not done after all' : 'Mark as done',
            onclick: async () => { if (await run(() => api(`/api/places/${p.id}`, { method: 'PUT', body: { done: !p.done } }))) reload(); } }, '✓')));
    }),
    !shown.length ? h('p', { class: 'empty' }, f === 'all' ? 'No places yet.' : 'Nothing here.') : null);
}

function placeSheet(p, preset = {}) {
  const t = state.trip;
  const v = p || preset;
  const name = input('text', v.name, { maxlength: 80 });
  const city = input('text', v.city, { maxlength: 60, list: 'pcities' });
  const kind = select([['sight', '🏯 Sight'], ['activity', '🧗 Activity'], ['food', '🍜 Food'], ['stay', '🏨 Place to stay'], ['other', '📍 Other']], v.kind || 'sight');
  const must = check('★ Must-do', v.must);
  const day = select([['', 'Not planned yet'], ...t.days.map((d) => [d.date, `${niceDate(d.date)}${d.city ? ` · ${d.city}` : ''}`])], v.date || '');
  const time = input('time', v.time);
  const cost = input('number', v.cost, { inputmode: 'decimal', step: 'any', placeholder: `Each, in ${t.local_currency}` });
  const link = input('url', v.link, { placeholder: 'https://…' });
  const notes = h('textarea', { placeholder: 'Opening times, how to get there, tickets…' }, v.notes || '');
  const lname = input('text', v.local_name, { maxlength: 120, placeholder: 'e.g. 天坛', lang: 'zh' });
  const laddr = h('textarea', { maxlength: 300, placeholder: 'The address in the local language, for taxis', rows: 2 }, v.local_address || '');
  let pin = v.lat != null ? { lat: v.lat, lon: v.lon } : null;
  const pinBox = h('div');
  const q = input('search', '', { placeholder: 'Search the map, e.g. Temple of Heaven Beijing', class: 'search' });
  const results = h('div', { class: 'search-results' });
  const drawPin = () => fill(pinBox, pin ? h('div', { class: 'pin-set' }, `📍 Pinned on the map (${pin.lat.toFixed(4)}, ${pin.lon.toFixed(4)}) `,
    h('button', { class: 'link', style: 'padding:0;min-height:0', onclick: () => { pin = null; drawPin(); } }, 'Remove pin')) : null);
  drawPin();
  const search = async () => {
    const term = q.value.trim() || [name.value, city.value].filter(Boolean).join(' ');
    if (!term) return;
    fill(results, h('p', { class: 'hint' }, 'Searching…'));
    try {
      const found = await api(`/api/geocode?q=${encodeURIComponent(term)}`);
      fill(results, found.length ? found.map((x) => h('button', { onclick: () => {
        pin = { lat: x.lat, lon: x.lon };
        if (!name.value) name.value = x.name;
        fill(results); drawPin();
      } }, h('b', {}, x.name), x.where)) : h('p', { class: 'hint' }, 'Nothing found. Try the English name plus the city.'));
    } catch (e) { fill(results, h('p', { class: 'hint' }, e.message)); }
  };
  q.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); search(); } });
  openSheet(p ? p.name : 'Add a place',
    h('datalist', { id: 'pcities' }, [...new Set([...t.days.map((d) => d.city), ...t.places.map((x) => x.city)].filter(Boolean))].map((c) => h('option', { value: c }))),
    field('Name', name), h('div', { class: 'grid2' }, field('City', city), field('Kind', kind)), must.el,
    h('div', { class: 'section-title' }, 'On the map'), pinBox, h('div', { class: 'copy-box' }, q, h('button', { class: 'secondary', onclick: search }, 'Find on map')), results,
    h('div', { class: 'section-title' }, 'When'), h('div', { class: 'grid2' }, field('Day', day), field('Time', time)),
    field('Rough cost', cost), field('Link', link), field('Notes', notes),
    h('div', { class: 'section-title' }, 'For taxi drivers'), h('p', { class: 'hint', style: 'margin-top:-6px' }, 'Paste the name and address in the local language and "Show to driver" shows them big on your screen.'),
    field('Name there', lname), field('Address there', laddr),
    h('button', { class: 'primary', onclick: async () => {
      const body = { local_name: lname.value, local_address: laddr.value, name: name.value, city: city.value, kind: kind.value, must: must.box.checked, date: day.value, time: time.value,
        cost: cost.value, link: link.value, notes: notes.value, lat: pin ? pin.lat : null, lon: pin ? pin.lon : null };
      if (await run(() => api(p ? `/api/places/${p.id}` : `/api/trips/${t.id}/places`, { method: p ? 'PUT' : 'POST', body }), 'Saved.')) { closeSheet(); reload(); }
    } }, p ? 'Save' : 'Add place'),
    p ? h('button', { class: 'danger', onclick: async () => {
      if (!confirm(`Delete ${p.name}?`)) return;
      if (await run(() => api(`/api/places/${p.id}`, { method: 'DELETE' }), 'Deleted.')) { closeSheet(); reload(); }
    } }, 'Delete place') : null);
}

// ---------- Phrase cards ----------

// Full screen, big text, so a driver or waiter can read it off your phone.
function showCard(local, extra, english) {
  const el = h('div', { class: 'show-card', role: 'dialog', 'aria-label': english || 'Phrase', tabindex: '-1' },
    h('div', { class: 'local' }, local), extra ? h('div', { class: 'extra' }, extra) : null,
    english ? h('div', { class: 'en' }, english) : null, h('div', { class: 'tap' }, 'Tap anywhere to close'));
  const close = () => { el.remove(); document.removeEventListener('keydown', esc); };
  const esc = (e) => { if (e.key === 'Escape') close(); };
  el.addEventListener('click', close); document.addEventListener('keydown', esc);
  (sheet.open ? sheet : document.body).append(el); el.focus();
}

function phrasesSheet() {
  const t = state.trip;
  const en = input('text', '', { maxlength: 200, placeholder: 'In English' });
  const loc = h('textarea', { maxlength: 400, rows: 2, placeholder: 'In the local language (paste from a translator)' });
  const again = async () => { await loadTrip(); phrasesSheet(); };
  openSheet('Phrase cards',
    h('p', { class: 'hint' }, 'Tap a card to show it big. They\'re saved on your phone too, so they work with no signal.'),
    t.phrases.length ? t.phrases.map((x) => h('div', { class: 'phrase' },
      h('button', { class: 'phrase-main', onclick: () => showCard(x.local, x.note, x.english) }, h('span', { class: 'local' }, x.local), h('span', { class: 'small muted' }, x.english)),
      h('button', { class: 'link', 'aria-label': `Delete ${x.english}`, onclick: async () => { if (await run(() => api(`/api/phrases/${x.id}`, { method: 'DELETE' }))) again(); } }, '✕')))
      : h('p', { class: 'hint' }, 'No phrases yet.'),
    h('button', { class: 'secondary', onclick: async () => { if (await run(() => api(`/api/trips/${t.id}/phrases/starter`, { method: 'POST' }), 'Added the basics.')) again(); } }, '+ Add the basics (hello, thank you, how much…)'),
    h('div', { class: 'section-title' }, 'Your own'), field('English', en), field('Local language', loc),
    h('button', { class: 'primary', onclick: async () => {
      if (await run(() => api(`/api/trips/${t.id}/phrases`, { method: 'POST', body: { english: en.value, local: loc.value } }), 'Added.')) again();
    } }, 'Add phrase'));
}

// ---------- Bookings and to-dos ----------

function when(b) {
  if (!b.starts) return 'No date yet';
  const s = `${niceDate(b.starts)} ${b.starts.slice(11, 16)}`;
  if (!b.ends) return s;
  return b.ends.slice(0, 10) === b.starts.slice(0, 10) ? `${s}–${b.ends.slice(11, 16)}` : `${s} → ${niceDate(b.ends)} ${b.ends.slice(11, 16)}`;
}

function renderBookings() {
  const t = state.trip;
  const booked = t.bookings.filter((b) => b.status === 'booked'), ideas = t.bookings.filter((b) => b.status === 'idea');
  const card = (b) => h('button', { class: `booking${b.status === 'idea' ? ' idea' : ''}`, onclick: () => bookingSheet(b) },
    h('span', { class: 'k', 'aria-hidden': 'true' }, BOOKING_ICONS[b.kind]),
    h('span', { class: 'txt' }, h('b', {}, b.title), h('span', { class: 'small muted' }, when(b)),
      b.place ? h('span', { class: 'small muted' }, b.place) : null,
      b.ref ? h('span', { class: 'ref' }, b.ref) : null));
  const todo = h('input', { class: 'search', type: 'text', placeholder: 'Add something to do, e.g. apply for visas', maxlength: 200, 'aria-label': 'New to-do' });
  const addTodo = async () => {
    if (!todo.value.trim()) return;
    if (await run(() => api(`/api/trips/${t.id}/todos`, { method: 'POST', body: { text: todo.value } }))) reload();
  };
  todo.addEventListener('keydown', (e) => { if (e.key === 'Enter') addTodo(); });
  const packBox = h('div', {});
  drawPacking(t, packBox);
  fill(view,
    h('button', { class: 'primary', onclick: () => bookingSheet(null) }, '+ Add a booking'),
    h('div', { class: 'section-title' }, 'Booked'),
    booked.length ? booked.map(card) : h('p', { class: 'hint' }, 'Nothing booked yet.'),
    ideas.length ? [h('div', { class: 'section-title' }, 'Still to book'), ideas.map(card)] : null,
    h('div', { class: 'section-title' }, `To do${t.todos_left ? ` (${t.todos_left} left)` : ''}`),
    h('div', { class: 'card' },
      t.todos.map((x) => h('div', { class: `todo${x.done ? ' done' : ''}` },
        h('button', { class: 'tick-sm', 'aria-pressed': String(!!x.done), 'aria-label': x.done ? 'Not done' : 'Done',
          onclick: async () => { if (await run(() => api(`/api/todos/${x.id}`, { method: 'PUT', body: { done: !x.done } }))) reload(); } }, '✓'),
        h('span', { class: 't' }, x.text, x.who || x.due ? h('span', { class: 'small muted' }, ` · ${[x.who ? nameOf(x.who) : null, x.due ? `by ${niceDate(x.due)}` : null].filter(Boolean).join(', ')}`) : null),
        h('button', { class: 'link', 'aria-label': `Change ${x.text}`, onclick: () => todoSheet(x) }, 'Edit'))),
      h('div', { class: 'copy-box', style: 'margin-top:8px' }, todo, h('button', { class: 'secondary', onclick: addTodo }, 'Add'))),
    h('div', { class: 'chips', style: 'margin-top:10px' }, h('span', { class: 'small muted' }, 'Ready-made lists:'),
      [['china', '🇨🇳 China'], ['japan', '🇯🇵 Japan working holiday'], ['packing', '🎒 Packing']].map(([k, l]) => h('button', { class: 'chip', onclick: async () => {
        const r = await run(() => api(`/api/trips/${t.id}/todos/template`, { method: 'POST', body: { name: k } }));
        if (r) { toast(r.added ? `Added ${r.added} to do${r.added === 1 ? '' : 's'}.` : 'You already have all of those.'); reload(); }
      } }, `+ ${l}`))),
    packBox,
    h('p', { class: 'hint', style: 'margin:14px 2px' }, 'Tip: open Tabi once with signal before you fly. It keeps a copy of the trip, so bookings and reference numbers still show with no signal.'));
}

// Your own packing list (Jack has his own). It fills itself in three weeks before the trip, with extras for the
// place and, once there's a forecast, the weather.
async function drawPacking(t, box, data) {
  const p = data || await api(`/api/trips/${t.id}/packing`).catch(() => null);
  if (!p) { fill(box, h('div', { class: 'section-title' }, 'Your packing'), h('p', { class: 'hint' }, 'Couldn\'t load your packing list. It needs a connection the first time.')); return; }
  const redraw = (d) => drawPacking(t, box, d);
  const add = h('input', { class: 'search', type: 'text', placeholder: 'Add something to pack', maxlength: 120, 'aria-label': 'Add something to pack' });
  const addIt = async () => { if (!add.value.trim()) return; const d = await run(() => api(`/api/trips/${t.id}/packing`, { method: 'POST', body: { text: add.value } })); if (d) redraw(d); };
  add.addEventListener('keydown', (e) => { if (e.key === 'Enter') addIt(); });
  const others = t.members && t.members.length > 1;
  const title = `Your packing${p.total ? ` (${p.packed} of ${p.total} packed)` : ''}`;
  const bar = p.total ? h('div', { class: 'pack-bar', role: 'img', 'aria-label': `${p.packed} of ${p.total} packed` }, h('span', { style: `width:${Math.round(100 * p.packed / p.total)}%` })) : null;
  fill(box,
    h('div', { class: 'section-title' }, title),
    h('div', { class: 'card' },
      bar,
      !p.total && p.fills_in != null ? h('p', { class: 'hint' }, `This fills itself in ${p.fills_in === 0 ? 'today' : `${p.fills_in} day${p.fills_in === 1 ? '' : 's'} from now`}, three weeks before you go, with the basics, things for where you're going and, nearer the time, the weather.`) : null,
      p.items.map((x) => h('div', { class: `todo${x.packed ? ' done' : ''}` },
        h('button', { class: 'tick-sm', 'aria-pressed': String(!!x.packed), 'aria-label': x.packed ? `Not packed: ${x.text}` : `Packed: ${x.text}`,
          onclick: async () => { const d = await run(() => api(`/api/packing/${x.id}`, { method: 'PUT', body: { packed: !x.packed } })); if (d) redraw(d); } }, '✓'),
        h('span', { class: 't' }, x.text, x.why === 'forecast' ? h('span', { class: 'small muted' }, ' · for the forecast') : null),
        h('button', { class: 'link', 'aria-label': `Remove ${x.text}`, onclick: async () => { const d = await run(() => api(`/api/packing/${x.id}`, { method: 'DELETE' })); if (d) redraw(d); } }, '✕'))),
      h('div', { class: 'copy-box', style: 'margin-top:8px' }, add, h('button', { class: 'secondary', onclick: addIt }, 'Add')),
      !p.filled ? h('button', { class: 'chip', style: 'margin-top:8px', onclick: async () => { const d = await run(() => api(`/api/trips/${t.id}/packing/fill`, { method: 'POST' })); if (d) { toast(`Added ${d.total} things to pack.`); redraw(d); } } }, '🎒 Fill it in now') : null),
    others ? h('p', { class: 'hint', style: 'margin:6px 2px 0' }, 'Only you see this list. Everyone on the trip has their own.') : null);
}

function bookingSheet(b) {
  const t = state.trip;
  const v = b || {};
  const kind = select(Object.entries(BOOKING_ICONS).map(([k, i]) => [k, `${i} ${{ flight: 'Flight', train: 'Train', stay: 'Place to stay', ticket: 'Tickets', visa: 'Visa', insurance: 'Insurance', other: 'Other' }[k]}`]), v.kind || 'flight');
  const title = input('text', v.title, { maxlength: 100, placeholder: 'e.g. Beijing → Xi\'an' });
  const status = select([['booked', 'Booked'], ['idea', 'Still to book']], v.status || 'booked');
  const starts = input('datetime-local', v.starts || (t.start_date ? `${t.start_date}T09:00` : ''));
  const ends = input('datetime-local', v.ends);
  const ref = input('text', v.ref, { maxlength: 60, placeholder: 'Confirmation or booking number' });
  const place = input('text', v.place, { maxlength: 200, placeholder: 'Address, station or terminal' });
  const notes = h('textarea', {}, v.notes || '');
  openSheet(b ? b.title : 'Add a booking',
    h('div', { class: 'grid2' }, field('Kind', kind), field('Status', status)), field('What', title),
    h('div', { class: 'grid2' }, field('Starts', starts), field('Ends', ends)), field('Reference', ref), field('Where', place), field('Notes', notes),
    b && b.ref ? h('button', { class: 'secondary', onclick: async () => { if (await copyText(b.ref)) toast('Reference copied.'); else toast(`Couldn't copy. It's ${b.ref}`); } }, `Copy reference ${b.ref}`) : null,
    h('button', { class: 'primary', onclick: async () => {
      const body = { kind: kind.value, title: title.value, status: status.value, starts: starts.value, ends: ends.value, ref: ref.value, place: place.value, notes: notes.value };
      if (await run(() => api(b ? `/api/bookings/${b.id}` : `/api/trips/${t.id}/bookings`, { method: b ? 'PUT' : 'POST', body }), 'Saved.')) { closeSheet(); reload(); }
    } }, b ? 'Save' : 'Add booking'),
    h('p', { class: 'hint' }, 'What it cost goes in Money, so it\'s split fairly.'),
    b ? h('button', { class: 'danger', onclick: async () => {
      if (!confirm(`Delete ${b.title}?`)) return;
      if (await run(() => api(`/api/bookings/${b.id}`, { method: 'DELETE' }), 'Deleted.')) { closeSheet(); reload(); }
    } }, 'Delete booking') : null);
}

function todoSheet(x) {
  const t = state.trip;
  const txt = input('text', x.text, { maxlength: 200 });
  const who = select([['', 'Anyone'], ...t.members.map((m) => [m.id, m.id === state.me.id ? 'Me' : m.display_name])], x.who || '');
  const due = input('date', x.due);
  openSheet('To do', field('What', txt), h('div', { class: 'grid2' }, field('Who', who), field('By', due)),
    h('button', { class: 'primary', onclick: async () => {
      if (await run(() => api(`/api/todos/${x.id}`, { method: 'PUT', body: { text: txt.value, who: who.value ? +who.value : null, due: due.value } }), 'Saved.')) { closeSheet(); reload(); }
    } }, 'Save'),
    h('button', { class: 'danger', onclick: async () => { if (await run(() => api(`/api/todos/${x.id}`, { method: 'DELETE' }))) { closeSheet(); reload(); } } }, 'Delete'));
}

// ---------- Money ----------

function oweText(from, to, amount, cur) {
  if (from === state.me.id) return `You owe ${nameOf(to)} ${money(amount, cur)}`;
  if (to === state.me.id) return `${nameOf(from)} owes you ${money(amount, cur)}`;
  return `${nameOf(from)} owes ${nameOf(to)} ${money(amount, cur)}`;
}

// When you're the only one on a trip, splitting and "who paid" have no one to pick: say so, and add people in one tap.
function addPeopleCard(t, after) {
  const box = h('div', { class: 'card stack' },
    h('b', {}, 'Splitting costs with someone?'),
    h('p', { class: 'hint' }, 'Add them to this trip first. Then every cost lets you pick who paid (them, you, or several of you) and who it\'s for.'));
  const chips = h('div', { class: 'row', style: 'flex-wrap:wrap;gap:6px' });
  box.append(chips, h('button', { class: 'secondary', onclick: () => { closeSheet(); openSettings('people'); } }, 'Invite someone new'));
  if (state.settings.is_admin) {
    api('/api/people').then((everyone) => {
      const notOn = everyone.filter((u) => !t.members.some((m) => m.id === u.id));
      fill(chips, notOn.length ? [h('span', { class: 'small muted' }, 'Already has a login:'),
        notOn.map((u) => h('button', { class: 'chip', onclick: async () => {
          if (await run(() => api(`/api/trips/${t.id}/members`, { method: 'POST', body: { user_id: u.id } }), `${u.display_name} is on ${t.name} now.`)) { await loadTrip(); after ? after() : render(); }
        } }, `+ ${u.display_name}`))] : null);
    }).catch(() => {});
  }
  return box;
}

function renderMoney() {
  const t = state.trip, m = t.money, home = t.home_currency, local = t.local_currency;
  const parts = [];
  if (local !== home) {
    const a = input('number', '', { inputmode: 'decimal', step: 'any', placeholder: home, 'aria-label': `Amount in ${home}` });
    const b = input('number', '', { inputmode: 'decimal', step: 'any', placeholder: local, 'aria-label': `Amount in ${local}` });
    a.addEventListener('input', () => { b.value = a.value && m.rate ? (+a.value * m.rate).toFixed(2) : ''; });
    b.addEventListener('input', () => { a.value = b.value && m.rate ? (+b.value / m.rate).toFixed(2) : ''; });
    parts.push(h('div', { class: 'card' },
      h('div', { class: 'small muted', style: 'margin-bottom:8px' }, m.rate ? `${money(1, home)} = ${money(m.rate, local)} (${m.rate_date === 'set by hand' ? 'your own rate' : `European Central Bank, ${m.rate_date}`})` : 'No exchange rate yet. Set one in the trip details.'),
      h('div', { class: 'convert' }, a, h('span', {}, '⇄'), b)));
  }
  if (!t.shared) parts.push(addPeopleCard(t));
  parts.push(budgetCard(t));
  parts.push(h('div', { class: 'section-title' }, 'So far'),
    h('div', { class: 'money-top' },
      h('div', { class: 'stat' }, h('div', { class: 'k' }, 'Trip total'), h('div', { class: 'v' }, money(m.total, home))),
      h('div', { class: 'stat' }, h('div', { class: 'k' }, 'Your share'), h('div', { class: 'v' }, money(m.my_share, home)))));
  if (t.shared) {
    parts.push(h('div', { class: 'section-title' }, 'Who owes who'));
    if (!m.settle.length) parts.push(h('div', { class: 'owe even' }, 'All square. 🎉'));
    for (const s of m.settle) {
      parts.push(h('div', { class: 'owe', style: 'margin-bottom:6px' },
        h('div', { class: 'row between' }, h('span', {}, oweText(s.from, s.to, s.amount, home)),
          h('button', { class: 'chip', onclick: () => paymentSheet(s) }, 'Mark as paid')),
        local !== home && m.rate ? h('div', { class: 'small muted', style: 'font-weight:600' }, `≈ ${money(s.amount * m.rate, local)}`) : null));
    }
    if (t.payments.length) {
      parts.push(h('div', { class: 'section-title' }, 'Paid back'), h('div', { class: 'card' }, t.payments.map((x) => h('div', { class: 'expense', style: 'cursor:default' },
        h('span', {}, h('b', {}, `${nameOf(x.from_user)} → ${nameOf(x.to_user)}`), h('div', { class: 'small muted' }, [x.date ? niceDate(x.date) : null, x.note].filter(Boolean).join(' · '))),
        h('span', { class: 'amt' }, money(x.amount, x.currency),
          h('button', { class: 'link', style: 'padding:0;min-height:0;font-size:12px', onclick: async () => {
            if (!confirm('Delete this payment?')) return;
            if (await run(() => api(`/api/settlements/${x.id}`, { method: 'DELETE' }), 'Deleted.')) reload();
          } }, 'Delete'))))));
    }
  }
  const cats = Object.entries(m.by_category);
  if (cats.length) {
    const max = Math.max(...cats.map((c) => c[1]));
    parts.push(h('div', { class: 'section-title' }, 'Where it goes'), h('div', { class: 'card' },
      cats.map(([k, v]) => h('div', { class: 'cat-bar' }, h('span', {}, CAT_NAMES[k] || k), h('span', { class: 'b' }, h('span', { style: `width:${Math.round((100 * v) / max)}%` })), h('b', {}, money(v, home))))));
  }
  parts.push(h('div', { class: 'btn-row', style: 'margin-top:14px' },
    h('button', { class: 'primary', onclick: () => expenseSheet(null) }, '+ Add a cost'),
    h('button', { class: 'secondary', onclick: () => expenseSheet(null, { receipt: true }) }, '📷 Receipt')),
    h('div', { class: 'section-title' }, 'Costs'),
    t.expenses.length ? h('div', { class: 'card' }, t.expenses.map(expenseRow))
      : h('p', { class: 'hint' }, 'No costs yet. Add flights, hotels, meals and anything you pay for each other.'),
    m.unconverted ? h('p', { class: 'hint' }, `${m.unconverted} cost${m.unconverted > 1 ? 's' : ''} couldn't be converted (no exchange rate), so ${m.unconverted > 1 ? 'they\'re' : 'it\'s'} left out of the totals.`) : null);
  fill(view, parts);
}

function budgetCard(t) {
  const b = t.money.budget;
  if (!b) return h('button', { class: 'link', style: 'margin-top:6px', onclick: () => tripSheet(t) }, '+ Set a daily spending budget');
  const cur = b.currency;
  const bar = (used, of) => { const pct = of > 0 ? Math.min(100, Math.round((100 * used) / of)) : 0; return h('div', { class: `bar${used > of ? ' over' : ''}` }, h('span', { style: `width:${pct}%` })); };
  return h('div', {}, h('div', { class: 'section-title' }, 'Budget'), h('div', { class: 'card budget' },
    b.left_today != null ? [
      h('div', { class: 'row between' }, h('b', {}, 'Today'), h('span', { class: 'small muted' }, `${money(b.daily, cur)} a day`)),
      h('div', { class: 'big-num' }, b.left_today >= 0 ? `${money(b.left_today, cur)} left` : `${money(-b.left_today, cur)} over`),
      bar(b.today, b.daily),
      h('p', { class: 'hint' }, `Your share of today's costs: ${money(b.today, cur)}.`)] : null,
    b.days ? [h('div', { class: 'row between', style: b.left_today != null ? 'margin-top:12px' : null }, h('b', {}, `Trip so far (${b.days} day${b.days === 1 ? '' : 's'})`),
      h('span', { class: 'small muted' }, `${money(b.spent, cur)} of ${money(b.allowed, cur)}`)), bar(b.spent, b.allowed),
      h('p', { class: 'hint' }, b.spent <= b.allowed ? `${money(b.allowed - b.spent, cur)} under budget.` : `${money(b.spent - b.allowed, cur)} over budget.`)]
      : h('p', { class: 'hint' }, `${money(b.daily, cur)} a day each${b.trip_total ? `, ${money(b.trip_total, cur)} for the whole trip` : ''}. It counts your share of costs once the trip starts.`),
    h('button', { class: 'link', style: 'padding:0;min-height:0;margin-top:6px', onclick: () => tripSheet(t) }, 'Change budget')));
}

function expenseRow(e) {
  const t = state.trip, home = t.home_currency;
  const payers = Object.keys(e.payers_map);
  const who = payers.length > 1 ? `${payers.map((u) => `${nameOf(u)} ${money(e.payers_map[u], e.currency)}`).join(', ')} paid` : `${nameOf(e.paid_by)} paid`;
  const how = !t.shared ? '' : e.items ? ' · split by item' : e.shares ? ' · split by amount' : e.split.length === t.members.length ? ' · split equally' : ` · for ${e.split.map(nameOf).join(', ')}`;
  return h('div', { class: 'cost' },
    h('button', { class: 'expense', onclick: () => expenseSheet(e) },
      h('span', {}, h('b', {}, `${e.has_receipt ? '🧾 ' : ''}${e.title}`), h('div', { class: 'small muted' }, `${who}${how}${e.date ? ` · ${niceDate(e.date)}` : ''}`)),
      h('span', { class: 'amt' }, money(e.amount, e.currency), e.currency !== home && e.home_amount != null ? h('small', {}, money(e.home_amount, home)) : null)),
    t.shared ? e.debts.map((d) => h('div', { class: `debt${d.paid_back ? ' done' : ''}` },
      h('span', {}, d.paid_back ? `${d.from === state.me.id ? 'You' : nameOf(d.from)} paid ${d.to === state.me.id ? 'you' : nameOf(d.to)} back ${money(d.amount, e.currency)}`
        : oweText(d.from, d.to, d.left, e.currency)),
      h('button', { class: 'tick-sm wide', 'aria-pressed': String(d.paid_back), onclick: async () => {
        const ok = d.paid_back
          ? await run(() => api(`/api/expenses/${e.id}/paid-back?from=${d.from}`, { method: 'DELETE' }))
          : await run(() => api(`/api/expenses/${e.id}/paid-back`, { method: 'POST', body: { from: d.from } }), 'Marked as paid back.');
        if (ok) reload();
      } }, d.paid_back ? 'Paid ✓' : 'Paid?'))) : null);
}

function paymentSheet(s) {
  const t = state.trip;
  const opts = t.members.map((m) => [m.id, m.id === state.me.id ? 'Me' : m.display_name]);
  const from = select(opts, s ? s.from : state.me.id);
  const to = select(opts, s ? s.to : (t.members.find((m) => m.id !== state.me.id) || {}).id);
  const amount = input('number', s ? s.amount : '', { inputmode: 'decimal', step: 'any' });
  const cur = select([...new Set([t.home_currency, t.local_currency, ...(state.settings.currencies || [])])], t.home_currency);
  const note = input('text', '', { maxlength: 200, placeholder: 'e.g. bank transfer, cash' });
  openSheet('Paid back', h('p', { class: 'hint' }, 'Record money one of you has paid the other. It comes off what\'s owed.'),
    h('div', { class: 'grid2' }, field('Who paid', from), field('Paid to', to)),
    h('div', { class: 'grid2' }, field('Amount', amount), field('Currency', cur)), field('How (optional)', note),
    h('button', { class: 'primary', onclick: async () => {
      const body = { from: +from.value, to: +to.value, amount: amount.value, currency: cur.value, note: note.value };
      if (await run(() => api(`/api/trips/${t.id}/settlements`, { method: 'POST', body }), 'Saved.')) { closeSheet(); reload(); }
    } }, 'Save'));
}

// Shares from receipt items: each item is split between the people who had it (everyone if no one's picked),
// and whatever the items don't cover (service, tax, tip) is shared in proportion to what each person had.
function itemShares(items, total, members) {
  const base = Object.fromEntries(members.map((m) => [m, 0]));
  let sum = 0;
  for (const it of items) {
    const p = +it.price || 0;
    if (!p) continue;
    const who = it.people.length ? it.people : members;
    for (const u of who) base[u] += p / who.length;
    sum += p;
  }
  if (!sum) return null;
  const extras = (+total || 0) - sum;
  const share = {};
  for (const u of members) if (base[u]) share[u] = Math.round((base[u] + (extras * base[u]) / sum) * 100) / 100;
  const diff = Math.round(((+total || 0) - Object.values(share).reduce((a, b) => a + b, 0)) * 100) / 100;
  if (diff) { const big = Object.keys(share).sort((a, b) => share[b] - share[a])[0]; share[big] = Math.round((share[big] + diff) * 100) / 100; }
  return { share, extras: Math.round(extras * 100) / 100, sum: Math.round(sum * 100) / 100 };
}

function expenseSheet(e, opts = {}) {
  const t = state.trip;
  const v = e || {};
  const members = t.members.map((m) => m.id);
  const label = (u) => (u === state.me.id ? 'Me' : nameOf(u));
  const title = input('text', v.title, { maxlength: 100, placeholder: 'e.g. Dinner, Beijing' });
  const amount = input('number', v.amount, { inputmode: 'decimal', step: 'any' });
  const cur = select([...new Set([t.local_currency, t.home_currency, ...(state.settings.currencies || [])])], v.currency || t.local_currency);
  const cat = select(Object.entries(CAT_NAMES), v.category || (opts.receipt ? 'food' : 'other'));
  const date = input('date', v.date || (t.start_date && todayISO() >= t.start_date && todayISO() <= t.end_date ? todayISO() : ''));

  // --- receipt photo ---
  let photo = null;  // a new photo picked here, uploaded after saving
  let hasReceipt = !!v.has_receipt;
  const receiptBox = h('div', { class: 'stack' });
  const fileIn = h('input', { type: 'file', accept: 'image/*', capture: 'environment', hidden: true });
  const drawReceipt = () => fill(receiptBox,
    photo ? h('img', { class: 'receipt-img', src: URL.createObjectURL(photo), alt: 'Receipt' })
      : hasReceipt ? h('img', { class: 'receipt-img', src: `/api/expenses/${v.id}/receipt?${Date.now()}`, alt: 'Receipt', onclick: () => window.open(`/api/expenses/${v.id}/receipt`, '_blank') }) : null,
    h('div', { class: 'btn-row' },
      h('button', { class: 'secondary', onclick: () => fileIn.click() }, photo || hasReceipt ? '📷 Retake' : '📷 Add receipt photo'),
      photo ? h('button', { class: 'secondary', onclick: readIt }, '✨ Read items') : hasReceipt ? h('button', { class: 'secondary', onclick: async () => {
        if (!confirm('Remove the receipt photo?')) return;
        if (await run(() => api(`/api/expenses/${v.id}/receipt`, { method: 'DELETE' }))) { hasReceipt = false; drawReceipt(); }
      } }, 'Remove photo') : null));
  fileIn.addEventListener('change', () => { if (fileIn.files[0]) { photo = fileIn.files[0]; drawReceipt(); readIt(); } });
  async function readIt() {
    if (!photo) return;
    const form = new FormData(); form.append('photo', photo);
    toast('Reading the receipt…');
    let r;
    try {
      const res = await fetch('/api/receipts/read', { method: 'POST', body: form, credentials: 'same-origin' });
      r = await res.json();
      if (!res.ok) throw new Error(r.error || 'Couldn\'t read it.');
    } catch (err) { toast(err.message || 'Couldn\'t read it. Type the items in instead.'); return; }
    if (!r.items.length) { toast('No items found. Type them in instead.'); splitMode = 'items'; drawSplit(); return; }
    items = r.items.map((x) => ({ name: x.name, price: x.price, people: [] }));
    if (r.total && !amount.value) amount.value = r.total;
    else if (!amount.value) amount.value = items.reduce((a, b) => a + b.price, 0).toFixed(2);
    if (!title.value) title.value = 'Meal';
    splitMode = 'items'; drawSplit();
    toast(`Found ${items.length} item${items.length > 1 ? 's' : ''}${r.total ? ` and a total of ${r.total}` : ''}. Check them and tap who had what.`);
  }

  // --- who paid ---
  let payMode = v.payers ? 'several' : 'one';
  const paidBy = select(members.map((u) => [u, label(u)]), v.paid_by || state.me.id);
  const payInputs = Object.fromEntries(members.map((u) => [u, input('number', v.payers_map ? v.payers_map[u] : '', { inputmode: 'decimal', step: 'any', placeholder: '0', 'aria-label': `${label(u)} paid` })]));
  const payBox = h('div', { class: 'stack' });
  const drawPay = () => fill(payBox,
    t.shared ? seg([['one', 'One person'], ['several', 'Several of us']], payMode, (k) => { payMode = k; drawPay(); }) : null,
    payMode === 'one' ? paidBy : [members.map((u) => h('div', { class: 'per' }, h('span', {}, label(u)), payInputs[u])), remain(payInputs)]);

  // --- split ---
  let splitMode = v.items ? 'items' : v.shares ? 'amounts' : opts.receipt ? 'items' : 'equal';
  const eq = members.map((u) => ({ id: u, ...check(label(u), e ? v.split.includes(u) : true) }));
  const shareInputs = Object.fromEntries(members.map((u) => [u, input('number', v.shares_map && v.shares ? v.shares_map[u] : '', { inputmode: 'decimal', step: 'any', placeholder: '0', 'aria-label': `${label(u)} owes` })]));
  let items = v.items ? v.items.map((x) => ({ ...x, people: [...x.people] })) : [];
  const splitBox = h('div', { class: 'stack' });
  const preview = h('div', { class: 'hint' });
  function drawItems() {
    const r = itemShares(items, amount.value, members);
    fill(preview, r ? [
      h('div', {}, `Items ${money(r.sum, cur.value)}${Math.abs(r.extras) >= 0.01 ? ` · ${r.extras > 0 ? 'service, tax and extras' : 'discount'} ${money(Math.abs(r.extras), cur.value)} shared in proportion` : ''}`),
      h('b', {}, members.filter((u) => r.share[u]).map((u) => `${label(u)}: ${money(r.share[u], cur.value)}`).join(' · '))]
      : 'Add the items and tap who had each one. Nobody picked means shared.');
  }
  const itemRow = (it, i) => {
    const name = input('text', it.name, { maxlength: 80, 'aria-label': 'Item' });
    const price = input('number', it.price, { inputmode: 'decimal', step: 'any', 'aria-label': 'Price', class: 'price' });
    name.addEventListener('input', () => { it.name = name.value; });
    price.addEventListener('input', () => { it.price = +price.value || 0; drawItems(); });
    const chips = h('div', { class: 'who' }, members.map((u) => {
      const b = h('button', { class: 'chip', 'aria-pressed': String(it.people.includes(u)), onclick: () => {
        it.people = it.people.includes(u) ? it.people.filter((x) => x !== u) : [...it.people, u];
        b.setAttribute('aria-pressed', String(it.people.includes(u))); drawItems();
      } }, label(u));
      return b;
    }));
    return h('div', { class: 'item' }, h('div', { class: 'row' }, name, price,
      h('button', { class: 'link', 'aria-label': 'Remove item', style: 'color:var(--danger)', onclick: () => { items.splice(i, 1); drawSplit(); } }, '✕')), chips);
  };
  function drawSplit() {
    fill(splitBox,
      seg([['equal', 'Equally'], ['amounts', 'By amount'], ['items', 'By item']], splitMode, (k) => { splitMode = k; drawSplit(); }),
      splitMode === 'equal' ? h('div', { class: 'checks' }, eq.map((x) => x.el))
        : splitMode === 'amounts' ? [members.map((u) => h('div', { class: 'per' }, h('span', {}, label(u)), shareInputs[u])), remain(shareInputs),
          h('p', { class: 'hint' }, 'Put the whole amount against one person if they owe all of it.')]
          : [items.map(itemRow), h('button', { class: 'secondary', onclick: () => { items.push({ name: '', price: '', people: [] }); drawSplit(); } }, '+ Add item'), preview]);
    if (splitMode === 'items') drawItems();
  }
  function remain(inputs) {
    const out = h('div', { class: 'small muted' });
    const upd = () => {
      const sum = Object.values(inputs).reduce((a, b) => a + (+b.value || 0), 0);
      const left = Math.round(((+amount.value || 0) - sum) * 100) / 100;
      out.textContent = !amount.value ? 'Fill in the amount first.' : Math.abs(left) < 0.01 ? '✓ Adds up' : left > 0 ? `${money(left, cur.value)} still to place` : `${money(-left, cur.value)} too much`;
    };
    for (const x of Object.values(inputs)) x.addEventListener('input', upd);
    amount.addEventListener('input', upd);
    upd();
    return out;
  }
  amount.addEventListener('input', () => { if (splitMode === 'items') drawItems(); });
  drawPay(); drawSplit(); drawReceipt();

  openSheet(e ? e.title : 'Add a cost', receiptBox, fileIn,
    field('What for', title), h('div', { class: 'grid2' }, field('Amount', amount), field('Currency', cur)),
    h('div', { class: 'grid2' }, field('Kind', cat), field('Date', date)),
    h('div', { class: 'section-title' }, 'Who paid'), payBox,
    t.shared ? [h('div', { class: 'section-title' }, 'Who it\'s for'), splitBox] : addPeopleCard(t, () => expenseSheet(e, opts)),
    h('button', { class: 'primary', onclick: async (ev) => {
      const nums = (ins) => Object.fromEntries(Object.entries(ins).map(([u, x]) => [u, +x.value || 0]).filter(([, n]) => n));
      const body = { title: title.value, amount: amount.value, currency: cur.value, category: cat.value, date: date.value };
      if (payMode === 'several' && t.shared) body.payers = nums(payInputs); else { body.paid_by = +paidBy.value; body.payers = null; }
      if (!t.shared) body.split = [state.me.id];
      else if (splitMode === 'equal') { body.split = eq.filter((x) => x.box.checked).map((x) => x.id); body.items = null; }
      else if (splitMode === 'amounts') { body.shares = nums(shareInputs); body.items = null; }
      else {
        const r = itemShares(items, amount.value, members);
        if (!r) { toast('Add the items with their prices first.'); return; }
        body.shares = r.share; body.items = items.filter((x) => x.name || x.price);
      }
      ev.target.disabled = true;
      const r = await run(() => api(e ? `/api/expenses/${e.id}` : `/api/trips/${t.id}/expenses`, { method: e ? 'PUT' : 'POST', body }));
      if (r && photo) {
        const form = new FormData(); form.append('photo', photo);
        await fetch(`/api/expenses/${e ? e.id : r.id}/receipt`, { method: 'POST', body: form, credentials: 'same-origin' }).catch(() => toast('Saved, but the photo didn\'t upload.'));
      }
      ev.target.disabled = false;
      if (r) { toast('Saved.'); closeSheet(); reload(); }
    } }, e ? 'Save' : 'Add cost'),
    e ? h('button', { class: 'danger', onclick: async () => {
      if (!confirm(`Delete ${e.title}?`)) return;
      if (await run(() => api(`/api/expenses/${e.id}`, { method: 'DELETE' }), 'Deleted.')) { closeSheet(); reload(); }
    } }, 'Delete cost') : null);
  if (opts.receipt) setTimeout(() => fileIn.click(), 50);
}

function seg(options, value, onPick) {
  return h('div', { class: 'seg' }, options.map(([k, l]) => h('button', { 'aria-pressed': String(k === value), onclick: () => onPick(k) }, l)));
}

// ---------- Settings ----------

async function openSettings(start) {
  const st = await run(() => api('/api/settings'));
  if (!st) return;
  state.settings = st;
  const t = state.trip;
  const peopleBox = h('div', { class: 'stack' }), inviteBox = h('div', { class: 'stack' });
  const drawPeople = async () => {
    await loadTrip();
    const tr = state.trip;
    const everyone = st.is_admin ? await api('/api/people').catch(() => []) : [];
    const notOn = everyone.filter((u) => !tr.members.some((m) => m.id === u.id));
    fill(peopleBox,
      h('div', { class: 'card' }, tr.members.map((m) => h('div', { class: 'row between', style: 'padding:6px 0' },
        h('span', {}, h('b', {}, m.id === state.me.id ? `${m.display_name} (you)` : m.display_name), h('span', { class: 'muted' }, ` @${m.username}`)),
        st.is_admin && m.id !== tr.created_by ? h('button', { class: 'link', style: 'color:var(--danger);padding:0;min-height:0', onclick: async () => {
          if (!confirm(`Take ${m.display_name} off this trip? Their account stays.`)) return;
          if (await run(() => api(`/api/trips/${tr.id}/members/${m.id}`, { method: 'DELETE' }), 'Removed.')) drawPeople();
        } }, 'Remove') : null))),
      st.is_admin ? [
        h('button', { class: 'secondary', onclick: async () => {
          const r = await run(() => api(`/api/trips/${tr.id}/invite`, { method: 'POST' }));
          if (!r) return;
          const link = `${location.origin}/join?code=${r.code}`;
          const box = input('text', link, { readonly: true, 'aria-label': 'Invite link' });
          fill(inviteBox, h('div', { class: 'small muted' }, `Works once, until ${niceDate(r.expires_at)}. They need Tailscale on to open it.`),
            h('div', { class: 'copy-box' }, box, h('button', { class: 'primary', onclick: async () => {
              if (navigator.share) { try { await navigator.share({ title: `Plan ${tr.name} with me on Tabi`, url: link }); return; } catch { /* copy instead */ } }
              if (await copyText(link)) toast('Link copied.'); else { box.select(); toast('Press and hold the link to copy it.'); }
            } }, navigator.share ? 'Share' : 'Copy')));
        } }, `+ Invite someone to ${tr.name}`),
        notOn.length ? h('div', { class: 'row', style: 'flex-wrap:wrap;gap:6px' }, h('span', { class: 'small muted' }, 'Already has a login:'),
          notOn.map((u) => h('button', { class: 'chip', onclick: async () => { if (await run(() => api(`/api/trips/${tr.id}/members`, { method: 'POST', body: { user_id: u.id } }), `${u.display_name} added.`)) drawPeople(); } }, `+ ${u.display_name}`))) : null,
      ] : null);
  };
  const youPage = () => {
    const dn = input('text', state.me.display_name, { maxlength: 30 });
    const un = input('text', state.me.username, { maxlength: 24, autocapitalize: 'none' });
    const pw = input('password', '', { autocomplete: 'new-password', placeholder: 'Leave empty to keep it' });
    const sk = input('url', state.me.sekai_own || '', { maxlength: 200, autocapitalize: 'none', placeholder: state.me.sekai_url && !state.me.sekai_own ? `Found it: ${state.me.sekai_url}` : 'https://…' });
    return [h('div', { class: 'grid2' }, field('Your name', dn), field('Username', un)),
      st.is_admin ? h('p', { class: 'hint' }, 'You log in with your Yotei password; leave the username box empty.') : field('New password', pw),
      field('Your Sekai', sk),
      h('p', { class: 'hint' }, 'Sekai in the apps menu (top right) goes here. Leave it empty and Tabi finds your own Sekai on this server.'),
      h('button', { class: 'primary', onclick: async () => {
        const r = await run(() => api('/api/me', { method: 'PUT', body: { display_name: dn.value, username: un.value, sekai_url: sk.value, ...(pw.value ? { password: pw.value } : {}) } }), 'Saved.');
        if (r) { state.me = r; pw.value = ''; }
      } }, 'Save')];
  };
  const others = t ? t.members.filter((m) => m.id !== state.me.id).map((m) => m.display_name) : [];
  openSheet('Settings', Suite.settings([
    t && 'This trip',
    t && { id: 'trip', title: t.name, icon: 'plane', summary: 'Dates, money, budget and calendar link',
      body: () => [h('button', { class: 'secondary', onclick: () => tripSheet(state.trip) }, 'Trip details, dates and money'), calendarBox(t)] },
    t && { id: 'people', title: 'People on this trip', icon: 'people', summary: others.length ? `With ${others.join(', ')}` : 'Just you',
      body: () => { drawPeople(); return [peopleBox, inviteBox]; } },
    'You',
    { id: 'you', title: 'You', icon: 'you', summary: `${state.me.display_name} · @${state.me.username}`, body: youPage },
    { id: 'reminders', title: 'Phone reminders', icon: 'bell', summary: 'Costs, departures, the morning plan and the budget', body: () => alertsBox() },
    'App',
    Suite.appearance(),
    st.is_admin ? Suite.update({ what: 'Tabi' }) : null,
  ], {
    start: typeof start === 'string' ? start : null,
    footer: Suite.footer({
      version: st.version, credits: 'Maps © OpenStreetMap contributors. Exchange rates: European Central Bank via Frankfurter.',
      onLogout: async () => {
        await api('/api/logout', { method: 'POST' });
        try { for (const k of await caches.keys()) await caches.delete(k); } catch { /* */ }
        location.href = '/login';
      },
    }),
  }));
}
document.getElementById('settings-btn').addEventListener('click', openSettings);

// A private link your phone's calendar can subscribe to: bookings, cities and planned places.
function calendarBox(t) {
  const box = h('div', { class: 'stack' });
  const draw = (path) => {
    const url = `${location.origin}${path}`;
    const shown = input('text', url, { readonly: true, 'aria-label': 'Calendar link' });
    fill(box, h('div', { class: 'copy-box' }, shown, h('button', { class: 'secondary', onclick: async () => { if (await copyText(url)) toast('Link copied.'); else { shown.select(); toast('Press and hold the link to copy it.'); } } }, 'Copy')),
      h('p', { class: 'hint' }, 'iPhone: Settings › Apps › Calendar › Calendar Accounts › Add Account › Other › Add Subscribed Calendar, and paste it. Google Calendar: Other calendars › From URL. It updates while Tailscale is on. Anyone with the link can see the trip, so keep it to yourself.'),
      h('button', { class: 'link', style: 'align-self:flex-start;padding:0;min-height:0', onclick: async () => {
        if (!confirm('Make a new link? The old one stops working, so calendars using it need the new one.')) return;
        try { draw((await api(`/api/trips/${t.id}/calendar-link?new=1`)).path); toast('New link made.'); } catch (e) { toast(e.message); }
      } }, 'Make a new link'));
  };
  fill(box, h('button', { class: 'secondary', onclick: async () => { try { draw((await api(`/api/trips/${t.id}/calendar-link`)).path); } catch (e) { toast(e.message); } } }, '📅 Add the trip to your phone\'s calendar'));
  return box;
}

// Phone reminders through ntfy: costs others add, leaving for flights and trains, check-out and the morning plan.
function alertsBox() {
  const box = h('div', { class: 'stack' });
  api('/api/me/alerts').then((a) => {
    const topic = input('text', a.topic, { maxlength: 64, autocapitalize: 'none', placeholder: 'e.g. finlay-tabi-7k2q' });
    const costs = check('When someone else adds a cost', a.costs), travel = check('2 hours before flights, trains and tickets', a.travel),
      morning = check('Each morning of the trip: the day\'s plan and check-outs', a.morning),
      budget = check('Each night of the trip at 9pm: today\'s spending against the daily budget, and everyone\'s totals so far', a.budget);
    box.append(h('p', { class: 'hint' }, 'Install the ntfy app, subscribe to a topic name only you know, and put the same name here.'),
      field('ntfy topic', topic), costs.el, travel.el, morning.el, budget.el,
      h('div', { class: 'btn-row' },
        h('button', { class: 'secondary', onclick: () => run(() => api('/api/me/alerts', { method: 'PUT', body: { topic: topic.value, costs: costs.box.checked, travel: travel.box.checked, morning: morning.box.checked, budget: budget.box.checked } }), 'Saved.') }, 'Save'),
        h('button', { class: 'secondary', onclick: () => run(() => api('/api/me/alerts/test', { method: 'POST' }), 'Sent. Check your phone.') }, 'Send a test')));
  }).catch((e) => box.append(h('p', { class: 'hint' }, e.message)));
  return box;
}

// Top right: the apps menu (every app for the owner; this one and their own Sekai for a mate).
function drawSwitch() {
  const spot = document.getElementById('apps-spot');
  spot.replaceChildren(Suite.appsButton(() => ({ current: 'tabi', owner: !!(state.me && state.me.is_admin), sekai: state.me && state.me.sekai_url })));
}


// ---------- Offline ----------

function drawOffline() {
  let bar = document.getElementById('offline');
  if (navigator.onLine) { if (bar) bar.remove(); return; }
  if (!bar) { bar = h('div', { id: 'offline', class: 'offline', role: 'status' }); document.getElementById('top').after(bar); }
  bar.textContent = 'No signal. You\'re seeing the last saved copy of the trip; changes need signal.';
}
window.addEventListener('online', () => { drawOffline(); reload(); });
window.addEventListener('offline', drawOffline);

// ---------- Start ----------

window.addEventListener('scroll', () => document.getElementById('top').classList.toggle('scrolled', window.scrollY > 4), { passive: true });

async function boot() {
  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
    // First visit: fetch the trips again through the offline helper so a copy is kept.
    if (!navigator.serviceWorker.controller) navigator.serviceWorker.addEventListener('controllerchange', () => {
      for (const u of ['/api/me', '/api/settings', '/api/trips']) fetch(u).catch(() => {});
      for (const t of state.trips) fetch(`/api/trips/${t.id}`).catch(() => {});
      if (state.tripId) fetch(`/api/trips/${state.tripId}`).catch(() => {});
    }, { once: true });
  }
  drawOffline();
  try {
    [state.me, state.settings] = await Promise.all([api('/api/me'), api('/api/settings')]);
  } catch (e) { toast(e.message); }
  Suite.theme.adopt('tabi:theme');
  drawSwitch();
  let spot = {};
  try { spot = JSON.parse(localStorage.getItem('tabi:spot') || '{}'); } catch { /* */ }
  const linked = Number(new URLSearchParams(location.search).get('trip')) || 0;  // from the hub's Today page
  if (linked) { history.replaceState(null, '', '/'); state.tab = 'plan'; await openTrip(linked, 'plan'); return; }
  if (spot.trip) { state.tab = spot.tab || 'plan'; await openTrip(spot.trip, state.tab); } else render();
}
boot();
