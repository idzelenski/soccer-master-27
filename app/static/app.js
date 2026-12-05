const app = document.getElementById('app');
const toastRoot = document.getElementById('toast-root');
let sm27TouchStartX = 0;
let sm27TouchStartY = 0;
document.addEventListener('touchstart', function(event) {
  if (event.touches.length !== 1) return;
  sm27TouchStartX = event.touches[0].clientX;
  sm27TouchStartY = event.touches[0].clientY;
}, {passive:true});
document.addEventListener('touchmove', function(event) {
  if (event.touches.length !== 1) return;
  const dx = event.touches[0].clientX - sm27TouchStartX;
  const dy = event.touches[0].clientY - sm27TouchStartY;
  if (Math.abs(dx) > Math.abs(dy)) return;
  const scrollable = event.target.closest('.player-modal,.player-modal-backdrop');
  if (scrollable && scrollable.scrollHeight > scrollable.clientHeight + 1) {
    const atTop = scrollable.scrollTop <= 0;
    const atBottom = scrollable.scrollTop + scrollable.clientHeight >= scrollable.scrollHeight - 1;
    if ((atTop && dy > 0) || (atBottom && dy < 0)) event.preventDefault();
    return;
  }
  const y = window.scrollY || document.documentElement.scrollTop || 0;
  const maxY = document.documentElement.scrollHeight - window.innerHeight;
  if ((y <= 0 && dy > 0) || (y >= maxY - 1 && dy < 0)) event.preventDefault();
}, {passive:false});
const state = { manager: null, save: null, summary: null, clubs: [], leagues: [], tab: 'home', squad: [], fixtures: [], tactics: null, search: '', league: '', clubTotal: 0, clubOffset: 0, calendarMonth: null, calendarRefreshPending: false, selectedCalendarDate: null, calendarSimulation: null, selectedTournamentId: null, selectedOtherTournamentId: null, selectedCupStageByTournament:{}, tacticSlots: [], tacticBench: [], selectedTacticSlot: null, selectedTacticPlayer: null, tacticReserve: [], tacticSettings: {}, tacticFormation: '4-3-3', tabCache: {}, tabLoads: {}, cacheEpoch: 0, preloadStarted: false, creatingSave: false, newsItems: [], marketSearch: '', marketPosition: '', marketFilters: {name:'',nationality:'',club:'',league:'',position:'',contractYear:0,freeAgents:false,ageMin:16,ageMax:50,valueMin:0,valueMax:1000000000,overallMin:40,overallMax:99,potentialMin:40,potentialMax:99}, marketFilterLabels:{}, marketOptions:null, marketSubmitted:false, marketResults:{items:[],total:0} };

const CAREER_API_CACHE_DB = 'sm27-career-api-cache-v1';
const CAREER_API_CACHE_STORE = 'responses';
let careerApiCacheDbPromise = null;

function careerApiCacheScope() {
  const managerId = state.manager?.id;
  const saveId = state.save?.id;
  if (managerId === null || managerId === undefined || saveId === null || saveId === undefined) return null;
  return String(managerId) + ':' + String(saveId);
}

function careerApiCacheTtl(url) {
  let parsed;
  try { parsed = new URL(url, window.location.origin); } catch (_) { return 0; }
  if (parsed.origin !== window.location.origin) return 0;
  const path = parsed.pathname;
  if (path === '/api/dashboard') return 10000;
  if (path === '/api/squad' || path === '/api/tactics' || path === '/api/fixtures' || path === '/api/tournaments') return 15000;
  if (/^\/api\/tournaments\/[^/]+$/.test(path)) return 15000;
  if (path === '/api/news') return 10000;
  if (path === '/api/season/awards') return 30000;
  if (path === '/api/market/options') return 3600000;
  return 0;
}

function openCareerApiCache() {
  if (typeof indexedDB === 'undefined') return Promise.resolve(null);
  if (!careerApiCacheDbPromise) {
    careerApiCacheDbPromise = new Promise(resolve => {
      let request;
      try {
        request = indexedDB.open(CAREER_API_CACHE_DB, 1);
      } catch (_) {
        resolve(null);
        return;
      }
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(CAREER_API_CACHE_STORE)) {
          db.createObjectStore(CAREER_API_CACHE_STORE, {keyPath:'key'});
        }
      };
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => db.close();
        resolve(db);
      };
      request.onerror = () => resolve(null);
      request.onblocked = () => resolve(null);
    });
  }
  return careerApiCacheDbPromise;
}

async function readCareerApiCache(url, ttlMs) {
  const scope = careerApiCacheScope();
  if (!scope) return {hit:false};
  const db = await openCareerApiCache();
  if (!db) return {hit:false};
  const key = scope + '::' + url;
  return new Promise(resolve => {
    let request;
    try {
      request = db.transaction(CAREER_API_CACHE_STORE, 'readonly')
        .objectStore(CAREER_API_CACHE_STORE).get(key);
    } catch (_) {
      resolve({hit:false});
      return;
    }
    request.onsuccess = () => {
      const entry = request.result;
      if (entry && entry.scope === scope && Date.now() - entry.savedAt <= ttlMs) {
        resolve({hit:true, value:entry.value});
        return;
      }
      resolve({hit:false});
      if (entry) {
        try {
          db.transaction(CAREER_API_CACHE_STORE, 'readwrite')
            .objectStore(CAREER_API_CACHE_STORE).delete(key);
        } catch (_) { /* cache cleanup is best-effort */ }
      }
    };
    request.onerror = () => resolve({hit:false});
  });
}

async function writeCareerApiCache(url, value) {
  const scope = careerApiCacheScope();
  if (!scope) return;
  const db = await openCareerApiCache();
  if (!db) return;
  const key = scope + '::' + url;
  await new Promise(resolve => {
    let transaction;
    try {
      transaction = db.transaction(CAREER_API_CACHE_STORE, 'readwrite');
      transaction.objectStore(CAREER_API_CACHE_STORE).put({
        key, scope, savedAt:Date.now(), value
      });
    } catch (_) {
      resolve();
      return;
    }
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => resolve();
    transaction.onabort = () => resolve();
  });
}

async function clearCareerApiCache() {
  const db = await openCareerApiCache();
  if (!db) return;
  await new Promise(resolve => {
    let transaction;
    try {
      transaction = db.transaction(CAREER_API_CACHE_STORE, 'readwrite');
      transaction.objectStore(CAREER_API_CACHE_STORE).clear();
    } catch (_) {
      resolve();
      return;
    }
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => resolve();
    transaction.onabort = () => resolve();
  });
}


const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const initials = (value) => String(value || 'SM').split(/[\s-]+/).slice(0,2).map((part) => part[0] || '').join('').toUpperCase();
const normalizeSearchText = (value) => String(value ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('ru-RU');
function flagAssetUrl(code) {
  let value = String(code || '').trim().toLowerCase();
  const aliases = {
    eng:'gb-eng', sco:'gb-sct', wal:'gb-wls', nir:'gb-nir', 'gb-eng':'gb-eng', 'gb-sct':'gb-sct', 'gb-wls':'gb-wls', 'gb-nir':'gb-nir',
    bul:'bg', bgr:'bg', kos:'xk', xk:'xk',
    esp:'es', fra:'fr', deu:'de', ger:'de', bra:'br', por:'pt', prt:'pt',
    rus:'ru', ukr:'ua', ita:'it', ned:'nl', nld:'nl', bel:'be', arg:'ar',
    uru:'uy', ury:'uy', col:'co', chi:'cl', par:'py', mex:'mx', usa:'us',
    sui:'ch', che:'ch', sui:'ch', cro:'hr', hrv:'hr', gre:'gr', grc:'gr',
    den:'dk', dnk:'dk', swe:'se', nor:'no', fin:'fi', aut:'at', cze:'cz',
    svn:'si', slo:'si', svk:'sk', rou:'ro', rom:'ro', hun:'hu', pol:'pl',
    srp:'rs', ser:'rs', srb:'rs', tur:'tr', alg:'dz', mar:'ma', civ:'ci',
    nga:'ng', sen:'sn', gha:'gh', cmr:'cm', cod:'cd', dza:'dz', egy:'eg',
    tun:'tn', rsa:'za', zaf:'za', jpn:'jp', kor:'kr', irn:'ir', sau:'sa',
    ksa:'sa', aus:'au', nzl:'nz', can:'ca', crc:'cr', jam:'jm', ecu:'ec',
    bol:'bo', per:'pe', ven:'ve', bra:'br', qat:'qa', uae:'ae', isr:'il',
    alb:'al', mkd:'mk', mne:'me', bih:'ba', geo:'ge', arm:'am', aze:'az',
    kaz:'kz', uzb:'uz', idn:'id', tha:'th', chn:'cn', ind:'in', irl:'ie',
    ire:'ie', nir:'gb'
  };
  const names = {
    'almanya':'de','belcika':'be','italya':'it','avusturya':'at','hollanda':'nl',
    'guney kore':'kr','fildisi sahili':'ci','nijerya':'ng','romanya':'ro','sirbistan':'rs',
    'turkey':'tr','turkiye':'tr','cekya':'cz','portekiz':'pt','bosna-hersek':'ba',
    'france':'fr','francia':'fr','francia':'fr','espagne':'es','españa':'es',
    'spain':'es','argentina':'ar','argentin':'ar','germany':'de','allemagne':'de','brésil':'br','brasil':'br',
    'brazil':'br','italie':'it','italy':'it','portugal':'pt','portugal':'pt',
    'pays-bas':'nl','netherlands':'nl','holland':'nl','maroc':'ma','morocco':'ma',
    'sénégal':'sn','senegal':'sn','algérie':'dz','algeria':'dz',
    'angleterre':'gb-eng','england':'gb-eng','écosse':'gb-sct','scotland':'gb-sct',
    'pays de galles':'gb-wls','wales':'gb-wls','irlande':'ie','ireland':'ie','northern ireland':'gb-nir','irlande du nord':'gb-nir',
    'kosovo':'xk','russie':'ru','russia':'ru','ukraine':'ua','côte d’ivoire':'ci',
    "côte d'ivoire":'ci','ivory coast':'ci','république démocratique du congo':'cd',
    'democratic republic of the congo':'cd','rd congo':'cd','congo dr':'cd',
    'equateur':'ec','georgie':'ge','etats-unis':'us','islande':'is','algerie':'dz',
    'arabie saoudite':'sa','centrafrique':'cf','republique centrafricaine':'cf',
    'benin':'bj','burkina faso':'bf','burundi':'bi','comores':'km','republique du congo':'cg',
    'costa rica':'cr','finlande':'fi','gabon':'ga','guinee-bissau':'gw','haiti':'ht',
    'indonesie':'id','mauritanie':'mr','nigeria':'ng','niger':'ne','paraguay':'py',
    'drapeau de l angleterre':'gb','drapeau de la belgique':'be','drapeau de la cote d ivoire':'ci',
    'drapeau de la france':'fr','drapeau de la mauritanie':'mr','drapeau de la norvege':'no',
    'drapeau de la republique populaire de chine':'cn','drapeau de la suisse':'ch',
    'drapeau de la republique du congo':'cg','drapeau de la republique democratique du congo':'cd',
    'drapeau du cameroun':'cm','drapeau du chili':'cl','drapeau du ghana':'gh',
    'drapeau du maroc':'ma','drapeau du senegal':'sn'
  };
  value = value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[’']/g, ' ').replace(/\s+/g, ' ').trim();
  const stripped = value.replace(/^drapeau (?:de |du |des )?/, '').replace(/^(?:la |le |les |l )/, '').trim();
  const normalized = aliases[value] || aliases[stripped] || names[value] || names[stripped] || value;
  const safe = /^(?:[a-z]{2}|gb-(?:eng|sct|wls|nir))$/.test(normalized) ? normalized : '';
  return safe ? 'https://flagcdn.com/w80/' + safe + '.png' : '';
}
function flagImage(code) {
  const src = flagAssetUrl(code);
  if (!src) return '';
  return `<img class="national-flag" src="${src}" alt="Флаг ${esc(String(code).toUpperCase())}" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.onerror=null;this.src=this.src.replace('flagcdn.com/w80','flagcdn.com/24x18')">`;
}
const TRAINING_POSITIONS = {
  GK:[], RB:['LB','RWB'], LB:['RB','LWB'], CB:['CDM'], RWB:['RB','RM'], LWB:['LB','LM'],
  CDM:['CM','CB'], CM:['CDM','CAM'], CAM:['CM','CF'], RM:['RW','CM'], LM:['LW','CM'],
  RW:['RM','ST'], LW:['LM','ST'], ST:['CF','LW'], CF:['ST','CAM']
};
const MAX_NEGOTIATION_MONEY = 1_000_000_000;
const money = (value) => {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  if (n === 0) return '0';
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)} млрд`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)} млн`;
  if (n >= 1000) return `${Math.round(n / 1000)} тыс.`;
  return `${n}`;
};
document.addEventListener('input',event=>{
  const input=event.target;
  if(!(input instanceof HTMLInputElement)||input.type!=='number')return;
  if(!/(?:fee|wage|bonus|release|amount|cash|budget|price|transfer)/i.test(input.id))return;
  const value=Number(input.value);
  if(Number.isFinite(value)&&value>MAX_NEGOTIATION_MONEY)input.value=String(MAX_NEGOTIATION_MONEY);
});
const dateLabel = (value) => value ? new Date(value).toLocaleDateString('ru-RU',{day:'numeric',month:'short',year:'numeric'}) : '—';
const toast = (message, error = false) => {
  const node = document.createElement('div'); node.className = `toast${error ? ' error' : ''}`; node.textContent = message;
  toastRoot.appendChild(node); setTimeout(() => node.remove(), 3600);
};
async function api(url, options = {}) {
  const method = String(options.method || 'GET').toUpperCase();
  const requestEpoch = state.cacheEpoch;
  const cacheTtl = method === 'GET' ? careerApiCacheTtl(url) : 0;
  if (cacheTtl) {
    const cached = await readCareerApiCache(url, cacheTtl);
    if (cached.hit && requestEpoch === state.cacheEpoch) return cached.value;
  }

  let response;
  try {
    response = await fetch(url, { credentials: 'same-origin', headers: {'Content-Type':'application/json', ...(options.headers || {})}, ...options });
  } catch (_) {
    throw new Error('Не удалось связаться с сервером. Проверь подключение и повтори попытку.');
  }
  let data = {};
  try { data = await response.json(); } catch (_) { /* empty response */ }
  if (!response.ok) {
    const safeDetail = typeof data.detail === 'string' && !/^internal server error$/i.test(data.detail)
      ? data.detail
      : '';
    const message = response.status >= 500
      ? (safeDetail || `Ошибка сервера (${response.status}). Результат действия не подтверждён. Обнови экран перед повтором.`)
      : (data.detail || `Не удалось выполнить запрос (${response.status}).`);
    throw new Error(message);
  }
  if (method !== 'GET') {
    state.cacheEpoch += 1;
    state.tabCache = {};
    state.tabLoads = {};
    state.preloadStarted = false;
    await clearCareerApiCache();
  } else if (cacheTtl && requestEpoch === state.cacheEpoch) {
    await writeCareerApiCache(url, data);
  }
  return data;
}
function loadTabData(key, loader) {
  if (Object.prototype.hasOwnProperty.call(state.tabCache, key)) {
    return Promise.resolve(state.tabCache[key]);
  }
  if (state.tabLoads[key]) return state.tabLoads[key];
  const epoch = state.cacheEpoch;
  const pending = Promise.resolve().then(loader).then(data => {
    if (epoch === state.cacheEpoch) state.tabCache[key] = data;
    return data;
  }).finally(() => {
    if (state.tabLoads[key] === pending) delete state.tabLoads[key];
  });
  state.tabLoads[key] = pending;
  return pending;
}
function invalidateCareerTabs() {
  state.cacheEpoch += 1;
  state.tabCache = {};
  state.tabLoads = {};
  state.preloadStarted = false;
  void clearCareerApiCache();
}

async function preloadCareerTabs() {
  if (state.preloadStarted || !state.save) return;
  state.preloadStarted = true;
  const tasks = [
    loadTabData('squad', () => api('/api/squad')).then(players => { state.squad = players; }),
    loadTabData('tactics', async () => {
      const [players, tactics] = await Promise.all([
        loadTabData('squad', () => api('/api/squad')),
        api('/api/tactics')
      ]);
      return {players, tactics};
    }).then(data => { state.tactics = data.tactics; }),
    loadTabData('fixtures', () => api('/api/fixtures?limit=400')).then(rows => { state.fixtures = rows; }),
    loadTabData('tournaments', () => api('/api/tournaments'))
  ];
  const results = await Promise.allSettled(tasks);
  if (results.some(result => result.status === 'rejected')) state.preloadStarted = false;
}

function nationalityLabel(value) {
  const raw = String(value || '').trim();
  if (!raw) return 'Национальность не указана';
  const map = {
    'ARM':'Armenia','Armenie':'Armenia','Armenia':'Armenia','BLR':'Belarus','Belorusie':'Belarus','Biélorussie':'Belarus','Belorussia':'Belarus',
    'Alemania':'Germany','Allemagne':'Germany','Almanya':'Germany','Deutschland':'Germany','DEU':'Germany','GER':'Germany',
    'Angleterre':'England','ENG':'England','Espagne':'Spain','España':'Spain','ESP':'Spain','Francia':'France','FRA':'France',
    'Italie':'Italy','ITA':'Italy','Italia':'Italy','Portugal':'Portugal','POR':'Portugal','Pays-Bas':'Netherlands','Holland':'Netherlands',
    'Nederland':'Netherlands','NLD':'Netherlands','Belgique':'Belgium','BEL':'Belgium','Autriche':'Austria','AUT':'Austria',
    'Danemark':'Denmark','DEN':'Denmark','Suède':'Sweden','Sverige':'Sweden','Norvège':'Norway','Norge':'Norway',
    'Finlande':'Finland','Polska':'Poland','Pologne':'Poland','Croatie':'Croatia','Hrvatska':'Croatia','Serbie':'Serbia',
    'République tchèque':'Czechia','Czech Republic':'Czechia','Tchéquie':'Czechia','Grèce':'Greece','Turkiye':'Turkey','Türkiye':'Turkey',
    'Russie':'Russia','RUS':'Russia','Ukraine':'Ukraine','Ukraina':'Ukraine','Irlande':'Ireland','Écosse':'Scotland','Scotland':'Scotland',
    'Pays de Galles':'Wales','Wales':'Wales','Afrique du Sud':'South Africa','Brésil':'Brazil','Brasil':'Brazil','BRA':'Brazil',
    'Argentine':'Argentina','ARG':'Argentina','Côte d’Ivoire':'Ivory Coast','Côte d\'Ivoire':'Ivory Coast','Algérie':'Algeria','ALG':'Algeria',
    'Maroc':'Morocco','MAR':'Morocco','Sénégal':'Senegal','Cameroun':'Cameroon','CAM':'Cameroon','Chili':'Chile','CHI':'Chile',
    'Colombie':'Colombia','COL':'Colombia','Mexique':'Mexico','MEX':'Mexico','États-Unis':'United States','USA':'United States',
    'Japon':'Japan','JPN':'Japan','Corée du Sud':'South Korea','China':'China','Chine':'China','Australie':'Australia',
    'Géorgie':'Georgia','GEORGIA':'Georgia','Bosnie-Herzégovine':'Bosnia and Herzegovina','Bosnie-Herzegovine':'Bosnia and Herzegovina',
    'Cap-Vert':'Cape Verde','Cabo Verde':'Cape Verde','RD Congo':'DR Congo','République démocratique du Congo':'DR Congo',
    'République du Congo':'Congo','Arabie saoudite':'Saudi Arabia','Arabie-Saoudite':'Saudi Arabia','Qatar':'Qatar'
  };
  return map[raw] || raw;
}

function flagIcon(code, label = 'Флаг страны') {
  const src = flagAssetUrl(code || label);
  if (!src) return '';
  return `<img class="player-flag" src="${src}" alt="${esc(label)}" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.onerror=null;this.src=this.src.replace('flagcdn.com/w80','flagcdn.com/24x18')">`;
}
function renderToneCrystals(value) {
  const score = Math.max(0, Math.min(100, Number(value ?? 85)));
  const level = Math.max(0, Math.min(4, Math.ceil(score / 20) - 1));
  const colors = ['#ff6c79','#ffad55','#efd15c','#83d477','#58c9d8'];
  const color = colors[level];
  return '<span class="tone-crystals" role="img" aria-label="Тонус ' + score + ' из 100">' +
    '<svg viewBox="0 0 16 19" aria-hidden="true">' +
    '<path d="M8 1 14 5 12 14 8 18 4 14 2 5Z" fill="' + color + '" stroke="' + color + '" stroke-width="1"/>' +
    '<path d="M8 1 8 18M2 5 14 5M4 14 12 14" fill="none" stroke="#102117" stroke-width=".8" opacity=".65"/>' +
    '</svg></span>';
}
function renderMoodFaces(value) {
  const score = Math.max(0, Math.min(100, Number(value ?? 70)));
  const level = Math.max(0, Math.min(4, Math.ceil(score / 20) - 1));
  const colors = ['#f06b72','#f29a52','#e8c95a','#8dce72','#55c8a1'];
  const mouths = [
    'M5.5 10.8 Q8 8.4 10.5 10.8',
    'M5.5 10.5 Q8 9.6 10.5 10.5',
    'M5.5 10.5 L10.5 10.5',
    'M5.5 9.8 Q8 12.3 10.5 9.8',
    'M5 9.2 Q8 13.5 11 9.2'
  ];
  const color = colors[level];
  return '<span class="mood-faces" role="img" aria-label="Настрой ' + score + ' из 100">' +
    '<svg viewBox="0 0 16 16" aria-hidden="true">' +
    '<circle cx="8" cy="8" r="7" fill="' + color + '" stroke="' + color + '" stroke-width=".8"/>' +
    '<path d="M5.4 6.2v.2M10.6 6.2v.2' + mouths[level] + '" fill="none" stroke="#17231d" stroke-width="1.25" stroke-linecap="round"/>' +
    '</svg></span>';
}
const POSITION_TRAINING_OPTIONS = {
  GK: [], RB: ['LB','RWB'], LB: ['RB','LWB'], CB: ['CDM'],
  RWB: ['RB','RM'], LWB: ['LB','LM'], CDM: ['CM','CB'], CM: ['CDM','CAM'],
  CAM: ['CM','CF'], RM: ['RW','CM'], LM: ['LW','CM'], RW: ['RM','ST'],
  LW: ['LM','ST'], ST: ['CF','LW'], CF: ['ST','CAM']
};
function marketValueSourceLabel(player) {
  if (player.market_value_source === 'SofaScore') return 'SofaScore';
  if (player.market_value_source === 'Transfermarkt') return 'Transfermarkt';
  if (player.market_value_source === 'SM27 estimate') return 'Оценка Soccer Master';
  return 'Источник не указан';
}
const LIVERPOOL_BIRD_LOGO = 'https://raw.githubusercontent.com/JoseArroyave/football-logos/main/logos/england/Liverpool_FC.svg';
function crestLogoOverride(name, logo) {
  const identity = normalizeSearchText(name);
  if (identity.includes('liverpool')) return LIVERPOOL_BIRD_LOGO;
  return logo;
}
function crest(name, logo, size = 'normal') {
  const fallback = esc(initials(name));
  const selectedLogo = crestLogoOverride(name, logo);
  const safeLogo = typeof selectedLogo === 'string' && (/^https:\/\//i.test(selectedLogo) || selectedLogo.startsWith('/static/')) ? selectedLogo : '';
  return '<span class="crest ' + (size === 'large' ? 'crest-large' : '') + (safeLogo ? ' crest-has-logo' : '') + '" role="img" aria-label="Эмблема ' + esc(name) + '">' +
    '<span class="crest-fallback"' + (safeLogo ? ' hidden' : '') + '>' + fallback + '</span>' +
    (safeLogo ? '<img src="' + esc(safeLogo) + '" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.hidden=true;this.previousElementSibling.hidden=false">' : '') +
    '</span>';
}
function pageHead(kicker, title, description, action = '') {
  return `<div class="page-head"><div><div class="eyebrow">${esc(kicker)}</div><h1>${esc(title)}</h1><p>${esc(description || '')}</p></div>${action}</div>`;
}
function renderAuth(mode = 'login', error = '') {
  const register = mode === 'register';
  app.innerHTML = `
    <div class="auth-wrap">
      <section class="auth-hero">
        <div class="auth-brand"><div class="brand-icon">SM27</div><div><strong>SOCCER MASTER 27</strong><span>BUILD YOUR LEGACY</span></div></div>
        <div class="auth-copy"><div class="eyebrow">Сезон 2026 / 27</div><h1>Твоя команда.<br><em>Твои правила.</em></h1><p>Строй клуб, управляй составом, меняй тактику и веди команду к вершине. Каждое решение меняет твою историю.</p></div>
        <div class="auth-facts"><div><b>до 750</b>клубов в мире Soccer Master 27</div><div><b>2026/27</b>игровой сезон</div><div><b>∞</b>новые карьеры</div></div>
      </section>
      <section class="auth-card-wrap"><div class="auth-card">
        <div class="eyebrow">Добро пожаловать в Soccer Master 27</div><h2>${register ? 'Создать аккаунт' : 'С возвращением'}</h2>
        <p class="subtext">${register ? 'Создай менеджера и выбери клуб, который приведёшь к славе.' : 'Войди в аккаунт, чтобы продолжить свою карьеру.'}</p>
        <div class="auth-tabs"><button data-auth-mode="login" class="${!register?'active':''}">Войти</button><button data-auth-mode="register" class="${register?'active':''}">Регистрация</button></div>
        <form id="auth-form">
          ${register ? `<div class="form-field"><label for="auth-name">ИМЯ МЕНЕДЖЕРА</label><input id="auth-name" name="name" placeholder="Например, Иван" minlength="2" maxlength="48" required></div>` : ''}
          <div class="form-field"><label for="auth-email">EMAIL</label><input id="auth-email" name="email" type="email" placeholder="name@example.com" autocomplete="email" required></div>
          <div class="form-field"><label for="auth-password">ПАРОЛЬ</label><input id="auth-password" name="password" type="password" placeholder="Минимум 8 символов" minlength="8" autocomplete="${register?'new-password':'current-password'}" required></div>
          <div class="form-error" id="auth-error">${esc(error)}</div>
          <button class="btn-primary block" type="submit">${register ? 'Создать аккаунт →' : 'Войти в игру →'}</button>
        </form>
        <div class="form-foot">Продолжая, ты создаёшь игровое сохранение в Soccer Master 27.<br>Не используй пароль от других сервисов.</div>
      </div></section>
    </div>`;
  document.querySelectorAll('[data-auth-mode]').forEach((button) => button.addEventListener('click', () => renderAuth(button.dataset.authMode)));
  document.getElementById('auth-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = Object.fromEntries(form.entries());
    const target = register ? '/api/auth/register' : '/api/auth/login';
    const submit = event.currentTarget.querySelector('button[type="submit"]'); submit.disabled = true; submit.textContent = 'Подключаемся…';
    try {
      await api(target, {method:'POST', body: JSON.stringify(body)});
      await start();
    } catch (err) {
      const errorNode = document.getElementById('auth-error'); if (errorNode) errorNode.textContent = err.message;
      submit.disabled = false; submit.textContent = register ? 'Создать аккаунт →' : 'Войти в игру →';
    }
  });
}
async function loadClubPage() {
  const [summary, leagues, clubsPage] = await Promise.all([
    api('/api/catalog/summary'), api('/api/catalog/leagues'), api('/api/catalog/clubs?limit=200&sort=alphabetical')
  ]);
  state.summary = summary; state.leagues = leagues; state.clubs = clubsPage.items;
  state.clubTotal = clubsPage.total; state.clubOffset = clubsPage.items.length;
  renderClubSelection();
}
function renderClubSelection() {
  const clubCards = state.clubs.map((club) => `
    <button class="club-card" data-club="${esc(club.source_id)}">
      ${crest(club.club_name, club.logo_url)}
      <span><b>${esc(club.club_name)} <i class="club-star-rating">${club.fifa_stars ? Number(club.fifa_stars).toFixed(1) + ' ★' : ''}</i></b><small>${esc(club.country || '—')} · ${esc(club.league_name || 'Лига')}</small><em>${club.has_squad ? `Состав: ${club.squad_count} игроков` : 'Игровой состав будет сформирован'}</em></span>
    </button>`).join('');
  const leagueOptions = ['<option value="">Все лиги</option>', ...state.leagues.map((league) => `<option value="${esc(league.code)}" ${state.league===league.code?'selected':''}>${esc(league.name)} · ${league.clubs}</option>`)].join('');
  app.innerHTML = `<main class="onboard">
    <div class="auth-brand"><div class="brand-icon">SM27</div><div><strong>SOCCER MASTER 27</strong><span>BUILD YOUR LEGACY</span></div><div style="margin-left:auto"><button id="logout" class="btn-quiet">Выйти</button></div></div>
    <div class="onboard-head"><div class="eyebrow">Твоя история начинается здесь</div><h1>Выбери свой <span style="color:var(--green)">клуб</span></h1><p>Управляй командой, строй тактику и создавай собственную футбольную династию.</p></div>
    <div class="filters"><input class="search-input" id="club-search" placeholder="Поиск клуба, страны или лиги…" value="${esc(state.search)}"><select class="select-input" id="league-filter">${leagueOptions}</select></div>
    <div class="club-grid" id="club-grid">${clubCards || '<div class="empty-state"><strong>Каталог ещё не загружен</strong>Запусти команду импорта, указанную в README.md</div>'}</div>
    ${state.clubTotal > state.clubs.length ? `<div style="display:flex;justify-content:center;margin:18px 0"><button class="btn-secondary" id="load-more-clubs">Показать ещё клубы (${state.clubTotal-state.clubs.length})</button></div>` : ''}
    <div class="catalog-note"><span>ⓘ</span><span>Данные текущего сезона взяты из OpenFootballBase (релиз 21.11.2026). У части клубов составы подтверждены источником, у остальных используется явно помеченный игровой состав.</span></div>
  </main>`;
  document.getElementById('logout').addEventListener('click', logout);
  document.querySelectorAll('[data-club]').forEach((button) => button.addEventListener('click', () => selectClub(button.dataset.club)));
  document.getElementById('load-more-clubs')?.addEventListener('click', loadMoreClubs);
  document.getElementById('club-search').addEventListener('input', debounce(async (event) => { state.search = event.target.value; await refreshClubList(); }, 230));
  document.getElementById('league-filter').addEventListener('change', async (event) => { state.league = event.target.value; await refreshClubList(); });
}
let searchTimer;
function debounce(fn, delay) { return (...args) => { clearTimeout(searchTimer); searchTimer = setTimeout(() => fn(...args), delay); }; }
async function refreshClubList() {
  const query = new URLSearchParams({limit:'200',q:state.search,league:state.league,sort:'alphabetical'});
  try {
    query.set('offset','0');
    const data = await api(`/api/catalog/clubs?${query.toString()}`); state.clubs = data.items; state.clubTotal = data.total; state.clubOffset = data.items.length;
    const node = document.getElementById('club-grid'); if (!node) return;
    node.innerHTML = state.clubs.map((club) => `<button class="club-card" data-club="${esc(club.source_id)}">${crest(club.club_name,club.logo_url)}<span><b>${esc(club.club_name)} <i class="club-star-rating">${club.fifa_stars ? Number(club.fifa_stars).toFixed(1) + ' ★' : ''}</i></b><small>${esc(club.country||'—')} · ${esc(club.league_name||'Лига')}</small><em>${club.has_squad?`Состав: ${club.squad_count} игроков`:'Игровой состав будет сформирован'}</em></span></button>`).join('') || '<div class="empty-state">По запросу ничего не найдено.</div>';
    node.querySelectorAll('[data-club]').forEach((button) => button.addEventListener('click', () => selectClub(button.dataset.club)));
    const oldLoadMore = document.getElementById('load-more-clubs');
    if (oldLoadMore) oldLoadMore.parentElement.remove();
    if (state.clubOffset < state.clubTotal) {
      const container = document.createElement('div'); container.style.cssText='display:flex;justify-content:center;margin:18px 0';
      container.innerHTML = `<button class="btn-secondary" id="load-more-clubs">Показать ещё клубы (${state.clubTotal-state.clubOffset})</button>`;
      document.getElementById('club-grid').after(container);
      container.querySelector('button').addEventListener('click', loadMoreClubs);
    }
  } catch (err) { toast(err.message, true); }
}
async function loadMoreClubs() {
  const button = document.getElementById('load-more-clubs'); if (!button) return;
  button.disabled = true; button.textContent = 'Загружаем…';
  try {
    const query = new URLSearchParams({limit:'200',offset:String(state.clubOffset),q:state.search,league:state.league,sort:'alphabetical'});
    const data = await api(`/api/catalog/clubs?${query.toString()}`);
    state.clubs.push(...data.items); state.clubOffset += data.items.length; state.clubTotal = data.total;
    const node = document.getElementById('club-grid');
    node.insertAdjacentHTML('beforeend', data.items.map((club) => `<button class="club-card" data-club="${esc(club.source_id)}">${crest(club.club_name,club.logo_url)}<span><b>${esc(club.club_name)} <i class="club-star-rating">${club.fifa_stars ? Number(club.fifa_stars).toFixed(1) + ' ★' : ''}</i></b><small>${esc(club.country||'—')} · ${esc(club.league_name||'Лига')}</small><em>${club.has_squad?`Состав: ${club.squad_count} игроков`:'Игровой состав будет сформирован'}</em></span></button>`).join(''));
    data.items.forEach(club => node.querySelector(`[data-club="${CSS.escape(club.source_id)}"]`)?.addEventListener('click', () => selectClub(club.source_id)));
    const parent = button.parentElement; if (state.clubOffset >= state.clubTotal) parent.remove(); else { button.disabled=false; button.textContent=`Показать ещё клубы (${state.clubTotal-state.clubOffset})`; }
  } catch(err) { button.disabled=false; button.textContent='Повторить'; toast(err.message,true); }
}
async function selectClub(sourceId) {
  if (state.creatingSave) return;
  const careerProfile=await openCareerRegistrationModal();
  if(!careerProfile)return;
  state.creatingSave = true;
  const controls = () => document.querySelectorAll('[data-club], #load-more-clubs, #club-search, #league-filter');
  controls().forEach((control) => { control.disabled = true; });
  const button = document.querySelector(`[data-club="${CSS.escape(sourceId)}"]`);
  if (button) button.setAttribute('aria-busy', 'true');

  // Give immediate feedback before the server starts creating a full career.
  const loading = document.createElement('div');
  loading.className = 'action-loading';
  loading.innerHTML = '<div class="action-loading-card"><span class="loading-spinner"></span><b>Формируем карьеру</b><small>Загружаем составы, тактику и календарь сезона…</small></div>';
  document.body.appendChild(loading);

  try {
    await api('/api/saves', {
      method: 'POST',
      body: JSON.stringify({club_source_id:sourceId,save_name:'Моя карьера',...careerProfile})
    });
    toast('Карьера создана!');
    await start();
  } catch (err) {
    // A request can fail after the database transaction has committed.
    let openedExistingSave = false;
    try {
      const me = await api('/api/me');
      state.manager = me.manager;
      if (me.save) {
        state.save = me.save;
        state.tab = 'home';
        state.cacheEpoch += 1;
        state.tabCache = {};
        state.tabLoads = {};
        state.preloadStarted = false;
        toast('Карьера уже создана — открываем её.');
        await renderCurrent();
        openedExistingSave = true;
      }
    } catch (_) {
      // Keep the original request error if reconciliation also fails.
    }
    if (!openedExistingSave) {
      toast(err.message, true);
      controls().forEach((control) => { control.disabled = false; });
    }
  } finally {
    loading.remove();
    if (button) button.removeAttribute('aria-busy');
    state.creatingSave = false;
  }
}
async function openCareerRegistrationModal() {
  let nationalities=[];
  try {
    const catalogue=await api('/api/catalog/nationalities');
    nationalities=Array.isArray(catalogue.items)?catalogue.items:[];
  } catch (error) {
    toast('Не удалось загрузить список национальностей: '+error.message,true);
    return null;
  }
  return new Promise(resolve=>{
    document.getElementById('career-registration-modal')?.remove();
    const backdrop=document.createElement('div');
    backdrop.id='career-registration-modal';
    backdrop.className='player-modal-backdrop';
    backdrop.innerHTML=`
      <form class="player-modal panel career-registration-modal">
        <button type="button" class="modal-close" data-registration-close aria-label="Закрыть">×</button>
        <div class="eyebrow">SOCCER MASTER 27 · НОВАЯ КАРЬЕРА</div>
        <h2>Регистрация тренера</h2>
        <p>Настрой профиль менеджера и финансовые условия карьеры.</p>
        <label class="negotiation-field">Имя тренера
          <input id="career-coach-name" class="search-input" type="text" minlength="2" maxlength="48" required value="${esc(state.manager?.name||'')}">
        </label>
        <div class="negotiation-fields-grid">
          <label class="negotiation-field">Возраст
            <input id="career-coach-age" class="search-input" type="number" min="18" max="90" value="40" required>
          </label>
          <label class="negotiation-field">Национальность
            <select id="career-coach-nationality" class="select-input" required>
              <option value="">Выбери национальность</option>
              ${nationalities.map(name=>'<option value="'+esc(name)+'">'+esc(name)+'</option>').join('')}
            </select>
          </label>
        </div>
        <label class="negotiation-field">Дополнительный бюджет ($)
          <input id="career-extra-budget" class="search-input" type="number" min="0" max="1000000000" step="1000000" value="0">
          <small>Добавляется к базовому бюджету клуба. Максимум — $1 млрд.</small>
        </label>
        <label class="negotiation-field">Сложность переговоров
          <select id="career-negotiation-difficulty" class="select-input">
            <option value="1">1 · Лёгкая</option>
            <option value="2">2 · Ниже средней</option>
            <option value="3" selected>3 · Нормальная</option>
            <option value="4">4 · Высокая</option>
            <option value="5">5 · Максимальная</option>
          </select>
        </label>
        <div class="negotiation-actions">
          <button type="button" class="btn-quiet" data-registration-cancel>Отмена</button>
          <button type="submit" class="btn-primary">Начать карьеру</button>
        </div>
      </form>`;
    document.body.appendChild(backdrop);
    const form=backdrop.querySelector('form');
    const finish=value=>{backdrop.remove();resolve(value);};
    backdrop.querySelectorAll('[data-registration-close],[data-registration-cancel]').forEach(button=>button.addEventListener('click',()=>finish(null)));
    backdrop.addEventListener('click',event=>{if(event.target===backdrop)finish(null);});
    form.querySelector('#career-extra-budget').addEventListener('input',event=>{
      const value=Number(event.target.value);
      if(Number.isFinite(value)&&value>MAX_NEGOTIATION_MONEY)event.target.value=String(MAX_NEGOTIATION_MONEY);
    });
    form.addEventListener('submit',event=>{
      event.preventDefault();
      if(!form.reportValidity())return;
      finish({
        coach_name:form.querySelector('#career-coach-name').value.trim(),
        coach_age:Number(form.querySelector('#career-coach-age').value),
        coach_nationality:form.querySelector('#career-coach-nationality').value.trim(),
        additional_budget:Math.min(MAX_NEGOTIATION_MONEY,Math.max(0,Math.trunc(Number(form.querySelector('#career-extra-budget').value)||0))),
        negotiation_difficulty:Number(form.querySelector('#career-negotiation-difficulty').value)
      });
    });
  });
}

