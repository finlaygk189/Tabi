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
  const n = Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en-GB') : (+v).toFixed(Math.abs(v) < 100 && v % 1 ? 2 : 0);
  return `${v < 0 ? '−' : ''}${sym}${n.replace('-', '')}`;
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
  const sav = check('Show my savings goal from Yotei (only you see it)', t ? t.link_savings : false);
  openSheet(t ? 'Trip details' : 'New trip',
    h('div', { class: 'grid2' }, field('Name', name), field('Flag or emoji', emoji)),
    h('div', { class: 'grid2' }, field('From', start), field('To', end)),
    h('div', { class: 'grid2' }, field('Your money', home), field('Money there', local)),
    field('Exchange rate: 1 of your money = ? of theirs', rate),
    field('Notes', notes),
    state.me.is_admin ? sav.el : null,
    h('button', { class: 'primary', onclick: async () => {
      const payload = { name: name.value, emoji: emoji.value, start_date: start.value, end_date: end.value, home_currency: home.value,
        local_currency: local.value, fx_manual: rate.value, notes: notes.value, ...(state.me.is_admin ? { link_savings: sav.box.checked } : {}) };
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
      h('button', { class: 'link', onclick: () => citySheet() }, 'Set cities')));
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
        h('div', { class: 'when' }, h('b', {}, niceDate(d.date)), d.city ? h('span', { class: 'city', style: `color:${cityColour(d.city)}` }, d.city) : null),
        lines.length ? lines.map((l) => h('div', { class: 'line' }, h('time', {}, l.time), h('span', {}, l.text))) : h('div', { class: 'empty-day' }, 'Nothing planned yet'),
        d.notes ? h('div', { class: 'hint' }, d.notes) : null));
    }
  }
  fill(view, parts);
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
    h('button', { class: 'link', onclick: () => placeSheet(null, { date: d.date, city: d.city }) }, '+ New place for this day'));
  sheetOnClose = () => render();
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
    h('button', { class: 'primary', style: 'margin:12px 0', onclick: () => placeSheet(null, c ? { city: c } : {}) }, '+ Add a place'),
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
          p.link ? h('a', { href: p.link, target: '_blank', rel: 'noopener', class: 'sub', style: 'color:var(--accent-text)' }, 'Link') : null),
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
    h('button', { class: 'primary', onclick: async () => {
      const body = { name: name.value, city: city.value, kind: kind.value, must: must.box.checked, date: day.value, time: time.value,
        cost: cost.value, link: link.value, notes: notes.value, lat: pin ? pin.lat : null, lon: pin ? pin.lon : null };
      if (await run(() => api(p ? `/api/places/${p.id}` : `/api/trips/${t.id}/places`, { method: p ? 'PUT' : 'POST', body }), 'Saved.')) { closeSheet(); reload(); }
    } }, p ? 'Save' : 'Add place'),
    p ? h('button', { class: 'danger', onclick: async () => {
      if (!confirm(`Delete ${p.name}?`)) return;
      if (await run(() => api(`/api/places/${p.id}`, { method: 'DELETE' }), 'Deleted.')) { closeSheet(); reload(); }
    } }, 'Delete place') : null);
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
    h('p', { class: 'hint', style: 'margin:14px 2px' }, 'Tip: open Tabi once with signal before you fly. It keeps a copy of the trip, so bookings and reference numbers still show with no signal.'));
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

