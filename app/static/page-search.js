/* StreamingCommunity Web Panel — page-search.js */
//
// The search page: the source selector, the query, the result grid and its
// filters, and the shelves the start page shows with the box empty.

// What a title is, in the source's own word. StreamingCommunity says movie/tv;
// AnimeUnity says movie/tv/ova/ona/special/tv_short and keeps it in media_type, beside a
// type that is always "anime". Looked up lower case so one table serves both.
// One colour per kind, so a grid can be read at a glance instead of word by word.
const KIND_BADGES = {
  movie:   {label: 'Film',     cls: 'bg-blue-lt'},
  tv:      {label: 'Serie TV', cls: 'bg-green-lt'},
  ova:     {label: 'OVA',      cls: 'bg-purple-lt'},
  ona:     {label: 'ONA',      cls: 'bg-teal-lt'},
  special: {label: 'Speciale', cls: 'bg-yellow-lt'},
  tv_short: {label: 'TV Short', cls: 'bg-teal-lt'},
  anime:   {label: 'Anime',    cls: 'bg-purple-lt'},
};
function kindBadge(item) {
  const key = String(item.media_type || item.type || '').toLowerCase();
  // An unrecognised kind is shown as it came, in a neutral colour. Folding it
  // into "TV" is exactly the bug this replaced: every anime, films included,
  // was labelled a TV series. The source's own word first — AnimeUnity has a
  // long tail of them ("TV Short" turns up in a normal search) and its own name
  // for a thing says more than the "anime" every one of its records carries.
  return KIND_BADGES[key] || {label: item.media_type || item.type || '?',
                              cls: 'bg-secondary-lt'};
}

// ── Source selector ────────────────────────────────────────────────────────────

function setSource(src) {
  currentSource = src;
  document.getElementById('src-sc').classList.toggle('active', src === 'streamingcommunity');
  document.getElementById('src-au').classList.toggle('active', src === 'animeunity');
  const input = document.getElementById('search-input');
  if (input) input.placeholder = src === 'animeunity' ? 'Cerca anime...' : 'Film, serie TV...';
  document.getElementById('search-results').innerHTML = '';
  // The kinds are each source's own vocabulary, so a filter does not carry over.
  _searchResults = [];
  _requestStatus = {};
  _searchPage = 1;
  _searchExhausted = false;
  _kindFilter = '';
  _dubOnly = false;
  renderSearchFilters();
  _setMoreVisible(false);
  // Clearing the grid and leaving the query typed is what made the selector
  // read as broken: nothing happened until you typed again.
  _rerunSearch();
  syncHash();
}

// ── Search ─────────────────────────────────────────────────────────────────────

let _searchAbort = null;
let _searchDebounceTimer = null;

function setupSearchDebounce() {
  const input = document.getElementById('search-input');
  if (!input) return;
  input.addEventListener('input', () => {
    clearTimeout(_searchDebounceTimer);
    const q = input.value.trim();
    if (q.length >= 3) {
      _searchDebounceTimer = setTimeout(() => doSearch(), 400);
    } else if (q.length === 0) {
      // Only on empty, never on one or two characters: that is somebody on
      // their way to a three-letter query, and swapping the page out from
      // under them is worse than a blank pause.
      _searchDebounceTimer = setTimeout(() => showStartPage(), 200);
    }
  });
}

function _showSearchSkeletons() {
  const container = document.getElementById('search-results');
  container.innerHTML = '';
  for (let i = 0; i < 6; i++) {
    const col = document.createElement('div');
    col.className = 'col-6 col-sm-4 col-md-3 col-lg-2';
    col.innerHTML = '<div class="skeleton skeleton-card"></div>';
    container.appendChild(col);
  }
}

// ── Result filters and paging ─────────────────────────────────────────────────

let _searchPage = 1;
let _searchExhausted = false;
let _loadingMore = false;
let _kindFilter = '';   // '' | movie | tv | ova | ona | special
let _dubOnly = false;

// Each source classifies its catalogue in its own vocabulary, so the chips are
// rebuilt when the source changes rather than offering one of them a filter the
// other cannot answer.
const KIND_FILTERS = {
  streamingcommunity: [['', 'Tutti'], ['movie', 'Film'], ['tv', 'Serie TV']],
  animeunity: [['', 'Tutti'], ['movie', 'Film'], ['tv', 'Serie TV'],
               ['ova', 'OVA'], ['ona', 'ONA'], ['special', 'Speciali'], ['tv_short', 'TV Short']],
};