const CAREER_NAV_GROUPS = [
  {id:'central',label:'Центр',icon:'⌂',tabs:[['home','Обзор'],['fixtures','Календарь'],['table','Турнирная таблица'],['other-tournaments','Другие турниры']]},
  {id:'squad',label:'Состав',icon:'♟',tabs:[['squad','Команда'],['tactics','Тактика']]},
  {id:'transfers',label:'Трансферы',icon:'⇄',tabs:[['transfers','Скаутинг'],['market-transfers','Трансферы']]},
  {id:'office',label:'Офис',icon:'▤',tabs:[['office','Клуб'],['watchlist','Список отслеживания'],['awards','Награды']]}
];
function navItems() { return CAREER_NAV_GROUPS; }
function careerGroupForTab(tab) {
  return CAREER_NAV_GROUPS.find(group => group.tabs.some(([id]) => id === tab)) || CAREER_NAV_GROUPS[0];
}
function shell(content, title = 'Обзор') {
  const name = state.manager?.name || 'Менеджер';
  const club = state.save?.club_name || 'Без клуба';
  const activeGroup = careerGroupForTab(state.tab);
  const primaryNav = CAREER_NAV_GROUPS.map(group =>
    '<button type="button" class="career-primary-item ' + (group.id === activeGroup.id ? 'active' : '') +
    '" data-main-nav="' + group.id + '"><span>' + group.icon + '</span>' + group.label + '</button>'
  ).join('');
  const secondaryNav = activeGroup.tabs.map(([id,label]) =>
    '<button type="button" class="career-secondary-item ' + (state.tab === id ? 'active' : '') +
    '" data-nav="' + id + '">' + label + '</button>'
  ).join('');
  const season = state.save?.season || '2026/27';
  const currentDate = state.save?.game_date ? dateLabel(state.save.game_date) : '';
  app.innerHTML = `<div class="career-shell">
    <header class="career-header">
      <div class="career-brand">
        <div class="brand-icon">SM27</div>
        <div><strong>SOCCER MASTER 27</strong><small>КАРЬЕРА МЕНЕДЖЕРА</small></div>
      </div>
      <div class="career-club-context">
        ${crest(club,state.save?.logo_url,'large')}
        <span><b>${esc(club)}</b><small>${esc(state.save?.league || 'Выбери клуб')}</small></span>
      </div>
      <div class="career-header-right">
        <div class="career-date"><b>${esc(season)}</b><small>${esc(currentDate)}</small></div>
        <div class="manager-chip">
          <button type="button" class="avatar profile-menu-toggle" id="profile-menu-toggle" aria-label="Меню профиля" aria-expanded="false">${esc(initials(name))}</button>
          <span class="manager-info"><b>${esc(name)}</b><small>Главный тренер</small></span>
          <div class="profile-menu" id="profile-menu" hidden>
            <button type="button" id="profile-hard-refresh"><span>⟳</span>Обновить игру</button>
            <button type="button" id="profile-restart-career"><span>↻</span>Сброс карьеры</button>
            <button type="button" id="profile-logout"><span>↪</span>Выйти</button>
          </div>
        </div>
      </div>
    </header>
    <nav class="career-primary-nav" aria-label="Основные разделы">${primaryNav}</nav>
    <nav class="career-secondary-nav" aria-label="Подразделы">${secondaryNav}</nav>
    <main class="career-main">
      <div class="career-breadcrumb"><span>Карьера</span><i>›</i><b>${esc(title)}</b></div>
      ${content}
    </main>
  </div>`;
  document.querySelectorAll('[data-main-nav]').forEach(button => button.addEventListener('click', () => {
    const group = CAREER_NAV_GROUPS.find(item => item.id === button.dataset.mainNav);
    if (!group) return;
    state.tab = group.tabs[0][0];
    renderCurrent();
  }));
  document.querySelectorAll('[data-nav]').forEach(button => button.addEventListener('click', () => {
    state.tab = button.dataset.nav;
    if (state.tab === 'fixtures') {
      state.calendarMonth = null;
      state.selectedCalendarDate = null;
      state.calendarRefreshPending = true;
      invalidateCareerTabs();
    }
    renderCurrent();
  }));
  const profileToggle = document.getElementById('profile-menu-toggle');
  const profileMenu = document.getElementById('profile-menu');
  profileToggle?.addEventListener('click', () => {
    const isOpen = !profileMenu.hidden;
    profileMenu.hidden = isOpen;
    profileToggle.setAttribute('aria-expanded', String(!isOpen));
  });
  document.getElementById('profile-hard-refresh')?.addEventListener('click', () => {
    window.location.href = window.location.pathname + '?sm27-refresh=' + Date.now();
  });
  document.getElementById('profile-restart-career')?.addEventListener('click', restartCareer);
  document.getElementById('profile-logout')?.addEventListener('click', logout);
  document.onclick = (event) => {
    if (profileMenu && !profileMenu.hidden && !event.target.closest('.manager-chip')) {
      profileMenu.hidden = true;
      profileToggle?.setAttribute('aria-expanded', 'false');
    }
  };
}
async function restartCareer() {
  if (!window.confirm('Сбросить карьеру? Все сохранения этого менеджера и игровые данные будут удалены. При выборе клуба новая карьера будет создана из базовых данных каталога Soccer Master 27.')) return;
  const button=document.getElementById('restart-career'); if(button) button.disabled=true;
  try {
    await api('/api/saves/restart',{method:'POST',body:'{}'});
    state.save=null;state.tab='home';state.tactics=null;state.squad=[];state.fixtures=[];state.selectedTournamentId=null;
    await loadClubPage();
    toast('Карьера сброшена. Выбери клуб для новой карьеры.');
  } catch(err){toast(err.message,true);if(button)button.disabled=false;}
}
function competitionTheme(t) {
  const name=String(t?.name||'').toLowerCase();
  const country=String(t?.country||'').toLowerCase();
  const code=String(t?.code||'').toUpperCase();
  if(/champions league|лига чемпионов/.test(name))return 'ucl';
  if(/europa league|лига европы/.test(name))return 'uel';
  if(/conference league|лига конференций/.test(name))return 'uecl';
  if(['domestic_cup','continental_cup'].includes(t?.tournament_type))return 'cup';
  if(/russian premier|российская премьер|\bрпл\b/.test(name)||code.includes('RUS-'))return 'rpl';
  if(/premier league/.test(name)&&(code.includes('ENG')||/england|kingdom|royaume/.test(country)))return 'pl';
  if(/la liga|laliga/.test(name))return 'laliga';
  if(/bundesliga/.test(name))return 'bundesliga';
  if(/serie a/.test(name))return 'seriea';
  if(/ligue 1/.test(name))return 'ligue1';
  if(/eredivisie/.test(name))return 'eredivisie';
  if(/süper lig|super lig/.test(name))return 'superlig';
  if(/primeira liga|liga portugal/.test(name))return 'primeira';
  if(/belgian pro league|pro league/.test(name)&&(/belgium|belgique/.test(country)||code.includes('BEL')))return 'belgian';
  return 'league';
}
function isUefaCompetition(t) {
  return t?.format?.competition_format==='uefa_swiss'
    || /champions league|europa league|conference league/.test(String(t?.name||'').toLowerCase());
}
function competitionRoundLabel(t, fixture) {
  if(!fixture)return '';
  const stage=String(fixture.stage||'');
  if(isUefaCompetition(t) && /league phase/i.test(stage)){
    return 'ОБЩИЙ ЭТАП · ТУР '+(fixture.matchday||'—');
  }
  if(t?.tournament_type==='league')return 'ТУР '+(fixture.matchday||'—');
  return stage||t?.name||'МАТЧ';
}
function scorerNames(items) {
  if(!Array.isArray(items))return '';
  return items.map(item=>{
    const name=String(item?.name||'');
    return name+(item?.assist_name?' ('+item.assist_name+')':'');
  }).filter(Boolean).map(esc).join(', ');
}
function renderHome(data) {
  const save=data.save, competitions=data.competitions||[], fixtures=data.fixtures||[];
  const t=data.selectedCompetition, detail=data.selectedCompetitionDetail||{};
  const match=fixtures.find(f=>f.status==='scheduled')||null;
  const matchTournament=match?competitions.find(item=>String(item.id)===String(match.tournament_id)):null;
  const round=competitionRoundLabel(matchTournament,match);
  const matchTheme=competitionTheme(matchTournament);
  const matchCard=match?'<section class="panel hero-match overview-hero-match overview-theme-'+matchTheme+'"><div class="match-top"><span class="live-tag">СЛЕДУЮЩИЙ МАТЧ · '+esc(round)+'</span><span class="match-date">'+dateLabel(match.match_date)+'</span></div><div class="overview-match-competition">'+tournamentMark(matchTournament?.name||match.tournament_name,matchTournament?.logo_url||match.tournament_logo)+'<b>'+esc(matchTournament?.name||match.tournament_name||'ТУРНИР')+'</b></div><div class="match-teams"><div class="match-team">'+crest(match.home_name,match.home_logo,'large')+'<b>'+esc(match.home_name)+'</b><small>'+(match.is_home?'Хозяева':'Гости')+'</small></div><div class="vs">VS</div><div class="match-team">'+crest(match.away_name,match.away_logo,'large')+'<b>'+esc(match.away_name)+'</b><small>'+(match.is_home?'Гости':'Хозяева')+'</small></div></div><div class="match-bottom"><small>Время продолжить сезон</small><button class="btn-primary" id="advance-game" type="button">Сыграть матч →</button></div></section>':'<section class="panel hero-match"><div class="empty-state">Запланированных матчей нет.</div></section>';
  const isCup=['domestic_cup','continental_cup'].includes(t?.tournament_type)
    ||(isUefaCompetition(t)&&Array.isArray(detail.matches)&&detail.matches.length>0);
  const theme=competitionTheme(t);
  const selectedStandings=detail.standings||[];
  const managedStandingIndex=selectedStandings.findIndex(row=>String(row.club_id||row.id)===String(save.managed_club_id));
  const overviewPosition=!isCup&&managedStandingIndex>=0?managedStandingIndex+1:null;
  const tournamentView=t?'<section class="panel overview-competition-panel overview-theme-'+theme+'"><div class="overview-competition-heading"><div>'+tournamentMark(t.name,t.logo_url)+'<span><b>'+esc(t.name)+'</b><small>'+esc(t.season||save.season||'')+' · '+Number(t.teams||0)+' команд</small></span></div></div>'+(isCup?'<div class="overview-cup-grid">'+renderCupBracket(detail.matches,t.id,true)+'</div>':'<div class="overview-standings-wrap">'+renderTournamentStandings(detail.standings||[],t,{managedClubId:save.managed_club_id,compact:true})+'</div>')+'<button class="btn-quiet overview-full-table" data-nav="table" type="button">Открыть турнир полностью →</button></section>':'';
  return `${pageHead('ЦЕНТР УПРАВЛЕНИЯ','Добро пожаловать, '+(state.manager?.name||'тренер'),`${esc(save.club_name)} · ${esc(save.league)} · ${dateLabel(save.game_date)}`)}
    <div class="grid-main"><div>${matchCard}
    <div class="stats-strip"><div class="stat-card"><span>МЕСТО В ТУРНИРЕ</span><b>${overviewPosition||'—'}<small style="font-size:11px;color:var(--muted)"> / ${isCup?'—':selectedStandings.length}</small></b><small>Текущая позиция</small></div><div class="stat-card"><span>СОСТАВ</span><b>${data.squad.players}</b><small>Игроков в команде</small></div><div class="stat-card"><span>СРЕДНИЙ OVERALL</span><b>${data.squad.avg_overall||'—'}</b><small>Оценка Soccer Master</small></div></div>
    <section class="panel office-news-panel" style="margin-top:17px"><div class="panel-head"><h3>Новости СМИ</h3><span>${(data.news||[]).length} НОВОСТЕЙ</span></div><section class="news-feed">${renderNewsCards(data.news||[])}</section></section></div><div class="overview-right-column">${tournamentView}</div></div>`;
}

function renderSquad(players) {
  const rows = players.map((player) => {
    const hasValue = Number(player.market_value || 0) > 0;
    const valueLabel = hasValue ? money(player.market_value) : '—';
    const valueTrend = player.market_value_trend && Number(player.market_value_trend.delta || 0) !== 0
      ? '<small class="value-trend ' + (player.market_value_trend.direction === 'down' ? 'down' : 'up') + '">' +
        (player.market_value_trend.direction === 'down' ? '↓ ' : '↑ ') +
        (player.market_value_trend.direction === 'down' ? '' : '+') +
        (Number(player.market_value_trend.delta / Math.max(1,Number(player.market_value_trend.previous || 0)) * 100).toFixed(1)) + '%</small>'
      : '';
    const status = [
      Number(player.injury_days_remaining || 0) > 0
        ? '<span class="player-status injury-status">Травма</span>'
        : '',
      Number(player.suspension_matches || 0) > 0
        ? '<span class="player-status suspension-status">Дисквалификация</span>'
        : '',
      player.transfer_listed
        ? '<span class="player-status transfer-listed-status">На трансфере</span>'
        : ''
    ].filter(Boolean).join('');
    const currentOverall = Number(player.dynamic_overall ?? player.overall);
    const overallDelta = currentOverall - Number(player.overall);
    const overallLabel = overallDelta === 0
      ? String(player.overall)
      : String(player.overall) + ' <small class="rating-adjustment ' + (overallDelta > 0 ? 'up' : 'down') + '">' + (overallDelta > 0 ? '↑ ' : '↓ ') + currentOverall + '</small>';
    return `<tr class="player-row" data-player-details="${esc(player.id)}">
      <td><span class="rating">${overallLabel}</span></td>
      <td><div class="player-identity"><span class="player-name">${flagIcon(player.nationality_flag || player.nationality, player.nationality || 'Флаг страны')} ${esc(player.name)}</span><span class="player-status-group">${status}</span></div></td>
      <td><span class="position-tag">${esc(player.position)}</span></td>
      <td>${(player.secondary_positions || []).map(pos => `<span class="secondary-position">${esc(pos)}</span>`).join(' ') || '—'}</td>
      <td>${player.age}</td>
      <td><span class="potential-rating">${player.potential}</span></td>
      <td class="value">${valueLabel}${valueTrend}</td>
      <td>${player.contract_end ? new Date(player.contract_end).toLocaleDateString('ru-RU',{month:'short',year:'numeric'}) : '—'}</td>
      <td>${money(player.weekly_wage)}<div class="data-source">/ нед.</div></td>
      <td><small class="condition-value">${Number(player.form ?? 50)}</small><div class="condition-progress"><i><span style="width:${Number(player.form ?? 50)}%"></span></i></div></td>
      <td>${renderMoodFaces(player.morale)} <small class="condition-value">${Number(player.morale ?? 70)}</small></td>
      <td><small class="condition-value">${Number(player.match_fitness ?? player.sharpness ?? 85)}</small><div class="condition-progress"><i><span style="width:${Number(player.match_fitness ?? player.sharpness ?? 85)}%"></span></i></div></td>
    </tr>`;
  }).join('');
  return `${pageHead('ПЕРВАЯ КОМАНДА','Состав',`${players.length} игроков · нажми на игрока, чтобы открыть полный профиль`)}
    <section class="panel">
      <div class="panel-head"><h3>Игроки первой команды</h3><span>OVR / POTENTIAL / VALUE</span></div>
      <div class="table-wrap squad-table-wrap"><table class="squad-table">
        <thead><tr><th>OVR</th><th>ИГРОК</th><th>ПОЗ.</th><th>ДОП. ПОЗ.</th><th>ВОЗР.</th><th>POT</th><th>РЫНОЧНАЯ СТОИМОСТЬ</th><th>КОНТРАКТ</th><th>ЗАРПЛАТА / НЕДЕЛЯ</th><th>ФОРМА</th><th>НАСТРОЙ</th><th>ГОТОВНОСТЬ</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="12">Состав не загружен</td></tr>'}</tbody>
      </table></div>
      <div class="catalog-note" style="margin-top:18px"><span>ⓘ</span><span>Оценка стоимости учитывает источник данных, лигу, возраст, OVR, потенциал и игровые атрибуты. У каждой цены указан источник: SofaScore, Transfermarkt или расчёт Soccer Master.</span></div>
    </section>`;
}
function showContractCounterOfferModal(terms) {
  return new Promise(resolve => {
    const overlay=document.createElement('div');
    overlay.className='player-modal-backdrop contract-counter-backdrop';
    const rows=[
      ['Зарплата в неделю',money(terms.weekly_wage)],['Подписной бонус',money(terms.signing_bonus)],
      ['Бонус за матч',money(terms.appearance_bonus)+' · порог '+Number(terms.appearance_bonus_threshold||0)],
      ['Бонус за гол',money(terms.goal_bonus)+' · порог '+Number(terms.goal_bonus_threshold||0)],
      ['Бонус за сухой матч',money(terms.clean_sheet_bonus)+' · порог '+Number(terms.clean_sheet_bonus_threshold||0)],
      ['Срок',Number(terms.contract_years)+' лет'],['Опция продления',terms.contract_extension_option?'Да':'Нет'],['Отступные',money(terms.release_clause)]
    ].map(([label,value])=>'<div class="contract-counter-row"><span>'+esc(label)+'</span><b>'+esc(value)+'</b></div>').join('');
    overlay.innerHTML='<section class="panel contract-counter-modal"><div class="eyebrow">ПЕРЕГОВОРЫ · ВСТРЕЧНЫЕ УСЛОВИЯ</div><h2>Игрок предлагает другие условия</h2><p>Проверь предложение футболиста. Принятие сразу подпишет новый контракт.</p><div class="contract-counter-grid">'+rows+'</div><div class="contract-action-buttons"><button type="button" class="btn-quiet" data-counter-choice="reject">Отклонить</button><button type="button" class="btn-primary" data-counter-choice="accept">Принять условия</button></div></section>';
    document.body.appendChild(overlay);
    let settled=false;const finish=value=>{if(settled)return;settled=true;overlay.remove();resolve(value);};
    overlay.querySelector('[data-counter-choice="accept"]')?.addEventListener('click',()=>finish(true));
    overlay.querySelector('[data-counter-choice="reject"]')?.addEventListener('click',()=>finish(false));
    overlay.addEventListener('click',event=>{if(event.target===overlay)finish(false);});
  });
}