function renderMoney() {
  const t = state.trip, m = t.money, home = t.home_currency, local = t.local_currency;
  const parts = [];
  // Quick converter
  if (local !== home) {
    const a = input('number', '', { inputmode: 'decimal', step: 'any', placeholder: home, 'aria-label': `Amount in ${home}` });
    const b = input('number', '', { inputmode: 'decimal', step: 'any', placeholder: local, 'aria-label': `Amount in ${local}` });
    a.addEventListener('input', () => { b.value = a.value && m.rate ? (+a.value * m.rate).toFixed(2) : ''; });
    b.addEventListener('input', () => { a.value = b.value && m.rate ? (+b.value / m.rate).toFixed(2) : ''; });
    parts.push(h('div', { class: 'card' },
      h('div', { class: 'small muted', style: 'margin-bottom:8px' }, m.rate ? `${money(1, home)} = ${money(m.rate, local)} (${m.rate_date === 'set by hand' ? 'your own rate' : `European Central Bank, ${m.rate_date}`})` : 'No exchange rate yet. Set one in the trip details.'),
      h('div', { class: 'convert' }, a, h('span', {}, '⇄'), b)));
  }
  parts.push(h('div', { class: 'section-title' }, 'So far'),
    h('div', { class: 'money-top' },
      h('div', { class: 'stat' }, h('div', { class: 'k' }, 'Trip total'), h('div', { class: 'v' }, money(m.total, home))),
      h('div', { class: 'stat' }, h('div', { class: 'k' }, 'Your share'), h('div', { class: 'v' }, money(m.my_share, home)))));
  if (t.shared) {
    parts.push(h('div', { class: 'section-title' }, 'Who owes who'));
    if (!m.settle.length) parts.push(h('div', { class: 'owe even' }, 'All square.'));
    for (const s of m.settle) {
      const txt = s.from === state.me.id ? `You owe ${nameOf(s.to)} ${money(s.amount, home)}` : s.to === state.me.id ? `${nameOf(s.from)} owes you ${money(s.amount, home)}` : `${nameOf(s.from)} owes ${nameOf(s.to)} ${money(s.amount, home)}`;
      parts.push(h('div', { class: 'owe', style: 'margin-bottom:6px' }, txt,
        local !== home && m.rate ? h('div', { class: 'small muted', style: 'font-weight:600' }, `≈ ${money(s.amount * m.rate, local)}`) : null));
    }
    parts.push(h('p', { class: 'hint', style: 'margin:6px 2px' }, 'Paid it back? Add it as a payment: Add a cost, paid by them, split with just you.'));
  }
  const cats = Object.entries(m.by_category);
  if (cats.length) {
    const max = Math.max(...cats.map((c) => c[1]));
    parts.push(h('div', { class: 'section-title' }, 'Where it goes'), h('div', { class: 'card' },
      cats.map(([k, v]) => h('div', { class: 'cat-bar' }, h('span', {}, CAT_NAMES[k] || k), h('span', { class: 'b' }, h('span', { style: `width:${Math.round((100 * v) / max)}%` })), h('b', {}, money(v, home))))));
  }
  parts.push(h('button', { class: 'primary', style: 'margin-top:14px', onclick: () => expenseSheet(null) }, '+ Add a cost'),
    h('div', { class: 'section-title' }, 'Costs'),
    t.expenses.length ? h('div', { class: 'card' }, t.expenses.map((e) => h('button', { class: 'expense', onclick: () => expenseSheet(e) },
      h('span', {}, h('b', {}, e.title), h('div', { class: 'small muted' }, `${nameOf(e.paid_by)} paid${t.shared ? ` · ${e.split.length === t.members.length ? 'split between everyone' : `for ${e.split.map(nameOf).join(', ')}`}` : ''}${e.date ? ` · ${niceDate(e.date)}` : ''}`)),
      h('span', { class: 'amt' }, money(e.amount, e.currency), e.currency !== home && e.home_amount != null ? h('small', {}, money(e.home_amount, home)) : null))))
      : h('p', { class: 'hint' }, 'No costs yet. Add flights, hotels and anything you pay for each other.'),
    m.unconverted ? h('p', { class: 'hint' }, `${m.unconverted} cost${m.unconverted > 1 ? 's' : ''} couldn't be converted (no exchange rate), so ${m.unconverted > 1 ? 'they\'re' : 'it\'s'} left out of the totals.`) : null);
  fill(view, parts);
}