function renderSearchFilters() {
  const bar = document.getElementById('search-filters');
  if (!bar) return;
  const chips = (KIND_FILTERS[currentSource] || []).map(([value, label]) =>
    `<button class="source-btn${value === _kindFilter ? ' active' : ''}" ` +
    `data-action="search:kind" data-kind="${value}">${label}</button>`).join('');
  // AnimeUnity filters by language at the source (one title, a version per
  // language since #50), so this is a real filter there and meaningless on
  // the other source.
  const dub = currentSource === 'animeunity'
    ? `<button class="source-btn${_dubOnly ? ' active' : ''}" data-action="search:dub" data-on="${_dubOnly ? '0' : '1'}">` +
      `<i class="ti ti-microphone"></i>Solo doppiati IT</button>`
    : '';
  // Pushed to the end of the bar: it changes how results look, not which.
  const views = [['grid', 'ti-layout-grid', 'Griglia'], ['list', 'ti-list', 'Elenco']]
    .map(([view, icon, label]) =>
      `<button class="source-btn${_resultsView === view ? ' active' : ''}" ` +
      `data-action="search:view" data-view="${view}" title="${label}" aria-label="${label}">` +
      `<i class="ti ${icon}"></i></button>`).join('');
  bar.innerHTML = chips + dub + `<div class="results-view">${views}</div>`;
  _applyResultsView();
}

// ── Grid or list (#35) ────────────────────────────────────────────────────────
//
// The grid truncates titles to one line, and the parts of one anime differ
// only at the end of theirs. The list is the same cards laid out as rows
// (pages.css, .results-list), so nothing else about a result changes. The
// choice is this browser's own, so it lives in localStorage and the page
// works the same without it.

const _RESULTS_VIEW_KEY = 'sc.resultsView';
let _resultsView = (() => {
  try { return localStorage.getItem(_RESULTS_VIEW_KEY) === 'list' ? 'list' : 'grid'; }
  catch (e) { return 'grid'; }
})();

function _applyResultsView() {
  const container = document.getElementById('search-results');
  if (container) container.classList.toggle('results-list', _resultsView === 'list');
}

function setResultsView(view) {
  _resultsView = view === 'list' ? 'list' : 'grid';
  try { localStorage.setItem(_RESULTS_VIEW_KEY, _resultsView); } catch (e) { /* private window */ }
  renderSearchFilters();
}

function setKindFilter(kind) {
  if (kind === _kindFilter) return;
  _kindFilter = kind;
  renderSearchFilters();
  _afterFilterChange();
}

function setDubOnly(on) {
  _dubOnly = !!on;
  renderSearchFilters();
  _afterFilterChange();
}

function _rerunSearch() {
  const input = document.getElementById('search-input');
  if (input && input.value.trim()) doSearch();
  else showStartPage();
}

// With a query the filter belongs to the source, or paging and filtering stop
// composing: a page of sixty narrowed to four in the browser would page through
// a window that has already been narrowed. On the rails there is nothing to
// page, so it is applied where the cards already are.
function _afterFilterChange() {
  syncHash();
  const input = document.getElementById('search-input');
  if (input && input.value.trim()) doSearch();
  else applyClientFilter();
}

// A plain object for api.url, which drops undefined and keeps ''. That
// distinction matters here: an empty media_type must be *absent*, not sent
// blank, so the optional filters resolve to undefined rather than ''.
function _searchParams(q, page) {
  return {
    q, source: currentSource, page: String(page),
    media_type: _kindFilter || undefined,
    // Sent only where it means something; the other source answers 422 for it.
    dubbed: (_dubOnly && currentSource === 'animeunity') ? 'true' : undefined,
  };
}

function _setMoreVisible(on) {
  const wrap = document.getElementById('search-more');
  if (wrap) wrap.style.display = on ? '' : 'none';
}

