// Shared by Yotei, Kintore, Tabi (and parts by the hub and Sekai). Keep every copy the same:
// the master copy lives in the hub repo (suite/suite.js) and each app has its own copy in frontend/.
//
//   Suite.theme       one light/dark choice for every app on this phone or computer
//   Suite.appsButton  the "apps" button and menu for hopping between apps
//   Suite.settings    settings as a tidy menu: tap a row to open that section
//   Suite.appearance, Suite.update, Suite.footer   the sections every app shares, worded the same
(() => {
  const host = location.hostname;
  const secure = location.protocol === 'https:';

  // ---------- Theme: kept in a cookie, which every app on this server name can read (cookies ignore the port) ----------
  const THEME_LABELS = { auto: 'Auto', light: 'Light', dark: 'Dark' };
  const theme = {
    get() {
      const m = document.cookie.match(/(?:^|; )suite_theme=(auto|light|dark)/);
      return m ? m[1] : 'auto';
    },
    set(v) {
      if (!THEME_LABELS[v]) v = 'auto';
      document.cookie = `suite_theme=${v}; path=/; max-age=${400 * 86400}; SameSite=Lax`;
      theme.apply();
    },
    apply() {
      if (document.documentElement.hasAttribute('data-suite-own-theme')) return;  // Sekai keeps its own themes for now
      const v = theme.get();
      if (v === 'light' || v === 'dark') document.documentElement.dataset.theme = v; else delete document.documentElement.dataset.theme;
    },
    // First time on the shared theme: carry over what this app had on its own.
    adopt(oldKey) {
      if (/(?:^|; )suite_theme=/.test(document.cookie)) return;
      let old = null;
      try { old = localStorage.getItem(oldKey); } catch { /* */ }
      theme.set(old === 'light' || old === 'dark' ? old : 'auto');
    },
  };
  // Changed in another app while this one was in the background: catch up when it comes back.
  document.addEventListener('visibilitychange', () => { if (!document.hidden) theme.apply(); });

  // ---------- Small DOM helper ----------
  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (k === 'html') e.innerHTML = v;
      else e.setAttribute(k, v === true ? '' : v);
    }
    for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k.nodeType ? k : String(k));
    return e;
  }
  const svg = (paths) => `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
  const ICONS = {
    apps: '<rect x="4" y="4" width="7" height="7" rx="2"/><rect x="13" y="4" width="7" height="7" rx="2"/><rect x="4" y="13" width="7" height="7" rx="2"/><rect x="13" y="13" width="7" height="7" rx="2"/>',
    you: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    people: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6.5 6.5 0 0 1 3.5 6"/>',
    bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a2 2 0 0 0 3.4 0"/>',
    palette: '<circle cx="12" cy="12" r="9"/><circle cx="8" cy="10" r="1.2"/><circle cx="12" cy="7.5" r="1.2"/><circle cx="16" cy="10" r="1.2"/><path d="M12 21a3 3 0 0 1 0-6h2a3 3 0 0 0 3-3"/>',
    update: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    link: '<path d="M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>',
    money: '<rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/>',
    chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    swap: '<path d="M7 4 3 8l4 4"/><path d="M3 8h13"/><path d="m17 20 4-4-4-4"/><path d="M21 16H8"/>',
    school: '<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11v5c3 2 9 2 12 0v-5"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    repeat: '<path d="M17 2l4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15"/><path d="M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/>',
    template: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/>',
    check: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
    gym: '<path d="M6 7v10M18 7v10M3 9v6M21 9v6M6 12h12"/>',
    data: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    import: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
    plane: '<path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"/>',
    back: '<path d="M15 6l-6 6 6 6"/>',
    chevron: '<path d="M9 6l6 6-6 6"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
  };
  const icon = (name) => el('span', { class: 'suite-i', html: svg(ICONS[name] || ICONS.apps) });

  // ---------- Apps ----------
  // Every app runs on this server at a fixed port: plain http, or https through Tailscale.
  const APPS = [
    { id: 'hub', name: 'Hub', desc: 'Everything on the server', glyph: '⌂', bg: '#3F3F46', fg: '#FFFFFF', http: 8000, https: 10000 },
    { id: 'yotei', name: 'Yotei', desc: 'Your week: uni, Tesco, gym, plans', glyph: '予', bg: '#3730A3', fg: '#FFFFFF', http: 5050, https: 8443 },
    { id: 'kintore', name: 'Kintore', desc: 'Gym workouts and progress', glyph: '筋', bg: '#C2410C', fg: '#FFFFFF', http: 5070, https: 8445 },
    { id: 'tabi', name: 'Tabi', desc: 'Trips: plans, bookings, costs', glyph: '旅', bg: '#0F766E', fg: '#FFFFFF', http: 5080, https: 8446 },
    { id: 'kakeibo', name: 'Kakeibo', desc: 'Money: budgets, spending, statements', glyph: '家', bg: '#A15C07', fg: '#FFFFFF', http: 5090, https: 8447 },
    { id: 'sekai', name: 'Sekai', desc: 'Manga, novels, anime and more', glyph: '世', bg: '#161719', fg: '#D0EC91' },
  ];
  // Your Sekai is served over https on the server's Tailscale name (tailscale serve on 443).
  const appUrl = (a) => (a.id === 'sekai' ? `${host.endsWith('.ts.net') ? 'https' : 'http'}://${host}/` : secure ? `https://${host}:${a.https}/` : `http://${host}:${a.http}/`);
  // owner: the server's owner sees every app. Anyone else sees this app, their own Sekai (if they have one)
  // and any apps listed in also (e.g. a mate's Sekai linked to Tabi).
  function appList({ current, owner, sekai, also = [] }) {
    return APPS.filter((a) => owner || a.id === current || (a.id === 'sekai' && sekai) || also.includes(a.id))
      .map((a) => ({ ...a, url: a.id === 'sekai' && sekai ? sekai : appUrl(a), here: a.id === current }));
  }
  const tile = (a) => el('span', { class: 'suite-tile', style: `background:${a.bg};color:${a.fg}`, 'aria-hidden': 'true' }, a.glyph);

  function appsButton(opts) {
    const btn = el('button', { class: 'icon-btn suite-apps-btn', type: 'button', 'aria-label': 'Switch app', 'aria-haspopup': 'dialog', title: 'Switch app', html: svg(ICONS.apps) });
    btn.addEventListener('click', () => openApps(opts, btn));
    return btn;
  }
  function openApps(opts, btn) {
    if (document.querySelector('.suite-pop')) { closeApps(); return; }
    const list = appList(typeof opts === 'function' ? opts() : opts);
    const bg = el('div', { class: 'suite-pop-bg', onclick: closeApps });
    const pop = el('div', { class: 'suite-pop', role: 'dialog', 'aria-label': 'Your apps' },
      el('div', { class: 'suite-pop-title' }, 'Your apps'),
      list.map((a) => el(a.here ? 'div' : 'a', { class: `suite-app${a.here ? ' here' : ''}`, href: a.here ? null : a.url },
        tile(a), el('span', { class: 'suite-app-txt' }, el('b', {}, a.name), el('span', {}, a.here ? 'You\'re here' : a.desc)))));
    document.body.append(bg, pop);
    // Under the button, lined up with its right edge, kept on screen (above it if there's no room below).
    const r = btn.getBoundingClientRect(), w = pop.offsetWidth, ht = pop.offsetHeight;
    pop.style.left = `${Math.round(Math.min(Math.max(8, r.right - w), innerWidth - w - 8))}px`;
    pop.style.top = `${Math.round(r.bottom + 8 + ht > innerHeight - 8 ? Math.max(8, r.top - ht - 8) : r.bottom + 8)}px`;
    (pop.querySelector('a') || pop).focus?.();
    document.addEventListener('keydown', escApps);
  }
  function escApps(e) { if (e.key === 'Escape') closeApps(); }
  function closeApps() {
    document.querySelector('.suite-pop')?.remove(); document.querySelector('.suite-pop-bg')?.remove();
    document.removeEventListener('keydown', escApps);
  }

  // ---------- Settings as a menu ----------
  // sections: [{ id, title, icon, summary, body: () => nodes }], with strings for group headings.
  // Rows open their section; "‹ All settings" goes back.
  // footer: nodes shown under the list (log out, version).
  function settings(sections, { footer = [], start = null, onPage = null } = {}) {
    const root = el('div', { class: 'suite-settings' });
    const items = sections.filter(Boolean);
    sections = items.filter((x) => typeof x !== 'string');
    // The sheet's own heading shows where you are: "Settings", or the section's name.
    let shown = 'Settings';
    const heading = (text) => { shown = text; const h2 = root.closest('dialog')?.querySelector('h2'); if (h2) h2.textContent = text; };
    const showList = () => {
      heading('Settings');
      // A string in the list starts a new group with that heading.
      const groups = [];
      for (const s of items) {
        if (typeof s === 'string') { groups.push({ title: s, rows: [] }); continue; }
        if (!groups.length) groups.push({ title: null, rows: [] });
        groups[groups.length - 1].rows.push(s);
      }
      root.replaceChildren(
        ...groups.filter((g) => g.rows.length).map((g) => el('div', { class: 'suite-group' }, g.title ? el('div', { class: 'suite-group-title' }, g.title) : null,
          el('div', { class: 'suite-list' }, g.rows.map((s) => el('button', { class: 'suite-row', type: 'button', onclick: () => showPage(s.id) },
            icon(s.icon), el('span', { class: 'suite-row-txt' }, el('b', {}, s.title), s.summary ? el('span', {}, typeof s.summary === 'function' ? s.summary() : s.summary) : null),
            el('span', { class: 'suite-chev', html: svg(ICONS.chevron) })))))),
        el('div', { class: 'suite-foot' }, footer));
      onPage?.(null);
    };
    const showPage = (id) => {
      const s = sections.find((x) => x.id === id);
      if (!s) { showList(); return; }
      const body = el('div', { class: 'suite-page-body' });
      heading(s.title);
      root.replaceChildren(el('div', { class: 'suite-page' },
        el('button', { class: 'suite-back', type: 'button', onclick: showList }, el('span', { html: svg(ICONS.back) }), 'All settings'), body));
      const kids = s.body();
      for (const k of [kids].flat(Infinity)) if (k != null && k !== false) body.append(k.nodeType ? k : String(k));
      root.closest('dialog, .sheet-body, #sheet-body')?.scrollTo?.(0, 0);
      root.parentElement?.scrollTo?.(0, 0);
      onPage?.(id);
    };
    root.open = showPage; root.list = showList;
    if (start) showPage(start); else showList();
    setTimeout(() => heading(shown), 0);  // again once it's in the sheet
    return root;
  }

  // ---------- Shared sections ----------
  function appearance() {
    return {
      id: 'appearance', title: 'Appearance', icon: 'palette', summary: () => ({ auto: 'Auto: follows your device', light: 'Light', dark: 'Dark' })[theme.get()],
      body: () => {
        const box = el('div', { class: 'suite-seg', role: 'radiogroup', 'aria-label': 'Theme' });
        const draw = () => box.replaceChildren(...Object.entries(THEME_LABELS).map(([v, l]) => el('button', {
          type: 'button', role: 'radio', 'aria-checked': String(theme.get() === v), onclick: () => { theme.set(v); draw(); } }, l)));
        draw();
        return [el('div', { class: 'suite-label' }, 'Theme'), box,
          el('p', { class: 'hint' }, 'Auto follows your phone or computer. This changes Yotei, Kintore, Tabi, Sekai and the hub together on this device.')];
      },
    };
  }

  // Update: runs the server's update for every app, then reloads when this app has a new version.
  function update({ what = 'this app' } = {}) {
    return {
      id: 'update', title: 'Update', icon: 'update', summary: 'Get the latest version of every app',
      body: () => {
        const status = el('p', { class: 'hint' }, `Updates Yotei, Kintore, Tabi, Kakeibo, Sekai and the hub on the server. It also happens by itself every night at 04:00.`);
        const log = el('pre', { class: 'suite-log' }); log.hidden = true;
        const get = async (path, method = 'GET') => {
          const r = await fetch(path, { method, credentials: 'same-origin' });
          if (!r.ok) throw new Error(r.status === 403 ? 'Only the server\'s owner can update.' : `Couldn't start it (${r.status}).`);
          return r.json().catch(() => ({}));
        };
        const btn = el('button', { class: 'primary', type: 'button' }, 'Update now');
        btn.addEventListener('click', async () => {
          let before;
          try { before = (await get('/api/version')).commit; await get('/api/update', 'POST'); } catch (e) { status.textContent = e.message; return; }
          btn.disabled = true; btn.textContent = 'Updating…'; log.hidden = false;
          status.textContent = 'Getting the latest versions. Apps restart if there\'s something new.';
          const started = Date.now();
          const poll = async () => {
            let v = null;
            try { v = await get('/api/version'); } catch { /* restarting */ }
            if (v && v.log) {
              log.textContent = v.log.join('\n');
              if (v.commit && v.commit !== before) {
                status.textContent = `${what} updated to ${v.commit}. Reloading…`;
                try { for (const k of await caches.keys()) if (!k.endsWith('-data')) await caches.delete(k); } catch { /* */ }
                setTimeout(() => location.reload(), 1200);
                return;
              }
              const lastStart = v.log.map((l) => l.startsWith('=== Update started')).lastIndexOf(true);
              if (lastStart >= 0 && v.log.slice(lastStart).some((l) => l.startsWith('=== Done')) && Date.now() - started > 6000) {
                status.textContent = 'All done. Anything new is in the log.'; btn.disabled = false; btn.textContent = 'Update now'; return;
              }
            }
            if (Date.now() - started > 5 * 60000) { status.textContent = 'Still going. Check back in a few minutes.'; btn.disabled = false; btn.textContent = 'Update now'; return; }
            setTimeout(poll, 3000);
          };
          setTimeout(poll, 3000);
        });
        return [status, btn, log];
      },
    };
  }

  // Log out and the version line, under the settings list.
  function footer({ onLogout, version, credits }) {
    return [
      onLogout ? el('button', { class: 'secondary suite-logout', type: 'button', onclick: onLogout }, 'Log out') : null,
      el('p', { class: 'hint suite-version' }, [version ? `Version ${version}.` : null, credits].filter(Boolean).join(' ')),
    ];
  }

  window.Suite = { theme, appsButton, openApps, appList, settings, appearance, update, footer, icon, el };
  theme.apply();
})();
