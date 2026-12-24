/* StreamingCommunity Web Panel — page-settings.js */
//
// The settings page: source, libraries, naming, performance, access,
// notification channels and post-download hooks. Each section saves itself
// and reports into its own feedback line.

// ── Settings ───────────────────────────────────────────────────────────────────

// Every section in the settings modal saves itself, so each one reports into its
// own feedback line rather than sharing one status area.
const _SETTINGS_FEEDBACK_IDS = [
  'domain-feedback', 'libraries-feedback', 'perf-settings-feedback',
  'jf-connect-feedback', 'jf-reconnect-feedback', 'notif-channels-feedback',
  'domain-recovery-feedback', 'hosts-feedback',
  'jf-refresh-feedback', 'hooks-feedback', 'naming-feedback',
  'output-feedback', 'mcp-feedback', 'updates-feedback',
  'dw-feedback', 'dl-defaults-feedback',
];

function _feedback(id, message = '', kind = 'muted') {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = message;
  el.className = 'form-text' + (message ? ` text-${kind}` : '');
}

// Each tab fetches its own data the first time it is opened, so opening the
// modal no longer waits on the slowest section (disk usage stats every library
// path, on an NFS mount that can be asleep).
const _SETTINGS_TAB_LOADERS = {
  sorgente: () => Promise.all([loadDomainRecoverySettings(), loadDomainLastCheck(), loadHosts()]),
  // Loaded here rather than at boot. It was the one settings pane fed by a
  // prefetch the whole application waited on before it could show any page
  // at all, for data only this tab reads.
  librerie: () => loadLibraries().then(renderLibrariesList),
  associazioni: () => loadLibraryAssociations(),
  nomi: () => loadNamingTemplates(),
  // Both read the same endpoint, and _loadAppSettings() shares the promise, so
  // this is still one fetch.
  download: () => Promise.all([loadPerfSettings(), loadOutputSettings(),
                               loadDownloadWindow(), loadDownloadDefaults()]),
  accesso: () => loadJellyfinSettings(),
  notifiche: () => loadNotificationChannels(),
  hook: () => Promise.all([loadJellyfinRefresh(), loadHooks()]),
  mcp: () => loadMcpSettings(),
  aggiornamenti: () => loadUpdateSettings(),
};

// Two panes read the same endpoint. Shared per modal-open so switching between
// them does not fetch it twice; cleared alongside _settingsLoaded.
let _appSettingsPromise = null;

function _loadAppSettings() {
  if (!_appSettingsPromise) {
    _appSettingsPromise = api.get('/api/domain/settings').catch(() => null);
  }
  return _appSettingsPromise;
}

// Tabs whose panes only talk to MANAGE_SETTINGS endpoints: without it they would
// render as empty panes fed by 403s.
const _SETTINGS_TABS_NEED_MANAGE = ['sorgente', 'librerie', 'associazioni', 'nomi', 'download', 'notifiche', 'hook', 'mcp', 'aggiornamenti'];

let _settingsTab = 'sorgente';
const _settingsLoaded = new Set();

function setupSettingsTabs() {
  const tabs = document.getElementById('settings-tabs');
  if (!tabs) return;
  tabs.addEventListener('click', (e) => {
    const link = e.target.closest('[data-settings-tab]');
    if (!link) return;
    e.preventDefault();
    switchSettingsTab(link.dataset.settingsTab);
  });
}

function _visibleSettingsTabs() {
  return [...document.querySelectorAll('#settings-tabs [data-settings-tab]')]
    .filter(a => a.closest('.nav-item').style.display !== 'none')
    .map(a => a.dataset.settingsTab);
}

async function switchSettingsTab(name) {
  document.querySelectorAll('#settings-tabs [data-settings-tab]').forEach(a =>
    a.classList.toggle('active', a.dataset.settingsTab === name));
  document.querySelectorAll('[data-settings-pane]').forEach(pane => {
    pane.style.display = pane.dataset.settingsPane === name ? '' : 'none';
  });
  _settingsTab = name;
  // The tab belongs in the address. syncHash uses replaceState, which fires
  // nothing — assigning location.hash would route straight back into here.
  if (document.getElementById('page-settings')?.style.display !== 'none') syncHash('settings');
  window.scrollTo({ top: 0 });

  // Marked before awaiting, so a double click cannot fire two fetches.
  if (!_settingsLoaded.has(name)) {
    _settingsLoaded.add(name);
    await _SETTINGS_TAB_LOADERS[name]?.();
  }
}

// The sidebar's entry point. Settings is a page with an address now, so this
// navigates; the router calls openSettingsPage() back.
function openSettings() {
  navigate('settings');
}

// Reached through the router, either from openSettings() or from a pasted
// link naming a tab.
async function openSettingsPage(tab) {
  document.getElementById('domain-input').value = currentDomain;
  _SETTINGS_FEEDBACK_IDS.forEach(id => _feedback(id));
  renderLibrariesList();

  const manage = can('MANAGE_SETTINGS');
  document.querySelectorAll('#settings-tabs [data-settings-tab]').forEach(a => {
    const restricted = _SETTINGS_TABS_NEED_MANAGE.includes(a.dataset.settingsTab);
    a.closest('.nav-item').style.display = restricted && !manage ? 'none' : '';
  });

  // Cleared on every arrival so a value changed elsewhere is picked up; moving
  // between tabs while here does not refetch.
  _settingsLoaded.clear();
  _appSettingsPromise = null;
  showPage('settings');

  const tabs = _visibleSettingsTabs();
  // A tab named in the URL wins, unless the visitor cannot see it - linking
  // someone to a tab their permissions hide must not leave them on a blank
  // pane.
  const wanted = tab && tabs.includes(tab) ? tab
    : (tabs.includes('sorgente') ? 'sorgente' : tabs[0]);
  if (wanted) await switchSettingsTab(wanted);
}

// ── Canali di notifica (Apprise) ─────────────────────────────────────────────

let _notifChannels = [];

async function loadNotificationChannels() {
  try {
    const data = await api.get('/api/notification-channels');
    _notifChannels = data.channels || [];
    renderNotificationChannelsList();
  } catch (e) { console.error('loadNotificationChannels:', e); }
}

// The URL carries the bot token, so the list shows only enough of it to tell two
// channels apart. The full value stays behind the MANAGE_SETTINGS endpoint.
function _maskAppriseUrl(url) {
  const scheme = url.split('://')[0];
  return `${scheme}://…${url.slice(-4)}`;
}

// Which channels have their event picker open. Kept outside the render so
// rebuilding the list does not collapse what the user was editing.
const _expandedChannels = new Set();

// An empty list means "every event" on the server, so the picker needs a master
// switch: without it, unchecking the last box would silently mean the opposite
// of what it looks like.
function _eventSummary(ch) {
  if (!ch.events.length) return 'Tutti gli eventi';
  return ch.events.length === 1 ? '1 evento' : `${ch.events.length} eventi`;
}