// Cards are rendered from a base index rather than from the array, so a page
// appended later indexes into the same flat _searchResults and card n keeps
// pointing at title n forever.
function renderResultCards(items, container, baseIndex,
                           wrapperClass = 'col-6 col-sm-4 col-md-3 col-lg-2') {
  items.forEach((item, i) => {
    const idx = baseIndex + i;
    const isMovie = item.type === 'movie';
    const kind = kindBadge(item);
    const year = itemYear(item);
    const score = item.score ? parseFloat(item.score).toFixed(1) : null;
    const posterUrl = item.poster
      ? (item.poster.startsWith('http') ? item.poster : `/api/image/${item.poster}`)
      : '';
    const card = document.createElement('div');
    card.className = wrapperClass;
    card.dataset.idx = String(idx);
    const posterHtml = posterUrl
      ? `<img src="${escapeHtml(posterUrl)}" alt="" onerror="posterError(this)">`
      : '';
    // Movie cards carry no status ribbon: a movie can be requested again
    // freely (denied/failed/cancelled never block it), so a "richiesto" chip
    // would just read as blocked when it is not. TV and anime keep it — their
    // status is read from the grouped request rows anyway, not per-title.
    const ribbonHtml = isMovie
      ? ''
      : `<div class="status-ribbon" data-ribbon-for="${escapeHtml(String(item.id))}"></div>`;
    // Straight from the card: the film, the whole series, every episode of an
    // anime. Only with DOWNLOAD - a requester's batch goes through the title page.
    const dlLabel = _cardDownloadLabel(item);
    const dlHtml = can('DOWNLOAD') ? `
          <button type="button" class="card-dl" data-action="search:download" data-idx="${idx}"
                  title="${dlLabel}" aria-label="${dlLabel}"><i class="ti ti-download"></i></button>` : '';
    card.innerHTML = `
      <div class="result-card" data-action="search:open" data-idx="${idx}">
        <div class="poster-wrap">
          ${posterHtml}
          <div class="poster-noimg" style="${posterUrl?'display:none':''}">&#127916;</div>
          <div class="poster-overlay"></div>
          ${ribbonHtml}
          <div class="poster-play"><i class="ti ti-player-play-filled" style="font-size:16px"></i></div>
          ${dlHtml}
        </div>
        <div class="card-meta">
          <div class="card-title-text" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</div>
          <div class="card-badges">
            <span class="badge ${kind.cls}">${escapeHtml(kind.label)}</span>
            ${score?`<span class="badge bg-yellow-lt">★ ${score}</span>`:''}
            ${year?`<span style="font-size:10px;color:var(--text-muted)">${year}</span>`:''}
          </div>
        </div>
      </div>`;
    container.appendChild(card);
  });
}

// ── Download from the card ───────────────────────────────────────────────────
//
// The same calls as the title page's main button, with the tracks it would
// have preselected: the defaults from Settings › Download (#55), matched
// against what the title actually offers. A series or an anime asks first,
// and skips what is already in the library, as the title page does by default.

function _cardDownloadLabel(item) {
  if (item.type === 'movie') return 'Scarica il film';
  if (item.type === 'anime') return isAnimeFilm(item.media_type) ? 'Scarica il film' : 'Scarica tutti gli episodi';
  return 'Scarica tutta la serie';
}

// The tracks the title page would start with, for a StreamingCommunity title.
async function _cardTracks(item) {
  let audio = _defaultAudio(), subs = _defaultSubs();
  try {
    const info = await api.get(`/api/search/languages/${item.id}`,
      { type: item.type, slug: item.slug || '', version: currentVersion || '' });
    const offered = dedupeLangs(info.audio);
    const picked = [...preferredAudioSelection(offered)];
    audio = picked.length ? picked : ['ita'];
    subs = [...preferredSubSelection(dedupeLangs(info.subtitles))];
  } catch (e) {
    // The defaults as they are: the download itself says if the source is down.
  }
  return { audio, subs };
}