function showPlayerDetails(playerId) {
  const player = state.squad.find(item => String(item.id) === String(playerId));
  if (!player) return;
  document.getElementById('player-detail-modal')?.remove();
  const stats = player.attributes || {};
  const keeper = player.position === 'GK';
  const labels = keeper
    ? [['DIV','Отражение'],['HAN','Игра руками'],['KIC','Удар'],['REF','Реакция'],['SPE','Скорость'],['POS','Позиционирование']]
    : [['PAC','Скорость'],['SHO','Удар'],['PAS','Пас'],['DRI','Дриблинг'],['DEF','Защита'],['PHY','Физика']];
  const bars = labels.map(([code,label]) => {
    const current = Math.round(Math.max(1, Math.min(99, Number(stats[code] ?? player.overall))) * 100) / 100;
    return '<div class="attribute-item"><div><b>' + code + '</b><span>' + label + '</span><strong>' + current + '</strong></div><i><span style="width:' + current + '%"></span></i></div>';
  }).join('');
  const possibleExtraPosition = (POSITION_TRAINING_OPTIONS[player.position] || [])
    .find(position => !(player.secondary_positions || []).includes(position));
  const individualOptions = keeper
    ? [['none','Без тренировки'],['diving','Отражение · DIV + REF'],['handling','Игра руками · HAN + POS'],['kicking','Игра ногами · KIC + HAN'],['reflexes','Реакция · REF + DIV'],['positioning','Позиционирование · POS + HAN']]
    : [['none','Без тренировки'],['pace','Скорость · PAC + PHY'],['shooting','Удар · SHO + DRI'],['passing','Пас · PAS + DRI'],['dribbling','Дриблинг · DRI + PAC'],['defending','Защита · DEF + PHY'],['physical','Физика · PHY + PAC']];
  const individualProgress = Math.max(0,Math.min(99,Number(player.training_progress || 0)));
  const individualTrainingBlock = `<div class='position-training-panel individual-training-panel'>
      <div class='panel-head'><h3>Индивидуальная тренировка</h3><span>${player.training_focus ? 'НАЗНАЧЕНА' : 'НЕ НАЗНАЧЕНА'}</span></div>
      <label>Фокус тренировки
        <select id='individual-training-focus' class='select-input'>${individualOptions.map(([value,label])=>`<option value='${value}' ${(player.training_focus || 'none')===value?'selected':''}>${label}</option>`).join('')}</select>
      </label>
      <div class='position-training-progress'><b>Прогресс тренировки</b><span>${individualProgress}%</span><i><span style='width:${individualProgress}%'></span></i></div>
      <small class='training-help'>Каждую игровую неделю тренировка повышает две указанные характеристики. ${possibleExtraPosition ? 'При удачном развитии может дополнительно открыться позиция '+esc(possibleExtraPosition)+'.' : 'Дополнительная позиция для этой роли недоступна.'}</small>
      <button type='button' class='btn-secondary' id='save-individual-training'>Сохранить тренировку</button>
    </div>`;
    const hasVerifiedValue = Number(player.market_value || 0) > 0;
  const terminationCost = Number(player.termination_cost || 0);
  const clubBudget = Number(player.club_budget || 0);
  const squadAfterAgreedDepartures = Number(player.club_squad_size || 0) - Number(player.club_pending_departures || 0);
  const goalkeepersAfterAgreedDepartures = Number(player.club_goalkeeper_count || 0) - Number(player.club_pending_goalkeeper_departures || 0);
  const squadTooSmall = squadAfterAgreedDepartures <= 16;
  const noGoalkeeperAfterDeparture = goalkeepersAfterAgreedDepartures - (keeper ? 1 : 0) < 1;
  const terminationBlocked = Boolean(player.loan_parent_club_id) || squadTooSmall || noGoalkeeperAfterDeparture;
  const terminationWarning = player.loan_parent_club_id
    ? 'Игрок находится в аренде: расторжение недоступно.'
    : squadTooSmall || noGoalkeeperAfterDeparture
      ? 'Нельзя отпускать игрока: после ухода должно остаться минимум 16 футболистов и хотя бы один вратарь.'
      : '';
  const contractMarkup = `      <section class='contract-management-panel panel'>
        <div class='panel-head'><h3>Управление контрактом</h3><span>${player.transfer_listed ? 'ВЫСТАВЛЕН НА ТРАНСФЕР' : 'КОНТРАКТ И ТРАНСФЕРЫ'}</span></div>
        <div class='contract-summary-grid'>
          <div><small>Годовая зарплата</small><b>${money(Number(player.weekly_wage || 0)*52)}</b></div>
          <div><small>Бонус за матч</small><b>${money(player.appearance_bonus || 0)}</b></div>
          ${keeper
            ? `<div><small>Бонус за сухой матч</small><b>${money(player.clean_sheet_bonus || 0)}</b></div>`
            : `<div><small>Бонус за гол</small><b>${money(player.goal_bonus || 0)}</b></div>`}
          <div><small>Подписной бонус</small><b>${money(player.contract_signing_bonus || 0)}</b></div>
        </div>
        <div class='contract-action-buttons'>
          <button type='button' class='btn-primary' id='renew-contract-toggle'>Переподписать контракт</button>
          <button type='button' class='btn-secondary' id='transfer-list-toggle'>${player.transfer_listed ? 'Снять с трансфера' : 'Выставить на трансфер'}</button>
          <button type='button' class='btn-danger' id='terminate-contract' ${terminationBlocked ? 'disabled' : ''}>Расторгнуть контракт</button>
        </div>
        ${terminationWarning ? `<div class='contract-action-warning' role='status'>${esc(terminationWarning)}</div>` : ''}
        <div id='renew-contract-form' class='contract-renew-form' style='display:none'>
          <div class='contract-form-grid'>
            <label><span>Зарплата в неделю ($)</span><input id='contract-weekly-wage' class='text-input' type='number' min='0' step='100' value='${Number(player.weekly_wage || 0)}'></label>
            <label><span>Срок нового контракта</span><select id='contract-years' class='select-input'>${[1,2,3,4,5].map(years => "<option value='"+years+"' "+(years===3?'selected':'')+">"+years+" лет</option>").join('')}</select></label>
            <label><span>Подписной бонус ($)</span><input id='contract-signing-bonus' class='text-input' type='number' min='0' step='1000' value='0'></label>
            <label><span>Бонус за матч ($)</span><input id='contract-appearance-bonus' class='text-input' type='number' min='0' step='100' value='${Number(player.appearance_bonus || 0)}'></label>
            <label><span>Порог матчей</span><input id='contract-appearance-threshold' class='text-input' type='number' min='0' step='1' value='${Number(player.appearance_bonus_threshold || 0)}'></label>
${keeper
              ? `<label><span>Бонус за сухой матч ($)</span><input id='contract-clean-sheet-bonus' class='text-input' type='number' min='0' step='100' value='${Number(player.clean_sheet_bonus || 0)}'></label><label><span>Порог сухих матчей</span><input id='contract-clean-sheet-threshold' class='text-input' type='number' min='0' step='1' value='${Number(player.clean_sheet_bonus_threshold || 0)}'></label>`
              : `<label><span>Бонус за гол ($)</span><input id='contract-goal-bonus' class='text-input' type='number' min='0' step='100' value='${Number(player.goal_bonus || 0)}'></label><label><span>Порог голов</span><input id='contract-goal-threshold' class='text-input' type='number' min='0' step='1' value='${Number(player.goal_bonus_threshold || 0)}'></label>`}
            <label><span>Отступные ($), 0 — не устанавливать</span><input id='contract-release-clause' class='text-input' type='number' min='0' step='100000' value='${Number(player.release_clause || 0)}'></label>
          </div>
          <label class='contract-extension-option'><input id='contract-extension-option' type='checkbox' ${player.contract_extension_option ? 'checked' : ''}><span>Опция продления контракта ещё на один год</span></label>
          <small>Подписной бонус выплачивается сразу. Бонусы за матчи, голы и сухие матчи начисляются один раз после достижения указанного порога.</small>
          <div class='contract-action-buttons'><button type='button' class='btn-primary' id='contract-renew-submit'>Подписать новый контракт</button><button type='button' class='btn-quiet' id='contract-renew-cancel'>Отмена</button></div>
        </div>
        <small class='contract-buyout-note'>При расторжении клуб выплатит всю оставшуюся зарплату до конца контракта: <b>${money(player.termination_cost || 0)}</b>.</small>
      </section>`;
  const modal = document.createElement('div');
  modal.id = 'player-detail-modal';
  modal.className = 'player-modal-backdrop';
  modal.innerHTML = `
    <section class="player-modal panel">
      <button class="modal-close" id="close-player-modal" aria-label="Закрыть">×</button>
      <div class="player-modal-head">
        <div class="player-modal-flag">${flagIcon(player.nationality_flag || player.nationality, player.nationality || 'Флаг страны')}</div>
        <div><div class="eyebrow">ПРОФИЛЬ ФУТБОЛИСТА</div><h2>${esc(player.name)}</h2><p>${esc(nationalityLabel(player.nationality))} · ${player.age} лет · ${esc(player.position)}</p></div>
        <div class="player-modal-ratings"><b>${player.dynamic_overall ?? player.overall}</b><span>ДИНАМИЧЕСКИЙ OVR · БАЗА ${player.overall}</span><b>${player.potential}</b><span>POT · ПРОГНОЗ</span></div>
      </div>
      <div class="player-modal-grid">
        <div class="player-metric"><small>Дополнительные позиции</small><b>${(player.secondary_positions || []).map(esc).join(' · ') || 'Не освоены'}</b></div>
        <div class="player-metric"><small>Рыночная стоимость</small><b>${hasVerifiedValue ? money(player.market_value) : 'Нет оценки'}</b></div>
        <div class="player-metric"><small>Контракт до</small><b>${player.contract_end ? dateLabel(player.contract_end) : 'Не указано'}</b></div>
        <div class="player-metric"><small>Зарплата в неделю</small><b>${money(player.weekly_wage)}</b></div>
        <div class="player-metric"><small>Отступные</small><b>${Number(player.release_clause || 0) > 0 ? money(player.release_clause) : 'Не установлены'}</b></div>
      </div>
      <div class="dynamic-ovr-breakdown">
        <div><small>Базовый OVR</small><b>${player.overall}</b></div>
        <div><small>Форма</small><b class="${Number(player.form_modifier || 0) >= 0 ? 'positive' : 'negative'}">${Number(player.form_modifier || 0) > 0 ? '+' : ''}${Number(player.form_modifier || 0)}</b></div>
        <div><small>Настрой</small><b class="${Number(player.morale_modifier || 0) >= 0 ? 'positive' : 'negative'}">${Number(player.morale_modifier || 0) > 0 ? '+' : ''}${Number(player.morale_modifier || 0)}</b></div>
        <div><small>Готовность</small><b class="${Number(player.fitness_modifier || 0) >= 0 ? 'positive' : 'negative'}">${Number(player.fitness_modifier || 0) > 0 ? '+' : ''}${Number(player.fitness_modifier || 0)}</b></div>
      </div>
      <div class="player-season-stats">
        <div><small>Матчи</small><b>${Number(player.appearances || 0)}</b></div>
        <div><small>Голы</small><b>${Number(player.season_goals || 0)}</b></div>
        <div><small>Ассисты</small><b>${Number(player.season_assists || 0)}</b></div>
        <div><small>Средняя оценка</small><b>${player.season_average_rating == null ? '—' : Number(player.season_average_rating).toFixed(2)}</b></div>
      </div>
      <div class="player-extra-stats">
        ${keeper
          ? 'Сейвы: ' + Number(player.season_saves || 0) + ' · Сухие матчи: ' + Number(player.season_clean_sheets || 0)
          : 'Удары: ' + Number(player.season_shots || 0) + ' · Отборы: ' + Number(player.season_tackles || 0) + ' · Перехваты: ' + Number(player.season_interceptions || 0)}
      </div>
      <div class="player-state-grid">
        <div class="condition-metric"><small>Форма</small><b>${player.form ?? 50}/100</b><i><span style="width:${Math.max(0,Math.min(100,Number(player.form ?? 50)))}%"></span></i></div>
        <div class="condition-metric"><small>Настрой</small><b>${player.morale ?? 70}/100</b><i><span style="width:${Math.max(0,Math.min(100,Number(player.morale ?? 70)))}%"></span></i></div>
        <div class="condition-metric"><small>Матчевая готовность</small><b>${player.match_fitness ?? player.sharpness ?? 85}/100</b><i><span style="width:${Math.max(0,Math.min(100,Number(player.match_fitness ?? player.sharpness ?? 85)))}%"></span></i></div>
        ${Number(player.injury_days_remaining || 0) > 0 ? `<div class="condition-metric"><small>Травма</small><b>${esc(player.injury_name || "Травма")} · ${player.injury_days_remaining} дн. · до ${dateLabel(player.injury_return_date)}</b></div>` : ''}
        ${Number(player.suspension_matches || 0) > 0 ? `<div class="condition-metric"><small>Дисквалификация</small><b>Осталось ${player.suspension_matches} матч. · ${esc(player.suspension_reason || "причина не записана")} · до ${dateLabel(player.suspension_return_date)}</b></div>` : ''}
      </div>
      <div class="potential-explanation">POT — прогноз вероятного уровня игрока к пику карьеры, а не жёсткий потолок. Он может быть превышен или не достигнут.</div>
      ${individualTrainingBlock}
      <div class="panel-head"><h3>Характеристики ${keeper ? 'вратаря' : 'полевого игрока'}</h3><span>ШКАЛА 1–99</span></div>
      <div class="attribute-grid">${bars}</div>
       ${contractMarkup}
    </section>`;
  document.body.appendChild(modal);
  document.getElementById('close-player-modal').addEventListener('click', () => modal.remove());
  modal.addEventListener('click', event => { if (event.target === modal) modal.remove(); });
  document.getElementById('renew-contract-toggle')?.addEventListener('click',()=>{
    const form=document.getElementById('renew-contract-form');
    if(form)form.style.display=form.style.display==='none'?'block':'none';
  });
  document.getElementById('contract-renew-cancel')?.addEventListener('click',()=>{
    const form=document.getElementById('renew-contract-form');if(form)form.style.display='none';
  });
  document.getElementById('contract-renew-submit')?.addEventListener('click',async()=>{
    const read=id=>Number(document.getElementById(id)?.value||0);
    const payload={weekly_wage:read('contract-weekly-wage'),contract_years:read('contract-years'),
      signing_bonus:read('contract-signing-bonus'),appearance_bonus:read('contract-appearance-bonus'),
      appearance_bonus_threshold:read('contract-appearance-threshold'),
      goal_bonus:keeper?0:read('contract-goal-bonus'),goal_bonus_threshold:keeper?0:read('contract-goal-threshold'),
      clean_sheet_bonus:keeper?read('contract-clean-sheet-bonus'):0,
      clean_sheet_bonus_threshold:keeper?read('contract-clean-sheet-threshold'):0,
      contract_extension_option:Boolean(document.getElementById('contract-extension-option')?.checked),
      release_clause:read('contract-release-clause'),accept_counter:false};
    const values=Object.entries(payload).filter(([key])=>!['accept_counter','contract_extension_option'].includes(key)).map(([,value])=>value);
    if(values.some(value=>!Number.isSafeInteger(value)||value<0)){toast('Проверь зарплату, бонусы и отступные',true);return;}
    if((payload.appearance_bonus>0&&payload.appearance_bonus_threshold<1)||(payload.goal_bonus>0&&payload.goal_bonus_threshold<1)||(payload.clean_sheet_bonus>0&&payload.clean_sheet_bonus_threshold<1)){toast('Для каждого бонуса укажи порог матчей, голов или сухих матчей',true);return;}
    const button=document.getElementById('contract-renew-submit');
    if(button){button.disabled=true;button.textContent='Переговоры…';}
    try{
      let result=await api('/api/players/'+encodeURIComponent(player.id)+'/contract',{method:'PUT',body:JSON.stringify(payload)});
      if(result.stage==='rejected'){
        toast(result.message||'Игрок не хочет переподписывать контракт',true);
        if(button){button.disabled=false;button.textContent='Попробовать снова';}
        return;
      }
      if(result.stage==='counter'){
        const terms=result.counter_terms||{};
        const accepted=await showContractCounterOfferModal(terms);
        if(!accepted){
          toast('Ты отклонил встречные условия игрока');
          if(button){button.disabled=false;button.textContent='Подписать новый контракт';}
          return;
        }
        result=await api('/api/players/'+encodeURIComponent(player.id)+'/contract',{method:'PUT',body:JSON.stringify({...terms,accept_counter:true})});
      }
      state.squad=await api('/api/squad');showPlayerDetails(player.id);toast(result.message||'Контракт обновлён');
    }catch(error){toast(error.message,true);if(button){button.disabled=false;button.textContent='Подписать новый контракт';}}
  });
  document.getElementById('transfer-list-toggle')?.addEventListener('click',async()=>{
    try{
      const result=await api('/api/players/'+encodeURIComponent(player.id)+'/transfer-list',{
        method:'PUT',body:JSON.stringify({listed:!player.transfer_listed})
      });
      state.squad=await api('/api/squad');
      await renderCurrent();
      showPlayerDetails(player.id);
      toast(result.message||'Статус трансфера изменён');
    }catch(error){toast(error.message,true);}
  });
  document.getElementById('terminate-contract')?.addEventListener('click',async()=>{
    const payout=Number(player.termination_cost||0);
    if(payout>clubBudget){
      toast('Недостаточно средств для расторжения: нужно '+money(payout)+', доступно '+money(clubBudget)+', не хватает '+money(payout-clubBudget)+'.',true);
      return;
    }
    const message='Расторгнуть контракт с '+player.name+'?\n\nКлуб выплатит всю оставшуюся зарплату: '+money(payout)+'. Игрок станет свободным агентом.';
    if(!window.confirm(message))return;
    const button=document.getElementById('terminate-contract');
    if(button){button.disabled=true;button.textContent='Расторгаем…';}
    try{
      const result=await api('/api/players/'+encodeURIComponent(player.id)+'/terminate-contract',{method:'POST'});
      state.squad=await api('/api/squad');
      document.getElementById('player-detail-modal')?.remove();
      await renderCurrent();toast(result.message||'Контракт расторгнут');
    }catch(error){toast(error.message,true);if(button){button.disabled=false;button.textContent='Расторгнуть контракт';}}
  });
  document.getElementById('save-individual-training')?.addEventListener('click', async () => {
    const focus = document.getElementById('individual-training-focus')?.value || 'none';
    const button = document.getElementById('save-individual-training');
    if (button) { button.disabled = true; button.textContent = 'Сохраняем…'; }
    try {
      await api('/api/players/' + encodeURIComponent(player.id) + '/individual-training', {
        method: 'PUT', body: JSON.stringify({focus})
      });
      state.squad = await api('/api/squad');
      showPlayerDetails(player.id);
      toast(focus === 'none' ? 'Индивидуальная тренировка остановлена' : 'Индивидуальная тренировка назначена');
    } catch (error) {
      toast(error.message, true);
      if (button) { button.disabled = false; button.textContent = 'Сохранить тренировку'; }
    }
  });

}


