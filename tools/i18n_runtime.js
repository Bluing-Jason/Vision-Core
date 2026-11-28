// Embedded in static/i18n.js by build_i18n_runtime.cjs. No framework dependency.
const STORAGE_KEY = 'visioncore.language';
const reverse = new Map(Object.entries(EN).map(([zh,en]) => [en,zh]));
let language = 'zh-HK';
try { if (localStorage.getItem(STORAGE_KEY) === 'en') language = 'en'; } catch (_) {}
const callbacks = new WeakMap();
const dynamicSources = new WeakMap();
const attributeSources = new WeakMap();
const source = value => reverse.get(String(value ?? '')) || String(value ?? '');
// Event content has its own source data. Never run arbitrary descriptions through EN.
const EVENT_TYPES = {
  '闖入':'Intrusion','闯入':'Intrusion','吸煙':'Smoking','吸烟':'Smoking',
  '跌倒':'Fall detected','尾隨警告':'Tailgating alert','尾随警告':'Tailgating alert',
  '異常投喂馬騮':'Unusual monkey feeding','异常投喂马骝':'Unusual monkey feeding',
  '不正當使用梯臺':'Improper ladder/platform use','不正當使用梯台':'Improper ladder/platform use',
  '不正当使用梯台':'Improper ladder/platform use','(未分類)':'Uncategorized'
};
const eventCache = new Map();
const eventTypeCache = new Map();
let eventEndpoint = '', eventTimer = null, eventBusy = false;
const hasHan = value => /[\u3400-\u9fff]/.test(value || '');
const eventKey = e => JSON.stringify([e.id || null,e.event_types || [],e.description || '']);
const htmlEscape = value => String(value ?? '').replace(/[&<>"']/g,c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function eventType(value) { return language === 'en' ? eventTypeCache.get(value) || EVENT_TYPES[value] || value : value; }
function eventText(e, field, fallback = '', allowRetry = true) {
  const data = {id:e.id || null,event_types:e.event_types || [],description:e.description || '',english:e.english || null,minimax:e.minimax || null,field,fallback};
  return `<span class="event-copy" data-event-copy="${htmlEscape(JSON.stringify(data))}"><span class="value"></span><small class="note" style="margin-left:.5em;font-size:11px;color:var(--muted,#8295a8)" hidden></small>${allowRetry ? '<button type="button" data-event-retry hidden style="margin-left:.5em;padding:0;border:0;background:transparent;color:var(--info,#69baff);font:inherit;font-size:11px;text-decoration:underline;cursor:pointer">Retry translation</button>' : ''}</span>`;
}
function eventData(node) { try { return JSON.parse(node.getAttribute('data-event-copy')); } catch (_) { return null; } }
function validEnglish(value, data) {
  return value && Array.isArray(value.event_types) && value.event_types.length === data.event_types.length
    && value.event_types.every(x=>typeof x==='string') && typeof value.description==='string';
}
function rememberEventTypes(data, english) {
  if (!validEnglish(english,data)) return false;
  let changed = false;
  data.event_types.forEach((original,i) => {
    const translated = english.event_types[i];
    if (translated !== original && eventTypeCache.get(original) !== translated) {
      eventTypeCache.set(original,translated); changed = true;
    }
  });
  return changed;
}
function applyEvent(node) {
  const data = eventData(node);
  if (!data) return;
  const cached = eventCache.get(eventKey(data));
  const english = cached?.english || (validEnglish(data.english,data) ? data.english : null);
  const original = data.field === 'types' ? data.event_types.join('、') : data.description;
  let text = original;
  if (language === 'en') text = data.field === 'types'
    ? data.event_types.map((x,i)=> eventType(english?.event_types[i] || x)).join(', ')
    : english?.description || original;
  if (!text) text = t(data.fallback);
  const mm=data.field==='description' && data.minimax?.status==='ready' ? data.minimax : null;
  if(mm)text=(language==='en'?mm.en:mm.zh)||text;
  const value = node.querySelector('.value'), note = node.querySelector('.note');
  if (value && value.textContent !== text) value.textContent = text;
  const status = english?.status || 'pending';
  const needsTranslation = !mm && language === 'en' && hasHan(text) && !!original && status !== 'ready';
  if (note) {
    const machine = !mm && language === 'en' && data.field === 'description' && status === 'ready' && english?.machine === true;
    const unavailable = {
      local_model_missing:'Local translation model is not installed',
      local_runtime_missing:'Local translation runtime is not installed',
      local_install_incomplete:'Local translation setup is incomplete',
      local_model_invalid:'Local translation model needs repair',
      disabled:'Translation is disabled'
    };
    note.hidden = (!needsTranslation && !machine) || !data.id;
    note.textContent = machine ? 'Machine translation'
      : status === 'unavailable' ? unavailable[english?.unavailable_reason] || 'English translation unavailable'
      : status === 'failed' ? 'Translation failed' + (english?.retry_after_seconds > 0 ? ` · Retry in ${Math.ceil(english.retry_after_seconds)}s` : '') : 'Translating…';
  }
  const retry = node.querySelector('[data-event-retry]');
  if (retry) retry.hidden = !needsTranslation || status !== 'failed' || !data.id || !eventEndpoint;
  node.title = language === 'en' && original && text !== original ? 'Original text: ' + original : '';
}
function configureEventTranslations(endpoint) { eventEndpoint = endpoint; scheduleEventTranslations(); }
function refreshEventTranslations(id) {
  if (Number.isSafeInteger(id)) for (const key of eventCache.keys()) {
    if (JSON.parse(key)[0] === id) eventCache.delete(key);
  }
  scheduleEventTranslations();
}
async function retryEventTranslation(node) {
  const data = eventData(node);
  if (!data || !eventEndpoint || language !== 'en' || eventBusy) return;
  const button = node.querySelector('[data-event-retry]');
  if (button) button.disabled = true;
  eventBusy = true;
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),15000);
  try {
    const response = await fetch(eventEndpoint,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({event_ids:[data.id],retry_failed:true}),signal:controller.signal});
    if (!response.ok) throw new Error('translation retry failed');
    const result = await response.json();
    for (const copy of result.events || []) {
      if (copy.id !== data.id || !Array.isArray(copy.event_types) || !validEnglish(copy.english,copy)) continue;
      eventCache.set(eventKey(copy),{english:copy.english,attempts:0,nextAt:0});
      copy.event_types.forEach((x,i)=>{if(copy.english.event_types[i] !== x) eventTypeCache.set(x,copy.english.event_types[i]);});
    }
    apply(document);
  } catch (_) { /* Keep the original text and the explicit retry control. */ }
  finally {
    clearTimeout(timeout);
    eventBusy = false;
    if (button) button.disabled = false;
    scheduleEventTranslations();
  }
}
// Capture before a surrounding event row's click handler, preserving its selection.
document.addEventListener('click', event => {
  const button = event.target.closest?.('[data-event-retry]');
  if (!button) return;
  event.preventDefault(); event.stopPropagation();
  retryEventTranslation(button.closest('[data-event-copy]'));
},true);
function scheduleEventTranslations(delay = 100) {
  if (!eventEndpoint || language !== 'en' || eventBusy) return;
  clearTimeout(eventTimer);
  eventTimer = setTimeout(fetchEventTranslations,delay);
}
async function fetchEventTranslations() {
  eventTimer = null;
  if (!eventEndpoint || language !== 'en' || eventBusy) return;
  const wanted = new Map(), now = Date.now();
  let nextDue = Infinity;
  for (const node of document.querySelectorAll('[data-event-copy]')) {
    if (!node.getClientRects().length) continue;
    const data = eventData(node);
    if (!data || !Number.isSafeInteger(data.id) || data.id <= 0) continue;
    if(data.field==='description' && data.minimax?.status==='ready')continue;
    if (!hasHan(data.description) && !data.event_types.some(x=>hasHan(EVENT_TYPES[x] || x))) continue;
    const key = eventKey(data), cached = eventCache.get(key);
    const english = cached?.localFailure && cached.nextAt <= now ? data.english : cached?.english || data.english;
    if (['ready','original','unavailable','failed'].includes(english?.status)) continue;
    if (cached?.nextAt > now) {
      if (english?.status === 'pending') nextDue = Math.min(nextDue,cached.nextAt);
      continue;
    }
    wanted.set(data.id,data);
    if (wanted.size === 50) break;
  }
  if (!wanted.size) {
    if (Number.isFinite(nextDue)) scheduleEventTranslations(Math.max(100,nextDue-now+100));
    return;
  }
  eventBusy = true;
  let pending = false;
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),15000);
  try {
    const response = await fetch(eventEndpoint,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({event_ids:[...wanted.keys()]}),signal:controller.signal});
    if (!response.ok) throw new Error('translation request failed');
    const result = await response.json();
    if (!Array.isArray(result.events)) throw new Error('invalid translation response');
    const received = new Set();
    for (const data of result.events) {
      if (!wanted.has(data.id) || !Array.isArray(data.event_types) || !validEnglish(data.english,data)) continue;
      received.add(data.id);
      const key = eventKey(data), prev = eventCache.get(key);
      const attempts = (prev?.attempts || 0) + 1;
      eventCache.set(key,{english:data.english,attempts,nextAt:Date.now()+(attempts < 60 ? 2000 : 300000)});
      // Pair only labels belonging to this response; descriptions are never dictionary entries.
      data.event_types.forEach((x,i)=>{if(data.english.event_types[i] !== x) eventTypeCache.set(x,data.english.event_types[i]);});
      if (data.english.status === 'pending') pending = true;
    }
    for (const [id,data] of wanted) if (!received.has(id)) eventCache.set(eventKey(data),{
      english:{event_types:data.event_types.map(x=>EVENT_TYPES[x] || x),description:data.description,status:'failed'},
      nextAt:Date.now()+300000,localFailure:true
    });
    // Update text nodes only: inputs, selected events, media and wall controls stay intact.
    apply(document);
  } catch (_) {
    for (const data of wanted.values()) eventCache.set(eventKey(data),{
      english:{event_types:data.event_types.map(x=>EVENT_TYPES[x] || x),description:data.description,status:'failed'},
      nextAt:Date.now()+300000,localFailure:true
    });
    apply(document);
  } finally {
    clearTimeout(timeout);
    eventBusy = false;
    if (pending) scheduleEventTranslations(2100);
    else scheduleEventTranslations(); // A later batch may still be waiting.
  }
}
function t(key, values = {}) {
  key = source(key);
  let result = key;
  if (language === 'en') {
    if (Object.hasOwn(EN,key)) result = EN[key];
    else if (Object.hasOwn(EN,key.trim())) result = key.replace(key.trim(),EN[key.trim()]);
  }
  return result.replace(/\{([a-zA-Z0-9_]+)\}/g, (all,name) => Object.hasOwn(values,name) ? String(values[name]) : all);
}
const roleKeys = {
  super_admin:'系統管理員（可見所有客戶）', support:'技術支援（可見所有客戶）',
  customer_admin:'客戶管理員', supervisor:'主管', operator:'操作員', viewer:'只可檢視', auditor:'稽核'
};
const statusKeys = {ready:'已就緒',expected:'等待中',missing:'缺失',none:'無',
  triggered:'偵測中',snapshot_ready:'已取得圖片',ended:'已結束',video_ready:'已取得影片',
  completed:'已完成',incomplete:'缺少圖片或影片',pending:'待發送',sending:'發送中',retry:'等待重試',
  sent:'已送出',failed:'失敗',cancelled:'已取消'};