async function searchCardDownload(idx, btn) {
  const item = _searchResults[idx];
  if (!item || btn.classList.contains('is-busy')) return;
  btn.classList.add('is-busy');
  try {
    await loadDownloadPrefs();
    const year = itemYear(item) || null;

    if (item.type === 'anime') {
      // One version per file: the first default language the anime has.
      const langs = item.languages || [];
      const lang = _defaultAudio().find(c => langs.includes(c)) || langs[0] || 'ita';
      const film = isAnimeFilm(item.media_type);
      if (!film && !await scConfirm(
          `Aggiungere alla coda tutti gli episodi di «${item.name}» in ${langName(lang)}? `
          + 'Quelli già in libreria vengono saltati.')) return;
      await _startBatch('/api/download/anime-all', {
        anime_id: String(item.id), anime_name: item.name,
        anime_type: item.media_type || 'tv', year,
        audio_languages: [lang], subtitle_languages: [],
        only_missing: true,
      });
      return;
    }

    await ensureDomain();
    if (item.type === 'movie') {
      const { audio, subs } = await _cardTracks(item);
      await startFilmDownload(item.id, item.name, year, null, audio, subs, item.poster);
      return;
    }

    const what = item.seasons_count > 1 ? `tutte le ${item.seasons_count} stagioni di` : 'tutta la serie';
    if (!await scConfirm(
        `Aggiungere alla coda ${what} «${item.name}»? `
        + 'Gli episodi già in libreria vengono saltati.')) return;
    const { audio, subs } = await _cardTracks(item);
    await _startBatch('/api/download/series', {
      tv_id: item.id, slug: item.slug || '', tv_name: item.name, year,
      audio_languages: audio, subtitle_languages: subs,
      only_missing: true,
    });
  } finally {
    btn.classList.remove('is-busy');
  }
}

async function doSearch(options) {
  const append = !!(options && options.append);
  const q = document.getElementById('search-input').value.trim();
  if (!q) return;
  // The boot no longer blocks routing on the domain, so a search restored
  // from the address can start before it is known. Asking costs nothing once
  // it is: ensureDomain() shares the one request.
  if (currentSource !== 'animeunity') {
    await ensureDomain();
    if (!currentDomain) { openSettings(); return; }
  }
  if (append && (_loadingMore || _searchExhausted)) return;

  if (!append) {
    // Only a fresh search cancels what is in flight. A load-more must not abort
    // itself, and must not be aborted by the debounce still pending from the
    // last keystroke.
    if (_searchAbort) _searchAbort.abort();
    _searchAbort = new AbortController();
    _searchPage = 1;
    _searchExhausted = false;
    _searchResults = [];
    _requestStatus = {};
    _setStartPageVisible(false);
  }

  const container = document.getElementById('search-results');
  const btn = document.getElementById('search-btn');
  const moreBtn = document.getElementById('search-more-btn');
  const moreLabel = moreBtn ? moreBtn.innerHTML : '';
  if (append) {
    _loadingMore = true;
    if (moreBtn) {
      moreBtn.disabled = true;
      moreBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Carico...';
    }
  } else {
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Cerca';
    _showSearchSkeletons();
    _setMoreVisible(false);
  }

  try {
    let results;
    try {
      results = await api.get('/api/search', _searchParams(q, _searchPage),
                              append ? undefined : {signal: _searchAbort.signal});
    } catch (e) {
      if (e.name === 'AbortError') throw e;   // handled by the catch below
      const detail = escapeHtml(errText(e));
      if (append) showToast(detail, 'danger');
      else container.innerHTML = `<div class="col-12"><div class="alert alert-danger">${detail}</div></div>`;
      return;
    }
    if (!append) container.innerHTML = '';

    renderResultCards(results, container, _searchResults.length);
    _searchResults = _searchResults.concat(results);
    syncHash();

    // A filtered page coming back empty means "none of that kind here", not
    // "no more results". StreamingCommunity has no filter of its own, so the
    // panel applies one per page, and the source groups its results by kind:
    // measured, a query whose first page is sixty series has its films on a
    // later one. AnimeUnity filters at the source, where the offset walks the
    // filtered catalogue, so there an empty page really is the end.
    const filterIsPerPage = currentSource !== 'animeunity' && !!_kindFilter;
    _searchExhausted = !results.length && !filterIsPerPage;

    if (!_searchResults.length) {
      container.innerHTML = '<div class="col-12"><p class="text-muted">Nessun risultato.</p></div>';
    } else if (append && !results.length) {
      showToast('Nessun altro risultato', 'info');
    }
    _setMoreVisible(!_searchExhausted);

    loadRequestStatuses(results.filter(r => r.type !== 'movie').map(r => String(r.id)));
  } catch(e) {
    if (e.name === 'AbortError') return; // cancelled by new search
    if (append) showToast('Errore di rete', 'danger');
    else container.innerHTML=`<div class="col-12"><div class="alert alert-danger">Errore: ${escapeHtml(e.message)}</div></div>`;
  } finally {
    if (append) {
      _loadingMore = false;
      if (moreBtn) { moreBtn.disabled = false; moreBtn.innerHTML = moreLabel; }
    } else {
      btn.disabled=false; btn.innerHTML='<i class="ti ti-search me-1"></i>Cerca';
    }
  }
}