function expenseSheet(e) {
  const t = state.trip;
  const v = e || {};
  const title = input('text', v.title, { maxlength: 100, placeholder: 'e.g. Hotel in Beijing' });
  const amount = input('number', v.amount, { inputmode: 'decimal', step: 'any' });
  const cur = select([...new Set([t.local_currency, t.home_currency, ...(state.settings.currencies || [])])], v.currency || t.local_currency);
  const paid = select(t.members.map((m) => [m.id, m.id === state.me.id ? 'Me' : m.display_name]), v.paid_by || state.me.id);
  const cat = select(Object.entries(CAT_NAMES), v.category || 'other');
  const date = input('date', v.date || '');
  const splits = t.members.map((m) => ({ id: m.id, ...check(m.id === state.me.id ? 'Me' : m.display_name, e ? v.split.includes(m.id) : true) }));
  openSheet(e ? e.title : 'Add a cost', field('What for', title),
    h('div', { class: 'grid2' }, field('Amount', amount), field('Currency', cur)),
    h('div', { class: 'grid2' }, field('Paid by', paid), field('Kind', cat)),
    t.shared ? h('div', { class: 'field' }, h('label', {}, 'Split equally between'), h('div', { class: 'checks' }, splits.map((s) => s.el))) : null,
    field('Date', date),
    h('button', { class: 'primary', onclick: async () => {
      const body = { title: title.value, amount: amount.value, currency: cur.value, paid_by: +paid.value, category: cat.value, date: date.value,
        split: t.shared ? splits.filter((s) => s.box.checked).map((s) => s.id) : [state.me.id] };
      if (await run(() => api(e ? `/api/expenses/${e.id}` : `/api/trips/${t.id}/expenses`, { method: e ? 'PUT' : 'POST', body }), 'Saved.')) { closeSheet(); reload(); }
    } }, e ? 'Save' : 'Add cost'),
    e ? h('button', { class: 'danger', onclick: async () => {
      if (!confirm(`Delete ${e.title}?`)) return;
      if (await run(() => api(`/api/expenses/${e.id}`, { method: 'DELETE' }), 'Deleted.')) { closeSheet(); reload(); }
    } }, 'Delete cost') : null);
}

// ---------- Settings ----------

