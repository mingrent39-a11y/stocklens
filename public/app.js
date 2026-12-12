const byId = id => document.getElementById(id);
const API_BASE = (window.STOCKLENS_API_BASE || '').replace(/\/$/, '');
const api = path => API_BASE + path;
let authEnabled = true;
let currentQuote;
let screening;
const format = value => value.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
const last = values => values[values.length-1];
let days = 5;
let latestRequest = 0;
function draw(){
  if (!currentQuote) return;
  const values = currentQuote.closes.slice(-days);
  const max=Math.max(...values),min=Math.min(...values),pad=(max-min)*0.16 || max*0.01;
  byId('high').textContent=format(max);byId('low').textContent=format(min);
  byId('ceiling').textContent=format(max+pad);byId('middle').textContent=format((max+min)/2);byId('floor').textContent=format(min-pad);
  byId('firstDay').textContent = currentQuote.history?.slice(-days)[0]?.date || '近 '+values.length+' 个模拟交易日';
  byId('endDay').textContent = currentQuote.trade_date || '模拟交易日';
  const canvas=byId('chart'),w=canvas.clientWidth,h=canvas.clientHeight;
  canvas.setAttribute('aria-label',currentQuote.symbol+' 近 '+values.length+' 个交易日收盘走势，从 '+format(values[0])+' 到 '+format(last(values)));
  if(!w||!h)return;
  const dpr=window.devicePixelRatio||1;canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
  const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
  ctx.strokeStyle='#3c4548';ctx.setLineDash([3,5]);
  for(const y of [1,h/2,h-1]){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke()}
  ctx.setLineDash([]);
  const points = values.length === 1 ? [[w/2, h/2]] : values.map((v,i)=>[
    4+(w-10)*i/(values.length-1), h*(max+pad-v)/(max-min+2*pad)
  ]);
  ctx.beginPath();points.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));
  ctx.lineJoin='round';ctx.lineWidth=2.5;ctx.strokeStyle='#d4fa82';ctx.stroke();
  const [x,y]=last(points);ctx.lineTo(x,h);ctx.lineTo(points[0][0],h);ctx.closePath();
  const fade=ctx.createLinearGradient(0,0,0,h);fade.addColorStop(0,'rgba(195,237,121,.20)');fade.addColorStop(1,'rgba(195,237,121,0)');ctx.fillStyle=fade;ctx.fill();
  ctx.beginPath();ctx.arc(x,y,4,0,2*Math.PI);ctx.fillStyle='#d4fa82';ctx.fill();
}
function markActive(code){for(const btn of byId('list').children)btn.setAttribute('aria-pressed',String(btn.dataset.code===code))}
function renderQuote(stock){
  currentQuote = stock;
  const code = stock.symbol, current = stock.close, prev = stock.closes.at(-2);
  const simulated = stock.kind === 'demo';
  const labels = {demo:'模拟行情', local:'本地 JSON', cached:'回退快照', source:'联网行情'};
  const qualityLabels = {source_checked:'已核对', unverified:'待核对', manual_test:'手改测试'};
  const fallbackLabels = {source_unavailable:'来源暂不可用', source_older_than_snapshot:'来源记录早于本地快照'};
  byId('quoteType').textContent = [labels[stock.status], qualityLabels[stock.data_quality]].filter(Boolean).join(' · ');
  const link = byId('source');
  link.hidden = simulated || !stock.source || stock.data_quality === 'manual_test';
  const dateLabel = simulated ? '课程演示数据' : '交易日期 '+stock.trade_date;
  const meta = [dateLabel, fallbackLabels[stock.fallback_reason]].filter(Boolean).join(' · ');
  byId('quoteDate').textContent = meta + (link.hidden ? '' : ' · ');
  if (!link.hidden) {
    link.href = stock.source.url;
    link.textContent = stock.source.name+(stock.asset_type === 'index' ? '（核对收盘点位）' : '（核对收盘价）');
  }
  const announcements = byId('quoteAnnouncements');
  announcements.hidden = !/^\d{6}$/.test(code) || stock.asset_type !== 'stock';
  announcements.href = '#announcements?q=' + encodeURIComponent(code);
  byId('empty').hidden=true;byId('quote').hidden=false;
  const prevLabel = prev === undefined ? '—' : format(prev);
  for(const [id,value] of Object.entries({symbol:code,company:stock.name,venue:stock.venue,currency:stock.unit,price:format(current),prev:prevLabel}))byId(id).textContent=value;
  const change = byId('change');
  change.textContent = '—';
  change.style.color = 'var(--muted)';
  if (prev !== undefined) {
    const delta = current - prev;
    const sign = delta >= 0 ? '+' : '−';
    change.textContent = sign+format(Math.abs(delta))+' ('+sign+Math.abs(delta/prev*100).toFixed(2)+'%)';
    change.style.color = delta >= 0 ? 'var(--lime)' : '#ffb69e';
  }
  const caption=document.createElement('span');caption.textContent='较前收盘';change.append(caption);
  markActive(code);draw();byId('announce').textContent=stock.name+' '+format(current)+' '+stock.unit+'，'+byId('quoteType').textContent;
}
function showState(title,detail){byId('quote').hidden=true;byId('empty').hidden=false;byId('stateTitle').textContent=title;byId('stateText').textContent=detail;markActive(null);byId('announce').textContent=title+' '+detail}
function clearError(){byId('error').hidden=true;byId('code').removeAttribute('aria-invalid')}
async function query(raw){
  const request = ++latestRequest;
  clearError();
  const code = raw.trim().toUpperCase();
  byId('code').value = code;
  if (!code) {
    byId('error').hidden = false;
    byId('code').setAttribute('aria-invalid','true');
    byId('code').focus();
    showState('等待查询','请输入股票或指数代码。');
    return;
  }
  showState('正在查询…',code);
  try {
    const response = await fetch(api('/api/stocks/'+encodeURIComponent(code)), {credentials:'include'});
    const payload = await response.json();
    if (request !== latestRequest) return;
    if (!response.ok) {
      const titles = {400:'代码格式错误', 404:'未找到该标的', 503:'行情暂不可用'};
      if (response.status === 400) byId('code').setAttribute('aria-invalid', 'true');
      showState(titles[response.status] || '查询失败',payload.error);
      return;
    }
    renderQuote(payload);
  } catch {
    if (request === latestRequest) showState('连接后端失败','请确认后端服务已启动，再重新查询。');
  }
}
function addStock(code, stock){
  const btn=document.createElement('button');btn.className='item';btn.dataset.code=code;
  btn.innerHTML='<span><strong></strong><small></small></span><span class="amount"><b></b><small></small></span>';
  btn.querySelector('strong').textContent=code;btn.querySelector('small').textContent=stock.name;
  const label = stock.asset_type === 'index' ? '指数收盘' : '历史收盘';
  btn.querySelector('b').textContent = stock.kind === 'demo' ? '模拟' : label;
  btn.lastElementChild.querySelector('small').textContent = stock.unit;
  btn.onclick=()=>query(code);byId('list').append(btn);
}
const pageTitles = { market: 'K 线看板', desk: '股票行情台', ai: 'AI 选股', announcements: '场外信息' };
function view(page){
  for(const key of Object.keys(pageTitles)){
    byId(key).hidden=key!==page;
    byId(key+'Tab').setAttribute('aria-pressed',String(key===page));
  }
  document.title = pageTitles[page] + ' · Stocklens';
  if (page === 'desk') draw();
  if (page === 'market') openMarket();
}
function readRoute() {
  const [route, params] = location.hash.slice(1).split('?');
  view(Object.hasOwn(pageTitles, route) ? route : 'market');
  const keyword = new URLSearchParams(params).get('q');
  if (route === 'announcements' && keyword) void loadAnnouncements(keyword);
}
for (const key of Object.keys(pageTitles)) {
  byId(key + 'Tab').addEventListener('click', () => { location.hash = key; });
}
window.addEventListener('hashchange', readRoute);
byId('search').onsubmit=e=>{e.preventDefault();query(byId('code').value)};byId('code').oninput=clearError;
const periods=document.querySelectorAll('[data-days]');for(const btn of periods)btn.onclick=()=>{days=Number(btn.dataset.days);for(const b of periods)b.setAttribute('aria-pressed',String(b===btn));draw()};
window.addEventListener('resize',draw);