async function loadMoreResults() {
  if (_loadingMore || _searchExhausted) return;
  _searchPage += 1;
  await doSearch({append: true});
}

// ── Start page ────────────────────────────────────────────────────────────────
//
// With nothing typed, the source's own front page: what is trending, what was
// added lately, today's top ten, the latest anime episodes. It is decoration, so
// it degrades to a bare search box rather than to an error banner — a red box
// where a carousel was is worse than no carousel.

let _homeAbort = null;
const _homeCache = {};   // source -> shelves, for a switch back and forth

function _setStartPageVisible(on) {
  const shelves = document.getElementById('home-shelves');
  const results = document.getElementById('search-results');
  const hero = document.getElementById('search-hero');
  if (hero) hero.style.display = on ? '' : 'none';
  if (shelves) shelves.style.display = on ? '' : 'none';
  if (results) results.style.display = on ? 'none' : '';
  if (on) _setMoreVisible(false);
}

// What happens on arriving at the search page, from the nav or from a link.
//
// With an empty box it is the start page. With a query it is that query's
// results — but only when there are none on screen, so coming back to the tab
// after a look at Download does not silently re-run the search you already
// have.
function searchPageEnter() {
  const input = document.getElementById('search-input');
  if (!input || !input.value.trim()) { showStartPage(); return; }
  if (!_searchResults.length) doSearch();
  else _setStartPageVisible(false);
}


function _shelfSkeletons() {
  const card = '<div class="shelf-item"><div class="skeleton skeleton-card"></div></div>';
  return ('<div class="shelf"><div class="shelf-rail">' + card.repeat(8) + '</div></div>').repeat(2);
}

async function showStartPage() {
  const host = document.getElementById('home-shelves');
  if (!host) return;
  if (currentSource !== 'animeunity') {
    await ensureDomain();
    if (!currentDomain) { _setStartPageVisible(false); return; }
  }

  _setStartPageVisible(true);
  if (_homeCache[currentSource]) { renderShelves(); return; }

  if (_homeAbort) _homeAbort.abort();
  _homeAbort = new AbortController();
  const source = currentSource;
  host.innerHTML = _shelfSkeletons();
  try {
    // A 409 with no domain configured throws like any other refusal, and
    // lands in the catch below, which leaves the same bare search box.
    const body = await api.get('/api/home', {source}, {signal: _homeAbort.signal});
    _homeCache[source] = body.shelves || [];
    if (source !== currentSource) return;  // switched away while it was in flight
    renderShelves();
  } catch (e) {
    if (e.name === 'AbortError') return;
    host.innerHTML = '';
  }
}

// The start page's own backdrop: a handful of titles the source is showing
// today, behind the headline. Decoration, so it is drawn from what has
// already been fetched and simply stays empty when there is nothing.
function _renderHeroArt(items) {
  const art = document.getElementById('search-hero-art');
  if (!art) return;
  const withArt = items.filter(i => i.poster);
  if (!withArt.length) { art.innerHTML = ''; return; }
  // Sampled without replacement, so the strip never repeats a title.
  const pool = [...withArt];
  const picked = [];
  while (picked.length < 7 && pool.length) {
    picked.push(pool.splice(Math.floor(Math.random() * pool.length), 1)[0]);
  }
  art.innerHTML = picked
    .map(i => `<span style="background-image:${escapeHtml(cssUrl(posterUrl(i)))}"></span>`)
    .join('');
}

function renderShelves() {
  const host = document.getElementById('home-shelves');
  const shelves = _homeCache[currentSource] || [];
  host.innerHTML = '';
  // One flat array across every rail, reset once here and appended to in order,
  // so openTitle(idx) needs no special case for the start page.
  _searchResults = [];
  _requestStatus = {};
  const ribbonIds = [];

  _shelfSyncs = [];
  shelves.forEach(shelf => {
    const section = document.createElement('div');
    section.className = 'shelf';
    section.innerHTML =
      `<div class="shelf-head"><div class="shelf-title">${escapeHtml(shelf.title)}</div></div>` +
      '<div class="shelf-rail-wrap">' +
        '<button class="shelf-arrow shelf-arrow-prev" hidden aria-label="Titoli precedenti">' +
          '<i class="ti ti-chevron-left"></i></button>' +
        '<div class="shelf-rail"></div>' +
        '<button class="shelf-arrow shelf-arrow-next" hidden aria-label="Titoli successivi">' +
          '<i class="ti ti-chevron-right"></i></button>' +
      '</div>';
    renderResultCards(shelf.items, section.querySelector('.shelf-rail'),
                      _searchResults.length, 'shelf-item');
    _searchResults = _searchResults.concat(shelf.items);
    shelf.items.forEach(i => { if (i.type !== 'movie') ribbonIds.push(String(i.id)); });
    host.appendChild(section);
    _shelfSyncs.push(_wireShelfArrows(section));
  });
  _renderHeroArt(_searchResults);

  applyClientFilter();
  loadRequestStatuses(ribbonIds);
}