const FORMATIONS = [
  "3-1-4-2","3-4-1-2","3-4-2-1","3-4-3","3-4-3 Flat","3-5-2",
  "4-1-2-1-2","4-1-2-1-2 (2)","4-1-2-1-2 Narrow","4-1-2-1-2 Wide","4-1-3-2","4-1-4-1",
  "4-2-1-3","4-2-2-2","4-2-3-1","4-2-3-1 (2)","4-2-3-1 Narrow","4-2-3-1 Wide",
  "4-2-4","4-3-1-2","4-3-2-1","4-3-3","4-3-3 (2)","4-3-3 (3)","4-3-3 (4)","4-3-3 Attack","4-3-3 Defend",
  "4-3-3 Flat","4-3-3 Holding","4-4-1-1 Midfield","4-4-2","4-4-2 (2)","4-4-2 Flat","4-4-2 Holding",
  "4-5-1","4-5-1 (2)","4-5-1 Attack","4-5-1 Flat","5-2-1-2","5-2-3","5-3-2",
  "5-3-2 Holding","5-4-1","5-4-1 Flat"
];
const FORMATION_SHAPES = {
  "3-1-4-2":[["GK"],["CB","CB","CB"],["CDM"],["LM","CM","CM","RM"],["ST","ST"]],
  "3-4-1-2":[["GK"],["CB","CB","CB"],["LM","CM","CM","RM"],["CAM"],["ST","ST"]],
  "3-4-2-1":[["GK"],["CB","CB","CB"],["LM","CM","CM","RM"],["CAM","CAM"],["ST"]],
  "3-4-3":[["GK"],["CB","CB","CB"],["LM","CM","CM","RM"],["LW","ST","RW"]],
  "3-5-2":[["GK"],["CB","CB","CB"],["LM","CDM","CM","CDM","RM"],["ST","ST"]],
  "4-1-2-1-2":[["GK"],["LB","CB","CB","RB"],["CDM"],["CM","CM"],["CAM"],["ST","ST"]],
  "4-1-3-2":[["GK"],["LB","CB","CB","RB"],["CDM"],["LM","CM","RM"],["ST","ST"]],
  "4-1-4-1":[["GK"],["LB","CB","CB","RB"],["CDM"],["LM","CM","CM","RM"],["ST"]],
  "4-2-1-3":[["GK"],["LB","CB","CB","RB"],["CDM","CM"],["CAM"],["LW","ST","RW"]],
  "4-2-2-2":[["GK"],["LB","CB","CB","RB"],["CDM","CM"],["CAM","CAM"],["ST","ST"]],
  "4-2-3-1":[["GK"],["LB","CB","CB","RB"],["CDM","CDM"],["LM","CAM","RM"],["ST"]],
  "4-2-4":[["GK"],["LB","CB","CB","RB"],["CDM","CM"],["LW","ST","ST","RW"]],
  "4-3-1-2":[["GK"],["LB","CB","CB","RB"],["CDM","CM","CM"],["CAM"],["ST","ST"]],
  "4-3-2-1":[["GK"],["LB","CB","CB","RB"],["CM","CDM","CM"],["CAM","CAM"],["ST"]],
  "4-3-3":[["GK"],["LB","CB","CB","RB"],["CDM","CM","CAM"],["LW","ST","RW"]],
  "4-3-3 Attack":[["GK"],["LB","CB","CB","RB"],["CDM"],["CM","CAM"],["LW","ST","RW"]],
  "4-3-3 Defend":[["GK"],["LB","CB","CB","RB"],["CDM","CM","CM"],["LW","ST","RW"]],
  "4-3-3 Flat":[["GK"],["LB","CB","CB","RB"],["CM","CM","CM"],["LW","ST","RW"]],
  "4-3-3 Holding":[["GK"],["LB","CB","CB","RB"],["CDM","CDM","CM"],["LW","ST","RW"]],
  "4-4-1-1 Midfield":[["GK"],["LB","CB","CB","RB"],["LM","CM","CM","RM"],["CAM"],["ST"]],
  "4-1-2-1-2 (2)":[["GK"],["LB","CB","CB","RB"],["CDM"],["CM","CM"],["CAM"],["ST","ST"]],
  "4-2-3-1 (2)":[["GK"],["LB","CB","CB","RB"],["CDM","CDM"],["LM","CAM","RM"],["ST"]],
  "4-3-3 (2)":[["GK"],["LB","CB","CB","RB"],["CM","CDM","CM"],["LW","ST","RW"]],
  "4-3-3 (3)":[["GK"],["LB","CB","CB","RB"],["CDM","CM","CDM"],["LW","ST","RW"]],
  "4-3-3 (4)":[["GK"],["LB","CB","CB","RB"],["CM","CAM","CM"],["LW","ST","RW"]],
  "4-4-2":[["GK"],["LB","CB","CB","RB"],["LM","CM","CM","RM"],["ST","ST"]],
  "4-4-2 (2)":[["GK"],["LB","CB","CB","RB"],["CDM","CDM","LM","RM"],["ST","ST"]],
  "4-4-2 Flat":[["GK"],["LB","CB","CB","RB"],["LM","CM","CM","RM"],["ST","ST"]],
  "4-5-1":[["GK"],["LB","CB","CB","RB"],["LM","CM","CDM","CM","RM"],["ST"]],
  "4-5-1 (2)":[["GK"],["LB","CB","CB","RB"],["LM","CM","CM","CM","RM"],["ST"]],
  "5-2-1-2":[["GK"],["LWB","CB","CB","CB","RWB"],["CM","CM"],["CAM"],["ST","ST"]],
  "5-2-3":[["GK"],["LWB","CB","CB","CB","RWB"],["CM","CM"],["LW","ST","RW"]],
  "5-3-2":[["GK"],["LWB","CB","CB","CB","RWB"],["CM","CDM","CM"],["ST","ST"]],
  "5-4-1":[["GK"],["LWB","CB","CB","CB","RWB"],["LM","CM","CM","RM"],["ST"]]
};
function shapeForFormation(formation) {
  const base = formation.replace(/ (Flat|Attack|Defend|Holding|Narrow|Wide|Midfield)$/i, "");
  return FORMATION_SHAPES[formation] || FORMATION_SHAPES[base] || FORMATION_SHAPES["4-3-3"];
}
function formationSlots(formation) {
  const lines = shapeForFormation(formation);
  const y = [91, 75, 56, 35, 15];
  const roles = [];
  lines.forEach((line,row) => {
    const n = line.length;
    line.forEach((role,index) => roles.push({
      role,
      left: n === 1 ? 50 : 10 + index * (80 / (n-1)),
      top: y[Math.min(row,y.length-1)]
    }));
  });
  return roles.slice(0,11);
}
function positionPenalty(player, target) {
  const primary = player.position || "CM";
  const secondary = player.secondary_positions || [];
  if (primary === target || secondary.includes(target)) return 0;
  if (primary === "GK" || target === "GK") return -40;
  const distances = {
    RB:{LB:-2,RWB:-2,LWB:-5,CB:-3,RM:-5,CDM:-7},
    LB:{RB:-2,LWB:-2,RWB:-5,CB:-3,LM:-5,CDM:-7},
    CB:{LB:-3,RB:-3,CDM:-3,RWB:-5,LWB:-5,CM:-7},
    CDM:{CM:-2,CB:-3,CAM:-5,RM:-7,LM:-7},
    CM:{CDM:-2,CAM:-2,RM:-3,LM:-3,CB:-7,ST:-10},
    CAM:{CM:-2,CF:-3,ST:-5,RM:-5,LM:-5},
    RM:{RW:-2,CM:-3,RB:-5,ST:-7,LM:-7},
    LM:{LW:-2,CM:-3,LB:-5,ST:-7,RM:-7},
    RW:{RM:-2,ST:-3,CF:-5,LW:-7,RB:-7},
    LW:{LM:-2,ST:-3,CF:-5,RW:-7,LB:-7},
    ST:{CF:-2,CAM:-5,RW:-7,LW:-7,CM:-10},
    CF:{ST:-2,CAM:-3,RW:-5,LW:-5,CM:-7},
    RWB:{RB:-2,RM:-3,LB:-5,CB:-5},
    LWB:{LB:-2,LM:-3,RB:-5,CB:-5}
  };
  return (distances[primary] || {})[target] ?? -7;
}
function optimiseLineup(players, formation) {
  const roles = formationSlots(formation).map(slot => slot.role);
  const eligiblePlayers = players.filter(player =>
    !Number(player.injury_days_remaining || 0) && !Number(player.suspension_matches || 0)
  );
  const fullMask = (1 << roles.length) - 1;
  const blank = Array(roles.length).fill(null);
  let dp = new Map([[0, {score: 0, path: blank}]]);
  const ordered = [...eligiblePlayers].sort((a,b) => String(a.id).localeCompare(String(b.id)));

  for (const player of ordered) {
    const next = new Map(dp);
    for (const [mask, entry] of dp.entries()) {
      for (let index = 0; index < roles.length; index++) {
        const bit = 1 << index;
        if (mask & bit) continue;
        const candidateMask = mask | bit;
        const candidatePath = [...entry.path];
        candidatePath[index] = player;
        const candidateScore = entry.score
          + Number(player.dynamic_overall ?? player.overall ?? 0)
          + positionPenalty(player, roles[index]);
        const previous = next.get(candidateMask);
        const candidateKey = candidatePath.map(item => String(item?.id ?? '')).join('|');
        const previousKey = previous ? previous.path.map(item => String(item?.id ?? '')).join('|') : '';
        if (!previous || candidateScore > previous.score
          || (candidateScore === previous.score && candidateKey < previousKey)) {
          next.set(candidateMask, {score: candidateScore, path: candidatePath});
        }
      }
    }
    dp = next;
  }
  const best = dp.get(fullMask);
  const starters = best ? best.path.filter(Boolean) : [];
  if (starters.length !== roles.length) {
    const fallback = [...eligiblePlayers].sort((a,b) => Number(b.dynamic_overall ?? b.overall) - Number(a.dynamic_overall ?? a.overall));
    return {starters: fallback.slice(0, roles.length), remaining: fallback.slice(roles.length)};
  }
  const selected = new Set(starters.map(player => String(player.id)));
  const remaining = eligiblePlayers.filter(player => !selected.has(String(player.id)));
  return {starters, remaining};
}
function ensureTacticState(players, tactics) {
  const formation = tactics.formation || "4-3-3";
  const existing = new Map(players.map(player => [String(player.id),player]));
  let starters = (tactics.starting_xi || []).map(id => existing.get(String(id))).filter(Boolean);
  let rest = players.filter(p => !starters.some(s => String(s.id)===String(p.id)));
  if (starters.length !== 11) {
    const optimized = optimiseLineup(players,formation);
    starters = optimized.starters;
    rest = optimized.remaining;
  }
  state.tacticFormation = formation;
  state.tacticSlots = starters.slice(0,11).map(p => String(p.id));
  const savedBench = (tactics.bench || []).map(id => String(id)).filter(id => existing.has(id) && !state.tacticSlots.includes(id));
  state.tacticBench = savedBench.slice(0,9);
  const fillBench = rest.filter(p => !state.tacticBench.includes(String(p.id))).sort((a,b)=>(b.dynamic_overall??b.overall)-(a.dynamic_overall??a.overall));
  while(state.tacticBench.length<7 && fillBench.length) state.tacticBench.push(String(fillBench.shift().id));
  state.tacticSettings = {
    build_up: "balanced", chance_creation: "balanced", pressing: "on_mistake",
    defensive_approach: "balanced", width: 50, depth: 55, tempo: "balanced",
    focus: "balanced", set_piece_roles: {}, ...(tactics.style || {})
  };
  delete state.tacticSettings.player_roles;
  state.tacticSettings.set_piece_roles ||= {};
  const currentStarters = state.tacticSlots.map(id => existing.get(String(id))).filter(Boolean);
  const preferredStarter = positions => currentStarters.find(player => positions.includes(String(player.position || "").toUpperCase())) || currentStarters[0] || null;
  const defaults = {
    captain: preferredStarter(["CM","CDM","CB"]),
    penalty: preferredStarter(["ST","CF","CAM"]),
    free_kick: preferredStarter(["CAM","CM","RM","LM"]),
    left_corner: preferredStarter(["LW","LM","LWB"]),
    right_corner: preferredStarter(["RW","RM","RWB"])
  };
  for (const [role,player] of Object.entries(defaults)) {
    const selectedId = String(state.tacticSettings.set_piece_roles[role] || "");
    if (!currentStarters.some(item => String(item.id) === selectedId)) {
      state.tacticSettings.set_piece_roles[role] = player ? String(player.id) : "";
    }
  }
  const savedReserve = Array.isArray(state.tacticSettings.reserve_order) ? state.tacticSettings.reserve_order.map(String) : [];
  const assigned = new Set([...state.tacticSlots, ...state.tacticBench]);
  state.tacticReserve = savedReserve.filter(id => existing.has(id) && !assigned.has(id));
  currentReserveIds();
  if (state.selectedTacticSlot === undefined) state.selectedTacticSlot = null;
  if (state.selectedTacticPlayer === undefined) state.selectedTacticPlayer = null;
  if (!Array.isArray(state.tacticReserve)) state.tacticReserve = [];
}
function redrawTactics() {
  const tactics = {formation: state.tacticFormation, mentality: 'balanced', style: state.tacticSettings, starting_xi: state.tacticSlots, bench: state.tacticBench};
  shell(renderTactics(state.squad, tactics), 'Тактика');
  setupTacticsInteractions();
}
function playerSurname(name) {
  const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : '';
}
function playerTag(player, slotIndex = null) {
  if (!player) return "";
  return `<div class="pitch-player-card" draggable="true" data-player-id="${esc(player.id)}" ${slotIndex !== null ? `data-pitch-slot="${slotIndex}"` : ""}>
    <b>${player.overall}</b><small>${esc(player.name)}</small>
  </div>`;
}
function currentReserveIds() {
  const used = new Set([...state.tacticSlots, ...state.tacticBench].filter(Boolean));
  const reserve = state.squad.filter(player => !used.has(String(player.id))).map(player => String(player.id));
  const valid = new Set(reserve);
  const ordered = (state.tacticReserve || []).filter(id => valid.has(id));
  reserve.forEach(id => { if (!ordered.includes(id)) ordered.push(id); });
  state.tacticReserve = ordered;
  return ordered;
}
function renderTactics(players, tactics) {
  const formation = tactics.formation || "4-3-3";
  const slots = formationSlots(formation);
  const byId = new Map(players.map(player => [String(player.id),player]));
  const pitchPlayers = slots.map((slot,index) => {
    const storedPlayer = byId.get(state.tacticSlots[index]);
    const unavailable = storedPlayer && (Number(storedPlayer.injury_days_remaining || 0) > 0 || Number(storedPlayer.suspension_matches || 0) > 0);
    const player = unavailable ? null : storedPlayer;
    const selected = state.selectedTacticSlot === index;
    const rating = player ? (player.dynamic_overall ?? player.overall) + positionPenalty(player,slot.role) : null;
    return `<button type="button" class="pitch-player ${selected ? "selected" : ""} ${player ? "" : "empty"}" style="left:${slot.left}%;top:${slot.top}%" data-pitch-slot="${index}" data-drop-slot="${index}" draggable="${Boolean(player)}" ${player ? `data-player-id="${esc(player.id)}"` : ""}>
      <strong>${player ? rating : "+"}</strong><small class="pitch-position-row">${player ? flagIcon(player.nationality_flag || player.nationality,player.nationality || "Флаг страны") : ""}<span>${esc(slot.role)}</span></small><em>${player ? esc(playerSurname(player.name)) : "Выбрать"}</em>
    </button>`;
  }).join("");
  const benchIds = new Set(state.tacticBench);
  const reserveIds = currentReserveIds();
  const bench = state.tacticBench.map(id => {
    const p=byId.get(id);
    return p && !Number(p.injury_days_remaining || 0) && !Number(p.suspension_matches || 0) ? '<div class="tactic-roster-item"><button class="tactic-player-row bench-player ' +
      (state.selectedTacticPlayer===String(id) ? 'selected' : '') +
      '" draggable="true" data-player-id="' + esc(id) + '"><b>' +
      (p.dynamic_overall ?? p.overall) + '</b><span>' + flagIcon(p.nationality_flag || p.nationality,p.nationality || "Флаг страны") + esc(playerSurname(p.name)) +
      '<small>' + esc(p.position) + ' · запас</small></span></button></div>' : '';
  }).join("");
  const reserves = reserveIds.map(id=>{
    const p=byId.get(id);
    return p && !Number(p.injury_days_remaining || 0) && !Number(p.suspension_matches || 0) ? '<div class="tactic-roster-item"><button class="tactic-player-row reserve-player ' +
      (state.selectedTacticPlayer===String(id) ? 'selected' : '') +
      '" draggable="true" data-player-id="' + esc(id) + '"><b>' +
      (p.dynamic_overall ?? p.overall) + '</b><span>' + flagIcon(p.nationality_flag || p.nationality,p.nationality || "Флаг страны") + esc(playerSurname(p.name)) +
      '<small>' + esc(p.position) + ' · резерв</small></span></button></div>' : '';
  }).join("");
  const settings = state.tacticSettings;
  const setPieceDefinitions = [
    ["captain","Капитан"],["penalty","Пенальти"],["free_kick","Штрафной"],
    ["left_corner","Левый угловой"],["right_corner","Правый угловой"]
  ];
  const setPiecePlayers = state.tacticSlots.map(id => byId.get(String(id))).filter(Boolean);
  settings.set_piece_roles ||= {};
  const preferredSetPiecePositions = {
    captain:["CM","CDM","CB"], penalty:["ST","CF","CAM"], free_kick:["CAM","CM","RM","LM"],
    left_corner:["LW","LM","LWB"], right_corner:["RW","RM","RWB"]
  };
  for (const [role] of setPieceDefinitions) {
    const selectedRoleId = String(settings.set_piece_roles[role] || "");
    if (!setPiecePlayers.some(player => String(player.id) === selectedRoleId)) {
      const fallback = setPiecePlayers.find(player => preferredSetPiecePositions[role].includes(String(player.position || "").toUpperCase())) || setPiecePlayers[0];
      settings.set_piece_roles[role] = fallback ? String(fallback.id) : "";
    }
  }
  const setPieceRoleFields = setPieceDefinitions.map(([role,label]) => {
    const options = setPiecePlayers.map(player => '<option value="' + esc(player.id) + '" ' +
      (String(settings.set_piece_roles?.[role] || "") === String(player.id) ? "selected" : "") + '>' +
      esc(player.name) + ' · ' + esc(player.position) + '</option>').join("");
    return '<label class="tactic-setting"><span>' + label + '</span><select data-set-piece-role="' + role +
      '" class="select-input">' + options + '</select></label>';
  }).join("");
  const select = (id,label,value,options) => `<label class="tactic-setting"><span>${label}</span><select id="${id}" class="select-input">${options.map(([v,l])=>`<option value="${v}" ${value===v?"selected":""}>${l}</option>`).join("")}</select></label>`;
  const options = {
    balanced:"Сбалансированно", short:"Короткий пас", direct:"Вертикальный пас", fast:"Быстрый выход",
    possession:"Контроль мяча", counter:"Контратака", high:"Высокий прессинг", mid:"Средний блок",
    low:"Низкий блок", aggressive:"Агрессивно", conservative:"Осторожно", wide:"Через фланги",
    centre:"Через центр", on_mistake:"Прессинг после потери", heavy:"Постоянный прессинг"
  };
  return `${pageHead("ПЛАН НА МАТЧ","Тактика","Выбери схему, расставь футболистов и настрой поведение команды.")}
    <div class="tactic-toolbar panel">
      <label>СХЕМА<select id="formation" class="select-input">${FORMATIONS.map(f=>`<option value="${esc(f)}" ${formation===f?"selected":""}>${esc(f)}</option>`).join("")}</select></label>
      <span class="lineup-counter">${state.tacticSlots.filter(Boolean).length}/11 В ОСНОВЕ</span>
      <span class="lineup-counter">${state.tacticBench.length}/9 В ЗАПАСЕ</span>
      <button id="auto-lineup" class="btn-secondary">Лучший состав</button>
      <button id="save-tactics" class="btn-primary">Сохранить</button>
    </div>
    <div class="tactic-layout tactic-layout-full">
      <section class="panel tactic-board-panel">
        <div class="panel-head"><h3>Тактическое поле</h3><span>Нажми на двух игроков в любой группе, чтобы поменять их местами</span></div>
        <div class="pitch pitch-football" id="tactic-pitch"><div class="pitch-line"></div><div class="pitch-box pitch-box-top"></div><div class="pitch-box pitch-box-bottom"></div><div class="pitch-circle"></div>${pitchPlayers}</div>
        <div class="catalog-note"><span>ⓘ</span><span>ОВР на поле учитывает позиционный штраф. Родная и дополнительная позиция не снижают рейтинг. Позиция вратаря и полевого игрока — штраф 40.</span></div>
        <div class="squad-bench-block"><div class="panel-head"><h3>Запас</h3><span>5–9 игроков · нажми на двух игроков для обмена</span></div><div class="tactic-roster-grid" id="tactic-bench">${bench || '<p class="empty-state">Скамейка пуста</p>'}</div></div>
        <div class="squad-bench-block"><div class="panel-head"><h3>Резерв</h3><span>Нажми на двух игроков для обмена с основой или запасом</span></div><div class="tactic-roster-grid reserves-list" id="tactic-reserves">${reserves || '<p class="empty-state">В резерве пока нет игроков</p>'}</div></div>
      </section>
      <aside class="panel tactic-controls tactic-settings-panel">
        <div class="panel-head"><h3>Тактика команды</h3><span>Установки на матч</span></div>
        ${select("build-up","Построение атаки",settings.build_up,[["balanced","Сбалансированно"],["short","Короткий пас"],["direct","Вертикальные передачи"],["fast","Быстрый выход"],["possession","Контроль мяча"]])}
        ${select("chance-creation","Создание моментов",settings.chance_creation,[["balanced","Сбалансированно"],["wide","Через фланги"],["centre","Через центр"],["direct","Забросы за спину"],["patient","Терпеливое владение"]])}
        ${select("pressing","Прессинг",settings.pressing,[["on_mistake","После потери"],["heavy","Постоянный прессинг"],["mid","Средний блок"],["low","Низкий блок"]])}
        ${select("defensive-approach","Оборонительная линия",settings.defensive_approach,[["balanced","Сбалансированно"],["aggressive","Высокая линия"],["conservative","Низкий блок"],["offside","Искусственный офсайд"]])}
        ${select("tempo","Темп",settings.tempo,[["balanced","Обычный"],["slow","Медленный"],["fast","Высокий"]])}
        ${select("focus","Акцент команды",settings.focus,[["balanced","Баланс"],["attack","Атака"],["defence","Оборона"],["left","Левый фланг"],["right","Правый фланг"],["centre","Центр поля"]])}
        <label class="tactic-setting"><span>Ширина атаки <b id="width-value">${settings.width}</b></span><input type="range" id="tactic-width" min="1" max="100" value="${settings.width}"></label>
        <label class="tactic-setting"><span>Высота линии <b id="depth-value">${settings.depth}</b></span><input type="range" id="tactic-depth" min="1" max="100" value="${settings.depth}"></label>
        <div class="panel-head"><h3>Роли</h3><span>Назначения на стандарты и капитан</span></div>
        <div class="player-role-list">${setPieceRoleFields}</div>
      </aside>
    </div>`;
}
function locateTacticPlayer(playerId) {
  const id = String(playerId);
  const xiIndex = state.tacticSlots.indexOf(id);
  if (xiIndex >= 0) return {kind: 'xi', index: xiIndex};
  const benchIndex = state.tacticBench.indexOf(id);
  if (benchIndex >= 0) return {kind: 'bench', index: benchIndex};
  const reserveIndex = currentReserveIds().indexOf(id);
  if (reserveIndex >= 0) return {kind: 'reserve', index: reserveIndex};
  return null;
}
function swapRosterPlayers(firstId, secondId) {
  const a = String(firstId), b = String(secondId);
  if (!a || !b || a === b) return;
  const first = locateTacticPlayer(a);
  const second = locateTacticPlayer(b);
  if (!first || !second) return;
  const collections = {xi: state.tacticSlots, bench: state.tacticBench, reserve: state.tacticReserve};
  const firstList = collections[first.kind];
  const secondList = collections[second.kind];
  [firstList[first.index], secondList[second.index]] = [secondList[second.index], firstList[first.index]];
  state.selectedTacticPlayer = null;
  state.selectedTacticSlot = null;
  redrawTactics();
}
function swapTacticPlayers(slotIndex, playerId) {
  const targetId = String(playerId);
  const currentId = state.tacticSlots[slotIndex];
  if (currentId && currentId === targetId) {
    state.selectedTacticPlayer = null;
    state.selectedTacticSlot = null;
    redrawTactics();
    return;
  }
  if (currentId) {
    swapRosterPlayers(currentId, targetId);
    return;
  }
  const target = locateTacticPlayer(targetId);
  if (!target) return;
  if (target.kind === 'xi') state.tacticSlots[target.index] = null;
  else {
    const list = target.kind === 'bench' ? state.tacticBench : state.tacticReserve;
    list.splice(target.index, 1);
  }
  state.tacticSlots[slotIndex] = targetId;
  state.selectedTacticPlayer = null;
  state.selectedTacticSlot = null;
  redrawTactics();
}
function syncTacticSelectionUI() {
  document.querySelectorAll(".pitch-player[data-pitch-slot]").forEach(node => {
    node.classList.toggle("selected", Number(node.dataset.pitchSlot) === state.selectedTacticSlot);
  });
}
function setupTacticsInteractions() {
  document.getElementById("formation")?.addEventListener("change",event=>{
    const previousXI=state.tacticSlots.map(id=>state.squad.find(player=>String(player.id)===String(id))).filter(Boolean);
    const result=optimiseLineup(previousXI,event.target.value);
    const preservedIds=result.starters.map(player=>String(player.id));
    const missing=previousXI.map(player=>String(player.id)).filter(id=>!preservedIds.includes(id));
    state.tacticSlots=preservedIds.concat(missing).slice(0,11);
    state.tacticFormation=event.target.value;
    state.selectedTacticPlayer=null;
    state.selectedTacticSlot=null;
    redrawTactics();
  });
  document.getElementById("auto-lineup")?.addEventListener("click",()=>{
    const formation=document.getElementById("formation").value;
    const result=optimiseLineup(state.squad,formation);
    state.tacticSlots=result.starters.map(player=>String(player.id));
    state.tacticBench=result.remaining.slice(0,7).map(player=>String(player.id));
    state.tacticReserve=[];
    state.selectedTacticPlayer=null;
    state.selectedTacticSlot=null;
    state.tacticFormation=formation;
    redrawTactics();
  });
  document.querySelectorAll("[data-pitch-slot]").forEach(button=>button.addEventListener("click",event=>{
    event.preventDefault();
    const slot=Number(button.dataset.pitchSlot);
    if(state.selectedTacticSlot!==null){
      if(state.selectedTacticSlot===slot){
        state.selectedTacticSlot=null;
        state.selectedTacticPlayer=null;
        syncTacticSelectionUI();
        return;
      }
      const first=state.tacticSlots[state.selectedTacticSlot];
      const second=state.tacticSlots[slot];
      state.tacticSlots[slot]=first;
      state.tacticSlots[state.selectedTacticSlot]=second;
      state.selectedTacticSlot=null;
      state.selectedTacticPlayer=null;
      redrawTactics();
      return;
    }
    if(state.selectedTacticPlayer){
      swapTacticPlayers(slot,state.selectedTacticPlayer);
      return;
    }
    state.selectedTacticSlot=slot;
    state.selectedTacticPlayer=state.tacticSlots[slot] || null;
    syncTacticSelectionUI();
  }));
  document.querySelectorAll(".tactic-player-row").forEach(button=>button.addEventListener("click",()=>{
    const id=String(button.dataset.playerId);
    if(state.selectedTacticSlot!==null){
      swapTacticPlayers(state.selectedTacticSlot,id);
      return;
    }
    if(state.selectedTacticPlayer && state.selectedTacticPlayer!==id){
      swapRosterPlayers(state.selectedTacticPlayer,id);
      return;
    }
    state.selectedTacticPlayer=state.selectedTacticPlayer===id ? null : id;
    redrawTactics();
  }));
  const pitch=document.getElementById("tactic-pitch");
  pitch?.querySelectorAll("[data-pitch-slot]").forEach(slot=>{
    slot.addEventListener("dragstart",event=>{
      event.dataTransfer.setData("text/player-id",state.tacticSlots[Number(slot.dataset.pitchSlot)]||"");
    });
  });
  document.querySelectorAll("[data-player-id]").forEach(node=>{
    node.addEventListener("dragstart",event=>event.dataTransfer.setData("text/player-id",node.dataset.playerId));
  });
  document.querySelectorAll(".tactic-player-row").forEach(target=>{
    target.addEventListener("dragover",event=>event.preventDefault());
    target.addEventListener("drop",event=>{
      event.preventDefault();
      event.stopPropagation();
      const from=event.dataTransfer.getData("text/player-id");
      const to=String(target.dataset.playerId || "");
      if(from && to && from!==to) swapRosterPlayers(from,to);
    });
  });
  pitch?.querySelectorAll("[data-drop-slot]").forEach(slot=>{
    slot.addEventListener("dragover",event=>event.preventDefault());
    slot.addEventListener("drop",event=>{
      event.preventDefault();
      const id=event.dataTransfer.getData("text/player-id");
      if(id) swapTacticPlayers(Number(slot.dataset.dropSlot),id);
    });
  });
  ["build-up","chance-creation","pressing","defensive-approach","tempo","focus"].forEach(id=>{
    document.getElementById(id)?.addEventListener("change",event=>{
      const key=id.replace(/-([a-z])/g,(_,character)=>character.toUpperCase()).replace(/^buildUp$/,"build_up").replace(/^chanceCreation$/,"chance_creation").replace(/^defensiveApproach$/,"defensive_approach");
      state.tacticSettings[key]=event.target.value;
    });
  });
  document.getElementById("tactic-width")?.addEventListener("input",event=>{
    state.tacticSettings.width=Number(event.target.value);
    document.getElementById("width-value").textContent=event.target.value;
  });
  document.getElementById("tactic-depth")?.addEventListener("input",event=>{
    state.tacticSettings.depth=Number(event.target.value);
    document.getElementById("depth-value").textContent=event.target.value;
  });
  document.querySelectorAll("[data-set-piece-role]").forEach(node=>node.addEventListener("change",event=>{
    state.tacticSettings.set_piece_roles ||= {};
    state.tacticSettings.set_piece_roles[event.target.dataset.setPieceRole]=event.target.value;
  }));
  document.getElementById("save-tactics")?.addEventListener("click",saveTactics);
}
function renderFixtures(rows) {
  if (!rows.length) {
    return pageHead("РАСПИСАНИЕ","Календарь","Календарь сезона 2026/27.") +
      '<section class="panel"><div class="empty-state">Матчей пока нет</div></section>';
  }
  if (!state.calendarMonth) {
    const gameDate = String(state.save?.game_date || "2026-07-01").slice(0,10);
    const initialDate = new Date(gameDate + "T12:00:00");
    state.calendarMonth = new Date(initialDate.getFullYear(), initialDate.getMonth(), 1);
  }
  const month = new Date(state.calendarMonth.getFullYear(), state.calendarMonth.getMonth(), 1);
  const monthLabel = month.toLocaleDateString("ru-RU", {month:"long", year:"numeric"});
  // API dates are ISO timestamps; use their calendar date, not the browser timezone.
  const keyDate = value => String(value || "").slice(0,10);
  const byDate = new Map();
  rows.forEach(row => {
    const key = keyDate(row.match_date);
    if (!byDate.has(key)) byDate.set(key, []);
    byDate.get(key).push(row);
  });
  const gameDate = String(state.save?.game_date || "2026-07-01").slice(0,10);
  const offset = (month.getDay()+6)%7;
  const days = new Date(month.getFullYear(), month.getMonth()+1, 0).getDate();
  const cells = [];
  for (let i=0; i<offset; i++) cells.push('<div class="calendar-empty"></div>');
  for (let day=1; day<=days; day++) {
    const key = month.getFullYear() + "-" + String(month.getMonth()+1).padStart(2,"0") + "-" + String(day).padStart(2,"0");
    const match = (byDate.get(key) || [])[0];
    const result = match?.result || "scheduled";
    let cell = '<button class="calendar-day ' +
      (state.selectedCalendarDate===key ? "selected " : "") +
      (key === gameDate ? "game-current " : "") +
      (key < gameDate ? "past-day " : "") +
      (match ? "has-event" : "") + '" data-calendar-date="' + key + '" title="' +
      (match ? esc(match.opponent_name) : "") + '"><b>' + day + '</b>';
    if (match) {
      const score = match.status === "completed"
        ? String(match.home_score) + " : " + String(match.away_score)
        : "— : —";
      cell += '<span class="calendar-day-event">' +
        crest(match.opponent_name, match.opponent_logo) +
        '<span class="calendar-day-opponent"><b>' + esc(match.opponent_name) +
        '</b><small class="calendar-day-meta">' + esc(match.tournament_name || "Турнир") +
        ' · ' + esc(match.stage_label || "МАТЧ") +
        '</small><small class="calendar-day-homeaway">' + (match.is_home ? "ДОМА" : "В ГОСТЯХ") +
        '</small></span><strong class="calendar-day-score ' + result + '">' + score +
        '</strong></span>';
    }
    cell += '</button>';
    cells.push(cell);
  }
  const currentGameDate = keyDate(state.save?.game_date || "2026-07-01");
  const latestCompletedDate = rows
    .filter(row => row.status === "completed")
    .map(row => keyDate(row.match_date))
    .filter(day => day <= currentGameDate)
    .sort()
    .pop();
  const selected = state.selectedCalendarDate ||
    (byDate.has(currentGameDate) ? currentGameDate : (latestCompletedDate || currentGameDate));
  const selectedRows = byDate.get(selected) || [];
  const selectedContent = selectedRows.length ? selectedRows.map(f => {
    const score = f.status === "completed"
      ? String(f.home_score) + " : " + String(f.away_score)
      : "— : —";
    const result = f.result || "scheduled";
    const homeScorers=scorerNames(f.home_scorers),awayScorers=scorerNames(f.away_scorers);
    const scorerLine=f.status==="completed"&&(homeScorers||awayScorers)
      ? '<small class="calendar-match-scorers">'+(homeScorers||'—')+'<br>'+(awayScorers||'—')+'</small>' : '';
    return '<button type="button" class="calendar-match-row calendar-selected-match" data-fixture-id="' + esc(f.id) + '">' +
      '<div class="calendar-selected-opponent">' + crest(f.opponent_name, f.opponent_logo) +
      '<span><b>' + esc(f.opponent_name) + '</b><small>' + esc(f.tournament_name || "Турнир") +
      '</small></span></div><div class="calendar-match-details"><span>' +
      esc(f.stage_label || "МАТЧ") + '</span><span>' + (f.is_home ? "ДОМА" : "В ГОСТЯХ") +
      '</span></div><strong class="calendar-match-score ' + result + '">' + score +
      '</strong>'+scorerLine+'<small>' + (f.status === "completed" ? "МАТЧ СЫГРАН · ПОДРОБНОСТИ ↗" : "ЗАПЛАНИРОВАН · ПРЕВЬЮ ↗") +
      '</small></button>';
  }).join("") : '<div class="empty-state">На выбранную дату матчей нет</div>';
  const weekdays = ["ПН","ВТ","СР","ЧТ","ПТ","СБ","ВС"].map(day => '<span>' + day + '</span>').join("");
  return pageHead("СЕЗОН 2026/27","Календарь","Месячный календарь матчей твоего клуба.") +
    '<div class="calendar-layout panel"><section class="calendar-main">' +
    '<div class="calendar-month-nav"><button class="btn-quiet" id="calendar-prev">‹</button><h2>' + monthLabel +
    '</h2><button class="btn-quiet" id="calendar-next">›</button></div>' +
    '<div class="calendar-simulation-toolbar"><span id="calendar-running-date">Текущая дата: ' + dateLabel(gameDate + "T12:00:00") + '</span><button type="button" id="calendar-simulation-stop" class="btn-secondary"' + (state.calendarSimulation?.running ? '' : ' hidden') + '>Остановить симуляцию</button></div>' +
    '<p class="calendar-scrub-hint">Зажми дату на полсекунды и веди пальцем по календарю, чтобы перемотать дни</p>' +
    '<div class="calendar-weekdays">' + weekdays + '</div><div class="calendar-grid">' + cells.join("") +
    '</div><div class="calendar-legend"><span class="calendar-score win">Победа</span>' +
    '<span class="calendar-score draw">Ничья</span><span class="calendar-score loss">Поражение</span></div></section>' +
    '<aside class="calendar-selected"><div class="eyebrow">ВЫБРАННЫЙ ДЕНЬ</div><h3>' +
    dateLabel(selected + "T12:00:00") + '</h3>' + selectedContent + '</aside></div>';
}
function applyCalendarResults(results) {
  for (const result of results || []) {
    const fixture = state.fixtures.find(row => String(row.id) === String(result.fixture_id));
    if (!fixture) continue;
    fixture.status = "completed";
    fixture.home_score = result.home_score;
    fixture.away_score = result.away_score;
    const clubScore = fixture.is_home ? result.home_score : result.away_score;
    const opponentScore = fixture.is_home ? result.away_score : result.home_score;
    fixture.result = clubScore > opponentScore ? "win" : clubScore < opponentScore ? "loss" : "draw";
    const scoreText = String(result.home_score) + " : " + String(result.away_score);
    const dateKey = String(fixture.match_date || "").slice(0,10);
    const dayCell = document.querySelector('[data-calendar-date="' + dateKey + '"]');
    const updateScore = node => {
      if (!node) return;
      node.textContent = scoreText;
      node.classList.remove("scheduled","win","loss","draw");
      node.classList.add(fixture.result);
    };
    updateScore(dayCell?.querySelector(".calendar-day-score"));
    const selectedMatch = Array.from(document.querySelectorAll(".calendar-selected-match"))
      .find(node => String(node.dataset.fixtureId) === String(fixture.id));
    updateScore(selectedMatch?.querySelector(".calendar-match-score"));
  }
  state.tabCache.fixtures = state.fixtures;
}
function setupCalendarInteractions() {
  document.getElementById("calendar-prev")?.addEventListener("click", () => {
    state.calendarMonth = new Date(state.calendarMonth.getFullYear(), state.calendarMonth.getMonth()-1, 1);
    renderCurrent();
  });
  document.getElementById("calendar-next")?.addEventListener("click", () => {
    state.calendarMonth = new Date(state.calendarMonth.getFullYear(), state.calendarMonth.getMonth()+1, 1);
    renderCurrent();
  });
  document.getElementById("calendar-simulation-stop")?.addEventListener("click", () => {
    const simulation = state.calendarSimulation;
    if (!simulation?.running) return;
    simulation.cancelRequested = true;
    const button = document.getElementById("calendar-simulation-stop");
    if (button) {
      button.disabled = true;
      button.textContent = "Останавливаем…";
    }
  });
  const advanceCalendarToDate = async targetDate => {
    if (state.calendarSimulation?.running) return;
    const initialDate = String(state.save?.game_date || "2026-07-01").slice(0,10);
    if (targetDate < initialDate) {
      toast("Нельзя перемотать карьеру назад. Выбери текущую или будущую дату.",true);
      return;
    }
    const start = new Date(initialDate + "T12:00:00");
    const end = new Date(targetDate + "T12:00:00");
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return;
    const simulation = {running:true,cancelRequested:false,currentDate:initialDate};
    state.calendarSimulation = simulation;
    let advancedDate = initialDate;
    let failed = false;
    let lastManagerResult = null;
    state.calendarMonth = new Date(start.getFullYear(),start.getMonth(),1);
    state.selectedCalendarDate = initialDate;

    try {
      await renderCurrent();
      const matchDates = new Set((state.fixtures || [])
        .map(row => String(row.match_date || "").slice(0,10))
        .filter(day => day >= initialDate && day <= targetDate));
      const processedMatchDates = new Set();
      const updateVisibleDate = key => {
        simulation.currentDate = key;
        state.selectedCalendarDate = key;
        if (state.save) state.save.game_date = key;
        const label = dateLabel(key + "T12:00:00");
        const runningDate = document.getElementById("calendar-running-date");
        if (runningDate) runningDate.textContent = "Текущая дата: " + label;
        const globalDate = document.querySelector(".career-date small");
        if (globalDate) globalDate.textContent = label;
        document.querySelectorAll("[data-calendar-date]").forEach(cell => {
          const cellDate = cell.dataset.calendarDate;
          cell.classList.toggle("selected",cellDate===key);
          cell.classList.toggle("game-current",cellDate===key);
          cell.classList.toggle("past-day",cellDate<key);
        });
      };
      const persistThroughDate = async key => {
        const result = await api('/api/game/advance-to-date?target_date=' + encodeURIComponent(key), {method:'POST',body:'{}'});
        advancedDate = String(result.game_date || key).slice(0,10);
        if (state.save) state.save.game_date = advancedDate;
        applyCalendarResults(result.results || []);
        const ownMatch = result.manager_result || (result.results || []).slice(-1)[0];
        if (result.manager_result && ownMatch) lastManagerResult = ownMatch;
        return result;
      };
      let cursor = new Date(start);
      while (cursor <= end) {
        if (simulation.cancelRequested) break;
        const key = cursor.getFullYear() + "-" + String(cursor.getMonth()+1).padStart(2,"0") + "-" + String(cursor.getDate()).padStart(2,"0");
        const monthKey = cursor.getFullYear() + "-" + cursor.getMonth();
        if (state.calendarMonth.getFullYear() + "-" + state.calendarMonth.getMonth() !== monthKey) {
          state.calendarMonth = new Date(cursor.getFullYear(),cursor.getMonth(),1);
          await renderCurrent();
        }
        updateVisibleDate(key);
        await new Promise(resolve => setTimeout(resolve,18));
        if (simulation.cancelRequested) break;
        if (matchDates.has(key) && key >= advancedDate && !processedMatchDates.has(key)) {
          await persistThroughDate(key);
          processedMatchDates.add(key);
        }
        cursor.setDate(cursor.getDate()+1);
      }
      if (simulation.currentDate > advancedDate ||
          (matchDates.has(simulation.currentDate) && !processedMatchDates.has(simulation.currentDate))) {
        const result = await persistThroughDate(simulation.currentDate);
        if (!simulation.cancelRequested && !result.manager_result) {
          toast('Дата обновлена: ' + dateLabel(advancedDate + "T12:00:00") + '. Твой клуб в этот день не играл.');
        }
      }
    } catch (err) {
      failed = true;
      if (state.save) state.save.game_date = advancedDate;
      toast(err.message,true);
    } finally {
      if (state.save) state.save.game_date = advancedDate;
      state.selectedCalendarDate = advancedDate;
      state.calendarSimulation = null;
      invalidateCareerTabs();
      state.tabCache.fixtures = state.fixtures;
      await renderCurrent();
      if (!failed && lastManagerResult) {
        toast(lastManagerResult.home + ' ' + lastManagerResult.home_score + ':' + lastManagerResult.away_score + ' ' + lastManagerResult.away);
      }
      if (!failed && simulation.cancelRequested) {
        toast("Симуляция остановлена: " + dateLabel(advancedDate + "T12:00:00"));
      }
    }
  };
  let activeCalendarPress = null;
  let suppressCalendarClickUntil = 0;
  const clearCalendarScrub = press => {
    if (!press) return;
    clearTimeout(press.timer);
    document.removeEventListener("pointermove", press.moveHandler);
    document.removeEventListener("pointerup", press.endHandler);
    document.removeEventListener("pointercancel", press.cancelHandler);
    if (activeCalendarPress === press) activeCalendarPress = null;
    document.body.classList.remove("calendar-scrubbing");
    document.querySelectorAll(".calendar-day.scrub-target").forEach(cell => {
      cell.classList.remove("scrub-target");
    });
  };
  document.querySelectorAll("[data-calendar-date]").forEach(button => {
    button.addEventListener("click", event => {
      if (state.calendarSimulation?.running) {
        event.preventDefault();
        return;
      }
      if (Date.now() < suppressCalendarClickUntil) {
        event.preventDefault();
        return;
      }
      state.selectedCalendarDate = button.dataset.calendarDate;
      renderCurrent();
    });
    button.addEventListener("contextmenu", event => {
      event.preventDefault();
      if (state.calendarSimulation?.running) return;
      advanceCalendarToDate(button.dataset.calendarDate);
    });
    button.addEventListener("pointerdown", event => {
      if (state.calendarSimulation?.running) return;
      if (event.pointerType !== "touch" || !event.isPrimary) return;
      if (activeCalendarPress) clearCalendarScrub(activeCalendarPress);

      const press = {
        pointerId: event.pointerId,
        originDate: button.dataset.calendarDate,
        targetDate: button.dataset.calendarDate,
        scrubbing: false,
        timer: null,
        moveHandler: null,
        endHandler: null,
        cancelHandler: null,
      };
      activeCalendarPress = press;

      const selectScrubTarget = targetDate => {
        if (!targetDate || targetDate === press.targetDate) return;
        press.targetDate = targetDate;
        document.querySelectorAll("[data-calendar-date]").forEach(cell => {
          cell.classList.toggle("scrub-target", cell.dataset.calendarDate === targetDate);
        });
      };
      press.moveHandler = moveEvent => {
        if (moveEvent.pointerId !== press.pointerId || !press.scrubbing) return;
        const pointed = document.elementFromPoint(moveEvent.clientX, moveEvent.clientY);
        const cell = pointed?.closest?.("[data-calendar-date]");
        if (cell) selectScrubTarget(cell.dataset.calendarDate);
      };
      press.endHandler = endEvent => {
        if (endEvent.pointerId !== press.pointerId) return;
        const shouldAdvance = press.scrubbing;
        const targetDate = press.targetDate;
        clearCalendarScrub(press);
        if (shouldAdvance) {
          suppressCalendarClickUntil = Date.now() + 900;
          endEvent.preventDefault();
          advanceCalendarToDate(targetDate);
        }
      };
      press.cancelHandler = cancelEvent => {
        if (cancelEvent.pointerId === press.pointerId) clearCalendarScrub(press);
      };

      document.addEventListener("pointermove", press.moveHandler);
      document.addEventListener("pointerup", press.endHandler);
      document.addEventListener("pointercancel", press.cancelHandler);
      press.timer = setTimeout(() => {
        if (activeCalendarPress !== press) return;
        press.scrubbing = true;
        document.body.classList.add("calendar-scrubbing");
        button.classList.add("scrub-target");
      }, 480);
    });
  });
}