const announcementForm = byId('announcementForm');
const announcementQuery = byId('announcementQuery');
let announcementRequest;
const announcementModes = {
  live: '本次联网抓取',
  cache: '近期抓取缓存',
  stale: '来源暂不可用 · 上次抓取',
  snapshot: '来源暂不可用 · 已核对的历史快照',
};
const announcementTextSources = {
  pdf_first_page: 'PDF 首页',
  snapshot_excerpt: 'PDF 原文摘录',
  search_excerpt: '公告检索摘要',
  title: '公告标题',
};
const announcementTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short',
});

function showAnnouncement(item, selected) {
  for (const button of byId('announcementList').children) {
    button.setAttribute('aria-pressed', String(button === selected));
  }
  byId('announcementMeta').textContent = [
    item.code, item.company, item.published_date, announcementTextSources[item.text_source],
  ].filter(Boolean).join(' · ');
  byId('announcementTitle').textContent = item.title;
  byId('announcementLink').href = item.source_url;
  byId('announcementRawTitle').textContent = item.raw.announcementTitle;
  byId('announcementCleanTitle').textContent = item.title;
  for (const [id, value] of [
    ['announcementRawText', item.raw_text], ['announcementCleanText', item.text],
  ]) {
    const field = byId(id);
    field.textContent = value;
    field.hidden = !value;
  }
  byId('announcementRawFields').textContent = JSON.stringify(item.raw, null, 2);
}