// The arrows scroll a few titles at a time rather than a whole screenful: the
// rail is a browse, and losing your place in it is worse than taking two clicks.
// Each one hides itself at the end it points at, so a rail that already fits
// shows neither.
let _shelfSyncs = [];

function _wireShelfArrows(section) {
  const rail = section.querySelector('.shelf-rail');
  const prev = section.querySelector('.shelf-arrow-prev');
  const next = section.querySelector('.shelf-arrow-next');

  function step() {
    const card = rail.querySelector('.shelf-item:not(.d-none)');
    const one = (card ? card.offsetWidth : 132) + 12;   // the rail's gap
    // Three cards, unless the rail is too narrow to show three — then as many
    // as fit, and never less than one.
    return Math.max(one, Math.min(one * 3, Math.floor(rail.clientWidth / one) * one));
  }

  function sync() {
    const max = rail.scrollWidth - rail.clientWidth;
    const scrollable = max > 4;   // a couple of pixels of rounding is not overflow
    prev.hidden = !scrollable || rail.scrollLeft <= 2;
    next.hidden = !scrollable || rail.scrollLeft >= max - 2;
  }

  prev.addEventListener('click', () => rail.scrollBy({left: -step(), behavior: 'smooth'}));
  next.addEventListener('click', () => rail.scrollBy({left: step(), behavior: 'smooth'}));
  rail.addEventListener('scroll', sync, {passive: true});
  sync();
  return sync;
}

function _syncShelfArrows() {
  _shelfSyncs.forEach(sync => sync());
}

window.addEventListener('resize', _syncShelfArrows);

function itemMatchesFilter(item) {
  if (_kindFilter &&
      String(item.media_type || item.type || '').toLowerCase() !== _kindFilter) return false;
  if (_dubOnly && currentSource === 'animeunity' && !item.dubbed) return false;
  return true;
}

// The rails are whatever the source's front page holds: there is no server-side
// variant of them to ask for, and no paging to keep honest. So the chips hide
// cards instead of refetching — instant, and it cannot desynchronise an index,
// because nothing is removed and nothing is reordered.
function applyClientFilter() {
  const host = document.getElementById('home-shelves');
  if (!host) return;
  host.querySelectorAll('.shelf').forEach(section => {
    let visible = 0;
    section.querySelectorAll('.shelf-item').forEach(card => {
      const item = _searchResults[Number(card.dataset.idx)];
      const show = !item || itemMatchesFilter(item);
      card.classList.toggle('d-none', !show);
      if (show) visible++;
    });
    section.classList.toggle('d-none', visible === 0);
  });
  _syncShelfArrows();
}

// ── Request status on the result cards ─────────────────────────────────────────
//
// The one thing worth taking from Seerr: the state of a title is readable on the
// card itself, without opening anything.

const STATUS_RIBBONS = {
  pending:         { label: 'Richiesto',    cls: 'ribbon-pending',   icon: 'ti-clock' },
  approved:        { label: 'Approvato',    cls: 'ribbon-approved',  icon: 'ti-check' },
  downloading:     { label: 'In download',  cls: 'ribbon-download',  icon: 'ti-download' },
  // Not "Disponibile": the panel never learns how many episodes a series has
  // without asking the source, and this ribbon is painted from one call that
  // decorates a whole page of cards. "In libreria" is what it can actually
  // vouch for — the count says how much, instead of implying all of it.
  completed:       { label: 'In libreria',  cls: 'ribbon-available', icon: 'ti-circle-check' },
  available:       { label: 'In libreria',  cls: 'ribbon-available', icon: 'ti-circle-check' },
  denied:          { label: 'Rifiutato',    cls: 'ribbon-denied',    icon: 'ti-x' },
  failed:          { label: 'Fallito',      cls: 'ribbon-denied',    icon: 'ti-alert-triangle' },
  needs_attention: { label: 'Attenzione',   cls: 'ribbon-attention', icon: 'ti-alert-circle' },
  cancelled:       { label: 'Annullato',    cls: 'ribbon-denied',    icon: 'ti-ban' },
};