function _renderEventPicker(ch) {
  const all = ch.events.length === 0;
  const groups = NOTIFICATION_EVENT_GROUPS.map(group => {
    const boxes = group.events.map(event => `
      <label class="form-check form-check-inline" style="min-width:200px">
        <input class="form-check-input" type="checkbox" value="${event}"
               data-channel="${ch.id}"
               ${all || ch.events.includes(event) ? 'checked' : ''}
               ${all ? 'disabled' : ''}
               data-change="cfg:channelEvents" data-id="${ch.id}">
        <span class="form-check-label" style="font-size:12px">
          <i class="ti ${NOTIFICATION_ICONS[event] || 'ti-bell'} me-1"></i>${NOTIFICATION_LABELS[event]}
        </span>
      </label>`).join('');
    return `
      <div class="mb-2">
        <p class="settings-section-label mb-1">${group.label}</p>
        ${boxes}
      </div>`;
  }).join('');

  return `
    <div class="ps-4 pb-2" id="notif-events-${ch.id}">
      <label class="form-check form-switch mb-2">
        <input class="form-check-input" type="checkbox" ${all ? 'checked' : ''}
               id="notif-all-events-${ch.id}"
               data-change="cfg:channelAllEvents" data-id="${ch.id}">
        <span class="form-check-label" style="font-size:12px">Tutti gli eventi</span>
      </label>
      ${groups}
    </div>`;
}

function renderNotificationChannelsList() {
  const c = document.getElementById('notif-channels-list');
  if (!c) return;
  if (!_notifChannels.length) {
    c.innerHTML = '<p class="text-muted small mb-0">Nessun canale configurato.</p>';
    return;
  }
  c.innerHTML = _notifChannels.map(ch => {
    const open = _expandedChannels.has(ch.id);
    return `
    <div class="border-bottom pb-1 mb-1">
      <div class="d-flex align-items-center gap-2 py-1">
        <label class="form-check form-switch mb-0">
          <input class="form-check-input" type="checkbox" ${ch.enabled ? 'checked' : ''}
                 data-change="cfg:channelEnabled" data-id="${ch.id}">
        </label>
        <div class="flex-fill text-truncate">
          <span style="color:var(--text)">${escapeHtml(ch.name)}</span>
          <span class="text-muted small ms-2">${escapeHtml(_maskAppriseUrl(ch.apprise_url))}</span>
        </div>
        <button type="button" class="btn btn-sm btn-ghost-secondary"
                data-action="cfg:channelPicker" data-id="${ch.id}" title="Scegli quali notifiche ricevere">
          <i class="ti ti-${open ? 'chevron-up' : 'chevron-down'} me-1"></i>${_eventSummary(ch)}
        </button>
        <button type="button" class="btn btn-sm btn-outline-secondary" data-action="cfg:testChannel" data-id="${ch.id}">
          <i class="ti ti-send me-1"></i>Test
        </button>
        <button type="button" class="btn btn-sm btn-outline-danger" data-action="cfg:deleteChannel" data-id="${ch.id}">
          <i class="ti ti-trash"></i>
        </button>
      </div>
      ${open ? _renderEventPicker(ch) : ''}
    </div>`;
  }).join('');
}

function toggleChannelEvents(id) {
  if (_expandedChannels.has(id)) _expandedChannels.delete(id);
  else _expandedChannels.add(id);
  renderNotificationChannelsList();
}

function _checkedEvents(id) {
  return [...document.querySelectorAll(`#notif-events-${id} input[data-channel="${id}"]`)]
    .filter(box => box.checked).map(box => box.value);
}

async function toggleAllChannelEvents(id, all) {
  // Turning "all" off pre-selects everything, so the user removes what they do
  // not want rather than starting from nothing.
  await _saveChannelEvents(id, all ? [] : ALL_NOTIFICATION_EVENTS.slice());
}

async function updateChannelEvents(id) {
  const chosen = _checkedEvents(id);
  if (!chosen.length) {
    // [] would be stored as "every event" — the opposite of an empty selection.
    _feedback('notif-channels-feedback', 'Seleziona almeno un evento, oppure attiva «Tutti gli eventi».', 'danger');
    renderNotificationChannelsList();
    return;
  }
  await _saveChannelEvents(id, chosen);
}

async function _saveChannelEvents(id, events) {
  try {
    const data = await api.patch(`/api/notification-channels/${id}`, {events});
    // Patched locally instead of refetching: a full reload would rebuild the
    // open picker under the cursor while the user is still clicking.
    const channel = _notifChannels.find(c => c.id === id);
    if (channel) channel.events = data.events || [];
    _feedback('notif-channels-feedback', 'Eventi aggiornati.', 'success');
    renderNotificationChannelsList();
  } catch (e) {
    _feedback('notif-channels-feedback', errText(e, 'Errore aggiornamento eventi.'), 'danger');
    // The list is refetched only on failure: local state may now disagree
    // with the server.
    if (e instanceof ApiError) await loadNotificationChannels();
  }
}

function toggleNotificationChannelForm() {
  const form = document.getElementById('notif-channel-form');
  form.style.display = form.style.display === 'none' ? '' : 'none';
}

async function saveNotificationChannel() {
  const btn = document.getElementById('notif-channel-save-btn');
  const nameEl = document.getElementById('notif-channel-name');
  const urlEl = document.getElementById('notif-channel-url');
  const name = nameEl.value.trim();
  const apprise_url = urlEl.value.trim();
  if (!name || !apprise_url) {
    _feedback('notif-channels-feedback', 'Compila nome e URL.', 'danger');
    return;
  }
  btn.disabled = true;
  _feedback('notif-channels-feedback', 'Salvataggio...');
  try {
    await api.post('/api/notification-channels', {name, apprise_url});
    nameEl.value = '';
    urlEl.value = '';
    document.getElementById('notif-channel-form').style.display = 'none';
    _feedback('notif-channels-feedback', 'Canale aggiunto.', 'success');
    await loadNotificationChannels();
  } catch (e) {
    _feedback('notif-channels-feedback', errText(e, 'Errore salvataggio.'), 'danger');
  }
  finally { btn.disabled = false; }
}

async function toggleNotificationChannel(id, enabled) {
  try {
    await api.patch(`/api/notification-channels/${id}`, {enabled});
    _feedback('notif-channels-feedback', enabled ? 'Canale attivo.' : 'Canale disattivato.', 'success');
    await loadNotificationChannels();
  } catch (e) {
    _feedback('notif-channels-feedback', errText(e, 'Errore aggiornamento.'), 'danger');
    await loadNotificationChannels();
  }
}

async function deleteNotificationChannel(id) {
  const channel = _notifChannels.find(c => c.id === id);
  if (!await scConfirm(`Eliminare il canale «${channel ? channel.name : id}»?`)) return;
  try {
    await api.del(`/api/notification-channels/${id}`);
    _feedback('notif-channels-feedback', 'Canale eliminato.', 'success');
    await loadNotificationChannels();
  } catch (e) {
    _feedback('notif-channels-feedback', errText(e, 'Errore eliminazione.'), 'danger');
  }
}