function renderAnnouncements(result) {
  const list = byId('announcementList');
  list.replaceChildren();
  for (const item of result.items) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'announcement-item';
    const title = document.createElement('span');
    title.textContent = item.title;
    const meta = document.createElement('small');
    meta.textContent = [item.company, item.code, item.published_date].filter(Boolean).join(' · ');
    button.append(title, meta);
    button.addEventListener('click', () => showAnnouncement(item, button));
    list.append(button);
  }
  const { received, duplicates, discarded, limited } = result.stats;
  byId('announcementCount').textContent = result.items.length + ' 条公告';
  byId('announcementProcessing').textContent = [
    '采集 ' + received, '去重 ' + duplicates,
    discarded && '筛除 ' + discarded, limited && '另有 ' + limited + ' 条未展示',
  ].filter(Boolean).join(' · ');
  byId('announcementSource').textContent = [
    result.source, announcementModes[result.mode], announcementTime.format(new Date(result.collected_at)),
  ].join(' · ');
  showAnnouncement(result.items[0], list.firstElementChild);
  byId('announcementResults').hidden = false;
  byId('announcementStatus').hidden = true;
}

async function loadAnnouncements(keyword) {
  announcementRequest?.abort();
  const controller = new AbortController();
  announcementRequest = controller;
  announcementQuery.value = keyword;
  const status = byId('announcementStatus');
  byId('announcementResults').hidden = true;
  status.hidden = false;
  status.dataset.kind = '';
  status.textContent = '正在向巨潮资讯查询公告…';
  try {
    const response = await fetch(api('/api/announcements?' + new URLSearchParams({q: keyword})), {
      signal: controller.signal,
    });
    const result = await response.json();
    if (controller.signal.aborted) return;
    if (!response.ok) {
      status.dataset.kind = 'error';
      status.textContent = result.error || '公告查询失败，请稍后再试。';
    } else if (!result.items.length) {
      status.textContent = '近半年没有匹配的 A 股公告，请试试其他代码或关键词。';
    } else {
      renderAnnouncements(result);
    }
  } catch {
    if (controller.signal.aborted) return;
    status.dataset.kind = 'error';
    status.textContent = '无法读取公告，请确认服务已启动后重试。';
  }
}