function role(code, fallback) { return t(roleKeys[code] || fallback || code); }
function status(code) { return t(statusKeys[code] || code); }
const errorPatterns = Object.entries(EN).filter(([key]) => /%(?:s|d|r)|\{[^}]+\}/.test(key)).map(([key,value]) => {
  const names = [];
  const pattern = key.split(/(%[sdr]|\{[^}]+\})/).map(part => {
    if (/^(?:%[sdr]|\{[^}]+\})$/.test(part)) { names.push(part); return '(.+?)'; }
    return part.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
  }).join('');
  return {key,value,names,regex:new RegExp('^'+pattern+'$')};
});
function error(value) {
  if (value == null) return '';
  if (typeof value !== 'string') return language === 'en' ? 'Please check the input format.' : '請檢查輸入格式。';
  const key = source(value);
  if (Object.hasOwn(EN,key)) return t(key);
  if (language !== 'en') return value;
  for (const entry of errorPatterns) {
    const m = entry.regex.exec(value);
    if (m) {
      let at = 0;
      return entry.value.replace(/%[sdr]|\{[^}]+\}/g, () => m[++at] ?? '');
    }
  }
  return value;
}
// These nodes contain compiler-marked system labels only, never API business data.
function canonicalUI(text) {
  if (reverse.has(text)) return reverse.get(text);
  if (language !== 'en') return text;
  // Relative ages are the only composed system labels emitted into such nodes.
  for (const key of [' 秒前',' 分鐘前',' 小時前',' 日前']) {
    const en = EN[key];
    if (en && text.endsWith(en)) return text.slice(0,-en.length) + key;
  }
  return text;
}
function translateUI(text) {
  const translated = t(text);
  if (translated !== text) return translated;
  for (const key of [' 秒前',' 分鐘前',' 小時前',' 日前']) {
    if (text.endsWith(key)) return text.slice(0,-key.length) + t(key);
  }
  return error(text);
}
function setText(node, callback) {
  if (!node) return '';
  node.removeAttribute?.('data-i18n');
  node.removeAttribute?.('data-i18n-dynamic');
  dynamicSources.delete(node);
  callbacks.set(node, callback);
  const value = String(callback() ?? '');
  if (node.textContent !== value) node.textContent = value;
  return value;
}
function setHTML(node, html) {
  if (!node) return '';
  callbacks.delete(node);
  dynamicSources.delete(node);
  node.removeAttribute('data-i18n');
  node.removeAttribute('data-i18n-dynamic');
  node.innerHTML = html;
  apply(node);
  return html;
}
function elements(root) {
  return [...(root.nodeType === 1 ? [root] : []), ...root.querySelectorAll('*')];
}
function apply(root = document) {
  const nodes = elements(root);
  let labelsChanged = false;
  // Seed event labels before rendering statistics or bounding boxes, regardless of DOM order.
  for (const node of nodes) if (node.hasAttribute('data-event-copy')) {
    const data = eventData(node);
    if (data) labelsChanged = rememberEventTypes(data,eventCache.get(eventKey(data))?.english || data.english) || labelsChanged;
  }
  for (const node of nodes) {
    if (node.hasAttribute('data-event-copy')) applyEvent(node);
    if (node.hasAttribute('data-event-original-panel')) node.hidden = language !== 'en';
    const callback = callbacks.get(node);
    if (callback) {
      try { const value=String(callback() ?? ''); if(node.textContent!==value) node.textContent=value; } catch (_) {}
    } else if (node.hasAttribute('data-i18n-error')) {
      const value = error(node.getAttribute('data-i18n-error'));
      if (node.textContent !== value) node.textContent = value;
    } else if (node.hasAttribute('data-i18n')) {
      const value = t(node.getAttribute('data-i18n'));
      if (node.textContent !== value) node.textContent = value;
    } else if (node.hasAttribute('data-i18n-dynamic')) {
      if (!dynamicSources.has(node)) dynamicSources.set(node,canonicalUI(node.textContent));
      const value = translateUI(dynamicSources.get(node));
      if (node.textContent !== value) node.textContent = value;
    }
    for (const name of ['placeholder','title','aria-label']) {
      if (node.hasAttribute('data-i18n-'+name+'-dynamic')) {
        if(!attributeSources.has(node)) attributeSources.set(node,{});
        const saved=attributeSources.get(node);
        if(!(name in saved)) saved[name]=canonicalUI(node.getAttribute(name) || '');
        const value=translateUI(saved[name]);
        if(node.getAttribute(name)!==value) node.setAttribute(name,value);
      }
      const key = node.getAttribute('data-i18n-'+name);
      if (key == null) continue;
      const params = {};
      for (let i=0;node.hasAttribute('data-i18n-'+name+'-param-'+i);i++) params[i]=node.getAttribute('data-i18n-'+name+'-param-'+i);
      const value = t(key,params);
      if (node.getAttribute(name) !== value) node.setAttribute(name,value);
    }
    if (node.hasAttribute('data-media-status')) node.title = t(node.getAttribute('data-i18n')) + ': ' + status(node.getAttribute('data-media-status'));
    if (node.matches('[data-language-switch]')) node.value = language;
  }
  if (labelsChanged) for (const node of document.querySelectorAll('[data-event-copy]')) {
    if (eventData(node)?.field === 'types') applyEvent(node);
  }
  scheduleEventTranslations();
}
function setLanguage(value) {
  if (value !== 'en' && value !== 'zh-HK') return;
  language = value;
  try { localStorage.setItem(STORAGE_KEY,language); } catch (_) {}
  document.documentElement.lang = language;
  apply(document);
  window.dispatchEvent(new CustomEvent('visioncore:languagechange',{detail:{language}}));
}
window.VisionI18n = {t,source,error,role,status,setText,setHTML,apply,setLanguage,eventType,eventText,configureEventTranslations,refreshEventTranslations,get language(){return language;}};
document.documentElement.lang = language;
document.addEventListener('change', event => { if(event.target.matches('[data-language-switch]')) setLanguage(event.target.value); });
function start() {
  apply(document);
  const observer = new MutationObserver(records => {
    const roots = new Set();
    for (const record of records) for (const node of record.addedNodes) if(node.nodeType===1) roots.add(node);
    for (const node of roots) if(node.isConnected) apply(node);
  });
  observer.observe(document.body,{subtree:true,childList:true});
}
if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',start,{once:true}); else start();
window.addEventListener('storage', event => {if(event.key===STORAGE_KEY && ['en','zh-HK'].includes(event.newValue)) setLanguage(event.newValue);});