async function testNotificationChannel(id) {
  _feedback('notif-channels-feedback', 'Invio notifica di test...');
  try {
    const data = await api.post(`/api/notification-channels/${id}/test`);
    if (data.ok) {
      _feedback('notif-channels-feedback', 'Notifica di test inviata.', 'success');
      showToast('Notifica di test inviata', 'success');
    } else {
      _feedback('notif-channels-feedback', 'Invio fallito: controlla la URL.', 'danger');
    }
  } catch (e) {
    _feedback('notif-channels-feedback', errText(e, 'Invio fallito: controlla la URL.'), 'danger');
  }
}

// ── Jellyfin connection ──────────────────────────────────────────────────────

async function loadJellyfinSettings() {
  try {
    const data = await api.get('/api/auth/status');
    const connected = !!data.jellyfin_url;
    document.getElementById('jf-not-connected').style.display = connected ? 'none' : '';
    document.getElementById('jf-connected').style.display = connected ? '' : 'none';
    if (connected) {
      document.getElementById('jf-connected-url').textContent = data.jellyfin_url;
      document.getElementById('jf-reconfigure-wrap').style.display = can('MANAGE_USERS') ? '' : 'none';
    }
  } catch (e) { console.error('loadJellyfinSettings:', e); }
}

function toggleJellyfinReconfigure() {
  const form = document.getElementById('jf-reconfigure-form');
  form.style.display = form.style.display === 'none' ? '' : 'none';
}

async function connectJellyfin(reconfigure) {
  const prefix = reconfigure ? 'jf-reconf-' : 'jf-';
  const btn = document.getElementById(reconfigure ? 'jf-reconnect-btn' : 'jf-connect-btn');
  const fbId = reconfigure ? 'jf-reconnect-feedback' : 'jf-connect-feedback';
  const url = document.getElementById(prefix + 'url').value.trim();
  const username = document.getElementById(prefix + 'username').value.trim();
  const password = document.getElementById(prefix + 'password').value;
  if (!url || !username) {
    _feedback(fbId, 'Compila URL e utente amministratore.', 'danger');
    return;
  }

  btn.disabled = true;
  _feedback(fbId, 'Connessione...');
  try {
    try {
      await api.post('/api/auth/jellyfin-connect', { url, username, password });
    } catch (e) {
      _feedback(fbId, errText(e, 'Collegamento fallito.'), 'danger');
      btn.disabled = false;
      return;
    }
    // A full reload re-runs initAuth() against the now-real permission set,
    // which is simpler than patching _me and the nav in place.
    _feedback(fbId, 'Collegato. Ricaricamento...', 'success');
    window.location.reload();
  } catch (e) {
    _feedback(fbId, 'Errore di rete.', 'danger');
    btn.disabled = false;
  }
}

async function loadPerfSettings() {
  const data = await _loadAppSettings();
  if (!data) return;
  document.getElementById('setting-max-concurrent').value = data.max_concurrent_downloads ?? 3;
  document.getElementById('setting-max-workers').value = data.max_segment_workers ?? 16;
  document.getElementById('setting-watch-interval').value =
    data.series_watch_interval_minutes ?? 240;
}

// ── Output format ─────────────────────────────────────────────
//
// The defaults are spelled in the markup's <option> values rather than fetched:
// there are two of each and the server rejects anything else outright, so a
// round trip would buy nothing. Unlike the naming templates, where the default
// is a string the server owns and the placeholder has to be synced from it.

async function loadOutputSettings() {
  const data = await _loadAppSettings();
  if (!data) return;
  document.getElementById('setting-output-container').value = data.output_container || 'mkv';
  document.getElementById('setting-subtitle-mode').value = data.subtitle_mode || 'embed';
}