announcementForm.addEventListener('submit', event => {
  event.preventDefault();
  const keyword = announcementQuery.value.trim();
  if (!keyword) {
    announcementQuery.focus();
    return;
  }
  const route = '#announcements?' + new URLSearchParams({q: keyword});
  if (location.hash === route) void loadAnnouncements(keyword);
  else location.hash = route;
});

const screenForm = byId('screenForm');
const accountDialog = byId('accountDialog');
const accountForm = byId('accountForm');
let currentUser = null;
let accountVersion = 0;
let accountReady = false;
let screenPending = false;
let authMode = 'login';
const modelStates = {
  generated: '模型已生成解读',
  not_configured: '模型未配置，当前结果来自规则筛选。',
  unavailable: '模型解读暂不可用，筛选结果仍可查看。',
  not_needed: '没有候选可供模型解读。',
};

function screenState(title, detail) {
  byId('aiStateTitle').textContent = title;
  byId('aiStateDetail').textContent = detail;
  byId('aiState').hidden = false;
  byId('aiAnswer').hidden = true;
  byId('aiStatus').textContent = title+' '+detail;
}

function candidateCard(candidate, insight) {
  const card = byId('aiCandidate').content.firstElementChild.cloneNode(true);
  const field = key => card.querySelector('[data-field="'+key+'"]');
  field('symbol').textContent = candidate.symbol+' · '+screening.markets[candidate.market];
  field('name').textContent = candidate.name;
  const modes = {source:'联网行情', local:'本地快照', cached:'回退快照'};
  field('period').textContent = candidate.from_date+' 至 '+candidate.trade_date+' · '+modes[candidate.quote_status];
  for (const metric of candidate.metrics) {
    const box = document.createElement('div');
    const label = document.createElement('small');
    label.textContent = metric.label;
    const value = document.createElement('strong');
    value.textContent = format(metric.value_pct)+'%';
    box.append(label, value);
    field('metrics').append(box);
  }
  field('reason').textContent = candidate.reason;
  if (insight) {
    field('insight').textContent = '模型解读 · '+insight;
    field('insight').hidden = false;
  }
  field('risk').textContent = candidate.risk;
  field('source').textContent = candidate.source.name+'（核对日线）';
  field('source').href = candidate.source.url;
  field('quote').onclick = () => { location.hash = 'desk'; query(candidate.symbol); };
  return card;
}

function renderScreen(result) {
  const strategy = screening.strategies[result.strategy];
  const total = result.candidates.length;
  byId('resultTag').textContent = strategy.name+' · '+total+' 只';
  byId('aiScope').textContent = screening.markets[result.market]+' · 已评估 '+result.evaluated+' / '+result.universe
    +' 只 · 符合条件 '+result.matched+' 只 · 每只使用 '+result.window+' 条收盘价';
  const modelStatus = result.ai.provider ? result.ai.provider+' 已生成解读' : modelStates[result.ai.status];
  byId('aiModelStatus').textContent = modelStatus;
  const savedAt = new Date(result.saved_at).toLocaleString('zh-CN');
  const savedLabel = !authEnabled ? '公开演示 · 即时计算'
    : (result.cached ? '复用已保存结果' : '本次结果已保存');
  byId('aiSavedAt').textContent = savedLabel+' · '+savedAt;
  byId('aiRule').textContent = strategy.rule;
  byId('aiBasis').hidden = false;
  if (!total) {
    const detail = result.evaluated ? '当前样本中没有股票满足策略条件。'
      : '所选市场暂无具备足够已核对日线数据的股票。';
    screenState('没有符合条件的候选', detail);
    return;
  }
  byId('aiAnswer').replaceChildren(...result.candidates.map(candidate =>
    candidateCard(candidate, result.ai.insights[candidate.symbol])
  ));
  byId('aiAnswer').hidden = false;
  byId('aiState').hidden = true;
  byId('aiStatus').textContent = '已生成 '+total+' 只候选。'+modelStatus;
}