async function openSettings() {
  const st = await run(() => api('/api/settings'));
  if (!st) return;
  state.settings = st;
  const t = state.trip;
  const dn = input('text', state.me.display_name, { maxlength: 30 });
  const un = input('text', state.me.username, { maxlength: 24, autocapitalize: 'none' });
  const pw = input('password', '', { autocomplete: 'new-password', placeholder: 'Leave empty to keep it' });
  const theme = select([['auto', 'Same as my phone'], ['light', 'Light'], ['dark', 'Dark']], (() => { try { return localStorage.getItem('tabi:theme') || 'auto'; } catch { return 'auto'; } })());
  theme.addEventListener('change', () => {
    try { if (theme.value === 'auto') localStorage.removeItem('tabi:theme'); else localStorage.setItem('tabi:theme', theme.value); } catch { /* */ }
    if (theme.value === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = theme.value;
  });
  const peopleBox = h('div', { class: 'stack' });
  const drawPeople = async () => {
    if (!t) return;
    await loadTrip();
    const tr = state.trip;
    const everyone = st.is_admin ? await api('/api/people').catch(() => []) : [];
    const notOn = everyone.filter((u) => !tr.members.some((m) => m.id === u.id));
    fill(peopleBox,
      tr.members.map((m) => h('div', { class: 'measure-row', style: 'display:flex;justify-content:space-between;padding:6px 0' },
        h('span', {}, h('b', {}, m.id === state.me.id ? `${m.display_name} (you)` : m.display_name), h('span', { class: 'muted' }, ` @${m.username}`)),
        st.is_admin && m.id !== tr.created_by ? h('button', { class: 'link', style: 'color:var(--danger);padding:0;min-height:0', onclick: async () => {
          if (!confirm(`Take ${m.display_name} off this trip? Their account stays.`)) return;
          if (await run(() => api(`/api/trips/${tr.id}/members/${m.id}`, { method: 'DELETE' }), 'Removed.')) drawPeople();
        } }, 'Remove') : null)),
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
  const inviteBox = h('div', { class: 'stack' });
  if (t) drawPeople();
  openSheet('Settings',
    t ? [h('div', { class: 'section-title' }, t.name), h('button', { class: 'secondary', onclick: () => tripSheet(state.trip) }, 'Trip details, dates and money'),
      h('div', { class: 'section-title' }, 'Who\'s on this trip'), peopleBox, inviteBox] : null,
    h('div', { class: 'section-title' }, 'You'),
    h('div', { class: 'grid2' }, field('Your name', dn), field('Username', un)),
    st.is_admin ? h('p', { class: 'hint' }, 'You log in with your Yotei password; leave the username box empty.') : field('New password', pw),
    h('button', { class: 'primary', onclick: async () => {
      const r = await run(() => api('/api/me', { method: 'PUT', body: { display_name: dn.value, username: un.value, ...(pw.value ? { password: pw.value } : {}) } }), 'Saved.');
      if (r) { state.me = r; pw.value = ''; }
    } }, 'Save'),
    h('div', { class: 'section-title' }, 'Appearance'), field('Theme', theme),
    st.is_admin ? updateSection(st) : null,
    h('button', { class: 'secondary', style: 'margin-top:12px', onclick: async () => {
      await api('/api/logout', { method: 'POST' });
      try { for (const k of await caches.keys()) await caches.delete(k); } catch { /* */ }
      location.href = '/login';
    } }, 'Log out'),
    h('p', { class: 'hint' }, `Version ${st.version || 'unknown'}. Maps © OpenStreetMap contributors. Exchange rates: European Central Bank via Frankfurter.`));
}
document.getElementById('settings-btn').addEventListener('click', openSettings);

function updateSection(st) {
  const log = h('pre', { class: 'update-log', hidden: true });
  const status = h('p', { class: 'hint' }, 'Updates Tabi and the rest of the server. It also updates itself every night at 04:00.');
  const btn = h('button', { class: 'secondary', onclick: async () => {
    let before;
    try { before = (await api('/api/version')).commit; await api('/api/update', { method: 'POST' }); } catch (e) { toast(e.message); return; }
    btn.disabled = true; btn.textContent = 'Updating…'; log.hidden = false;
    const started = Date.now();
    const poll = async () => {
      let v = null;
      try { v = await api('/api/version'); } catch { /* restarting */ }
      if (v) {
        fill(log, v.log.join('\n'));
        if (v.commit && v.commit !== before) {
          status.textContent = `Updated to ${v.commit}. Reloading…`;
          try { for (const k of await caches.keys()) if (!k.endsWith('-data')) await caches.delete(k); } catch { /* */ }
          setTimeout(() => location.reload(), 1200);
          return;
        }
        const lastStart = v.log.map((l) => l.startsWith('=== Update started')).lastIndexOf(true);
        if (lastStart >= 0 && v.log.slice(lastStart).some((l) => l.startsWith('=== Done')) && Date.now() - started > 6000) {
          status.textContent = 'All done. Everything was already up to date, or see the log.'; btn.disabled = false; btn.textContent = 'Update now'; return;
        }
      }
      if (Date.now() - started > 4 * 60000) { status.textContent = 'Still going. Check back in a few minutes.'; btn.disabled = false; btn.textContent = 'Update now'; return; }
      setTimeout(poll, 3000);
    };
    setTimeout(poll, 3000);
  } }, 'Update now');
  return [h('div', { class: 'section-title' }, 'Update'), status, btn, log];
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
  document.getElementById('hub-link').href = state.settings.hub_url || `http://${location.hostname}:8000`;
  let spot = {};
  try { spot = JSON.parse(localStorage.getItem('tabi:spot') || '{}'); } catch { /* */ }
  if (spot.trip) { state.tab = spot.tab || 'plan'; await openTrip(spot.trip, state.tab); } else render();
}
boot();