async function saveOutputSettings() {
  const btn = document.getElementById('save-output-btn');
  const outputContainer = document.getElementById('setting-output-container').value;
  const subtitleMode = document.getElementById('setting-subtitle-mode').value;
  btn.disabled = true;
  _feedback('output-feedback', 'Salvataggio...');
  try {
    // Only the two keys this section owns: set_app_settings merges over what is
    // stored, so it cannot clobber a change made seconds ago in another pane.
    await api.put('/api/domain/settings', {
      output_container: outputContainer,
      subtitle_mode: subtitleMode,
    });
    _feedback('output-feedback', 'Salvato.', 'success');
    showToast('Formato di uscita salvato', 'success');
  } catch (e) { _feedback('output-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function loadDomainRecoverySettings() {
  const data = await _loadAppSettings();
  if (!data) return;
  document.getElementById('domain-auto-check').checked =
    data.domain_auto_check_enabled !== false;
  document.getElementById('domain-auto-apply').checked = !!data.domain_auto_apply;
  document.getElementById('domain-check-interval').value =
    data.domain_check_interval_minutes ?? 360;
}


// AnimeUnity's host and the video host override. A blank field means the
// default, which the placeholder shows; the server reads "" as "reset".
function _fillHosts(data) {
  const au = document.getElementById('animeunity-host-input');
  au.placeholder = data.animeunity_default;
  au.value = data.animeunity_saved || '';
  document.getElementById('video-host-input').value = data.video_host || '';
}

async function loadHosts() {
  try { _fillHosts(await api.get('/api/domain/hosts')); } catch (e) { /* 403: tab hidden */ }
}

async function saveHosts() {
  const btn = document.getElementById('save-hosts-btn');
  btn.disabled = true;
  _feedback('hosts-feedback', 'Verifica in corso...');
  try {
    const data = await api.put('/api/domain/hosts', {
      animeunity: document.getElementById('animeunity-host-input').value.trim(),
      video_host: document.getElementById('video-host-input').value.trim(),
    });
    _fillHosts(data);
    _feedback('hosts-feedback', 'Salvato.', 'success');
    showToast('Host salvati', 'success');
  } catch (e) { _feedback('hosts-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

// ── Naming templates ───────────────────────────────────────────────────────────
//
// The preview is rendered by the server, using the same engine the downloader
// uses. Reimplementing it here would give two renderers that drift, and this way
// an invalid template shows its real validation error while it is being typed.

let _namingDefaults = null;
let _namingPreviewTimer = null;

function _namingInputs() {
  return [...document.querySelectorAll('[data-naming-slot]')];
}

async function loadNamingTemplates() {
  // The defaults come first: they are what every placeholder shows, and the
  // markup's hardcoded ones are only a fallback for when this fetch fails.
  // Without this the two copies drift the day a default changes server-side.
  if (!_namingDefaults) {
    try {
      _namingDefaults = (await api.get('/api/domain/settings/naming-defaults')).templates;
    } catch (e) { /* the markup's placeholders stand in */ }
  }

  const data = await _loadAppSettings();
  const templates = (data && data.naming_templates) || {};
  _namingInputs().forEach(input => {
    const slot = input.dataset.namingSlot;
    if (_namingDefaults && _namingDefaults[slot]) input.placeholder = _namingDefaults[slot];
    // Left blank when it matches the default, so the placeholder — which *is*
    // the default — stays visible, and the field reads as "nothing changed
    // here" rather than as a value somebody chose.
    const stored = templates[slot] || '';
    input.value = stored === input.placeholder ? '' : stored;
    if (!input.dataset.wired) {
      input.addEventListener('input', scheduleNamingPreview);
      input.dataset.wired = '1';
    }
  });
  refreshNamingPreview();
}

function scheduleNamingPreview() {
  clearTimeout(_namingPreviewTimer);
  _namingPreviewTimer = setTimeout(refreshNamingPreview, 200);
}

function _collectNamingTemplates() {
  // An empty field means the default, which is what its placeholder shows. The
  // server rejects an empty template outright, so the substitution happens here
  // rather than turning a blank box into a validation error.
  const templates = {};
  _namingInputs().forEach(i => {
    templates[i.dataset.namingSlot] = i.value.trim() || i.placeholder;
  });
  return templates;
}

async function refreshNamingPreview() {
  try {
    const data = await api.post('/api/domain/settings/naming-preview',
                                {templates: _collectNamingTemplates()});
    _namingInputs().forEach(input => {
      const slot = data.slots[input.dataset.namingSlot];
      const line = document.getElementById(`naming-preview-${input.dataset.namingSlot}`);
      if (!line || !slot) return;
      if (slot.error) {
        line.className = 'form-text text-danger';
        line.textContent = slot.error;
      } else {
        line.className = 'form-text';
        line.textContent = `Esempio: ${slot.preview}`;
      }
    });
  } catch (e) { /* previews are a convenience; saving still validates */ }
}

async function saveNamingTemplates() {
  const btn = document.getElementById('save-naming-btn');
  btn.disabled = true;
  _feedback('naming-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {naming_templates: _collectNamingTemplates()});
    _feedback('naming-feedback', 'Salvato.', 'success');
    showToast('Schema dei nomi salvato', 'success');
  } catch (e) { _feedback('naming-feedback', 'Errore di rete.', 'danger'); }
  finally { btn.disabled = false; }
}

async function resetNamingTemplates() {
  if (!await scConfirm('Ripristinare lo schema dei nomi predefinito?')) return;
  // Blank means default, so restoring is emptying every field.
  _namingInputs().forEach(input => { input.value = ''; });
  refreshNamingPreview();
  _feedback('naming-feedback', 'Predefiniti ripristinati: premi Salva per applicarli.');
}


// ── Post-download hooks ────────────────────────────────────────────────────────
//
// Webhooks only: open mode grants MANAGE_SETTINGS to every anonymous visitor, so
// a shell hook would be remote code execution for whoever can reach the panel.
// See app/downloads_hooks.py.

let _hooks = [];

const HOOK_EVENT_LABELS = {
  done: 'Completato',
  error: 'Fallito',
  cancelled: 'Annullato',
};

async function loadJellyfinRefresh() {
  const data = await _loadAppSettings();
  if (!data) return;
  document.getElementById('jf-refresh-on-download').checked =
    !!data.jellyfin_refresh_on_download;

}

// Set from the hooks payload, which reports whether the refresh has credentials
// to use. Inferring it from the auth status would report an installation that
// skipped the wizard and connected Jellyfin later as unconnected.
function renderJellyfinRefreshAvailability(connected) {
  const toggle = document.getElementById('jf-refresh-on-download');
  if (!toggle) return;
  toggle.disabled = !connected;
  document.getElementById('jf-refresh-status').textContent = connected
    ? ''
    : 'Jellyfin non è collegato: collegalo da Accesso e utenti perché questa opzione abbia effetto.';
}

async function saveJellyfinRefresh() {
  const btn = document.getElementById('save-jf-refresh-btn');
  btn.disabled = true;
  _feedback('jf-refresh-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      jellyfin_refresh_on_download:
        document.getElementById('jf-refresh-on-download').checked,
    });
    _feedback('jf-refresh-feedback', 'Salvato.', 'success');
    showToast('Impostazione salvata', 'success');
  } catch (e) { _feedback('jf-refresh-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function loadHooks() {
  try {
    const data = await api.get('/api/download-hooks');
    _hooks = data.hooks || [];
    renderJellyfinRefreshAvailability(!!data.jellyfin_connected);
    renderHooksList();
  } catch (e) { /* the list simply stays as it was */ }
}

function _hookEventSummary(hook) {
  // An empty list means every event — the same convention the notification
  // channels use, and the one thing here that is easy to read backwards.
  if (!hook.events || !hook.events.length) return 'Tutti gli esiti';
  return hook.events.map(e => HOOK_EVENT_LABELS[e] || e).join(', ');
}

function renderHooksList() {
  const container = document.getElementById('hooks-list');
  if (!_hooks.length) {
    container.innerHTML = '<p class="text-muted small mb-0">Nessun webhook configurato.</p>';
    return;
  }
  container.innerHTML = _hooks.map(hook => `
    <div class="border-bottom pb-1 mb-1">
      <div class="d-flex align-items-center gap-2 py-1">
        <label class="form-check form-switch mb-0">
          <input class="form-check-input" type="checkbox" ${hook.enabled ? 'checked' : ''}
                 data-change="cfg:hookEnabled" data-id="${hook.id}">
        </label>
        <div class="flex-fill text-truncate">
          <span style="color:var(--text)">${escapeHtml(hook.name)}</span>
          <span class="text-muted small ms-2">${escapeHtml(hook.method)} ${escapeHtml(hook.url_masked || '')}</span>
        </div>
        <span class="badge bg-secondary-lt">${escapeHtml(_hookEventSummary(hook))}</span>
        <button class="btn btn-sm btn-outline-secondary" data-action="cfg:testHook" data-id="${hook.id}">
          <i class="ti ti-send me-1"></i>Test
        </button>
        <button class="btn btn-sm btn-outline-danger" data-action="cfg:deleteHook" data-id="${hook.id}">
          <i class="ti ti-trash"></i>
        </button>
      </div>
    </div>`).join('');
}

function toggleHookForm() {
  const form = document.getElementById('hook-form');
  form.style.display = form.style.display === 'none' ? '' : 'none';
}

async function saveHook() {
  const btn = document.getElementById('hook-save-btn');
  const name = document.getElementById('hook-name').value.trim();
  const url = document.getElementById('hook-url').value.trim();
  if (!name || !url) {
    _feedback('hooks-feedback', 'Nome e URL sono obbligatori.', 'danger'); return;
  }
  btn.disabled = true;
  _feedback('hooks-feedback', 'Salvataggio...');
  try {
    await api.post('/api/download-hooks', {
      name, url,
      method: document.getElementById('hook-method').value,
      body_template: document.getElementById('hook-body').value,
    });
    document.getElementById('hook-name').value = '';
    document.getElementById('hook-url').value = '';
    document.getElementById('hook-body').value = '';
    document.getElementById('hook-form').style.display = 'none';
    _feedback('hooks-feedback', 'Aggiunto.', 'success');
    await loadHooks();
  } catch (e) { _feedback('hooks-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function toggleHook(id, enabled) {
  try {
    await api.patch(`/api/download-hooks/${id}`, {enabled});
  } catch (e) { _feedback('hooks-feedback', errText(e), 'danger'); }
  await loadHooks();
}

async function deleteHook(id) {
  if (!await scConfirm('Eliminare questo webhook?')) return;
  try {
    await api.del(`/api/download-hooks/${id}`);
    await loadHooks();
  } catch (e) { _feedback('hooks-feedback', errText(e), 'danger'); }
}

async function testHook(id) {
  _feedback('hooks-feedback', 'Invio chiamata di prova...');
  try {
    const data = await api.post(`/api/download-hooks/${id}/test`);
    // Only an outcome and a status code come back: the panel never relays what
    // the other end said.
    if (data.ok) {
      _feedback('hooks-feedback', `Riuscito (HTTP ${data.status}).`, 'success');
      showToast('Webhook raggiunto', 'success');
    } else {
      _feedback('hooks-feedback',
        data.status ? `Fallito (HTTP ${data.status}).` : 'Nessuna risposta.', 'danger');
    }
  } catch (e) { _feedback('hooks-feedback', 'Errore di rete.', 'danger'); }
}

// ── Post-download hooks end ────────────────────────────────────────────────────

async function saveDomainRecovery() {
  const btn = document.getElementById('save-domain-recovery-btn');
  const interval = parseInt(document.getElementById('domain-check-interval').value, 10);
  if (!(interval >= 30 && interval <= 1440)) {
    _feedback('domain-recovery-feedback', 'Intervallo tra 30 e 1440 minuti.', 'danger');
    return;
  }
  const autoApply = document.getElementById('domain-auto-apply').checked;
  // Turning this on hands a page we do not control the ability to move the
  // panel's source. Worth one deliberate click.
  if (autoApply && !await scConfirm(
      'Con l\'applicazione automatica il pannello adotta il dominio trovato senza chiedere. ' +
      'Verranno accettati solo domini verificati e con un nome riconosciuto. Continuare?')) {
    return;
  }
  btn.disabled = true;
  _feedback('domain-recovery-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      domain_auto_check_enabled: document.getElementById('domain-auto-check').checked,
      domain_auto_apply: autoApply,
      domain_check_interval_minutes: interval,
    });
    _feedback('domain-recovery-feedback', 'Salvato.', 'success');
    showToast('Impostazioni salvate', 'success');
  } catch (e) { _feedback('domain-recovery-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

// What a check found, as [text, kind]. Red is kept for a check that could not
// do its job: a domain that does not answer with nothing to replace it is a
// warning, since the panel did look and there is nothing more it can do.
function _domainCheckMessage(data) {
  if (data.applied) return [`Applicato ${data.candidate}.`, 'success'];
  if (data.candidate) return [`Trovato ${data.candidate}: da applicare.`, 'success'];

  // Rejections are shown rather than swallowed: a rebranded source and an
  // edited page look identical from here, and only a person can tell them apart.
  const why = (data.rejected || []).map(r => `${r.host} (${r.reason})`).join(', ');
  const found = {
    rejected: `Nessun dominio adottabile. Scartati: ${why}.`,
    only_current: 'La pagina esterna riporta solo il dominio già configurato.',
    empty: 'La pagina esterna non riporta nessun dominio.',
    page_error: 'Impossibile leggere la pagina esterna con i domini: riprova più tardi.',
  }[data.outcome] || '';

  const current = data.current_ok
    ? 'Il dominio attuale risponde.'
    : data.current
      ? `Il dominio attuale (${data.current}) non risponde come previsto.`
      : 'Nessun dominio configurato.';
  const kind = data.outcome === 'page_error' ? 'danger'
    : data.current_ok ? 'success' : 'warning';
  return [found ? `${current} ${found}` : current, kind];
}

async function loadDomainLastCheck() {
  const el = document.getElementById('domain-last-check');
  if (!el) return;
  try {
    const { last_check: last } = await api.get('/api/domain/candidate');
    el.textContent = last
      ? `Ultimo controllo: ${new Date(last.at * 1000).toLocaleString('it-IT')}. ${_domainCheckMessage(last)[0]}`
      : 'Nessun controllo dall\'avvio del pannello.';
  } catch (e) { el.textContent = ''; }
}

async function checkDomainNow() {
  const btn = document.getElementById('domain-check-btn');
  btn.disabled = true;
  _feedback('domain-recovery-feedback', 'Controllo in corso...');
  try {
    let data;
    try {
      data = await api.post('/api/domain/check');
    } catch (e) {
      _feedback('domain-recovery-feedback', errText(e, 'Controllo fallito.'), 'danger');
      return;
    }
    _feedback('domain-recovery-feedback', ..._domainCheckMessage(data));
    if (data.applied) await loadDomainStatus();
    await loadDomainLastCheck();
    await loadDomainCandidate();
  } catch (e) { _feedback('domain-recovery-feedback', 'Errore di rete.', 'danger'); }
  finally { btn.disabled = false; }
}

// ── Orari dei download (#54) ─────────────────────────────────────────────────
//
// Seven rows by twenty-four hours, painted with the pointer: press on a cell
// and drag, and every cell crossed takes the value the first one flipped to.
// pointermove + elementFromPoint rather than pointerenter, because a touch
// pointer is captured by the cell it started on and enters nothing else.
//
// The hours are the browser's local hours, and its timezone travels with them:
// the server judges the grid in that zone, not in its own (usually UTC).

const _DW_DAYS = ['Lun', 'Mar', 'Mer', 'Gio', 'Ven', 'Sab', 'Dom'];
let _dwGrid = Array.from({ length: 7 }, () => Array(24).fill(false));
let _dwPaint = null;      // the value being painted while the pointer is down
let _dwWired = false;

function _browserZone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ''; }
  catch { return ''; }
}

function _dwRender() {
  const el = document.getElementById('dw-grid');
  if (!el) return;
  const hours = Array.from({ length: 24 }, (_, h) =>
    `<div class="dw-head" data-dw-hour="${h}" title="Tutta la colonna">${String(h).padStart(2, '0')}</div>`).join('');
  const rows = _dwGrid.map((day, d) =>
    `<div class="dw-day" data-dw-day="${d}" title="Tutta la riga">${_DW_DAYS[d]}</div>`
    + day.map((on, h) => `<div class="dw-cell${on ? ' is-on' : ''}" data-dw-cell="${d},${h}"
         title="${_DW_DAYS[d]} ${String(h).padStart(2, '0')}:00–${String((h + 1) % 24).padStart(2, '0')}:00"></div>`).join('')
  ).join('');
  el.innerHTML = `<div></div>${hours}${rows}`;
  el.classList.toggle('is-disabled', !document.getElementById('dw-enabled')?.checked);
  if (!_dwWired) _dwWire(el);
}

function _dwSetCell(cell, value) {
  const [d, h] = cell.dataset.dwCell.split(',').map(Number);
  if (_dwGrid[d][h] === value) return;
  _dwGrid[d][h] = value;
  cell.classList.toggle('is-on', value);
}

function _dwWire(el) {
  _dwWired = true;
  el.addEventListener('pointerdown', e => {
    const cell = e.target.closest('.dw-cell');
    if (cell) {
      e.preventDefault();
      cell.releasePointerCapture?.(e.pointerId);
      const [d, h] = cell.dataset.dwCell.split(',').map(Number);
      _dwPaint = !_dwGrid[d][h];
      _dwSetCell(cell, _dwPaint);
      return;
    }
    const day = e.target.closest('[data-dw-day]');
    const hour = e.target.closest('[data-dw-hour]');
    if (day) {
      const d = Number(day.dataset.dwDay);
      const value = !_dwGrid[d].every(Boolean);
      _dwGrid[d] = Array(24).fill(value);
      _dwRender();
    } else if (hour) {
      const h = Number(hour.dataset.dwHour);
      const value = !_dwGrid.every(day => day[h]);
      _dwGrid.forEach(day => { day[h] = value; });
      _dwRender();
    }
  });
  el.addEventListener('pointermove', e => {
    if (_dwPaint === null) return;
    const cell = document.elementFromPoint(e.clientX, e.clientY)?.closest?.('.dw-cell');
    if (cell && el.contains(cell)) _dwSetCell(cell, _dwPaint);
  });
  const stop = () => { _dwPaint = null; };
  window.addEventListener('pointerup', stop);
  window.addEventListener('pointercancel', stop);
  document.getElementById('dw-enabled')?.addEventListener('change', () =>
    el.classList.toggle('is-disabled', !document.getElementById('dw-enabled').checked));
}

function dwPreset(name) {
  _dwGrid = Array.from({ length: 7 }, () =>
    Array.from({ length: 24 }, (_, h) => name === 'all' || (name === 'nights' && h < 7)));
  _dwRender();
}

async function loadDownloadWindow() {
  const data = await _loadAppSettings();
  if (!data) return;
  const stored = Array.isArray(data.download_window) && data.download_window.length === 7
    ? data.download_window : Array.from({ length: 7 }, () => [0, 1, 2, 3, 4, 5, 6]);
  _dwGrid = stored.map(hours => Array.from({ length: 24 }, (_, h) => hours.includes(h)));
  document.getElementById('dw-enabled').checked = !!data.download_window_enabled;
  const here = _browserZone();
  const saved = data.download_window_timezone || '';
  document.getElementById('dw-zone').textContent = saved && saved !== here
    ? `Orari salvati nel fuso ${saved}. Salvando ora passeranno al fuso di questo browser, ${here || 'quello del server'}.`
    : `Ore nel fuso orario ${here || 'del server'}.`;
  _dwRender();
}

async function saveDownloadWindow() {
  const btn = document.getElementById('save-dw-btn');
  const enabled = document.getElementById('dw-enabled').checked;
  const grid = _dwGrid.map(day => day.flatMap((on, h) => on ? [h] : []));
  if (enabled && !grid.some(day => day.length)) {
    _feedback('dw-feedback', 'Nessuna ora selezionata: i download non partirebbero mai.', 'danger');
    return;
  }
  btn.disabled = true;
  _feedback('dw-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      download_window_enabled: enabled,
      download_window: grid,
      download_window_timezone: _browserZone(),
    });
    resetDownloadPrefs();
    _feedback('dw-feedback', 'Salvato.', 'success');
    showToast('Orari dei download salvati', 'success');
    document.getElementById('dw-zone').textContent = `Ore nel fuso orario ${_browserZone() || 'del server'}.`;
  } catch (e) { _feedback('dw-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

// ── Lingue predefinite (#55) ─────────────────────────────────────────────────
//
// Toggles, kept in the order they were switched on: the first audio language is
// the file's main track, and an anime's version.

let _dlDefaults = { audio: ['ita'], subs: ['forced-ita', 'eng'] };

function _dlRenderDefaults() {
  const known = Object.keys(LANG_NAMES);
  const options = {
    audio: [...new Set([..._dlDefaults.audio, ...known])],
    subs: [...new Set(['forced-ita', ..._dlDefaults.subs, ...known])],
  };
  for (const which of ['audio', 'subs']) {
    const picked = _dlDefaults[which];
    const el = document.getElementById(which === 'audio' ? 'dl-default-audio' : 'dl-default-subs');
    el.innerHTML = options[which].map(code => {
      const i = picked.indexOf(code);
      const n = which === 'audio' && i >= 0 && picked.length > 1 ? `<span class="dl-lang-n">${i + 1}</span>` : '';
      return `<button type="button" class="th-track dl-lang-chip${i >= 0 ? ' on' : ''}"
                data-action="dl:toggleLang" data-which="${which}" data-code="${escapeHtml(code)}">${escapeHtml(langName(code))}${n}</button>`;
    }).join('');
  }
}

function dlToggleLang(which, code) {
  const list = _dlDefaults[which];
  _dlDefaults[which] = list.includes(code) ? list.filter(c => c !== code) : [...list, code];
  _dlRenderDefaults();
}

async function loadDownloadDefaults() {
  const data = await _loadAppSettings();
  if (!data) return;
  _dlDefaults = {
    audio: [...(data.default_audio_languages || ['ita'])],
    subs: [...(data.default_subtitle_languages || [])],
  };
  _dlRenderDefaults();
}

async function saveDownloadDefaults() {
  const btn = document.getElementById('save-dl-defaults-btn');
  if (!_dlDefaults.audio.length) {
    _feedback('dl-defaults-feedback', 'Scegli almeno una lingua audio.', 'danger');
    return;
  }
  btn.disabled = true;
  _feedback('dl-defaults-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      default_audio_languages: _dlDefaults.audio,
      default_subtitle_languages: _dlDefaults.subs,
    });
    resetDownloadPrefs();
    _feedback('dl-defaults-feedback', 'Salvato.', 'success');
    showToast('Lingue predefinite salvate', 'success');
  } catch (e) { _feedback('dl-defaults-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function savePerfSettings() {
  const btn = document.getElementById('save-perf-btn');
  const concurrent = parseInt(document.getElementById('setting-max-concurrent').value, 10);
  const workers = parseInt(document.getElementById('setting-max-workers').value, 10);
  const watchInterval = parseInt(document.getElementById('setting-watch-interval').value, 10);
  if (!concurrent || !workers || !watchInterval) {
    _feedback('perf-settings-feedback', 'Valori non validi.', 'danger'); return;
  }
  btn.disabled = true;
  _feedback('perf-settings-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      max_concurrent_downloads: concurrent,
      max_segment_workers: workers,
      series_watch_interval_minutes: watchInterval,
    });
    _feedback('perf-settings-feedback', 'Salvato.', 'success');
    showToast('Performance salvate', 'success');
  } catch (e) { _feedback('perf-settings-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function saveDomain() {
  const domain = document.getElementById('domain-input').value.trim();
  const btn = document.getElementById('save-domain-btn');
  if (!domain) { _feedback('domain-feedback', 'Inserisci un domain.', 'danger'); return; }
  btn.disabled = true;
  _feedback('domain-feedback', 'Verifica in corso...');
  try {
    const data = await api.put('/api/domain', {domain});
    currentDomain = data.domain; currentVersion = data.version;
    _feedback('domain-feedback', `OK — versione ${data.version}`, 'success');
    const badge = document.getElementById('domain-badge');
    badge.className = 'badge bg-success';
    badge.textContent = data.domain;
    showToast('Domain salvato', 'success');
  } catch(e) {
    _feedback('domain-feedback', 'Errore di rete', 'danger');
  } finally { btn.disabled = false; }
}

// ── Libraries ──────────────────────────────────────────────────────────────────

async function loadLibraries() {
  try {
    const data = await api.get('/api/domain/libraries');
    _libraries = data.libraries || [];
    const excl = (data.excluded_folders || []).join(', ');
    const inp = document.getElementById('excluded-input');
    if (inp) inp.value = excl;
  } catch(e) { console.error('loadLibraries:', e); }
}
const _LIB_TYPE_OPTIONS = [{value:'film',label:'Film'},{value:'tv',label:'Serie TV'},{value:'anime',label:'Anime'}];
function renderLibrariesList() {
  const c = document.getElementById('libraries-list');
  if (!c) return;
  if (!_libraries.length) { c.innerHTML = '<p class="text-muted small mb-0">Nessuna libreria.</p>'; return; }
  const usedTypes = _libraries.map(l => l.type);
  c.innerHTML = _libraries.map((lib, i) => {
    const opts = _LIB_TYPE_OPTIONS.map(o => {
      const disabled = o.value !== lib.type && usedTypes.some((t,j) => j !== i && t === o.value) ? 'disabled' : '';
      const selected = o.value === lib.type ? 'selected' : '';
      return `<option value="${o.value}" ${selected} ${disabled}>${o.label}</option>`;
    }).join('');
    return `
    <div class="row g-2 mb-2 align-items-center">
      <div class="col-4"><select class="form-select form-select-sm" id="lib-type-${i}"><option value="">Tipo...</option>${opts}</select></div>
      <div class="col"><input type="text" class="form-control form-control-sm" id="lib-path-${i}" value="${escapeHtml(lib.path)}" placeholder="/srv/nfs/films"></div>
      <div class="col-auto"><button class="btn btn-sm btn-outline-danger" data-action="cfg:removeLibrary" data-index="${i}"><i class="ti ti-trash"></i></button></div>
    </div>`;
  }).join('');
}
function _syncLibs() {
  _libraries = _libraries.map((_,i) => ({
    type: document.getElementById(`lib-type-${i}`)?.value||'',
    path: document.getElementById(`lib-path-${i}`)?.value||'',
  }));
}
function addLibrary() {
  _syncLibs(); _libraries.push({type:'',path:''}); renderLibrariesList();
  document.getElementById(`lib-path-${_libraries.length-1}`)?.focus();
}
function removeLibrary(idx) { _syncLibs(); _libraries.splice(idx,1); renderLibrariesList(); }
async function saveLibraries() {
  const updated = _libraries.map((_,i) => ({
    type:(document.getElementById(`lib-type-${i}`)?.value||'').trim(),
    path:(document.getElementById(`lib-path-${i}`)?.value||'').trim(),
  })).filter(l => l.type && l.path);
  const excluded = (document.getElementById('excluded-input')?.value||'').split(',').map(s=>s.trim()).filter(Boolean);
  const btn = document.getElementById('save-libraries-btn');
  btn.disabled = true;
  _feedback('libraries-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/libraries', {libraries:updated, excluded_folders:excluded});
    _libraries = updated;
    renderLibrariesList();
    _feedback('libraries-feedback', 'Salvato.', 'success');
    showToast('Librerie salvate','success');
  } catch(e) { _feedback('libraries-feedback', errText(e), 'danger'); }
  finally { btn.disabled = false; }
}


// ── MCP server ───────────────────────────────────────────────────────────────

// The address an MCP client should use: wherever this page was reached from,
// which behind a reverse proxy is the public HTTPS name.
function _mcpUrl(path) {
  return `${window.location.origin}${path || '/mcp'}`;
}

function _renderMcpSnippet(path, token) {
  const snippet = {
    mcpServers: {
      streamingcommunity: {
        type: 'http',
        url: _mcpUrl(path),
        headers: { Authorization: `Bearer ${token || '<TOKEN>'}` },
      },
    },
  };
  document.getElementById('mcp-config-snippet').textContent = JSON.stringify(snippet, null, 2);
}

let _mcpPath = '/mcp';

async function loadMcpSettings() {
  _feedback('mcp-feedback', '');
  try {
    const status = await api.get('/api/mcp/status');
    _mcpPath = status.path;
    document.getElementById('setting-mcp-enabled').checked = !!status.enabled;
    const tokenStatus = document.getElementById('mcp-token-status');
    if (!status.has_token) {
      tokenStatus.textContent = 'Nessun token: genera un token perché un agente possa collegarsi.';
    } else if (!status.owner) {
      // Owner disabled or removed, or minted before Jellyfin was connected.
      tokenStatus.textContent = 'Il token non è più valido: chi l’ha generato non è più un utente attivo. Generane uno nuovo.';
    } else {
      tokenStatus.textContent = `Token attivo, generato da ${status.owner}: l’agente agisce con i suoi permessi.`;
    }
    document.getElementById('mcp-revoke-btn').style.display = status.has_token ? '' : 'none';
    document.getElementById('mcp-token-once').style.display = 'none';
    _renderMcpSnippet(_mcpPath, '');
  } catch (e) {
    _feedback('mcp-feedback', errText(e, 'Errore nel caricamento.'), 'danger');
  }
}

async function saveMcpSettings() {
  const btn = document.getElementById('save-mcp-btn');
  btn.disabled = true;
  _feedback('mcp-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      mcp_enabled: document.getElementById('setting-mcp-enabled').checked,
    });
    _appSettingsPromise = null;
    _feedback('mcp-feedback', 'Salvato.', 'success');
    showToast('Impostazione salvata', 'success');
  } catch (e) { _feedback('mcp-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function regenerateMcpToken() {
  const hadToken = document.getElementById('mcp-revoke-btn').style.display !== 'none';
  if (hadToken && !await scConfirm(
    'Generare un nuovo token? Quello attuale smette subito di funzionare: '
    + 'gli agenti che lo usano vanno riconfigurati.'
  )) return;
  try {
    const res = await api.post('/api/mcp/token', {});
    await loadMcpSettings();
    document.getElementById('mcp-token-display').value = res.token;
    document.getElementById('mcp-token-once').style.display = '';
    _renderMcpSnippet(_mcpPath, res.token);
  } catch (e) {
    _feedback('mcp-feedback', errText(e, 'Errore nella generazione del token.'), 'danger');
  }
}

async function revokeMcpToken() {
  if (!await scConfirm(
    'Revocare il token? Nessun agente potrà collegarsi finché non ne generi uno nuovo.'
  )) return;
  try {
    await api.del('/api/mcp/token');
    await loadMcpSettings();
    showToast('Token revocato', 'success');
  } catch (e) {
    _feedback('mcp-feedback', errText(e, 'Errore nella revoca.'), 'danger');
  }
}

// The clipboard API exists only in a secure context, and a panel reached at
// http://192.168.x.x is not one: there the selection-and-execCommand route is
// the only one left.
async function _copyText(text) {
  if (!text) return false;
  if (navigator.clipboard && window.isSecureContext) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* fall through */ }
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
  document.body.removeChild(ta);
  return ok;
}

async function _copyWithToast(text, what) {
  const ok = await _copyText(text);
  showToast(ok ? `${what} copiato` : 'Impossibile copiare: selezionalo a mano', ok ? 'success' : 'warning');
}


// ── New versions ─────────────────────────────────────────────────────────────

function _renderUpdateStatus(info) {
  const installed = `Versione installata: v${info.current}.`;
  let text;
  if (info.update_available) text = `${installed} Disponibile: v${info.latest}.`;
  else if (info.checked_at) text = `${installed} È la più recente.`;
  else text = `${installed} Nessun controllo ancora riuscito.`;
  if (info.checked_at) {
    text += ` Ultimo controllo: ${new Date(info.checked_at * 1000).toLocaleString('it-IT')}.`;
  }
  document.getElementById('update-status').textContent = text;
  const updater = info.updater;
  document.getElementById('updater-status').textContent = updater?.ready
    ? 'Aggiornamento dal pannello: disponibile.'
    : updater
      ? `Aggiornamento dal pannello: non disponibile. ${updater.problem}`
      : 'Aggiornamento dal pannello: servizio updater non configurato (vedi il README).';
}

async function loadUpdateSettings() {
  const [settings, info] = await Promise.all([
    _loadAppSettings(), api.get('/api/updates').catch(() => null),
  ]);
  if (settings) {
    document.getElementById('update-check-enabled').checked =
      settings.update_check_enabled !== false;
  }
  if (info) _renderUpdateStatus(info);
}

async function saveUpdateSettings() {
  const btn = document.getElementById('save-updates-btn');
  btn.disabled = true;
  _feedback('updates-feedback', 'Salvataggio...');
  try {
    await api.put('/api/domain/settings', {
      update_check_enabled: document.getElementById('update-check-enabled').checked,
    });
    _feedback('updates-feedback', 'Salvato.', 'success');
    showToast('Impostazioni salvate', 'success');
  } catch (e) { _feedback('updates-feedback', errText(e, 'Errore salvataggio.'), 'danger'); }
  finally { btn.disabled = false; }
}

async function checkUpdatesNow() {
  const btn = document.getElementById('update-check-btn');
  btn.disabled = true;
  _feedback('updates-feedback', 'Controllo in corso...');
  try {
    const info = await api.post('/api/updates/check');
    _renderUpdateStatus(info);
    renderUpdateBadge(info);
    if (info.failed) _feedback('updates-feedback', 'GitHub non ha risposto. Riprova più tardi.', 'danger');
    else if (info.update_available) _feedback('updates-feedback', `Disponibile la v${info.latest}.`, 'success');
    else _feedback('updates-feedback', 'Il pannello è aggiornato.', 'success');
  } catch (e) { _feedback('updates-feedback', errText(e, 'Controllo fallito.'), 'danger'); }
  finally { btn.disabled = false; }
}


// ── Delegated handlers ───────────────────────────────────────────────────────

registerActions({
  'settings:open':        () => openSettings(),
  'cfg:saveUpdates':      () => saveUpdateSettings(),
  'cfg:checkUpdates':     () => checkUpdatesNow(),
  'cfg:saveDomain':       () => saveDomain(),
  'cfg:saveHosts':        () => saveHosts(),
  'cfg:saveRecovery':     () => saveDomainRecovery(),
  'cfg:checkDomain':      () => checkDomainNow(),
  'cfg:addLibrary':       () => addLibrary(),
  'cfg:saveLibraries':    () => saveLibraries(),
  'cfg:removeLibrary':    d => removeLibrary(Number(d.index)),
  'cfg:saveNaming':       () => saveNamingTemplates(),
  'cfg:resetNaming':      () => resetNamingTemplates(),
  'cfg:savePerf':         () => savePerfSettings(),
  'cfg:saveOutput':       () => saveOutputSettings(),
  'dw:preset':            d => dwPreset(d.preset),
  'dw:save':              () => saveDownloadWindow(),
  'dl:toggleLang':        d => dlToggleLang(d.which, d.code),
  'dl:saveDefaults':      () => saveDownloadDefaults(),
  'cfg:jfConnect':        d => connectJellyfin(d.reconfigure === '1'),
  'cfg:jfReconfigure':    () => toggleJellyfinReconfigure(),
  'cfg:saveJfRefresh':    () => saveJellyfinRefresh(),
  'cfg:saveChannel':      () => saveNotificationChannel(),
  'cfg:toggleChannelForm': () => toggleNotificationChannelForm(),
  'cfg:channelPicker':    d => toggleChannelEvents(Number(d.id)),
  'cfg:channelEvents':    d => updateChannelEvents(Number(d.id)),
  'cfg:channelAllEvents': (d, el) => toggleAllChannelEvents(Number(d.id), el.checked),
  'cfg:channelEnabled':   (d, el) => toggleNotificationChannel(Number(d.id), el.checked),
  'cfg:testChannel':      d => testNotificationChannel(Number(d.id)),
  'cfg:deleteChannel':    d => deleteNotificationChannel(Number(d.id)),
  'cfg:saveHook':         () => saveHook(),
  'cfg:toggleHookForm':   () => toggleHookForm(),
  'cfg:hookEnabled':      (d, el) => toggleHook(Number(d.id), el.checked),
  'cfg:testHook':         d => testHook(Number(d.id)),
  'cfg:deleteHook':       d => deleteHook(Number(d.id)),
  'cfg:saveMcp':          () => saveMcpSettings(),
  'cfg:copyMcpToken':     () => _copyWithToast(document.getElementById('mcp-token-display').value, 'Token'),
  'cfg:copyMcpSnippet':   () => _copyWithToast(document.getElementById('mcp-config-snippet').textContent, 'Configurazione'),
  'cfg:regenerateMcpToken': () => regenerateMcpToken(),
  'cfg:revokeMcpToken':   () => revokeMcpToken(),
});


// The tab is a path segment, not a query parameter: it names which page of
// settings you are on, the way the title's id does.
registerPageHash('settings', {
  read: () => ({ extra: [_settingsTab] }),
});