function syncScreenControls() {
  const locked = !screening || screenPending || (authEnabled && !currentUser);
  screenForm.querySelector('fieldset').disabled = locked;
  const generate = byId('generateScreen');
  generate.disabled = locked;
  generate.hidden = !screening || (authEnabled && !currentUser);
  byId('screenSignIn').hidden = !screening || !accountReady || !authEnabled || Boolean(currentUser);
}

async function loadSavedScreen(version) {
  try {
    const response = await fetch(api('/api/screen/latest'), {credentials:'include'});
    if (version !== accountVersion) return;
    if (response.status === 401) {
      setAccount(null);
      return;
    }
    const payload = await response.json();
    if (version !== accountVersion) return;
    if (!response.ok) {
      screenState('无法读取保存结果', payload.error);
    } else if (payload.result) {
      const {strategy, market} = payload.result;
      screenForm.elements.strategy.value = strategy;
      screenForm.elements.market.value = market;
      renderScreen(payload.result);
    } else {
      screenState('还没有选股结果', '选择市场和策略后，点击「生成候选」。');
    }
  } catch {
    if (version === accountVersion) screenState('无法读取保存结果', '请重试。');
  } finally {
    if (version === accountVersion) {
      screenPending = false;
      syncScreenControls();
    }
  }
}

function setAccount(user) {
  currentUser = user;
  const version = ++accountVersion;
  accountReady = true;
  screenPending = Boolean(user && screening);
  byId('openAuth').hidden = Boolean(user) || !authEnabled;
  byId('signOut').hidden = !user;
  byId('accountName').hidden = !user;
  byId('accountName').textContent = user?.username || '';
  byId('resultTag').textContent = '';
  byId('aiBasis').hidden = true;
  byId('screenPanel').setAttribute('aria-busy', 'false');
  byId('aiAnswer').replaceChildren();
  syncScreenControls();
  if (screenPending) {
    screenState('正在读取保存结果…', '');
    void loadSavedScreen(version);
  } else if (screening && authEnabled) {
    screenState('请先登录', '登录后生成候选，或查看上次保存的解读。');
  } else if (screening) {
    screenState('选择策略开始', '选择市场与策略后，点击「生成候选」。');
  }
}

function changeAuthMode(mode) {
  authMode = mode;
  const register = mode === 'register';
  const label = register ? '注册' : '登录';
  byId('accountTitle').textContent = label;
  byId('accountSubmit').textContent = label;
  byId('switchAuth').textContent = register ? '返回登录' : '注册账号';
  const password = accountForm.elements.password;
  password.autocomplete = register ? 'new-password' : 'current-password';
  password.minLength = register ? 12 : 1;
  byId('accountError').hidden = true;
}

function openAccount() {
  if (accountDialog.open) return;
  accountForm.reset();
  changeAuthMode('login');
  accountDialog.showModal();
}