async function loadRequestStatuses(externalIds) {
  if (!externalIds.length || !(can('REQUEST') || can('DOWNLOAD'))) return;
  try {
    const statuses = await api.post('/api/requests/status',
      { source: currentSource, external_ids: externalIds });
    // Merged, not replaced. Called with only the new page's ids, an
    // assignment would wipe every ribbon already painted on the pages
    // before it, because renderRequestRibbons re-reads the whole map.
    // Staleness is bounded: _requestStatus is cleared on every fresh
    // search and on a source switch.
    Object.assign(_requestStatus, statuses);
    renderRequestRibbons();
  } catch (e) { /* the cards simply stay plain */ }
}

const IN_LIBRARY_STATUSES = new Set(['completed', 'available']);

// What the ribbon can add without overstating: one episode names itself, more
// than one is counted. The server sends season and episode_number precisely so
// this does not have to guess, and a film is never counted — it is one file,
// and films carry no ribbon anyway.
function ribbonDetail(info) {
  if (!IN_LIBRARY_STATUSES.has(info.status) || info.media_type === 'film') return '';
  const n = info.library_count || 0;
  if (n === 1 && info.season != null && info.episode_number != null) {
    const pad = v => String(v).padStart(2, '0');
    return `S${pad(info.season)}E${pad(info.episode_number)}`;
  }
  return n ? `${n} ep` : '';
}

function renderRequestRibbons() {
  document.querySelectorAll('[data-ribbon-for]').forEach(el => {
    const info = _requestStatus[el.dataset.ribbonFor];
    const style = info && STATUS_RIBBONS[info.status];
    if (!style) { el.innerHTML = ''; el.className = 'status-ribbon'; return; }
    const detail = ribbonDetail(info);
    el.className = `status-ribbon ${style.cls}`;
    el.innerHTML = `<i class="ti ${style.icon}"></i>${style.label}` +
      (detail ? `<span class="ribbon-count">${escapeHtml(detail)}</span>` : '');
  });
}


// ── Delegated handlers ───────────────────────────────────────────────────────

registerActions({
  'search:source': d => setSource(d.source),
  'search:run':    () => doSearch(),
  'search:more':   () => loadMoreResults(),
  'search:kind':   d => setKindFilter(d.kind),
  'search:dub':    d => setDubOnly(d.on === '1'),
  'search:view':   d => setResultsView(d.view),
  'search:open':   d => openTitle(Number(d.idx)),
  'search:download': (d, el) => searchCardDownload(Number(d.idx), el),
});


// ── The address ──────────────────────────────────────────────────────────────
//
// The query is the page here, so it is what the link has to carry. The page
// number is not: restoring "page 4" would mean four requests to the source
// before anything appeared, and the results of pages 1-3 are what the user
// actually wants back first.

registerPageHash('search', {
  read: () => ({
    params: {
      q: document.getElementById('search-input')?.value.trim() || null,
      src: currentSource === 'animeunity' ? 'animeunity' : null,
      type: _kindFilter || null,
      dub: _dubOnly ? '1' : null,
    },
  }),
  apply: params => {
    const input = document.getElementById('search-input');
    if (input) input.value = params.q || '';
    // Not setSource(): that clears the grid and re-runs the search, which is
    // the opposite of restoring one. Only the parts that are state.
    currentSource = params.src === 'animeunity' ? 'animeunity' : 'streamingcommunity';
    document.getElementById('src-sc')?.classList.toggle('active', currentSource === 'streamingcommunity');
    document.getElementById('src-au')?.classList.toggle('active', currentSource === 'animeunity');
    if (input) input.placeholder = currentSource === 'animeunity' ? 'Cerca anime...' : 'Film, serie TV...';
    _kindFilter = params.type || '';
    _dubOnly = params.dub === '1';
    _searchResults = [];
    _searchPage = 1;
    _searchExhausted = false;
    renderSearchFilters();
  },
});