function tournamentMark(name, logo) {
  const safe = typeof logo === 'string' && (/^https:\/\//i.test(logo) || logo.startsWith('/static/')) ? logo : '';
  const title = String(name || '').toLocaleLowerCase('en');
  const variant = title.includes('russian premier') || title.includes('рпл') ? ' tournament-mark--rpl' :
    title.includes('eliteserien') ? ' tournament-mark--eliteserien' :
    title.includes('ligue 1') ? ' tournament-mark--ligue1' : '';
  return '<span class="tournament-mark' + variant + '"><span' + (safe ? ' hidden' : '') + '>' + esc(initials(name)) + '</span>' +
    (safe ? '<img src="' + esc(safe) + '" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.hidden=true;this.previousElementSibling.hidden=false">' : '') + '</span>';
}
function matchStatRow(label, homeValue, awayValue, suffix = '') {
  const left = Number(homeValue || 0), right = Number(awayValue || 0);
  const total = left + right;
  const leftWidth = total > 0 ? Math.max(0, Math.min(100, left / total * 100)) : 50;
  const rightWidth = 100 - leftWidth;
  const same = left === right;
  return `<div class="match-stat-row">
    <b class="home-stat ${left > right && !same ? 'stat-better' : ''}">${esc(homeValue ?? '—')}${suffix}</b>
    <span class="stat-name">${esc(label)}</span>
    <b class="away-stat ${right > left && !same ? 'stat-better' : ''}">${esc(awayValue ?? '—')}${suffix}</b>
    <span class="stat-track"><i class="stat-home-fill" style="width:${leftWidth}%"></i><i class="stat-away-fill" style="width:${rightWidth}%"></i></span>
  </div>`;
}
async function showMatchDetails(fixtureId) {
  document.getElementById('match-detail-modal')?.remove();
  const loadingModal = document.createElement('div');
  loadingModal.id = 'match-detail-modal';
  loadingModal.className = 'match-modal-backdrop';
  loadingModal.innerHTML = '<section class="match-modal panel"><button type="button" class="modal-close" id="close-match-modal" aria-label="Закрыть">×</button><div class="empty-state"><span class="loading-spinner"></span><strong>Загружаем отчёт матча</strong>Получаем события, оценки и статистику…</div></section>';
  loadingModal.addEventListener('click', event => { if (event.target === loadingModal) loadingModal.remove(); });
  document.body.appendChild(loadingModal);
  loadingModal.querySelector('#close-match-modal').addEventListener('click', () => loadingModal.remove());
  try {
    const data = await api('/api/matches/' + encodeURIComponent(fixtureId));
    if (!loadingModal.isConnected) return;
    loadingModal.remove();
    const fixture = data.fixture || {};
    const stats = data.stats;
    const home = stats?.home || {};
    const away = stats?.away || {};
    const players = data.players || [];
    const events = data.events || [];
    const hasStats = Boolean(data.stats_available);
    const timelineLabels = {
      goal: 'ГОЛ',
      penalty_goal: 'ГОЛ С ПЕНАЛЬТИ',
      own_goal: 'АВТОГОЛ',
      yellow_card: 'ЖЁЛТАЯ КАРТОЧКА',
      red_card: 'КРАСНАЯ КАРТОЧКА',
      injury: 'ТРАВМА',
      substitution: 'ЗАМЕНА',
      penalty_miss: 'НЕЗАБИТЫЙ ПЕНАЛЬТИ',
      var: 'VAR'
    };
    const scorerForEvent = event => event.player_name
      ? event.player_name + (event.assist_name && ['goal','penalty_goal'].includes(event.event_type) ? ' (' + event.assist_name + ')' : '')
      : '';
    const scorerLines = club => events
      .filter(event => event.club_name === club && ['goal','penalty_goal','own_goal'].includes(event.event_type))
      .map(scorerForEvent).filter(Boolean).map(esc).join(', ');
    const timeline = events.map(event => {
      const detail = event.detail || {};
      const eventTitle = detail.name || detail.injury || detail.reason || timelineLabels[event.event_type] || event.event_type;
      const isGoal = ['goal','penalty_goal'].includes(event.event_type);
      const actor = isGoal ? scorerForEvent(event) : (event.player_name || event.club_name || '');
      const assist = !isGoal && event.assist_name ? ' · пас: ' + esc(event.assist_name) : '';
      const injuryName = detail.name ? ' · ' + esc(detail.name) : '';
      const days = detail.days_out ? ' · выбыл на ' + detail.days_out + ' дн.' : '';
      const returnDate = detail.return_date ? ' · возвращение ' + dateLabel(detail.return_date) : '';
      return `<div class="match-timeline-event event-${esc(event.event_type)}">
        <b>${Number(event.minute || 0)}'${event.added_time ? '+' + event.added_time : ''}</b>
        <span><strong>${esc(timelineLabels[event.event_type] || eventTitle)}</strong>
        <small>${esc(actor)}${injuryName}${assist}${days}${returnDate}</small></span>
        <em>${esc(event.club_name || '')}</em>
      </div>`;
    }).join('');
    const playerRows = players.map(player => {
      const isGoalkeeper = String(player.position || '').toUpperCase() === 'GK';
      const specialStats = isGoalkeeper
        ? 'Сейвы: ' + Number(player.saves || 0)
        : 'Удары: ' + Number(player.shots || 0) +
          ' · Отборы: ' + Number(player.tackles || 0) +
          ' · Перехваты: ' + Number(player.interceptions || 0);
      return '<tr class="' + (player.is_mvp ? 'mvp-row' : '') + '">' +
        '<td>' + (player.is_mvp ? '<b class="mvp-mark">MVP</b>' : '') + esc(player.name) + '</td>' +
        '<td>' + esc(player.club_name) + '</td><td><b class="rating">' + Number(player.rating).toFixed(1) + '</b></td>' +
        '<td>' + Number(player.minutes_played || 0) + "'</td><td>" + Number(player.goals || 0) + '</td><td>' + Number(player.assists || 0) + '</td>' +
        '<td>' + Number(player.passes || 0) + '</td><td>' + Number(player.passes ? Math.round(Number(player.accurate_passes || 0) * 100 / Number(player.passes)) : 0) + '%</td>' +
        '<td>' + specialStats + '</td><td title="Карточки">' +
        ('🟨'.repeat(Math.min(2,Math.max(0,Number(player.yellow_cards||0)))) +
         '🟥'.repeat(Math.min(1,Math.max(0,Number(player.red_cards||0)))) || '—') + '</td></tr>';
    }).join('');
    const keyMoments = events.filter(event => ['goal','penalty_goal','own_goal','penalty_miss','red_card'].includes(event.event_type));
    const teamKeyMoments = club => keyMoments.filter(event => event.club_name === club).map(event => {
      const detail = event.detail || {};
      const label = event.event_type === 'penalty_miss' ? 'Пенальти не забит' : event.event_type === 'red_card' ? 'Красная карточка' :
        event.event_type === 'own_goal' ? 'Автогол' : event.event_type === 'penalty_goal' ? 'Гол с пенальти' : 'Гол';
      const scorer = ['goal','penalty_goal'].includes(event.event_type) ? scorerForEvent(event) : (event.player_name || label);
      return '<div class="match-key-moment"><b>' + Number(event.minute || 0) + "'</b> " + esc(scorer) +
        ' · ' + label +
        (detail.reason ? ' · ' + esc(detail.reason) : '') + '</div>';
    }).join('') || '<small>Ключевых эпизодов нет</small>';
    const modal = document.createElement('div');
    modal.id = 'match-detail-modal';
    modal.className = 'match-modal-backdrop';
    modal.innerHTML = `<section class="match-modal panel">
      <button type="button" class="modal-close" id="close-match-modal" aria-label="Закрыть">×</button>
      <div class="eyebrow">${esc(fixture.tournament_name || 'ТУРНИР')} · ${dateLabel(fixture.match_date)}</div>
      <div class="match-modal-scoreline">
        <div>${crest(fixture.home_name,fixture.home_logo,'large')}<b>${esc(fixture.home_name)}</b>${scorerLines(fixture.home_name)?'<small class="match-score-scorers">'+scorerLines(fixture.home_name)+'</small>':''}</div>
        <strong>${fixture.status === 'completed' ? fixture.home_score + ' : ' + fixture.away_score : '— : —'}</strong>
        <div>${crest(fixture.away_name,fixture.away_logo,'large')}<b>${esc(fixture.away_name)}</b>${scorerLines(fixture.away_name)?'<small class="match-score-scorers">'+scorerLines(fixture.away_name)+'</small>':''}</div>
      </div>
      ${hasStats ? '<section class="match-key-moments"><div><b>' + esc(fixture.home_name) + '</b>' + teamKeyMoments(fixture.home_name) + '</div><div><b>' + esc(fixture.away_name) + '</b>' + teamKeyMoments(fixture.away_name) + '</div></section>' : ''}
      ${data.historical_estimate ? '<div class="catalog-note estimate-note">Историческая реконструкция статистики. Итог матча сохранён, индивидуальные показатели и рейтинг рассчитаны приблизительно.</div>' : ''}
      ${!hasStats ? '<div class="empty-state"><strong>Матч ещё не сыгран</strong>После симуляции появятся события, рейтинги и статистика.</div>' : ''}
      ${hasStats ? `<section class="match-modal-section"><h3>Статистика матча</h3>
        ${matchStatRow('Владение',home.possession,away.possession,'%')}
        ${matchStatRow('Удары',home.shots,away.shots)}
        ${matchStatRow('В створ',home.shots_on_target,away.shots_on_target)}
        ${matchStatRow('Передачи',home.passes,away.passes)}
        ${matchStatRow('Точность передач',home.pass_accuracy,away.pass_accuracy,'%')}
        ${matchStatRow('Ожидаемые голы xG',home.xg,away.xg)}
        ${matchStatRow('Офсайды',home.offsides,away.offsides)}
        ${matchStatRow('Угловые',home.corners,away.corners)}
        ${matchStatRow('Фолы',home.fouls,away.fouls)}
        ${matchStatRow('Жёлтые карточки',home.yellow_cards,away.yellow_cards)}
        ${matchStatRow('Красные карточки',home.red_cards,away.red_cards)}
      </section>
      <section class="match-modal-section"><h3>Ход матча</h3><div class="match-timeline">${timeline || '<div class="empty-state">События матча не записаны</div>'}</div></section>
      <section class="match-modal-section"><h3>Оценки игроков</h3><div class="table-wrap"><table class="match-player-table">
        <thead><tr><th>Игрок</th><th>Клуб</th><th>Оценка</th><th>Мин.</th><th>Г</th><th>А</th><th>П</th><th>Точн.</th><th>Показатели</th><th>Карточки</th></tr></thead>
        <tbody>${playerRows || '<tr><td colspan="10">Статистика игроков недоступна</td></tr>'}</tbody>
      </table></div></section>` : ''}
    </section>`;
    document.body.appendChild(modal);
    document.getElementById('close-match-modal').addEventListener('click', () => modal.remove());
    modal.addEventListener('click', event => { if (event.target === modal) modal.remove(); });
  } catch (error) {
    document.getElementById('match-detail-modal')?.remove();
    toast(error.message, true);
  }
}
function leagueZone(tournament, position, teamCount) {
  const name = String(tournament?.name || '').toLowerCase();
  const country = String(tournament?.country || '').toLowerCase();
  const tier = Number(tournament?.tier || 1);
  const leagueCode = String(tournament?.code || '').replace(/^SM27-/, '');
  if (tournament?.tournament_type === 'continental' ||
      /champions league|europa league|conference league|лига чемпионов|лига европы|лига конференций/.test(name)) {
    if (position <= 8) return 'zone-ucl';
    if (position <= 24) return 'zone-europe-playoff';
    return 'zone-out';
  }
  if (tier > 1) {
    const isEnglishChampionship = /championship/.test(name) || leagueCode === 'ENG-CH';
    const promotion = isEnglishChampionship
      ? 2
      : Math.min(2,Math.max(1,Math.floor(teamCount*.12)));
    const playoff = isEnglishChampionship
      ? 4
      : Math.min(teamCount-promotion-3,Math.max(2,Math.ceil(teamCount*.18)));
    if (position<=promotion) return 'zone-promotion';
    if (position<=promotion+playoff) return 'zone-promotion-playoff';
    if (tournament?.has_lower_division && position>teamCount-3) return 'zone-relegation';
    return '';
  }
  const formats = {
    'ENG-PL':{ucl:4,uel:2,uecl:1,playoff:0,relegation:3},
    'ESP-LL':{ucl:4,uel:2,uecl:1,playoff:0,relegation:3},
    'ITA-SA':{ucl:4,uel:2,uecl:1,playoff:0,relegation:3},
    'DEU-BL':{ucl:4,uel:2,uecl:1,playoff:1,relegation:2},
    'FRA-L1':{ucl:3,uel:2,uecl:1,playoff:1,relegation:2},
    'PRT-PL':{ucl:2,uel:2,uecl:1,playoff:1,relegation:2},
    'NLD-ED':{ucl:1,uel:2,uecl:1,playoff:1,relegation:2},
    'RUS-L1':{ucl:2,uel:2,uecl:2,playoff:1,relegation:2},
    'TUR-SL':{ucl:1,uel:1,uecl:2,playoff:0,relegation:3},
    'UKR-L1':{ucl:1,uel:1,uecl:1,playoff:2,relegation:2},
    'BEL-PL':{ucl:1,uel:1,uecl:2,playoff:0,relegation:2},
    'GRC-L1':{ucl:1,uel:1,uecl:2,playoff:0,relegation:0}
  };
  const format = formats[leagueCode];
  if (format) {
    const uclEnd=format.ucl;
    const uelEnd=uclEnd+format.uel;
    const ueclEnd=uelEnd+format.uecl;
    if (format.ucl>0 && position<=uclEnd) return 'zone-ucl';
    if (format.uel>0 && position<=uelEnd) return 'zone-uel';
    if (format.uecl>0 && position<=ueclEnd) return 'zone-uecl';
    if (tournament?.has_lower_division && format.relegation>0) {
      const playoffStart=teamCount-format.relegation-format.playoff;
      const relegationStart=teamCount-format.relegation;
      if (format.playoff>0 && position>playoffStart && position<=relegationStart) return 'zone-relegation-playoff';
      if (position>relegationStart) return 'zone-relegation';
    }
    return '';
  }
  const isEngland=/england|англи/.test(country) || /premier league/.test(name);
  const isGermany=/germany|герман/.test(country) || /bundesliga/.test(name);
  const isFrance=/france|франц/.test(country) || /ligue 1/.test(name);
  const isNetherlands=/netherlands|нидерланд/.test(country) || /eredivisie/.test(name);
  const isPortugal=/portugal|португал/.test(country) || /primeira liga/.test(name);
  const isScotland=/scotland|шотланд/.test(country) || /premiership/.test(name);
  const isSpain=/spain|испан/.test(country) || /la liga/.test(name);
  const isItaly=/italy|итал/.test(country) || /serie a/.test(name);
  const isRussia=/russia|росси/.test(country) || /рпл|premier liga/.test(name);
  if (tournament?.has_lower_division && position>teamCount-(isGermany||isFrance||isPortugal?2:3)) return 'zone-relegation';
  if (isEngland || isSpain || isItaly || isGermany || isFrance) {
    if(position<=4)return 'zone-ucl';
    if(position===5)return 'zone-uel';
    if(position===6)return 'zone-uecl';
    return '';
  }
  if (isNetherlands) {
    if(position<=2)return 'zone-ucl';
    if(position===3)return 'zone-ucl-playoff';
    if(position===4)return 'zone-uel';
    if(position<=8)return 'zone-europe-playoff';
    return '';
  }
  if (isPortugal) {
    if(position<=2)return 'zone-ucl';
    if(position===3)return 'zone-ucl-playoff';
    if(position===4)return 'zone-uel';
    if(position===5)return 'zone-uecl';
    return '';
  }
  if (isScotland) {
    if(position<=2)return 'zone-ucl';
    if(position===3)return 'zone-uel';
    if(position===4)return 'zone-uecl';
    return '';
  }
  if (isRussia) {
    if(position<=2)return 'zone-ucl';
    if(position<=4)return 'zone-uel';
    if(position<=6)return 'zone-uecl';
    return '';
  }
  if(position<=4)return 'zone-ucl';
  if(position===5)return 'zone-uel';
  if(position===6)return 'zone-uecl';
  return '';
}
function renderZoneLegend(tournament, standings = []) {
  const isUefaLeaguePhase = tournament?.format?.competition_format === 'uefa_swiss'
    || /champions league|europa league|conference league/.test(String(tournament?.name || '').toLowerCase());
  const labels = isUefaLeaguePhase ? [
    ['zone-ucl','Плей-офф'],['zone-europe-playoff','Стыковые матчи']
  ] : [
    ['zone-ucl','Лига чемпионов'],['zone-ucl-playoff','Квалификация ЛЧ'],
    ['zone-uel','Лига Европы'],['zone-uecl','Лига конференций'],
    ['zone-europe-playoff','Плей-офф за еврокубки'],
    ['zone-promotion','Повышение'],['zone-promotion-playoff','Плей-офф за повышение'],
    ['zone-relegation-playoff','Переходные матчи'],['zone-relegation','Вылет']
  ];
  const activeZones = new Set((standings || []).map((row,index)=>leagueZone(tournament,index+1,standings.length)));
  const visible = labels.filter(([zone]) => activeZones.has(zone));
  return visible.length ? `<div class="table-zone-legend">${visible.map(([zone,label])=>`<span><i class="${zone}"></i>${label}</span>`).join('')}</div>` : '';
}
function renderTournamentStandings(rows, tournament, options = {}) {
  const allRows=rows||[], teamCount=allRows.length;
  const managedIndex=options.managedClubId?allRows.findIndex(row=>String(row.club_id||row.id)===String(options.managedClubId)):allRows.findIndex(row=>row.name===state.save?.club_name);
  let visibleRows=allRows, offset=0;
  if(options.compact&&managedIndex>=0&&allRows.length>6){offset=Math.max(0,Math.min(allRows.length-6,managedIndex-3));visibleRows=allRows.slice(offset,offset+6);}
  if(options.compact){
    const rowsMarkup=visibleRows.map((r,i)=>{
      const position=offset+i+1,zone=leagueZone(tournament,position,teamCount);
      const isManaged=options.managedClubId?String(r.club_id||r.id)===String(options.managedClubId):r.name===state.save?.club_name;
      return '<tr class="'+zone+' '+(isManaged?'me-row overview-me-row':'')+'"><td><span class="table-position">'+position+'</span></td><td><div class="team-cell">'+crest(r.name,r.logo_url)+esc(r.name)+'</div></td><td>'+Number(r.played||0)+'</td><td><b>'+Number(r.points||0)+'</b></td></tr>';
    }).join('');
    return '<div class="table-wrap overview-mini-table"><table class="league-standings overview-compact-standings"><thead><tr><th>#</th><th>Клуб</th><th>И</th><th>ОЧКИ</th></tr></thead><tbody>'+(rowsMarkup||'<tr><td colspan="4">Таблица пока пустая</td></tr>')+'</tbody></table></div><div class="overview-table-position">Позиция '+(managedIndex+1)+' из '+teamCount+'</div>';
  }
  const formLabel={W:'Победа',D:'Ничья',L:'Поражение'};
  const formMarkup=result=>{const value=String(result||'').toUpperCase(),tone=value==='W'?'win':value==='D'?'draw':'loss';return '<span class="form-square form-'+tone+'" title="'+formLabel[value]+'" aria-label="'+formLabel[value]+'"></span>';};
  const fullRows=allRows.map((r,i)=>{const position=i+1,zone=leagueZone(tournament,position,teamCount),form=Array.isArray(r.form)?r.form:[],isManaged=options.managedClubId?String(r.club_id||r.id)===String(options.managedClubId):r.name===state.save?.club_name;return '<tr class="'+zone+' '+(isManaged?'me-row':'')+'"><td><span class="table-position">'+position+'</span></td><td><div class="team-cell">'+crest(r.name,r.logo_url)+esc(r.name)+'</div></td><td>'+r.played+'</td><td>'+r.won+'</td><td>'+r.drawn+'</td><td>'+r.lost+'</td><td>'+r.goals_for+'</td><td>'+r.goals_against+'</td><td>'+r.goal_difference+'</td><td><b>'+r.points+'</b></td><td><div class="standings-form">'+(form.map(formMarkup).join('')||'<span class="form-empty">—</span>')+'</div></td></tr>';}).join('');
  return '<div class="table-wrap"><table class="league-standings"><thead><tr><th>#</th><th>Клуб</th><th>И</th><th>В</th><th>Н</th><th>П</th><th>ЗМ</th><th>ПМ</th><th>РМ</th><th>ОЧКИ</th><th>ФОРМА</th></tr></thead><tbody>'+(fullRows||'<tr><td colspan="11">Таблица пока пустая</td></tr>')+'</tbody></table></div>'+renderZoneLegend(tournament,allRows);
}
function renderTopTen(title, players, field, formatter = value => value, minimumAppearances = 0) {
  const sorted = [...(players || [])].filter(p => Number(p[field] || 0) > 0 || field === 'average_rating')
    .filter(p => Number(p.appearances || 0) >= minimumAppearances)
    .sort((a,b)=>Number(b[field] || 0)-Number(a[field] || 0) || Number(b.goals || 0)-Number(a.goals || 0))
    .slice(0,10);
  return `<section class="panel top-ten-card"><div class="panel-head"><h3>${title}</h3><span>ТОП-10</span></div>
    <div class="top-ten-list">${sorted.map((p,i)=>`<div class="top-ten-row">
      <b class="top-ten-rank">${i+1}</b><span class="top-ten-player"><strong>${flagIcon(p.nationality_flag,p.nationality || 'Флаг страны')}${esc(p.name)}</strong><small>${esc(p.club_name)} · ${esc(p.position || '')}</small></span>
      <strong class="top-ten-value">${formatter(p[field])}</strong>
    </div>`).join('') || '<div class="empty-state">Статистика появится после матчей</div>'}</div></section>`;
}
function renderTeamTopTen(title, teams, field, formatter = value => value) {
  const sorted = [...(teams || [])].filter(team=>team[field]!=null)
    .sort((a,b)=>Number(b[field] || 0)-Number(a[field] || 0)).slice(0,10);
  return `<section class="panel top-ten-card"><div class="panel-head"><h3>${title}</h3><span>ТОП-10</span></div>
    <div class="top-ten-list">${sorted.map((team,i)=>`<div class="top-ten-row">
      <b class="top-ten-rank">${i+1}</b><span class="top-ten-player"><strong>${crest(team.name,team.logo_url)}${esc(team.name)}</strong></span>
      <strong class="top-ten-value">${formatter(team[field])}</strong>
    </div>`).join('') || '<div class="empty-state">Статистика появится после матчей</div>'}</div></section>`;
}
function renderTournamentPlayers(players) {
  const groups = [
    ['Лучшие бомбардиры','goals',v=>v],
    ['Лучшие ассистенты','assists',v=>v],
    ['Гол + пас','goal_contributions',v=>v],
    ['Средняя оценка','average_rating',v=>Number(v).toFixed(2),1],
    ['Игрок матча (MVP)','mvp',v=>v],
    ['Жёлтые карточки','yellow_cards',v=>v],
    ['Красные карточки','red_cards',v=>v],
    ['Сухие матчи','clean_sheets',v=>v]
  ];
  return `<div class="tournament-analytics player-leaderboards">${groups.map(([title,field,format,min])=>renderTopTen(title,players,field,format,min||0)).join('')}</div>`;
}
function renderCupBracket(matches, tournamentId, overview = false, leagueStandings = null, tournament = null) {
  const rows=Array.isArray(matches)?matches:[];
  if(!rows.length)return '<div class="empty-state">Жеребьёвка турнира появится после создания расписания.</div>';
  const normaliseStage=match=>{
    const raw=String(match.stage||'');
    if(/league phase/i.test(raw))return 'League phase';
    return raw.replace(/\s*(?:—|-|·)?\s*(?:1st|first|leg 1|первый)\s+leg\s*$/i,'')
      .replace(/\s*(?:—|-|·)?\s*(?:2nd|second|leg 2|второй)\s+leg\s*$/i,'')
      .replace(/\s*(?:—|-|·)?\s*(?:первый|второй)\s+матч\s*$/i,'')
      .trim() || 'Раунд '+String(match.matchday||1);
  };
  const displayStage=stage=>stage==='League phase'?'Общий этап':stage;
  const rounds=new Map();
  rows.forEach(match=>{
    const stage=normaliseStage(match);
    const key=stage==='League phase'?'00:League phase':String(match.stage||'').trim()?stage:'Раунд '+String(match.matchday||1);
    if(!rounds.has(key))rounds.set(key,{label:stage,round:Number(match.matchday||0),fixtures:[]});
    const group=rounds.get(key);
    group.round=Math.min(group.round||Number(match.matchday||0),Number(match.matchday||0));
    group.fixtures.push(match);
  });
  const sortedRounds=[...rounds.entries()].sort((a,b)=>{
    if(a[1].label==='League phase')return -1;
    if(b[1].label==='League phase')return 1;
    return a[1].round-b[1].round||a[1].label.localeCompare(b[1].label);
  });
  const managedPending=sortedRounds.findIndex(([,group])=>group.fixtures.some(match=>match.is_managed&&match.status!=='completed'));
  const firstPending=sortedRounds.findIndex(([,group])=>group.fixtures.some(match=>match.status!=='completed'));
  const activeIndex=managedPending>=0?managedPending:firstPending>=0?firstPending:Math.max(0,sortedRounds.length-1);
  const storedIndex=Number(state.selectedCupStageByTournament?.[tournamentId]);
  const selectedIndex=overview?activeIndex:(sortedRounds.some((_,index)=>index===storedIndex)?storedIndex:activeIndex);
  const stageOptions=sortedRounds.map((_,index)=>index).map(index=>{
    const group=sortedRounds[index][1];
    return `<option value="${index}" ${index===selectedIndex?'selected':''}>${esc(displayStage(group.label))}</option>`;
  }).join('');
  const stageSelector=overview?'':`<label class="cup-stage-select"><span>СТАДИЯ</span><select id="cup-stage-select" class="select-input">${stageOptions}</select></label>`;
  const group=sortedRounds[selectedIndex]?.[1];
  if(!group)return stageSelector+'<div class="empty-state">Матчей на этой стадии нет.</div>';
  const isLeaguePhase=group.label==='League phase';
  if(isLeaguePhase && Array.isArray(leagueStandings)) {
    return stageSelector+'<section class="panel tournament-table-panel"><div class="panel-head"><h3>Общий этап</h3><span>'+leagueStandings.length+' КОМАНД</span></div>'+renderTournamentStandings(leagueStandings,tournament||{})+'</section>';
  }
  const ties=new Map();
  group.fixtures.forEach(match=>{
    if(isLeaguePhase){
      ties.set(String(match.id||match.match_date+'-'+match.home_name+'-'+match.away_name),[match]);
      return;
    }
    const pair=[String(match.home_name||''),String(match.away_name||'')].sort().join('::');
    if(!ties.has(pair))ties.set(pair,[]);
    ties.get(pair).push(match);
  });
  const tieCards=[...ties.values()].map(legs=>{
    legs.sort((a,b)=>Number(a.leg||1)-Number(b.leg||1)||String(a.match_date).localeCompare(String(b.match_date)));
    const first=legs[0],second=legs.length>1?legs[1]:null,twoLeg=Boolean(second);
    const homeName=first.home_name,awayName=first.away_name;
    const score=(match,team)=>{
      if(!match||match.status!=='completed')return '—';
      return Number(String(match.home_name)===String(team)?(match.home_score||0):(match.away_score||0));
    };
    const homeScore1=score(first,homeName),awayScore1=score(first,awayName);
    const homeScore2=second?score(second,homeName):'—',awayScore2=second?score(second,awayName):'—';
    const date=twoLeg?dateLabel(first.match_date)+' · '+dateLabel(second.match_date):dateLabel(first.match_date);
    const penalties=(second||first).home_penalties!=null&&(second||first).away_penalties!=null
      ? '<small class="cup-penalties">Пен. '+Number((second||first).home_penalties)+':'+Number((second||first).away_penalties)+'</small>' : '';
    const team=(name,logo,one,two)=>'<div class="cup-tie-team">'+crest(name,logo)+'<span>'+esc(name)+'</span><b>'+one+'</b>'+(twoLeg?'<b>'+two+'</b>':'')+'</div>';
    return '<article class="cup-tie '+(legs.some(x=>x.is_managed)?'cup-tie-managed':'')+(twoLeg?' cup-tie-two-leg':'')+'>'+
      '<div class="cup-tie-date">'+date+'</div>'+
      (twoLeg?'<div class="cup-tie-leg-head"><span></span><span></span><span>ПЕРВЫЙ</span><span>ВТОРОЙ</span></div>':'')+
      team(homeName,first.home_logo,homeScore1,homeScore2)+
      team(awayName,first.away_logo,awayScore1,awayScore2)+penalties+'</article>';
  }).join('');
  return stageSelector+'<div class="cup-bracket"><section class="cup-round"><div class="cup-round-title"><b>'+esc(displayStage(group.label))+'</b><span>'+group.fixtures.length+' матч.</span></div>'+tieCards+'</section></div>';
}

function renderTable(tournaments, detail = null, detailError = '', selectionKey = 'selectedTournamentId') {
  const competitionOrder = item => {
    const name=String(item.name||'').toLowerCase();
    const code=String(item.code||'').toUpperCase();
    const isEuropean=/champions league|europa league|conference league/.test(name) ||
      /^SM27-(UCL|UEL|UECL)$/.test(code) || item.tournament_type==='continental_cup';
    if (item.tournament_type==='league' && !isEuropean) return 0;
    if (/super cup|supercup|суперкубок/.test(name)) return 3;
    if (isEuropean) return 1;
    if (item.tournament_type==='domestic_cup') return 2;
    return 4;
  };
  const rows = [...(tournaments || [])].sort((a,b)=>
    competitionOrder(a)-competitionOrder(b) ||
    Number(a.tier||99)-Number(b.tier||99) ||
    String(a.name||'').localeCompare(String(b.name||''),'ru')
  );
  if (!rows.length) {
    return `${pageHead('СОРЕВНОВАНИЯ','Таблицы','Турнирная таблица и статистика сезона.')}
      <section class="panel"><div class="empty-state"><strong>Турниры не найдены</strong>Для этого сохранения не найден турнир текущего сезона.</div></section>`;
  }
  const selectedId = String(state[selectionKey] || rows[0].id);
  const options = rows.map(t => `<option value="${esc(t.id)}" ${String(t.id) === selectedId ? 'selected' : ''}>${esc(t.name)} · ${esc(t.season)}</option>`).join('');
  const selector = `<section class="panel tournament-selector">
    <div><div class="eyebrow">ТЕКУЩИЙ СЕЗОН</div><h3>Выбор турнира</h3><p>Таблица и индивидуальные рейтинги участников.</p></div>
    <select class="select-input" id="tournament-select" aria-label="Выбрать турнир">${options}</select>
  </section>`;
  if (!detail) {
    return `${pageHead('СОРЕВНОВАНИЯ','Таблицы','Турнирная таблица и подробная статистика сезона.')}
      ${selector}
      <section class="panel"><div class="empty-state">${detailError ? '<strong>Не удалось загрузить статистику</strong>' + esc(detailError) : '<strong>Загружаем турнир</strong>Получаем таблицу и статистику…'}</div></section>`;
  }
  const tournamentMeta = rows.find(item => String(item.id) === String(detail.tournament?.id)) || {};
  const t = {...(detail.tournament || {}),...tournamentMeta};
  const teamCount = t.teams || (detail.standings || []).length;
  const teamStats = detail.teams || [];
  const theme = competitionTheme(t);
  const themedSelector = selector.replace('class="panel tournament-selector"','class="panel tournament-selector tournament-theme-'+theme+'"');
  const isUefaKnockout = isUefaCompetition(t) && Array.isArray(detail.matches) && detail.matches.length>0;
  if (t.tournament_type === 'domestic_cup' || t.tournament_type === 'continental_cup' || isUefaKnockout) {
    return `${pageHead('СОРЕВНОВАНИЯ','Кубок','Сетка национального кубка и результаты раундов.')}
      ${themedSelector}
      <section class="panel tournament-hero tournament-theme-${theme}">
        ${tournamentMark(t.name,t.logo_url)}
        <div><h2>${esc(t.name)}</h2><span>${esc(t.country || '')} · ${esc(t.season || '')} · ${teamCount} КОМАНД</span></div>
      </section>
      <section class="panel cup-bracket-panel tournament-theme-${theme}">
        <div class="panel-head"><h3>Стадии турнира</h3><span>ОБЩИЙ ЭТАП И ПЛЕЙ-ОФФ</span></div>
${renderCupBracket(detail.matches,t.id,false,detail.standings,t)}
      </section>`;
  }
  return `${pageHead('СОРЕВНОВАНИЯ','Таблицы','Положение команд и статистические лидеры турнира.')}
    ${themedSelector}
    <section class="panel tournament-hero tournament-theme-${theme}">
      ${tournamentMark(t.name,t.logo_url)}
      <div><h2>${esc(t.name)}</h2><span>${esc(t.country || t.continent || '')} · ${esc(t.season || '')}</span></div>
    </section>
    <section class="panel tournament-table-panel tournament-theme-${theme}"><div class="panel-head"><h3>Турнирная таблица</h3><span>${teamCount} КОМАНД</span></div>
      ${renderTournamentStandings(detail.standings,t)}
    </section>
    <section class="panel tournament-statistics-heading"><div class="eyebrow">СТАТИСТИКА ТУРНИРА</div><h2>Лидеры соревнования</h2><p>Отдельный рейтинг по каждому показателю — первые 10 мест.</p></section>
    ${renderTournamentPlayers(detail.players)}
    <div class="tournament-analytics team-leaderboards">
      ${renderTeamTopTen('Самые результативные команды',teamStats,'goals',v=>v+' гол.') }
      ${renderTeamTopTen('Средний рейтинг команды',teamStats,'average_rating',v=>Number(v).toFixed(2))}
      ${renderTeamTopTen('Больше всего MVP',teamStats,'mvp',v=>v)}
      ${renderTeamTopTen('Сухие матчи команды',teamStats,'clean_sheets',v=>v)}
    </div>`;
}


function marketOptionIcon(kind, item) {
  if (kind === 'nationality') return flagIcon(item.flag || item.value, item.label || item.value);
  if (kind === 'club') return crest(item.label, item.logo_url);
  return tournamentMark(item.label, item.logo_url);
}
function marketClearButton(key) {
  return '<button type="button" class="market-clear-filter" data-market-clear="' + key + '" aria-label="Очистить фильтр" title="Очистить фильтр">×</button>';
}
function marketComboMarkup(kind, label, placeholder) {
  const value = state.marketFilters[kind] || '';
  const shown = state.marketFilterLabels[kind] || value;
  return '<div class="market-combo market-filter-control" data-market-combo="' + kind + '">' +
    '<label><span>' + label + '</span><input id="market-' + kind + '" class="search-input market-combo-input" data-market-combo-input="' + kind + '" value="' + esc(shown) + '" placeholder="' + placeholder + '" autocomplete="off"></label>' +
    marketClearButton(kind) + '<div class="market-combo-menu" data-market-combo-menu="' + kind + '" hidden></div></div>';
}
function marketRangeMarkup(key, title, min, max, low, high, step, formatter) {
  return '<div class="market-range" data-market-range="' + key + '">' +
    '<div class="market-range-head"><b>' + title + '</b><span id="market-' + key + '-label">' + formatter(low) + ' — ' + formatter(high) + '</span>' + marketClearButton(key) + '</div>' +
    '<div class="market-range-inputs">' +
      '<label><small>От</small><input type="range" id="market-' + key + '-min" min="' + min + '" max="' + max + '" step="' + step + '" value="' + low + '"></label>' +
      '<label><small>До</small><input type="range" id="market-' + key + '-max" min="' + min + '" max="' + max + '" step="' + step + '" value="' + high + '"></label>' +
    '</div></div>';
}
function renderTransfers(payload) {
  payload = payload || {items:[],total:0};
  const players = payload.items || [];
  const rows = players.map(function(player) {
    const secondary = (player.secondary_positions || []).join(' · ');
    return '<tr class="market-player-row" data-market-player="' + esc(player.source_id) + '" tabindex="0" role="button" aria-label="Открыть профиль ' + esc(player.name) + '">' +
      '<td><span class="rating">' + Number(player.overall || 0) + '</span></td>' +
      '<td><span class="potential-rating">' + Number(player.potential || 0) + '</span></td>' +
      '<td><div class="market-player-name-cell">' + flagIcon(player.nationality_flag || player.nationality, player.nationality) +
        '<button type="button" class="market-player-open" data-market-player="' + esc(player.source_id) +
        '" aria-label="Открыть профиль ' + esc(player.name) + '"><b class="player-name-text">' + esc(player.name) +
        '</b><small class="market-player-nationality">' + esc(nationalityLabel(player.nationality || '')) +
        ' · ' + Number(player.age || 0) + ' лет · ' + esc(player.position || '—') +
        (secondary ? ' / ' + esc(secondary) : '') + '</small></button></div></td>' +
      '<td><div class="team-cell">' + crest(player.club_name || 'Клуб не указан',player.logo_url) + '<span>' + esc(player.club_name || '—') + '</span></div></td>' +
      '<td><div class="market-league-cell">' + tournamentMark(player.league_name || 'Лига',player.league_logo_url) + '<span>' + esc(player.league_name || '—') + '</span></div></td>' +
      '<td class="value">' + money(player.market_value) + '</td></tr>';
  }).join('');
  const f = state.marketFilters;
  const contractYears = Array.from({length:11},(_,index)=>2026+index).map(year =>
    '<option value="' + year + '"' + (Number(f.contractYear)===year?' selected':'') + '>' + year + '</option>'
  ).join('');
  const results = !state.marketSubmitted
    ? '<div class="market-awaiting"><span class="market-search-mark">⌕</span><b>Настрой фильтры поиска</b><small>Список игроков появится здесь после применения хотя бы одного фильтра</small></div>'
    : '<div class="market-results-meta"><b>Результаты поиска</b><span>' + players.length + ' из ' + Number(payload.total || 0).toLocaleString('ru-RU') + ' · сортировка по OVR</span></div>' +
      '<div class="table-wrap"><table class="market-table"><thead><tr><th>OVR</th><th>POT</th><th>ИГРОК</th><th>КЛУБ</th><th>ЛИГА</th><th>СТОИМОСТЬ</th></tr></thead>' +
      '<tbody>' + (rows || '<tr><td colspan="6"><div class="empty-state"><strong>Игроки не найдены</strong>Измени параметры фильтра.</div></td></tr>') + '</tbody></table></div>';
  return pageHead('ТРАНСФЕРНЫЙ ЦЕНТР','Скаутинг','Настрой параметры поиска — в результатах будут первые 20 игроков, отсортированные по общему рейтингу.') +
    '<section class="panel scouting-panel">' +
      '<div class="panel-head"><h3>Фильтр игроков</h3><span>ГЛОБАЛЬНЫЙ КАТАЛОГ</span></div>' +
      '<form class="market-filter-form" id="market-search-form">' +
        '<div class="market-filter-top">' +
          '<div class="market-field market-field-control"><label><span>ИМЯ ИГРОКА</span><input id="market-name" class="search-input" value="' + esc(f.name) + '" placeholder="..." autocomplete="off"></label>' + marketClearButton('name') + '</div>' +
          marketComboMarkup('nationality','НАЦИОНАЛЬНОСТЬ','...') +
          marketComboMarkup('club','КЛУБ','...') +
          marketComboMarkup('league','ЛИГА','...') +
          '<div class="market-field market-field-control"><label><span>ПОЗИЦИЯ</span><select id="market-position" class="select-input"><option value="">Любая позиция</option>' +
          ['GK','RB','LB','CB','RWB','LWB','CDM','CM','CAM','RM','LM','RW','LW','ST','CF'].map(function(pos){return '<option value="' + pos + '"' + (f.position===pos?' selected':'') + '>' + pos + '</option>';}).join('') +
          '</select><small class="market-field-hint">Учитывается основная и дополнительная позиция</small></label>' + marketClearButton('position') + '</div>' +
        '</div>' +
        '<div class="market-filter-contracts">' +
          '<div class="market-field market-field-control"><label><span>ГОД ОКОНЧАНИЯ КОНТРАКТА</span><select id="market-contract-year" class="select-input"><option value="0">Любой год</option>' + contractYears + '</select></label>' + marketClearButton('contractYear') + '</div>' +
          '<label class="market-free-agent"><input type="checkbox" id="market-free-agents" ' + (f.freeAgents?'checked':'') + '> <span>Только свободные агенты</span></label>' +
          marketClearButton('freeAgents') +
        '</div>' +
        '<div class="market-range-grid">' +
          marketRangeMarkup('age','ВОЗРАСТ',16,50,f.ageMin,f.ageMax,1,function(v){return v + ' лет';}) +
          marketRangeMarkup('value','СТОИМОСТЬ',0,1000000000,f.valueMin,f.valueMax,5000000,function(v){return money(v);}) +
          marketRangeMarkup('overall','ОБЩИЙ РЕЙТИНГ',40,99,f.overallMin,f.overallMax,1,function(v){return String(v);}) +
          marketRangeMarkup('potential','ПОТЕНЦИАЛ',40,99,f.potentialMin,f.potentialMax,1,function(v){return String(v);}) +
        '</div>' +
        '<div class="market-filter-actions"><button type="button" class="btn-quiet" id="market-filter-reset">Сбросить фильтры</button><button type="submit" class="btn-primary">Применить фильтр</button></div>' +
      '</form>' +
      '<div class="market-results-wrap">' + results + '</div>' +
      '<div class="catalog-note"><span>ⓘ</span><span>ОВР, потенциал, стоимость, контракт и зарплата берутся из базового каталога или сохранения карьеры. Состояние и травмы показываются только при наличии данных в текущем сохранении.</span></div>' +
    '</section>';
}
function openIncomingOfferNegotiation(offer) {
  const backdrop=document.createElement('div');
  backdrop.className='player-modal-backdrop market-negotiation-backdrop';
  const originalAmount=Math.max(1,Number(offer.offer_amount||0));
  backdrop.innerHTML=`
    <section class="player-modal market-negotiation-modal panel">
      <button type="button" class="modal-close" id="close-incoming-negotiation" aria-label="Закрыть">×</button>
      <div class="negotiation-header">
        <div class="eyebrow">ТРАНСФЕРНЫЙ ЦЕНТР · ВСТРЕЧНОЕ ПРЕДЛОЖЕНИЕ</div>
        <h2>Переговоры по трансферу</h2>
        <p>${esc(offer.player_name)} · OVR ${Number(offer.overall||0)}</p>
      </div>
      <div class="negotiation-club-columns">
        <div class="negotiation-club-card"><small>КЛУБ-ПОКУПАТЕЛЬ</small><strong>${esc(offer.buyer_name||'Клуб')}</strong><span>${esc(offer.buyer_league||'Лига не указана')}</span></div>
        <div class="negotiation-club-card negotiation-user-club"><small>ТВОЙ КЛУБ</small><strong>${esc(state.save?.club_name||'Твой клуб')}</strong><span>Твоё решение по продаже</span></div>
      </div>
      <div class="negotiation-player-summary"><b>${esc(offer.player_name)}</b><span>Первоначальное предложение: ${money(originalAmount)}</span></div>
      <label class="negotiation-field">Твоя встречная сумма ($)
        <input id="incoming-negotiation-amount" class="search-input" type="number" min="1" step="100000" value="${originalAmount}">
      </label>
      <div class="negotiation-response" id="incoming-negotiation-response" role="status">Измени сумму и отправь встречное предложение. Покупатель может согласиться, отказаться или предложить другую сумму.</div>
      <div class="negotiation-actions">
        <button type="button" class="btn-quiet" id="cancel-incoming-negotiation">Назад</button>
        <button type="button" class="btn-primary" id="submit-incoming-negotiation">Отправить встречное предложение</button>
      </div>
    </section>`;
  document.body.appendChild(backdrop);
  const close=()=>backdrop.remove();
  backdrop.querySelector('#close-incoming-negotiation').addEventListener('click',close);
  backdrop.querySelector('#cancel-incoming-negotiation').addEventListener('click',close);
  backdrop.addEventListener('click',event=>{if(event.target===backdrop)close();});
  const amountInput=backdrop.querySelector('#incoming-negotiation-amount');
  const response=backdrop.querySelector('#incoming-negotiation-response');
  const submit=backdrop.querySelector('#submit-incoming-negotiation');
  submit.addEventListener('click',async()=>{
    const raw=String(amountInput?.value||'').trim();
    if(!/^\d+$/.test(raw)||Number(raw)<=0){toast('Введи корректную сумму',true);return;}
    submit.disabled=true;
    submit.textContent='Переговоры…';
    try{
      const result=await api('/api/market/incoming-offers/'+encodeURIComponent(offer.offer_id),{
        method:'PATCH',body:JSON.stringify({offer_amount:Math.round(Number(raw))})
      });
      if(result.status==='countered'){
        if(amountInput)amountInput.value=String(Number(result.offer_amount||0));
        response.textContent=result.message||('Клуб предлагает встречную сумму '+money(result.offer_amount)+'. Можешь ответить ещё раз.');
        response.classList.remove('is-error');
        submit.disabled=false;
        submit.textContent='Ответить встречным предложением';
        return;
      }
      close();
      toast(result.message||'Переговоры завершены');
      await renderCurrent();
    }catch(error){
      response.textContent=error.message||'Не удалось отправить предложение';
      response.classList.add('is-error');
      submit.disabled=false;
      submit.textContent='Повторить отправку';
    }
  });
}

function renderMarketTransfers(payload) {
  payload = payload || {};
  const items = payload.items || [];
  const marketDate = String(payload.game_date || '');
  if (marketDate && state.worldTransfersDate !== marketDate) {
    state.worldTransfersDate = marketDate;
    state.worldTransfersVisibleCount = 10;
  }
  const allWorldItems = (payload.world_items || []).slice().sort((a,b) =>
    Number(b.overall || 0)-Number(a.overall || 0) || Number(b.transfer_fee || 0)-Number(a.transfer_fee || 0)
  );
  const incoming = payload.incoming || [];
  const worldItems = allWorldItems;
  const upcomingItems = (payload.upcoming_items || []).slice().sort((a,b) =>
    Number(b.overall || 0)-Number(a.overall || 0) ||
    String(a.arrival_on || '').localeCompare(String(b.arrival_on || '')) ||
    Number(b.transfer_fee || 0)-Number(a.transfer_fee || 0)
  );
  const offerCards = incoming.map(function(offer) {
    return '<article class="incoming-offer-card">' +
      '<div class="incoming-offer-club">' + crest(offer.buyer_name,offer.buyer_logo) +
      '<span><b>' + esc(offer.buyer_name) + '</b><small>' + esc(offer.buyer_league || 'Лига не указана') + '</small><small>Предложение за ' + esc(offer.player_name) + ' · OVR ' + Number(offer.overall||0) + (offer.expires_on ? ' · Ответить до ' + dateLabel(offer.expires_on) : '') + '</small></span></div>' +
      '<strong class="incoming-offer-value">' + money(offer.offer_amount) + '</strong>' +
      '<div class="incoming-offer-actions">' +
      '<button type="button" class="btn-secondary" data-offer-edit-id="' + esc(offer.offer_id) + '" data-offer-amount="' + Number(offer.offer_amount||0) + '">Изменить предложение</button>' +
       '<button type="button" class="btn-primary" data-offer-decision="accept" data-offer-id="' + esc(offer.offer_id) + '">Принять</button>' +
      '<button type="button" class="btn-quiet" data-offer-decision="reject" data-offer-id="' + esc(offer.offer_id) + '">Отклонить</button>' +
      '</div></article>';
  }).join('');
  const rowsFor = function(list, world) {
    return list.map(function(item) {
      const fromLeague = item.from_league ? '<small class="transfer-league-label">' + esc(item.from_league) + '</small>' : '';
      const toLeague = item.to_league ? '<small class="transfer-league-label">' + esc(item.to_league) + '</small>' : '';
      const contractYear = item.contract_end ? String(item.contract_end).slice(0,4) : '';
      const sellerCash = Number(item.exchange_cash_from_seller || 0)>0
        ? '<small class="transfer-fee-note">Доплата продавца: ' + money(item.exchange_cash_from_seller) + '</small>' : '';
      return '<tr class="market-player-row" data-market-player="' + esc(item.source_id) + '" tabindex="0" role="button" aria-label="Открыть профиль ' + esc(item.name) + '">' +
        '<td><div class="market-player-name-cell">' + flagIcon(item.nationality_flag || item.nationality,item.nationality) +
        '<span><b class="player-name-text">' + esc(item.name) + '</b>' + (world ? '<small class="market-player-nationality">Мировой рынок</small>' : '') + '</span></div></td>' +
        '<td><span class="rating">' + Number(item.overall || 0) + '</span></td>' +
        '<td><div class="team-cell">' + crest(item.from_club,item.from_logo) + '<span>' + esc(item.from_club || '—') + fromLeague + '</span></div></td>' +
        '<td><div class="team-cell">' + crest(item.to_club,item.to_logo) + '<span>' + esc(item.to_club || '—') + toLeague + '</span></div></td>' +
        '<td>' + (item.stage === 'pending_arrival' ? 'В пути' : 'Завершён') + ' · ' + (item.deal_type === 'loan' ? 'Аренда · ' + Number(item.loan_months || 0) + ' мес.' : 'Покупка') + '</td>' +
        '<td class="value">' + money(item.transfer_fee) + sellerCash + '</td><td>' + (contractYear ? 'До ' + esc(contractYear) : '—') + '</td><td>' + (item.transferred_at ? dateLabel(item.transferred_at) : '—') + '</td></tr>';
    }).join('');
  };
  const windowKey = function(item) {
    const date = String(item.proposed_on || item.transferred_at || '').slice(0,10);
    if (!date) return 'unknown';
    const year = Number(date.slice(0,4));
    const month = Number(date.slice(5,7));
    return month === 1 ? 'winter-' + year : 'summer-' + year;
  };
  const windowLabel = function(key) {
    const parts = key.split('-');
    if (parts.length !== 2) return 'Другой период';
    return (parts[0] === 'winter' ? 'Зимнее ТО ' : 'Летнее ТО ') + parts[1];
  };
  const groupedWindows = new Map();
  items.forEach(item => {
    const key = windowKey(item);
    if (!groupedWindows.has(key)) groupedWindows.set(key,[]);
    groupedWindows.get(key).push(item);
  });
  const windowGroups = Array.from(groupedWindows.entries()).sort((a,b) => {
    const da = a[1].reduce((min,item)=>String(item.proposed_on||item.transferred_at||'9999').slice(0,10)<min?String(item.proposed_on||item.transferred_at||'9999').slice(0,10):min,'9999-99-99');
    const db = b[1].reduce((min,item)=>String(item.proposed_on||item.transferred_at||'9999').slice(0,10)<min?String(item.proposed_on||item.transferred_at||'9999').slice(0,10):min,'9999-99-99');
    return db.localeCompare(da);
  });
  if (state.selectedCareerWindow && !windowGroups.some(group=>group[0]===state.selectedCareerWindow)) {
    state.selectedCareerWindow = null;
  }
  if (!state.selectedCareerWindow && windowGroups.length) state.selectedCareerWindow = windowGroups[0][0];
  const selectedWindowIndex = Math.max(0,windowGroups.findIndex(group=>group[0]===state.selectedCareerWindow));
  const selectedWindow = windowGroups[selectedWindowIndex];
  const careerItems = selectedWindow ? selectedWindow[1].slice().sort((a,b)=>
    String(b.proposed_on || b.transferred_at || '').localeCompare(String(a.proposed_on || a.transferred_at || ''))
  ) : [];
  const worldRows = rowsFor(worldItems,true);
  const upcomingRows = rowsFor(upcomingItems,true);
  const careerRows = rowsFor(careerItems,false);
  const incomingSection = '<section class="panel incoming-offers-panel"><div class="panel-head"><h3>Предложения по игрокам твоего клуба</h3><span>' + incoming.length + ' АКТИВНЫХ</span></div>' +
    (offerCards || '<div class="market-awaiting compact"><b>Новых предложений нет</b><small>Когда другие клубы заинтересуются твоими футболистами, предложения появятся здесь.</small></div>') +
    '</section>';
  const worldSection = '<section class="panel scouting-panel"><div class="panel-head"><h3>Мировые трансферы за сегодня</h3><span>' + allWorldItems.length + ' СДЕЛОК</span></div>' +
    (worldRows ? '<div class="table-wrap"><table class="market-table"><thead><tr><th>ИГРОК</th><th>ОВР</th><th>ОТКУДА</th><th>КУДА</th><th>ТИП</th><th>СУММА</th><th>КОНТРАКТ ДО</th><th>ДАТА</th></tr></thead><tbody>' + worldRows + '</tbody></table></div>' +
      '' :
      '<div class="market-awaiting"><span class="market-search-mark">⇄</span><b>Сегодня новых прибытий нет</b><small>Список содержит только сделки текущей игровой даты и обновляется при продвижении календаря.</small></div>') +
    '</section>';
  const upcomingSection = '<section class="panel scouting-panel"><div class="panel-head"><h3>Трансферы в пути</h3><span>' + upcomingItems.length + ' ОЖИДАЮТ ПРИБЫТИЯ</span></div>' +
    (upcomingRows ? '<div class="table-wrap"><table class="market-table"><thead><tr><th>ИГРОК</th><th>ОВР</th><th>ОТКУДА</th><th>КУДА</th><th>ТИП</th><th>СУММА</th><th>КОНТРАКТ ДО</th><th>ПРИБЫТИЕ</th></tr></thead><tbody>' + upcomingRows + '</tbody></table></div>' :
      '<div class="market-awaiting compact"><b>Нет согласованных трансферов в пути</b></div>') +
    '</section>';
  const careerNavigation = windowGroups.length > 1
    ? '<div class="career-window-nav"><button type="button" class="btn-quiet" id="career-window-prev" ' + (selectedWindowIndex >= windowGroups.length-1 ? 'disabled' : '') + '>←</button><b>' + esc(selectedWindow ? windowLabel(selectedWindow[0]) : '') + '</b><button type="button" class="btn-quiet" id="career-window-next" ' + (selectedWindowIndex <= 0 ? 'disabled' : '') + '>→</button></div>'
    : '<div class="career-window-nav"><b>' + esc(selectedWindow ? windowLabel(selectedWindow[0]) : 'Трансферные окна') + '</b></div>';
  const careerSection = '<section class="panel scouting-panel"><div class="panel-head"><h3>Мои трансферы</h3><span>' + items.length + ' СДЕЛОК</span></div>' +
    (careerRows ? careerNavigation + '<div class="table-wrap"><table class="market-table"><thead><tr><th>ИГРОК</th><th>ОВР</th><th>ОТКУДА</th><th>КУДА</th><th>ТИП</th><th>СУММА</th><th>КОНТРАКТ ДО</th><th>ДАТА</th></tr></thead><tbody>' + careerRows + '</tbody></table></div>' :
      '<div class="market-awaiting compact"><b>В выбранной карьере пока нет моих трансферов</b></div>') +
    '</section>';
  return pageHead('ТРАНСФЕРНЫЙ ЦЕНТР','Трансферы','Ежедневные мировые сделки и твои трансферы по каждому трансферному окну.') +
    incomingSection + worldSection + upcomingSection + careerSection;
}

function renderWatchlist(players) {
  const items = players || [];
  const rows = items.map(function(player) {
    return '<tr class="market-player-row" data-market-player="' + esc(player.source_id) + '">' +
      '<td><span class="rating">' + Number(player.overall || 0) + '</span></td><td><span class="potential-rating">' + Number(player.potential || 0) + '</span></td>' +
      '<td><div class="market-player-name-cell">' + flagIcon(player.nationality_flag || player.nationality,player.nationality) + '<b class="player-name-text">' + esc(player.name) + '</b></div></td>' +
      '<td><div class="team-cell">' + crest(player.club_name || 'Клуб не указан',player.logo_url) + '<span>' + esc(player.club_name || '—') + '</span></div></td>' +
      '<td>' + esc(player.league_name || '—') + '</td><td class="value">' + money(player.market_value) + '</td></tr>';
  }).join('');
  return pageHead('ОФИС КЛУБА','Список отслеживания','Футболисты, за которыми твой клуб наблюдает на трансферном рынке.') +
    '<section class="panel scouting-panel"><div class="panel-head"><h3>Отслеживаемые игроки</h3><span>' + items.length + ' ИГРОКОВ</span></div>' +
    (rows ? '<div class="table-wrap"><table class="market-table"><thead><tr><th>ОВР</th><th>POT</th><th>ИГРОК</th><th>КЛУБ</th><th>ЛИГА</th><th>СТОИМОСТЬ</th></tr></thead><tbody>' + rows + '</tbody></table></div>' :
      '<div class="market-awaiting"><span class="market-search-mark">☆</span><b>Список пока пуст</b><small>Открой профиль футболиста в скаутинге и добавь его в список отслеживания.</small></div>') +
    '</section>';
}
function renderNewsCards(items) {
  const news = items || [];
  state.newsItems = news;
  const cards = news.map(function(item,index) {
    const category = item.category === 'club' ? 'НОВОСТИ КЛУБА' : item.category === 'tournament' ? 'ТУРНИРЫ' : item.category === 'transfer' ? 'ТРАНСФЕРЫ' : 'МИРОВОЙ ФУТБОЛ';
    const logo = item.home_logo ? crest(item.home_name,item.home_logo) : '';
    return '<article class="news-card news-card-clickable" data-news-index="' + index + '" tabindex="0" role="button" aria-label="Подробнее: ' + esc(item.headline) + '">' +
      '<div class="news-card-meta"><span>' + category + '</span><time>' + dateLabel(item.news_date) + '</time></div>' +
      '<div class="news-card-heading">' + logo + '<h3>' + esc(item.headline) + '</h3></div><p>' + esc(item.body || '') + '</p><small class="news-card-more">Подробнее →</small></article>';
  }).join('');
  return cards || '<div class="market-awaiting"><span class="market-search-mark">▤</span><b>Пока нет новостей</b><small>Лента начнёт наполняться после первых игровых событий.</small></div>';
}

function renderNews(items) {
  return pageHead('ЦЕНТР УПРАВЛЕНИЯ','Новости СМИ','Последние события в текущей карьере.') +
    '<section class="news-feed">' + renderNewsCards(items) + '</section>';
}

function showNewsDetail(index) {
  const item = state.newsItems?.[Number(index)];
  if (!item) return;
  document.getElementById('news-detail-modal')?.remove();
  const modal = document.createElement('div');
  modal.id = 'news-detail-modal';
  modal.className = 'match-modal-backdrop';
  const category = item.category === 'club' ? 'НОВОСТИ КЛУБА' : item.category === 'tournament' ? 'ТУРНИРЫ' : item.category === 'transfer' ? 'ТРАНСФЕРЫ' : 'МИРОВОЙ ФУТБОЛ';
  modal.innerHTML = '<section class="match-modal panel news-detail-modal">' +
    '<button type="button" class="modal-close" id="close-news-detail" aria-label="Закрыть">×</button>' +
    '<div class="eyebrow">' + category + ' · ' + dateLabel(item.news_date) + '</div>' +
    '<h2>' + esc(item.headline || 'Новость') + '</h2>' +
    (item.home_logo ? '<div class="news-detail-club">' + crest(item.home_name,item.home_logo) + '<b>' + esc(item.home_name || '') + '</b></div>' : '') +
    '<p class="news-detail-body">' + esc(item.body || 'Дополнительная информация пока не опубликована.') + '</p>' +
    (item.fixture_id ? '<button type="button" class="btn-primary" id="news-open-match">Открыть подробный отчёт матча</button>' : '') +
    '</section>';
  document.body.appendChild(modal);
  const close = () => modal.remove();
  document.getElementById('close-news-detail').addEventListener('click',close);
  modal.addEventListener('click',event=>{if(event.target===modal)close();});
  document.getElementById('news-open-match')?.addEventListener('click',()=>{
    const fixtureId=item.fixture_id;
    close();
    showMatchDetails(fixtureId);
  });
}
document.addEventListener('click',event=>{
  const card=event.target.closest('.news-card[data-news-index]');
  if(card) showNewsDetail(card.dataset.newsIndex);
});
document.addEventListener('keydown',event=>{
  if(event.key!=='Enter' && event.key!==' ') return;
  const card=event.target.closest?.('.news-card[data-news-index]');
  if(card){event.preventDefault();showNewsDetail(card.dataset.newsIndex);}
});

async function openMarketNegotiationScreen(player, refreshProfile) {
  let squad = state.squad;
  if (!Array.isArray(squad) || !squad.length) {
    try { squad = await api('/api/squad'); state.squad = squad; }
    catch (error) { toast(error.message,true); return; }
  }
  const personalStage = player.negotiation_stage === 'player';
  const playerAge = Math.max(16, Number(player.age || 24));
  const maxContractYears = playerAge <= 23 ? 5 : playerAge <= 28 ? 4 : playerAge <= 31 ? 3 : playerAge <= 34 ? 2 : 1;
  const defaultContractYears = Math.min(3, maxContractYears);
  const goalkeeper = String(player.position || '').toUpperCase() === 'GK';
  const exchangeCandidates = player.is_free_agent ? [] : (squad || []).filter(item =>
    String(item.id) !== String(player.id) && !item.loan_until
  );
  const exchangeOptions = exchangeCandidates.map(item =>
    '<label class="negotiation-exchange-choice"><input type="checkbox" data-exchange-player value="' + esc(item.id) +
    '" data-market-value="' + Number(item.market_value || 0) + '"><span><b>' + esc(item.name) +
    '</b><small>' + esc(item.position || '—') + ' · OVR ' + Number(item.overall || 0) +
    ' · ' + money(item.market_value || 0) + '</small></span></label>'
  ).join('');
  const modal = document.createElement('div');
  modal.id = 'market-negotiation-modal';
  modal.className = 'player-modal-backdrop market-negotiation-backdrop';
  const clubMarkup = `
    <div class="negotiation-step"><span>ЭТАП 1 ИЗ 2</span><b>Согласование условий с клубом</b></div>
    <div class="negotiation-club-columns">
      <div class="negotiation-club-card"><small>ПРОДАЮЩИЙ КЛУБ</small><strong>${esc(player.club_name || 'Клуб игрока')}</strong><span>Стоимость: ${money(player.market_value || 0)}</span></div>
      <div class="negotiation-club-card negotiation-user-club"><small>ТВОЙ КЛУБ</small><strong>${esc(state.save?.club_name || 'Твой клуб')}</strong><span>Бюджет: ${money(player.club_budget || 0)}</span></div>
    </div>
    <label class="negotiation-field">Трансферное предложение ($)
      <input id="negotiation-transfer-fee" class="search-input" type="number" min="0" max="1000000000" step="100000" value="0">
    </label>
    <label class="negotiation-field">Игроки в обмен (до 5)
      <div id="negotiation-exchange-players" class="negotiation-exchange-list">${exchangeOptions || '<small>Нет игроков, доступных для обмена.</small>'}</div>
      <small>Нажми на игрока, чтобы добавить его. Повторное нажатие убирает его из обмена.</small>
    </label>
    <label class="negotiation-field" id="negotiation-exchange-cash-field" hidden>Доплата с их стороны ($)
      <input id="negotiation-exchange-seller-cash" class="search-input" type="number" min="0" max="1000000000" step="100000" value="0">
    </label>
    <label class="negotiation-field">Количество платежей
      <select id="negotiation-installments" class="select-input">
        <option value="1">Одним платежом</option><option value="2">2 платежа</option><option value="3">3 платежа</option>
        <option value="4">4 платежа</option><option value="5">5 платежей</option><option value="6">6 платежей</option>
      </select>
    </label>
    ${player.release_clause ? '<button type="button" class="btn-quiet negotiation-clause" id="negotiation-release-clause">Выплатить отступные · '+money(player.release_clause)+'</button>' : ''}
    <p class="negotiation-note">Обсуждаются только сумма, рассрочка и обмен. Зарплата и бонусы согласуются отдельно с футболистом.</p>`;
  const personalMarkup = `
    <div class="negotiation-step"><span>ЭТАП 2 ИЗ 2</span><b>Личные условия контракта</b></div>
    <div class="negotiation-player-summary"><b>${esc(player.name)}</b><span>${esc(player.club_name || '')} · OVR ${Number(player.overall || 0)}</span></div>
    <div class="negotiation-fields-grid">
      <label class="negotiation-field">Зарплата в неделю ($)<input id="negotiation-weekly-wage" class="search-input" type="number" min="0" max="1000000000" step="100" value="0"></label>
      <label class="negotiation-field">Срок контракта<select id="negotiation-years" class="select-input">${[1,2,3,4,5].filter(years=>years<=maxContractYears).map(years=>'<option value="'+years+'" '+(years===defaultContractYears?'selected':'')+'>'+years+' '+(years===1?'год':years<5?'года':'лет')+'</option>').join('')}</select></label>
      <label class="contract-extension-option"><input id="negotiation-contract-extension" type="checkbox" ${playerAge>=33?'disabled':''}>Опция продления на 1 год</label>
      <label class="negotiation-field">Подписной бонус ($)<input id="negotiation-signing-bonus" class="search-input" type="number" min="0" max="1000000000 step="1000" value="0"></label>
      <label class="negotiation-field">Бонус за матч ($)<input id="negotiation-appearance-bonus" class="search-input" type="number" min="0" max="1000000000" step="100" value="0"></label>
      <label class="negotiation-field">Порог матчей<input id="negotiation-appearance-threshold" class="search-input" type="number" min="0" step="1" value="0"></label>
      ${goalkeeper ? '<label class="negotiation-field">Бонус за сухой матч ($)<input id="negotiation-clean-sheet-bonus" class="search-input" type="number" min="0" max="1000000000" step="100" value="0"></label><label class="negotiation-field">Порог сухих матчей<input id="negotiation-clean-sheet-threshold" class="search-input" type="number" min="0" step="1" value="0"></label>' : '<label class="negotiation-field">Бонус за гол ($)<input id="negotiation-goal-bonus" class="search-input" type="number" min="0" max="1000000000" step="100" value="0"></label><label class="negotiation-field">Порог голов<input id="negotiation-goal-threshold" class="search-input" type="number" min="0" step="1" value="0"></label>'}
      <label class="negotiation-field">Отступные ($)<input id="negotiation-release-clause" class="search-input" type="number" min="0" max="1000000000" step="100000" value="0"></label>
    </div>
    <p class="negotiation-note">Подписной бонус будет списан при подтверждении. Остальные бонусы входят в условия контракта.</p>`;
  modal.innerHTML = `
    <section class="player-modal market-negotiation-modal panel">
      <button type="button" class="modal-close" id="close-market-negotiation" aria-label="Закрыть">×</button>
      <div class="negotiation-header"><div class="eyebrow">ТРАНСФЕРНЫЙ ЦЕНТР · ПЕРЕГОВОРЫ</div><h2>${personalStage ? 'Личный контракт' : 'Предложение клубу'}</h2><p>${esc(player.name)} · ${esc(player.position || '—')} · ${Number(player.age || 0)} лет</p></div>
      <div class="negotiation-progress"><i class="${personalStage ? 'done' : 'active'}"></i><i class="${personalStage ? 'active' : ''}"></i></div>
      ${personalStage ? personalMarkup : clubMarkup}
      <div class="negotiation-actions"><button type="button" class="btn-quiet" id="negotiation-back">Назад к игроку</button><button type="button" class="btn-primary" id="negotiation-submit">${personalStage ? 'Предложить личный контракт' : 'Отправить предложение клубу'}</button></div>
    </section>`;
  document.body.appendChild(modal);
  const close=()=>modal.remove();
  document.getElementById('close-market-negotiation').addEventListener('click',close);
  document.getElementById('negotiation-back').addEventListener('click',close);
  modal.addEventListener('click',event=>{if(event.target===modal)close();});
  let payReleaseClause=false;
  const feeInput=modal.querySelector('#negotiation-transfer-fee');
  const exchangeSelect=modal.querySelector('#negotiation-exchange-players');
  const exchangeCashField=modal.querySelector('#negotiation-exchange-cash-field');
  const exchangeCashInput=modal.querySelector('#negotiation-exchange-seller-cash');
  const selectedExchange=()=>Array.from(exchangeSelect?.querySelectorAll('[data-exchange-player]:checked')||[]);
  const updateExchangeFields=()=>{
    const selectedCount=selectedExchange().length;
    if(exchangeCashField)exchangeCashField.hidden=selectedCount===0;
    if(!selectedCount&&exchangeCashInput)exchangeCashInput.value='0';
  };
  exchangeSelect?.addEventListener('change',()=>{
    const selected=selectedExchange();
    if(selected.length>5){
      selected.slice(5).forEach(option=>{option.checked=false;});
      showNegotiationResponse('В одном обмене можно предложить не более пяти игроков.');
    }
    if(selected.length)payReleaseClause=false;
    updateExchangeFields();

  });
  updateExchangeFields();

  const showNegotiationResponse=(message,isError=false)=>{
    let notice=modal.querySelector('#negotiation-response');
    if(!notice){notice=document.createElement('div');notice.id='negotiation-response';notice.className='negotiation-response';modal.querySelector('.negotiation-actions')?.before(notice);}
    notice.textContent=message;
    notice.classList.toggle('is-error',Boolean(isError));
  };
  modal.querySelector('#negotiation-release-clause')?.addEventListener('click',()=>{
    payReleaseClause=true;
    const feeInput=modal.querySelector('#negotiation-transfer-fee');
    if(feeInput)feeInput.value=String(Number(player.release_clause || 0));
    if(exchangeSelect)exchangeSelect.querySelectorAll('[data-exchange-player]').forEach(option=>{option.checked=false;});
    if(exchangeCashInput)exchangeCashInput.value='0';
    updateExchangeFields();

    toast('Предложена выплата отступных.');
  });
  document.getElementById('negotiation-submit').addEventListener('click',async()=>{
    const numericIds=personalStage
      ? ['negotiation-weekly-wage','negotiation-signing-bonus','negotiation-appearance-bonus','negotiation-release-clause',goalkeeper?'negotiation-clean-sheet-bonus':'negotiation-goal-bonus']
      : ['negotiation-transfer-fee','negotiation-exchange-seller-cash'];
    if(numericIds.some(id=>{
      const value=document.getElementById(id)?.value || '0';
      return !/^\d+$/.test(String(value));
    })){toast('Проверь числовые условия предложения',true);return;}
    const read=id=>Math.min(MAX_NEGOTIATION_MONEY,Math.max(0,Math.trunc(Number(document.getElementById(id)?.value || 0))));
    const payload=personalStage ? {
      action:'player_offer',weekly_wage_offer:read('negotiation-weekly-wage'),
      contract_years:Math.max(1,Math.min(maxContractYears,Number(document.getElementById('negotiation-years')?.value || defaultContractYears))),
       contract_extension_option:Boolean(document.getElementById('negotiation-contract-extension')?.checked),
      signing_bonus:read('negotiation-signing-bonus'),appearance_bonus:read('negotiation-appearance-bonus'),
      goal_bonus:goalkeeper?0:read('negotiation-goal-bonus'),
      clean_sheet_bonus:goalkeeper?read('negotiation-clean-sheet-bonus'):0,
      release_clause_offer:read('negotiation-release-clause'),
      appearance_bonus_threshold:read('negotiation-appearance-threshold'),
      goal_bonus_threshold:goalkeeper?0:read('negotiation-goal-threshold'),
      clean_sheet_bonus_threshold:goalkeeper?read('negotiation-clean-sheet-threshold'):0
    } : {
      action:'club_offer',offer_amount:Math.min(MAX_NEGOTIATION_MONEY,payReleaseClause?Number(player.release_clause || 0):read('negotiation-transfer-fee')),
      pay_release_clause:payReleaseClause,installments:Math.max(1,Math.min(6,Number(document.getElementById('negotiation-installments')?.value || 1))),
      exchange_player_ids:selectedExchange().map(option=>option.value).slice(0,5),
      exchange_cash_from_seller:selectedExchange().length?read('negotiation-exchange-seller-cash'):0
    };
    const button=document.getElementById('negotiation-submit');
    button.disabled=true;button.textContent='Переговоры…';
    try{
      const result=await api('/api/market/players/'+encodeURIComponent(player.source_id)+'/negotiations',{method:'POST',body:JSON.stringify(payload)});
      if(result.stage==='club'){
        if(result.counter_offer!=null&&feeInput)feeInput.value=String(Math.max(0,Number(result.counter_offer)||0));

        showNegotiationResponse(result.message||('Клуб просит '+money(result.counter_offer||0)+' доплаты.'));
        button.disabled=false;button.textContent='Отправить новое предложение';
        if(typeof refreshProfile==='function') await refreshProfile();
        return;
      }
      if(result.stage==='player'){
        if(!personalStage){
          close();
          if(typeof refreshProfile==='function') await refreshProfile();
          return;
        }
        const hasCounterTerms=result.counter_wage!=null||result.counter_years!=null||result.counter_extension_option!==undefined;
        if(personalStage&&hasCounterTerms){
          const wageInput=modal.querySelector('#negotiation-weekly-wage');
          const yearsInput=modal.querySelector('#negotiation-years');
          const extensionInput=modal.querySelector('#negotiation-contract-extension');
          if(result.counter_wage!=null&&wageInput)wageInput.value=String(result.counter_wage);
          if(result.counter_years!=null&&yearsInput)yearsInput.value=String(result.counter_years);
          if(result.counter_extension_option!==undefined&&extensionInput)extensionInput.checked=Boolean(result.counter_extension_option);
          showNegotiationResponse(result.message||'Игрок предложил изменить личные условия контракта.');
          button.disabled=false;button.textContent='Отправить встречное предложение';
          return;
        }
        close();
        if(typeof refreshProfile==='function') await refreshProfile();
        return;
      }
      if(result.stage==='rejected'){
        if(personalStage && String(result.message||'').includes('Игрок отказался')){
          close();
          toast(result.message||'Игрок отказался от переговоров',true);
          if(typeof refreshProfile==='function') await refreshProfile();
          return;
        }
        showNegotiationResponse(result.message||'Переговоры отклонены.',true);
        button.disabled=false;button.textContent='Изменить условия';
        if(typeof refreshProfile==='function') await refreshProfile();
        return;
      }
      toast(result.message || 'Условия согласованы.');
      close();
      if(typeof refreshProfile==='function') await refreshProfile();
    }catch(error){
      showNegotiationResponse(error.message||'Клуб не принял условия. Проверь состав и бюджет.',true);
      button.disabled=false;button.textContent=personalStage?'Предложить личный контракт':'Отправить предложение клубу';
    }
  });
}

function openMarketLoanNegotiation(player, refreshProfile) {
  const monthsDefault=12;
  const monthsFactor=1+Math.max(0,Number(player.overall||0)-75)*0.05;
  const suggestedFee=Math.min(MAX_NEGOTIATION_MONEY,Math.max(50000,Math.round(Number(player.market_value||0)*0.025*monthsDefault/12*monthsFactor*1.15)));
  const suggestedWage=Math.max(0,Math.round(Number(player.weekly_wage||0)));
  const backdrop=document.createElement('div');
  backdrop.className='player-modal-backdrop market-negotiation-backdrop';
  backdrop.innerHTML=`
    <section class="player-modal market-negotiation-modal panel">
      <button type="button" class="modal-close" id="close-market-loan" aria-label="Закрыть">×</button>
      <div class="negotiation-header"><div class="eyebrow">ТРАНСФЕРНЫЙ ЦЕНТР · АРЕНДА</div><h2>Предложение по аренде</h2><p>${esc(player.name)} · OVR ${Number(player.overall||0)} · ${esc(player.club_name||'Клуб игрока')}</p></div>
      <div class="negotiation-club-columns">
        <div class="negotiation-club-card"><small>ТВОЙ КЛУБ</small><strong>${esc(state.save?.club_name||'Твой клуб')}</strong><span>Бюджет: ${money(player.club_budget||0)}</span></div>
        <div class="negotiation-club-card"><small>АРЕНДОДАТЕЛЬ</small><strong>${esc(player.club_name||'Клуб игрока')}</strong><span>Стоимость игрока: ${money(player.market_value||0)}</span></div>
      </div>
      <div class="negotiation-fields-grid">
        <label class="negotiation-field">Срок аренды<select id="market-loan-months" class="select-input"><option value="6">6 месяцев</option><option value="12" selected>12 месяцев</option><option value="18">18 месяцев</option><option value="24">24 месяца</option></select></label>
        <label class="negotiation-field">Плата за аренду ($)<input id="market-loan-fee" class="search-input" type="number" min="0" max="1000000000 step="50000" value="${suggestedFee}"></label>
        <label class="negotiation-field">Недельная зарплата ($)<input id="market-loan-wage" class="search-input" type="number" min="0" max="1000000000" step="100" value="${suggestedWage}"></label>
      </div>
      <div class="negotiation-acceptance" id="market-loan-guidance">Рекомендуемая плата: ${money(suggestedFee)}. Зарплата предложена в размере текущей недельной ставки игрока.</div>
      <p class="negotiation-note">Аренда возможна только в трансферное окно. Клуб должен сохранить минимум 16 игроков, а твой состав — не превышать 32 футболиста.</p>
      <div class="negotiation-actions"><button type="button" class="btn-quiet" id="cancel-market-loan">Назад</button><button type="button" class="btn-primary" id="submit-market-loan">Отправить предложение</button></div>
    </section>`;
  document.body.appendChild(backdrop);
  const close=()=>backdrop.remove();
  backdrop.querySelector('#close-market-loan').addEventListener('click',close);
  backdrop.querySelector('#cancel-market-loan').addEventListener('click',close);
  backdrop.addEventListener('click',event=>{if(event.target===backdrop)close();});
  const months=backdrop.querySelector('#market-loan-months');
  const fee=backdrop.querySelector('#market-loan-fee');
  const wage=backdrop.querySelector('#market-loan-wage');
  const guidance=backdrop.querySelector('#market-loan-guidance');
  const updateGuidance=()=>{
    const factor=1+Math.max(0,Number(player.overall||0)-75)*0.05;
    const minFee=Math.max(50000,Math.round(Number(player.market_value||0)*0.025*Number(months.value||12)/12*factor));
    guidance.textContent='Минимальная плата по расчёту клуба: '+money(minFee)+'. Недельная зарплата: '+money(wage.value)+'.';
  };
  months.addEventListener('change',updateGuidance);
  fee.addEventListener('input',updateGuidance);
  wage.addEventListener('input',updateGuidance);
  backdrop.querySelector('#submit-market-loan').addEventListener('click',async()=>{
    const numeric=[fee.value,wage.value];
    if(numeric.some(value=>!/^\d+$/.test(String(value||'')))){toast('Проверь сумму аренды и зарплату',true);return;}
    const button=backdrop.querySelector('#submit-market-loan');
    button.disabled=true;button.textContent='Отправляем…';
    try{
      const result=await api('/api/market/players/'+encodeURIComponent(player.source_id)+'/loan',{
        method:'POST',body:JSON.stringify({
          loan_months:Number(months.value),loan_fee:Math.min(MAX_NEGOTIATION_MONEY,Number(fee.value)),weekly_wage_offer:Math.min(MAX_NEGOTIATION_MONEY,Number(wage.value))
        })
      });
      toast(result.message||'Аренда согласована.');
      close();
      if(typeof refreshProfile==='function')await refreshProfile();
    }catch(error){
      guidance.textContent=error.message||'Не удалось согласовать аренду.';
      guidance.classList.add('is-error');
      button.disabled=false;button.textContent='Повторить отправку';
    }
  });
}

function renderMarketPlayerDetails(player) {
  const activeInjury = Number(player.injury_days_remaining || 0) > 0;
  const suspended = Number(player.suspension_matches || 0) > 0;
  const dealUnavailable = player.market_deal_available === false;
  const clubs = (player.interested_clubs || []).map(function(club) {
    return '<div class="interested-club">' + crest(club.name,club.logo_url) + '<span><b>' + esc(club.name) + '</b><small>' + esc(club.status) + '</small></span></div>';
  }).join('');
  const agent = player.agent || null;
  const agentPending = Boolean(agent && !player.agent_report_ready);
  const report = player.agent_report_ready;
  const attrs = player.report_attributes || {};
  const keeper = player.position === 'GK';
  const labels = keeper
    ? [['DIV','Отражение'],['HAN','Игра руками'],['KIC','Удар'],['REF','Реакция'],['SPE','Скорость'],['POS','Позиционирование']]
    : [['PAC','Темп'],['SHO','Удар'],['PAS','Пас'],['DRI','Дриблинг'],['DEF','Защита'],['PHY','Физика']];
  const attributeRows = labels.filter(function(pair){return attrs[pair[0]] != null;}).map(function(pair){
    const value = Math.max(1,Math.min(99,Number(attrs[pair[0]])));
    return '<div class="market-attribute"><span>' + pair[1] + '</span><b>' + value + '</b><i><em style="width:' + value + '%"></em></i></div>';
  }).join('');
  const noCareer = !player.has_career_data;
  const condition = noCareer ? '<div class="market-profile-note">Доступность: нет активного статуса травмы или дисквалификации в доступных данных. Игровые форма, настрой и тонус пока не отслеживаются для этого футболиста.</div>' :
    '<div class="market-detail-grid">' +
      '<div class="player-metric"><small>Настрой</small><b>' + Number(player.morale ?? 70) + '/100</b></div>' +
      '<div class="player-metric"><small>Форма</small><b>' + Number(player.form ?? 50) + '/100</b></div>' +
      '<div class="player-metric"><small>Тонус</small><b>' + Number(player.sharpness ?? 85) + '/100</b></div>' +
      '<div class="player-metric"><small>Усталость</small><b>' + Number(player.fatigue ?? 0) + '/100</b></div>' +
    '</div>';
  const statuses = (activeInjury ? '<div class="market-status injury-status"><b>Травма: ' + esc(player.injury_name || 'Неизвестный тип') + '</b><span>До ' + dateLabel(player.injury_until) + ' · осталось ' + Number(player.injury_days_remaining) + ' дн.</span></div>' : '') +
    (suspended ? '<div class="market-status suspension-status"><b>Дисквалификация</b><span>' + Number(player.suspension_matches) + ' матч. · ' + esc(player.suspension_reason || 'Причина не указана') + (player.suspension_return_date ? ' · до ' + dateLabel(player.suspension_return_date) : '') + '</span></div>' : '') +
    (!activeInjury && !suspended && !noCareer ? '<div class="market-profile-note">Доступен: нет активных травм или дисквалификаций.</div>' : '') +
    (noCareer ? '<div class="market-profile-note">Данные доступности неполные: игрок не входит в ростер текущего сохранения.</div>' : '') +
    (player.permanent_move_blocked ? '<div class="market-profile-note">Игрок недавно сменил клуб. Постоянный трансфер недоступен в течение первых шести месяцев; возможна аренда.</div>' : '') +
    (dealUnavailable ? '<div class="market-profile-note">' + esc(player.market_deal_unavailable_reason || 'Переговоры доступны только с клубами твоей карьеры и свободными агентами.') + '</div>' : '');
  const agentInfo = agentPending
    ? '<div class="market-profile-note">Агент уже работает. Отчёт ожидается к ' + dateLabel(agent.returns_on) + ' игрового календаря.</div>'
    : report
      ? '<div class="market-profile-note market-report-ready">Отчёт скаута готов (' + dateLabel(agent.returns_on) + '). Ниже доступны дополнительные игровые характеристики.</div>'
      : '<div class="market-profile-note">Отправь агента: подробный отчёт поступит через 2–7 игровых дней. Одновременно доступно до пяти агентов.</div>';
  const negotiationLabel = player.negotiation_stage === 'player' ? 'Предложить личный контракт' :
    player.negotiation_stage === 'club' ? 'Предложить новую сумму' :
    player.permanent_move_blocked ? 'Только аренда · недавний переход' :
    player.is_free_agent ? 'Предложить контракт' : 'Начать переговоры';
  const negotiationDisabled = dealUnavailable || player.negotiation_stage === 'pending_arrival' || player.negotiation_stage === 'completed' || player.club_refused_permanently || player.player_refused_this_window;
  const modal = document.createElement('div');
  modal.id = 'market-player-modal';
  modal.className = 'player-modal-backdrop';
  modal.innerHTML =
    '<section class="player-modal market-player-modal panel">' +
      '<button type="button" class="modal-close" id="close-market-player-modal" aria-label="Закрыть">×</button>' +
      '<div class="player-modal-head">' +
        '<div class="player-modal-flag">' + flagIcon(player.nationality_flag || player.nationality,player.nationality) + '</div>' +
        '<div><div class="eyebrow">ТРАНСФЕРНЫЙ ЦЕНТР · ПРОФИЛЬ ИГРОКА</div><h2>' + esc(player.name) + '</h2><p>' + esc(nationalityLabel(player.nationality)) + ' · ' + Number(player.age || 0) + ' лет · ' + esc(player.position || '—') + '</p></div>' +
        '<div class="player-modal-ratings"><b>' + Number(player.overall || 0) + '</b><span>OVR</span><b>' + Number(player.potential || 0) + '</b><span>POT</span></div>' +
      '</div>' +
      '<div class="market-player-clubline">' + crest(player.club_name || 'Клуб не указан',player.logo_url) + '<span><b>' + esc(player.club_name || 'Клуб не указан') + '</b><small>' + tournamentMark(player.league_name || 'Лига',player.league_logo_url) + esc(player.league_name || '—') + '</small></span></div>' +
      '<div class="player-modal-grid">' +
        '<div class="player-metric"><small>Контракт до</small><b>' + (player.contract_end ? dateLabel(player.contract_end) : 'Нет данных') + '</b></div>' +
        '<div class="player-metric"><small>Зарплата</small><b>' + (player.weekly_wage != null ? money(player.weekly_wage) + ' / нед.' : 'Нет данных') + '</b></div>' +
        '<div class="player-metric"><small>Стоимость</small><b>' + money(player.market_value) + '</b></div>' +
        (player.release_clause ? '<div class="player-metric"><small>Отступные</small><b>' + money(player.release_clause) + '</b></div>' : '') +
        (player.last_transfer_date ? '<div class="player-metric"><small>Последний переход</small><b>' + dateLabel(player.last_transfer_date) + '</b></div>' : '') +
        '<div class="player-metric"><small>Позиции</small><b>' + esc([player.position].concat(player.secondary_positions || []).filter(Boolean).join(' · ')) + '</b></div>' +
      '</div>' +
      '<div class="panel-head market-subhead"><h3>Состояние футболиста</h3><span>' + (noCareer ? 'НЕТ ДАННЫХ КАРЬЕРЫ' : 'ТЕКУЩЕЕ СОХРАНЕНИЕ') + '</span></div>' +
      condition + '<div class="market-status-list">' + statuses + '</div>' +
      '<div class="panel-head market-subhead"><h3>Клубы, следящие за игроком</h3><span>' + (player.interested_clubs || []).length + '</span></div>' +
      '<div class="interested-clubs">' + (clubs || '<span class="market-muted">Нет зарегистрированных предложений или интереса других клубов.</span>') + '</div>' +
      '<div class="market-agent-panel"><div class="panel-head"><h3>Отчёт скаута</h3><span>' + Number(player.active_agent_count || 0) + ' / 5 АГЕНТОВ ЗАНЯТЫ</span></div>' + agentInfo +
        (report ? '<div class="market-attributes">' + (attributeRows || '<span class="market-muted">Дополнительные атрибуты не доступны в источнике отчёта.</span>') + '</div>' : '') +
      '</div>' +
      '<div class="market-actions">' +
        '<button type="button" class="btn-secondary" id="market-watchlist-action">' + (player.watchlisted ? 'Убрать из списка отслеживания' : 'Добавить в список отслеживания') + '</button>' +
        '<button type="button" class="btn-secondary" id="market-agent-action" ' + ((agentPending || Number(player.active_agent_count || 0) >= 5) ? 'disabled' : '') + '>' + (agentPending ? 'Агент уже отправлен' : 'Отправить агента') + '</button>' +
        '<button type="button" class="btn-primary" id="market-negotiations-action" ' + (negotiationDisabled ? 'disabled' : '') + '>' + negotiationLabel + '</button>' +
        '<button type="button" class="btn-secondary" id="market-loan-action" ' + (dealUnavailable || player.is_free_agent || player.negotiation_stage === 'pending_arrival' || player.club_refused_permanently ? 'disabled' : '') + '>Предложить аренду</button>' +
        '<button type="button" class="btn-quiet" id="market-interest-action" ' + (player.interest_declared_on ? 'disabled' : '') + '>' + (player.interest_declared_on ? 'Интерес выражен в СМИ' : 'Выразить заинтересованность') + '</button>' +
      '</div>' +
      (player.player_refused_this_window ? '<div class="market-profile-note">Игрок прервал переговоры. Новые предложения по нему будут недоступны до окончания текущего трансферного периода.</div>' :
        player.negotiation_message ? '<div class="market-profile-note">' + esc(player.negotiation_message) + '</div>' :
        player.negotiation_stage === 'pending_arrival' ? '<div class="market-profile-note">Переход согласован. Прибытие ожидается ' + dateLabel(player.pending_arrival_on) + '.</div>' :
        '<div class="market-profile-note">Переговоры идут по этапам: согласование суммы с клубом, затем личный контракт с игроком.</div>') +
    '</section>';
  document.body.appendChild(modal);
  const refresh = async function(){
    const scrollLeft=window.scrollX,scrollTop=window.scrollY;
    modal.remove();
    await showMarketPlayerDetails(player.source_id);
    window.scrollTo(scrollLeft,scrollTop);
  };
  document.getElementById('close-market-player-modal').addEventListener('click',function(){modal.remove();});
  modal.addEventListener('click',function(event){if(event.target===modal)modal.remove();});
  document.getElementById('market-watchlist-action').addEventListener('click',async function(event){
    event.preventDefault();
    try {
      const url='/api/market/players/'+encodeURIComponent(player.source_id)+'/watchlist';
      await api(url,{method:player.watchlisted?'DELETE':'POST'});
      toast(player.watchlisted?'Игрок удалён из списка отслеживания':'Игрок добавлен в список отслеживания');
      await refresh();
    } catch(error){toast(error.message,true);}
  });
  document.getElementById('market-agent-action').addEventListener('click',async function(event){
    event.preventDefault();
    try {
      const result=await api('/api/market/players/'+encodeURIComponent(player.source_id)+'/agent',{method:'POST'});
      toast('Агент отправлен. Вернётся через '+result.days+' игровых дней.');
      await refresh();
    } catch(error){toast(error.message,true);}
  });
  document.getElementById('market-negotiations-action').addEventListener('click',async function(event){
    event.preventDefault();
    if(player.permanent_move_blocked && player.negotiation_stage!=='player'){
      toast('Игрок только недавно перешёл в новый клуб. Сейчас возможна только аренда.',true);
      return;
    }
    openMarketNegotiationScreen(player,refresh);
  });
  document.getElementById('market-loan-action').addEventListener('click',function(event){
    event.preventDefault();
    openMarketLoanNegotiation(player,refresh);
  });
  document.getElementById('market-interest-action').addEventListener('click',async function(event){
    event.preventDefault();
    try {
      await api('/api/market/players/'+encodeURIComponent(player.source_id)+'/interest',{method:'POST'});
      toast('Клуб выразил заинтересованность в СМИ.');
      await refresh();
    } catch(error){toast(error.message,true);}
  });
}
async function showMarketPlayerDetails(sourceId) {
  try {
    document.getElementById('market-player-modal')?.remove();
    const modal=document.createElement('div');
    modal.id='market-player-modal';
    modal.className='player-modal-backdrop';
    modal.innerHTML='<section class="player-modal panel"><div class="empty-state"><strong>Загружаем профиль</strong>Получаем данные игрока…</div></section>';
    document.body.appendChild(modal);
    const player=await api('/api/market/players/'+encodeURIComponent(sourceId));
    modal.remove();
    renderMarketPlayerDetails(player);
  } catch(error) {
    document.getElementById('market-player-modal')?.remove();
    toast(error.message,true);
  }
}
function bindMarketPlayerRows() {
  document.querySelectorAll('[data-market-player]').forEach(function(row) {
    if (row.dataset.playerClickBound === 'true') return;
    row.dataset.playerClickBound = 'true';
    row.addEventListener('pointerdown', function(event) {
      if (event.pointerType === 'mouse') return;
      row.dataset.marketPointerStartX = String(event.clientX);
      row.dataset.marketPointerStartY = String(event.clientY);
      row.dataset.marketPointerSwipedAt = '0';
    }, {passive:true});
    const openProfile = function(event) {
      if (event.type === 'keydown') {
        if (row.tagName === 'BUTTON' || event.target !== row) return;
        if (event.key !== 'Enter' && event.key !== ' ') return;
        event.preventDefault();
      } else if (event.type === 'pointerup') {
        if (event.pointerType === 'mouse') return;
        const startX = Number(row.dataset.marketPointerStartX || event.clientX);
        const startY = Number(row.dataset.marketPointerStartY || event.clientY);
        if (Math.abs(event.clientX - startX) > 9 || Math.abs(event.clientY - startY) > 9) {
          row.dataset.marketPointerSwipedAt = String(Date.now());
          return;
        }
        if (row.tagName !== 'BUTTON' && event.target.closest('button,a,input,select,textarea')) return;
        event.preventDefault();
        row.dataset.marketPointerHandledAt = String(Date.now());
      } else {
        const swipedAt = Number(row.dataset.marketPointerSwipedAt || 0);
        if (swipedAt && Date.now() - swipedAt < 900) return;
        const handledAt = Number(row.dataset.marketPointerHandledAt || 0);
        if (handledAt && Date.now() - handledAt < 800) {
          row.dataset.marketPointerHandledAt = '0';
          return;
        }
        if (row.tagName !== 'BUTTON' && event.target.closest('button,a,input,select,textarea')) return;
      }
      const sourceId = row.dataset.marketPlayer;
      if (sourceId) void showMarketPlayerDetails(sourceId);
    };
    row.addEventListener('pointerup', openProfile);
    row.addEventListener('click', openProfile);
    row.addEventListener('keydown', openProfile);
  });
}

function setupMarketScouting() {
  const form=document.getElementById('market-search-form');
  const rangeFormatters={
    age:function(v){return v+' лет';}, value:function(v){return money(v);},
    overall:function(v){return String(v);}, potential:function(v){return String(v);}
  };
  function hasFilters(f) {
    return Boolean(f.name||f.nationality||f.club||f.league||f.position||f.contractYear||f.freeAgents||
      f.ageMin!==16||f.ageMax!==50||f.valueMin!==0||f.valueMax!==1000000000||
      f.overallMin!==40||f.overallMax!==99||f.potentialMin!==40||f.potentialMax!==99);
  }
  function rerunAfterClear() {
    state.marketSubmitted=state.marketSubmitted && hasFilters(state.marketFilters);
    void renderCurrent();
  }
  ['age','value','overall','potential'].forEach(function(key){
    const low=document.getElementById('market-'+key+'-min');
    const high=document.getElementById('market-'+key+'-max');
    const label=document.getElementById('market-'+key+'-label');
    if(!low||!high||!label)return;
    const update=function(changed){
      if(Number(low.value)>Number(high.value)){
        if(changed===low)low.value=high.value;
        else high.value=low.value;
      }
      label.textContent=rangeFormatters[key](Number(low.value))+' — '+rangeFormatters[key](Number(high.value));
      state.marketFilters[key+'Min']=Number(low.value);
      state.marketFilters[key+'Max']=Number(high.value);
    };
    low.addEventListener('input',function(){update(low);});
    high.addEventListener('input',function(){update(high);});
  });
  document.getElementById('market-name')?.addEventListener('input',function(event){
    state.marketFilters.name=event.target.value.trim();
  });
  document.getElementById('market-position')?.addEventListener('change',function(event){
    state.marketFilters.position=event.target.value;
  });
  document.getElementById('market-contract-year')?.addEventListener('change',function(event){
    state.marketFilters.contractYear=Number(event.target.value||0);
  });
  document.getElementById('market-free-agents')?.addEventListener('change',function(event){
    state.marketFilters.freeAgents=Boolean(event.target.checked);
  });
  document.querySelectorAll('[data-market-combo-input]').forEach(function(input){
    const kind=input.dataset.marketComboInput;
    const menu=document.querySelector('[data-market-combo-menu="'+kind+'"]');
    const renderOptions=function(){
      const optionKey=kind==='nationality'?'nationalities':kind+'s';
      const sourceOptions=(state.marketOptions && state.marketOptions[optionKey]) || [];
      let all=sourceOptions;
      if(kind==='nationality'){
        const seenFlags=new Set();
        all=sourceOptions.filter(function(item){
          const flagKey=flagAssetUrl(item.flag || item.value) || normalizeSearchText(item.label || item.value);
          if(seenFlags.has(flagKey))return false;
          seenFlags.add(flagKey);
          return true;
        });
      }
      const query=normalizeSearchText(input.value.trim());
      const matches=all.filter(function(item){return !query || normalizeSearchText(item.label||'').includes(query);}).slice(0,30);
      menu.innerHTML=matches.map(function(item,index){
        return '<button type="button" class="market-combo-option" data-market-option-index="'+index+'">'+
          marketOptionIcon(kind,item)+'<span>'+esc(item.label)+'</span></button>';
      }).join('') || '<div class="market-combo-empty">Совпадений нет. Можно оставить введённое название.</div>';
      menu.hidden=false;
      menu.querySelectorAll('[data-market-option-index]').forEach(function(button){
        button.addEventListener('pointerdown',function(event){event.preventDefault();});
        button.addEventListener('click',function(){
          const item=matches[Number(button.dataset.marketOptionIndex)];
          if(!item)return;
          input.value=item.label;
          input.dataset.selectedValue=item.value;
          state.marketFilters[kind]=item.value;
          state.marketFilterLabels[kind]=item.label;
          menu.hidden=true;
        });
      });
    };
    input.addEventListener('focus',renderOptions);
    input.addEventListener('input',function(){
      input.dataset.selectedValue='';
      state.marketFilters[kind]=input.value.trim();
      state.marketFilterLabels[kind]=input.value.trim();
      renderOptions();
    });
    input.addEventListener('blur',function(){setTimeout(function(){menu.hidden=true;},140);});
  });
  document.querySelectorAll('[data-market-clear]').forEach(function(button){
    button.addEventListener('click',function(event){
      event.preventDefault();
      event.stopPropagation();
      const key=button.dataset.marketClear;
      const f=state.marketFilters;
      if(key==='name'){
        f.name='';
        const input=document.getElementById('market-name'); if(input)input.value='';
      } else if(key==='position'){
        f.position='';
        const input=document.getElementById('market-position'); if(input)input.value='';
      } else if(key==='contractYear'){
        f.contractYear=0;
        const input=document.getElementById('market-contract-year'); if(input)input.value='0';
      } else if(key==='freeAgents'){
        f.freeAgents=false;
        const input=document.getElementById('market-free-agents'); if(input)input.checked=false;
      } else if(['nationality','club','league'].includes(key)){
        f[key]='';
        state.marketFilterLabels[key]='';
        const input=document.querySelector('[data-market-combo-input="'+key+'"]');
        const menu=document.querySelector('[data-market-combo-menu="'+key+'"]');
        if(input){input.value='';input.dataset.selectedValue='';}
        if(menu)menu.hidden=true;
      } else if(['age','value','overall','potential'].includes(key)){
        const box=document.querySelector('[data-market-range="'+key+'"]');
        const low=box?.querySelector('input[id$="-min"]');
        const high=box?.querySelector('input[id$="-max"]');
        if(low&&high){
          low.value=low.min;high.value=high.max;
          f[key+'Min']=Number(low.value);f[key+'Max']=Number(high.value);
          const label=document.getElementById('market-'+key+'-label');
          if(label)label.textContent=rangeFormatters[key](Number(low.value))+' — '+rangeFormatters[key](Number(high.value));
        }
      }
      rerunAfterClear();
    });
  });
  form?.addEventListener('submit',async function(event){
    event.preventDefault();
    const f=state.marketFilters;
    f.name=document.getElementById('market-name')?.value.trim() || '';
    f.position=document.getElementById('market-position')?.value || '';
    f.contractYear=Number(document.getElementById('market-contract-year')?.value || 0);
    f.freeAgents=Boolean(document.getElementById('market-free-agents')?.checked);
    document.querySelectorAll('[data-market-combo-input]').forEach(function(input){
      const kind=input.dataset.marketComboInput;
      f[kind]=input.dataset.selectedValue || input.value.trim();
      state.marketFilterLabels[kind]=input.value.trim();
    });
    if(!hasFilters(f)){toast('Настрой хотя бы один фильтр перед поиском.');return;}
    state.marketSubmitted=true;
    await renderCurrent();
  });
  document.getElementById('market-filter-reset')?.addEventListener('click',function(){
    state.marketFilters={name:'',nationality:'',club:'',league:'',position:'',contractYear:0,freeAgents:false,ageMin:16,ageMax:50,valueMin:0,valueMax:1000000000,overallMin:40,overallMax:99,potentialMin:40,potentialMax:99};
    state.marketFilterLabels={};
    state.marketSubmitted=false;
    void renderCurrent();
  });
}
function renderOffice(data) {
  const save = data.save || state.save || {};
  const squad = data.squad || {};
  const match = data.next_match;
  const nextMatch = match
    ? esc(match.home_name) + ' — ' + esc(match.away_name) + ' · ' + dateLabel(match.match_date)
    : 'Нет запланированного матча';
  return `${pageHead('ОФИС КЛУБА','Клуб','Сводка твоей карьеры, состояние команды и быстрые переходы к управлению.')}
    <div class="office-layout">
      <section class="panel office-club-panel">
        <div class="office-club-identity">${crest(save.club_name || 'Клуб',save.logo_url,'large')}
          <div><div class="eyebrow">ТВОЙ КЛУБ</div><h2>${esc(save.club_name || '—')}</h2><p>${esc(save.league || '—')}</p></div>
        </div>
        <div class="office-metrics">
          <div class="office-metric"><small>СЕЗОН</small><b>${esc(save.season || '—')}</b></div>
          <div class="office-metric"><small>ИГРОВАЯ ДАТА</small><b>${dateLabel(save.game_date)}</b></div>
          <div class="office-metric"><small>МЕСТО В ЛИГЕ</small><b>${data.my_position || '—'}</b></div>
          <div class="office-metric"><small>ИГРОКИ</small><b>${squad.players || 0}</b></div>
          <div class="office-metric"><small>СРЕДНИЙ OVR</small><b>${squad.avg_overall || '—'}</b></div>
          <div class="office-metric"><small>СТОИМОСТЬ СОСТАВА</small><b>${money(squad.squad_value || 0)}</b></div>
          <div class="office-metric"><small>ТРАНСФЕРНЫЙ БЮДЖЕТ</small><b>${money(save.budget || 0)}</b></div>
          <div class="office-metric"><small>ЗАРПЛАТЫ / НЕДЕЛЯ</small><b>${money(squad.weekly_payroll || 0)}</b></div>
        </div>
      </section>
      <section class="panel">
        <div class="panel-head"><h3>Следующий матч</h3><span>КАЛЕНДАРЬ</span></div>
        <div class="office-next-match">${nextMatch}</div>
        <button class="btn-secondary" data-nav="fixtures">Открыть календарь →</button>
      </section>
      <section class="panel">
        <div class="panel-head"><h3>Быстрые действия</h3><span>УПРАВЛЕНИЕ</span></div>
        <div class="office-shortcuts">
          <button class="office-shortcut" data-nav="squad"><b>Состав</b><span>Роли, характеристики, форма и мораль</span><i>→</i></button>
          <button class="office-shortcut" data-nav="tactics"><b>Тактика</b><span>Схема, стартовый состав и запас</span><i>→</i></button>
          <button class="office-shortcut" data-nav="transfers"><b>Скаутинг</b><span>Поиск футболистов в каталоге</span><i>→</i></button>
          <button class="office-shortcut" data-nav="table"><b>Турнирная таблица</b><span>Место клуба и статистика турнира</span><i>→</i></button>
        </div>
      </section>
      <section class="panel office-danger-zone">
        <div><div class="eyebrow">УПРАВЛЕНИЕ СОХРАНЕНИЕМ</div><h3>Начать новую карьеру</h3><p>Сброс удалит игровые данные карьеры. Базовые профили каталога останутся нетронутыми.</p></div>
        <button type="button" class="btn-danger office-reset-button" id="restart-career"><span class="nav-ico">↻</span>Сброс карьеры</button>
      </section>
    </div>`;
}

function renderAwards(items) {
  const labels = { ballon_dor:'Золотой мяч', golden_boot:'Золотая бутса', kopa_trophy:'Трофей Копа', yashin_trophy:'Трофей Яшина', gerd_muller_trophy:'Трофей Герда Мюллера', playmaker_of_the_year:'Лучший плеймейкер', goalkeeper_of_the_year:'Лучший вратарь',
    player_of_the_season:'Игрок сезона',
    golden_boot:'Золотая бутса',
    playmaker_of_the_season:'Лучший ассистент',
    goalkeeper_of_the_season:'Лучший вратарь'
  };
  const rows = Array.isArray(items) ? items : [];
  if (!rows.length) {
    return pageHead('СЕЗОННЫЕ ИТОГИ','Награды','Индивидуальные достижения футболистов по итогам завершённых сезонов.') +
      '<section class="panel"><div class="empty-state"><strong>Наград пока нет</strong>Победители появятся после завершения первого сезона карьеры.</div></section>';
  }
  const seasons = [...new Set(rows.map(row => String(row.season || '—')))];
  return pageHead('СЕЗОННЫЕ ИТОГИ','Награды','Индивидуальные достижения футболистов по итогам завершённых сезонов.') +
    seasons.map(season => {
      const seasonRows = rows.filter(row => String(row.season || '—') === season);
      return '<section class="panel awards-season"><div class="panel-head"><h3>' + esc(season) + '</h3><span>' + seasonRows.length + ' НАГРАДЫ</span></div>' +
        '<div class="awards-grid">' + seasonRows.map(row => {
          const details = row.details || {};
          const rating = Number(details.average_rating || 0);
          const stats = [
            details.goals ? Number(details.goals) + ' гол.' : '',
            details.assists ? Number(details.assists) + ' ассист.' : '',
            details.clean_sheets ? Number(details.clean_sheets) + ' сух. матчей' : '',
            details.saves ? Number(details.saves) + ' сейвов' : ''
          ].filter(Boolean).join(' · ');
          return '<article class="award-card"><div class="award-icon">★</div><div class="award-content"><small>' +
            esc(labels[row.award_code] || row.award_code || 'Награда') + '</small><b>' + esc(row.name || '—') +
            '</b><span>' + esc(row.club_name || 'Без клуба') + ' · ' + esc(row.position || '—') + ' · OVR ' +
            Number(row.overall || 0) + '</span><em>' + (rating ? 'Средняя оценка ' + rating.toFixed(2) : '') +
            (stats ? (rating ? ' · ' : '') + esc(stats) : '') + '</em></div></article>';
        }).join('') + '</div></section>';
    }).join('');
}

async function renderCurrent() {
  const tab = state.tab;
  const titles = {home:'Обзор',squad:'Команда',tactics:'Тактика',fixtures:'Календарь',table:'Турнирная таблица','other-tournaments':'Другие турниры',transfers:'Скаутинг','market-transfers':'Трансферы',watchlist:'Список отслеживания',office:'Клуб',awards:'Награды'};
  const title = titles[tab] || 'Soccer Master 27';
  const cacheKey = tab === 'table' ? 'tournaments' : tab;
  const cached = Object.prototype.hasOwnProperty.call(state.tabCache, cacheKey);
  if (!cached) {
    shell(pageHead('КАРЬЕРА', 'Загружаем ' + title.toLowerCase(), 'Получаем данные карьеры…') +
      '<section class="panel"><div class="empty-state"><strong>Загрузка…</strong>Загружаем данные карьеры…</div></section>', title);
  }
  try {
    if (tab === 'home') {
      const data = await loadTabData('home', () => api('/api/dashboard'));
      state.save = data.save;
      const [newsResult, competitionsResult, fixturesResult] = await Promise.allSettled([
        api('/api/news?limit=8'),
        loadTabData('tournaments', () => api('/api/tournaments')),
        loadTabData('fixtures', () => api('/api/fixtures?limit=400'))
      ]);
      data.news = newsResult.status === 'fulfilled' ? newsResult.value : [];
      data.competitions = competitionsResult.status === 'fulfilled'
        ? competitionsResult.value.filter(item => item.is_participant) : [];
      data.fixtures = fixturesResult.status === 'fulfilled' ? fixturesResult.value : [];
      if (competitionsResult.status === 'rejected') toast('Не удалось загрузить список турниров: '+competitionsResult.reason.message,true);
      if (fixturesResult.status === 'rejected') toast('Не удалось загрузить календарь: '+fixturesResult.reason.message,true);
      const earliestUpcoming = data.fixtures.find(item => item.status === 'scheduled') || null;
      const earliestCompetition = earliestUpcoming
        ? data.competitions.find(item => String(item.id) === String(earliestUpcoming.tournament_id))
        : null;
      const selectedCompetition = earliestCompetition
        || data.competitions.find(item => item.tournament_type === 'league')
        || data.competitions[0];
      if (selectedCompetition) {
        data.selectedCompetition = selectedCompetition;
        try {
          data.selectedCompetitionDetail = await loadTabData('overview-tournament:' + selectedCompetition.id, () => api('/api/tournaments/' + encodeURIComponent(selectedCompetition.id)));
        } catch (error) {
          data.selectedCompetitionDetail = null;
          toast('Не удалось загрузить детали турнира: '+error.message,true);
        }
      }
      shell(renderHome(data), 'Обзор');
      document.getElementById('advance-game')?.addEventListener('click', advanceGame);
    } else if (tab === 'squad') {
      const players = await loadTabData('squad', () => api('/api/squad'));
      state.squad = players;
      shell(renderSquad(players), 'Команда');
      document.querySelectorAll('[data-player-details]').forEach(row =>
        row.addEventListener('click', () => showPlayerDetails(row.dataset.playerDetails))
      );
    } else if (tab === 'tactics') {
      const data = await loadTabData('tactics', async () => {
        const [players, tactics] = await Promise.all([
          loadTabData('squad', () => api('/api/squad')),
          api('/api/tactics')
        ]);
        return {players, tactics};
      });
      state.squad = data.players;
      state.tactics = data.tactics;
      ensureTacticState(data.players, data.tactics);
      shell(renderTactics(data.players, data.tactics), 'Тактика');
      setupTacticsInteractions();
    } else if (tab === 'fixtures') {
      let rows;
      if (state.calendarRefreshPending) {
        const [me, freshRows] = await Promise.all([api('/api/me'), api('/api/fixtures?limit=400')]);
        if (me.save) state.save = { ...(state.save || {}), ...me.save };
        rows = freshRows;
        state.tabCache.fixtures = rows;
        state.calendarRefreshPending = false;
      } else {
        rows = await loadTabData('fixtures', () => api('/api/fixtures?limit=400'));
      }
      state.fixtures = rows;
      shell(renderFixtures(rows), 'Календарь');
      document.querySelectorAll('[data-fixture-id]').forEach(button =>
        button.addEventListener('click', () => showMatchDetails(button.dataset.fixtureId))
      );
      setupCalendarInteractions();
    } else if (tab === 'table' || tab === 'other-tournaments') {
      const allRows = await loadTabData('tournaments', () => api('/api/tournaments'));
      const rows = tab === 'table'
        ? allRows.filter(item => item.is_participant)
        : allRows.filter(item => !item.is_participant);
      const selectionKey = tab === 'table' ? 'selectedTournamentId' : 'selectedOtherTournamentId';
      if (rows.length && !rows.some(item => String(item.id) === String(state[selectionKey]))) {
        state[selectionKey] = String(rows[0].id);
      }
      let detail = null;
      let detailError = '';
      if (state[selectionKey]) {
        try {
          detail = await loadTabData(
            'tournament:' + state[selectionKey],
            () => api('/api/tournaments/' + encodeURIComponent(state[selectionKey]))
          );
        } catch (error) {
          detailError = error.message;
        }
      }
      shell(renderTable(rows,detail,detailError,selectionKey),
        tab === 'table' ? 'Турнирная таблица' : 'Другие турниры');
      document.getElementById('tournament-select')?.addEventListener('change',event => {
        state[selectionKey] = event.target.value;
        renderCurrent();
      });
      document.getElementById('cup-stage-select')?.addEventListener('change',event=>{
        state.selectedCupStageByTournament[state[selectionKey]]=Number(event.target.value);
        renderCurrent();
      });
      document.querySelectorAll('[data-fixture-id]').forEach(button =>
        button.addEventListener('click',() => showMatchDetails(button.dataset.fixtureId))
      );
    } else if (tab === 'transfers') {
      if (!state.marketOptions) state.marketOptions = await api('/api/market/options');
      let payload = {items:[],total:0};
      if (state.marketSubmitted) {
        const f=state.marketFilters;
        const params=new URLSearchParams({
          q:f.name||'',nationality:f.nationality||'',club:f.club||'',league:f.league||'',position:f.position||'',
          contract_year:String(f.contractYear||0),free_agents:String(Boolean(f.freeAgents)),
          age_min:String(f.ageMin),age_max:String(f.ageMax),value_min:String(f.valueMin),value_max:String(f.valueMax),
          overall_min:String(f.overallMin),overall_max:String(f.overallMax),
          potential_min:String(f.potentialMin),potential_max:String(f.potentialMax)
        });
        payload=await api('/api/market/players?'+params.toString());
        state.marketResults=payload;
      }
      shell(renderTransfers(payload),'Скаутинг');
      bindMarketPlayerRows();
      setupMarketScouting();
    } else if (tab === 'market-transfers') {
      const payload=await api('/api/market/transfers');
      shell(renderMarketTransfers(payload),'Трансферы');
      bindMarketPlayerRows();
      const careerWindowKeys = Array.from(new Set((payload.items || []).map(item => {
        const date=String(item.proposed_on || item.transferred_at || '').slice(0,10);
        return (date.slice(5,7)==='01'?'winter-':'summer-')+date.slice(0,4);
      }))).sort((a,b)=>{
        const dateFor=key=>key.startsWith('winter-')?key.slice(7)+'-01-01':key.slice(7)+'-06-01';
        return dateFor(b).localeCompare(dateFor(a));
      });
      document.getElementById('career-window-prev')?.addEventListener('click',function(){
        const current=careerWindowKeys.indexOf(state.selectedCareerWindow);
        if(current>=0 && current<careerWindowKeys.length-1){state.selectedCareerWindow=careerWindowKeys[current+1];renderCurrent();}
      });
      document.getElementById('career-window-next')?.addEventListener('click',function(){
        const current=careerWindowKeys.indexOf(state.selectedCareerWindow);
        if(current>0){state.selectedCareerWindow=careerWindowKeys[current-1];renderCurrent();}
      });
      document.querySelectorAll('[data-offer-edit-id]').forEach(button=>button.addEventListener('click',event=>{
        event.preventDefault();
        const offer=(payload.incoming||[]).find(item=>String(item.offer_id)===String(button.dataset.offerEditId));
        if(offer)openIncomingOfferNegotiation(offer);
      }));
      document.querySelectorAll('[data-offer-decision]').forEach(button=>button.addEventListener('click',async event=>{
        event.preventDefault();
        const id=button.dataset.offerId, decision=button.dataset.offerDecision;
        try {
          const result=await api('/api/market/incoming-offers/'+encodeURIComponent(id)+'?decision='+decision,{method:'POST'});
          toast(result.message || (decision==='accept'?'Предложение принято':'Предложение отклонено'));
          await renderCurrent();
        } catch(error){toast(error.message,true);}
      }));
    } else if (tab === 'watchlist') {
      const payload=await api('/api/market/watchlist');
      shell(renderWatchlist(payload),'Список отслеживания');
      bindMarketPlayerRows();
    } else if (tab === 'awards') {
      const payload = await loadTabData('awards', () => api('/api/season/awards'));
      shell(renderAwards(payload.items || []), 'Награды');
    } else if (tab === 'office') {
      const data = await loadTabData('home', () => api('/api/dashboard'));
      state.save = data.save;
      shell(renderOffice(data), 'Клуб');
      document.getElementById('restart-career')?.addEventListener('click', restartCareer);
    }
    if (state.save && !state.preloadStarted) void preloadCareerTabs();
  } catch (err) {
    if (err.message.includes('Сохранение не найдено')) {
      state.save = null; state.cacheEpoch += 1; state.tabCache = {}; await loadClubPage();
    } else {
      toast(err.message, true);
    }
  }
}
async function saveTactics() {
  const starting_xi = state.tacticSlots.filter(Boolean);
  const bench = state.tacticBench.filter(id => !starting_xi.includes(id)).slice(0,9);
  if (starting_xi.length !== 11) { toast('На поле должно быть 11 игроков',true); return; }
  if (bench.length < 5) { toast('В запасе должно быть минимум 5 игроков',true); return; }
  const button=document.getElementById('save-tactics'); if(button){button.disabled=true;button.textContent='Сохраняем…';}
  try {
    const formation=document.getElementById('formation').value;
    const style={...state.tacticSettings,reserve_order:currentReserveIds(),slot_roles:formationSlots(formation).map((slot,index)=>({player_id:starting_xi[index],role:slot.role}))};
    await api('/api/tactics',{method:'PUT',body:JSON.stringify({formation,mentality:'balanced',style,starting_xi,bench})});
    toast('Тактика сохранена'); await renderCurrent();
  } catch(err){toast(err.message,true);if(button){button.disabled=false;button.textContent='Сохранить';}}
}
async function advanceGame() {
  const button = document.getElementById('advance-game'); if(button){button.disabled=true;button.textContent='Симулируем матчи…';}
  try {
    const result = await api('/api/game/advance',{method:'POST',body:'{}'});
    const ownMatch = result.manager_result || (result.results || [])[0];
    if (ownMatch) toast(ownMatch.home + ' ' + ownMatch.home_score + ':' + ownMatch.away_score + ' ' + ownMatch.away);
    else if (result.new_season) toast('Начался новый сезон ' + result.new_season);
    else if (result.awards_published) toast('Вручены ежегодные награды ('+Number(result.awards_count||0)+').');
    else toast('Тур сыгран. Твой клуб в этом туре не играл.');
    invalidateCareerTabs();
    state.tab='home'; await renderCurrent();
  } catch(err){toast(err.message,true);if(button){button.disabled=false;button.textContent='Сыграть тур →';}}
}
async function logout() {
  try { await api('/api/auth/logout',{method:'POST',body:'{}'}); } catch (_) { /* clear local screen anyway */ }
  state.manager=null;state.save=null;state.selectedTournamentId=null;renderAuth('login');
}
async function start() {
  try {
    const me = await api('/api/me'); state.manager=me.manager; state.save=me.save;
    if (!state.save) { state.selectedTournamentId=null; await loadClubPage(); return; }
    state.tab='home'; await renderCurrent();
  } catch (_) { renderAuth('login'); }
}
start();