function postJSON(path, payload) {
  return fetch(api(path), {
    method: 'POST',
    credentials: 'include',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
}

byId('openAuth').onclick = openAccount;
byId('screenSignIn').onclick = openAccount;
byId('closeAuth').onclick = () => accountDialog.close();
byId('switchAuth').onclick = () => changeAuthMode(authMode === 'login' ? 'register' : 'login');
accountForm.onsubmit = async event => {
  event.preventDefault();
  const button = byId('accountSubmit');
  const error = byId('accountError');
  if (button.disabled) return;
  button.disabled = byId('switchAuth').disabled = true;
  error.hidden = true;
  try {
    const {username, password} = accountForm.elements;
    const response = await postJSON('/api/auth/'+authMode, {username: username.value, password: password.value});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    accountForm.reset();
    accountDialog.close();
    setAccount(result.user);
  } catch (failure) {
    error.textContent = failure.message || '账户服务暂不可用。';
    error.hidden = false;
  } finally {
    button.disabled = byId('switchAuth').disabled = false;
  }
};

byId('signOut').onclick = async () => {
  const button = byId('signOut');
  button.disabled = true;
  try {
    const response = await postJSON('/api/auth/logout', {});
    if (!response.ok) throw new Error();
    setAccount(null);
  } catch {
    byId('accountName').textContent = '退出失败，请重试';
  } finally {
    button.disabled = false;
  }
};

screenForm.onsubmit = async event => {
  event.preventDefault();
  if (!screening || screenPending || (authEnabled && !currentUser)) return;
  const version = accountVersion;
  const {strategy, market} = screenForm.elements;
  const selection = {strategy: strategy.value, market: market.value};
  screenPending = true;
  syncScreenControls();
  byId('screenPanel').setAttribute('aria-busy', 'true');
  byId('aiBasis').hidden = true;
  byId('resultTag').textContent = screening.strategies[selection.strategy].name;
  screenState('正在获取候选…', screening.markets[selection.market]);
  try {
    const response = await postJSON('/api/screen', selection);
    const result = await response.json();
    if (version !== accountVersion) return;
    if (response.status === 401) {
      setAccount(null);
      openAccount();
      return;
    }
    if (!response.ok) {
      screenState('筛选失败', result.error || '请重新尝试。');
      return;
    }
    renderScreen(result);
  } catch {
    if (version === accountVersion) screenState('筛选失败', '请确认后端服务已启动，再重试。');
  } finally {
    if (version === accountVersion) {
      byId('screenPanel').setAttribute('aria-busy', 'false');
      screenPending = false;
      syncScreenControls();
    }
  }
};

function initScreen(config) {
  if (!config) {
    byId('aiMode').textContent = '等待选股配置';
    screenState('选股功能尚未加载', '请重启本地服务后刷新页面。');
    return;
  }
  screening = config;
  for (const [key, label] of Object.entries(config.markets)) {
    byId('screenMarket').add(new Option(label, key));
  }
  const choices = byId('strategyChoices');
  for (const [key, item] of Object.entries(config.strategies)) {
    const choice = document.createElement('label');
    choice.className = 'choice';
    choice.innerHTML = '<input type="radio" name="strategy"><span><strong></strong><small></small></span>';
    const input = choice.querySelector('input');
    input.value = key;
    input.checked = !choices.children.length;
    choice.querySelector('strong').textContent = item.name;
    choice.querySelector('small').textContent = item.description;
    choices.append(choice);
  }
  byId('aiMode').textContent = !authEnabled ? '公开演示 · 免登录'
    : (config.model_configured ? '模型已配置' : '模型未配置');
  syncScreenControls();
}

async function restoreAccount() {
  if (!authEnabled) {
    setAccount(null);
    return;
  }
  const version = accountVersion;
  try {
    const response = await fetch(api('/api/auth/me'), {credentials:'include'});
    if (version !== accountVersion) return;
    if (response.status === 404) {
      if (screening) screenState('当前后端版本过旧', '请刷新页面后重试。');
      return;
    }
    if (!response.ok) throw new Error();
    const result = await response.json();
    if (version === accountVersion) setAccount(result.user);
  } catch {
    if (version === accountVersion && screening) {
      screenState('账户服务暂不可用', '请稍后刷新页面重试。');
    }
  }
}

async function initialize(){
  readRoute();
  try {
    const response = await fetch(api('/api/catalog'));
    if (!response.ok) throw new Error();
    const catalog = await response.json();
    authEnabled = catalog.auth_enabled !== false;
    const entries = Object.entries(catalog.stocks);
    entries.forEach(([code, stock]) => addStock(code, stock));
    byId('stockCount').textContent = entries.length+' 项';
    initScreen(catalog.screening);
    void restoreAccount();
    if (!latestRequest) await query(catalog.defaultCode);
  } catch {
    const message = '无法连接后端服务，请稍后重试。';
    showState('无法读取后端数据',message);
    byId('aiMode').textContent = '行情服务不可用';
    screenState('无法读取后端数据', message);
  }
}
initialize();
