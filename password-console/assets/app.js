'use strict';
/* VPN Radar · 工作台逻辑（重新设计版）
   与旧版 app.js 完全兼容：所有原有 id、函数名、数据字段保持不变。
   新增的只有三件事：
   1. 顶部状态卡 renderStatusCard()：GitHub 上次成功更新时间（北京时间 + 相对时间）、
      上次尝试、下次预计刷新、节点数、来源数、状态。
   2. 每条来源卡片上加一行“来源更新：…”（没有就写“未知”）。
   3. refresh() 会额外读 ./data/subscription.json（worker 与 Pages 都提供），
      作为更新时间的权威来源；读不到时回退到 latest.json 里的 subscription。 */
const REPOSITORY='BEIMUX/vpn-radar';
/* 来源卡片选项图标（内联 SVG，不用 emoji）：删除/详情/重命名/复制/好用/不好用/替换/打开链接/取消 */
const RADAR_ICONS={
 trash:'<path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/>',
 eye:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
 pencil:'<path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
 copy:'<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
 good:'<path d="M7 22V11"/><path d="M7 11l4.2-7.2A2.4 2.4 0 0 1 13.6 6L13 11h6.6a2 2 0 0 1 2 2.4l-1.1 6.9a2 2 0 0 1-2 1.7H7Z"/>',
 bad:'<path d="M17 2v11"/><path d="M17 13l-4.2 7.2A2.4 2.4 0 0 1 10.4 18L11 13H4.4a2 2 0 0 1-2-2.4l1.1-6.9a2 2 0 0 1 2-1.7H17Z"/>',
 replace:'<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
 open:'<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><path d="M15 3h6v6"/><path d="M10 14 21 3"/>',
 x:'<path d="M18 6 6 18"/><path d="m6 6 12 12"/>'
};
window.radarIcon=name=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${RADAR_ICONS[name]||''}</svg>`;

const WORKFLOW=`https://github.com/${REPOSITORY}/actions/workflows/check.yml`;
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function safeLink(value){try{const u=new URL(value);return ['https:','http:'].includes(u.protocol)?u.href:'#'}catch{return '#'}}
function date(value){if(!value||!Number.isFinite((typeof value==='number'?value:Date.parse(value))))return '—';return new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}
/* 相对时间：刚刚 / X 分钟前 / X 小时前 / X 天前；无效值返回空串。 */
function relTime(value){
  const t=typeof value==='number'?value:Date.parse(value);
  if(!value||!Number.isFinite(t))return '';
  const s=Math.max(0,Math.floor((Date.now()-t)/1000));
  if(s<60)return '刚刚';
  const m=Math.floor(s/60);if(m<60)return m+' 分钟前';
  const h=Math.floor(m/60);if(h<24)return h+' 小时前';
  const d=Math.floor(h/24);if(d<30)return d+' 天前';
  return Math.floor(d/30)+' 个月前';
}
/* 一条来源的文件更新时间：优先用本轮核对的证据 maintenance.updated_at，
   其次用 subscription.json 里的 updated；都没有就是未知。
   注意：fetched / checked_at 是“我们什么时候检查的”，不是“来源文件什么时候更新的”，
   不能拿来冒充更新时间，所以不放进这条链。 */
function sourceUpdatedAt(source){
  return source?.maintenance?.updated_at||source?.updated||null;
}
/* 紧凑日期：12-06 23:50（北京时间），卡片一行里用，完整时间放详情里。 */
function shortDate(value){
  if(!value||!Number.isFinite(Date.parse(value)))return '—';
  return new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
}
function sourceUpdatedText(source){
  const at=sourceUpdatedAt(source);
  if(!at)return '未知';
  return date(at)+' · '+relTime(at);
}
let latest, tasks=[], selected='', loading=false, rendered='', subData=null;
const expanded=new Set();
function toast(value){$('toast').textContent=value;$('toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,4500)}
function returned(task){const seen=new Set();return (task?.results||[]).filter(s=>{if(s.custom||s.status!=='content_checked'||s.format!=='URI / Base64'||(!s.pinned&&s.maintenance?.recent!==true)||safeLink(s.url)==='#'||seen.has(s.url))return false;seen.add(s.url);return true}).slice(0,8)}
async function copyText(value,message='已复制候选订阅；节点尚未实测'){try{if(!navigator.clipboard?.writeText)throw Error();await navigator.clipboard.writeText(value);toast(message)}catch{const d=$('copy-dialog');$('copy-text').value=value;if(!d.open)d.showModal();$('copy-text').focus();$('copy-text').select();$('copy-text').setSelectionRange(0,value.length)}}
$('repository').href=`https://github.com/${REPOSITORY}`;
$('start').href=WORKFLOW;
$('config').href=`https://github.com/${REPOSITORY}/edit/main/config.json`;
$('close-copy').addEventListener('click',()=>$('copy-dialog').close());
$('copy-all').addEventListener('click',()=>{const values=listed(currentTask()).map(s=>s.url);if(values.length)copyText(values.join('\n'))});
$('subscription-url').value=globalThis.RADAR_PASSWORD_MODE?new URL('./subscription.txt',location.href).href:new URL('./sub.txt',location.href).href;
$('copy-subscription').addEventListener('click',()=>copyText($('subscription-url').value,'已复制自动订阅链接'));
$('refresh').addEventListener('click',()=>refresh(true));
$('history').addEventListener('change',()=>{selected=$('history').value;render(true)});
function listed(task){return (window.radarManage?.overlay(task)||task?.slots||returned(task)).filter(s=>s.url&&safeLink(s.url)!=='#')}
function currentTask(){return tasks.find(t=>t.id===selected)||latest}
/* 好用保护优先备注：好用来源与自添来源重合仍保留时，卡片上直接写清
   与哪条自添重合、重合多少个节点、两种口径的重合率各是多少。 */
function overlapPct(value){const n=Math.round(Number(value||0)*1000)/10;return (Number.isInteger(n)?n:n.toFixed(1))+'%'}
function overlapNotesHtml(source){
 const notes=Array.isArray(source?.custom_overlap_notes)?source.custom_overlap_notes:[];
 if(!notes.length)return '';
 const kept=source?.custom?'自添来源保留，不自动删除':'因标记好用保留';
 return notes.map(n=>`<p class="overlap-note">与自添『${esc(n.custom_name||'自添来源')}』${n.same_file?'为同一文件/镜像重复，':''}重合 ${Number(n.overlap_nodes||0)} 个节点（占自添来源 ${overlapPct(n.overlap_ratio_of_custom)}、占本来源 ${overlapPct(n.overlap_ratio_of_source)}），${kept}</p>`).join('');
}
function sourceDetails(source){return `${source.url?`<p class="source-url">${esc(source.url)}</p>`:''}<p class="detail-copy">检查时间：${esc(date(source.fetched))}<br>维护证据：${esc(source.maintenance?.evidence||'未确认')}<br>${esc(source.maintenance?.reason||source.reason||'')}<br>可解析 ${Number(source.total_nodes||0)} 个，不支持 ${Number(source.unsupported||0)} 个</p>${(source.checks||[]).map((c,i)=>`<p class="check-line">第 ${i+1} 次：${c.parse_ok?'下载和解析通过':'未通过'} · ${esc(date(c.started))}${c.error?`<br>${esc(c.error)}`:''}</p>`).join('')}<p class="detail-copy">节点在线率：未验证<br>节点下载速度：未验证<br>Shadowrocket：${esc(source.shadowrocket||'实际导入未验证')}<br>v2rayN：${esc(source.v2rayn||'实际导入未验证')}</p>${source.reason?`<p class="detail-copy">${esc(source.reason)}</p>`:''}${source.change?`<p class="detail-copy">复查时新增 ${Number(source.change.added||0)} 个，移除 ${Number(source.change.removed||0)} 个节点。</p>`:''}<a href="${esc(safeLink(source.page||source.url))}" target="_blank" rel="noopener noreferrer">来源页面 ↗</a>`}
/* 顶部状态卡：数据来自 subscription.json（优先）或 latest.json 的 subscription。
   下次预计 = 上次成功更新 + refresh_hours；超过 2 倍间隔还没更新就标“已过期”。 */
function renderStatusCard(){
  const card=$('status-card');if(!card)return;
  const sub=subData||latest?.subscription;
  if(!sub){
    $('gh-updated').textContent='—';
    $('gh-updated-relative').textContent='尚未生成订阅';
    $('gh-attempt').textContent='上次尝试：—';
    $('gh-next').textContent='下次预计：—';
    $('gh-nodes').textContent='—';
    $('gh-sources').textContent='—';
    $('gh-status').textContent='等待生成';
    $('gh-status').className='badge';
    $('gh-stale').hidden=true;
    return;
  }
  const last=sub.last_successful_update, attempt=sub.last_attempt;
  const hours=Number(sub.refresh_hours||latest?.settings?.refresh_hours||6);
  const enabled=sub.refresh_enabled!==false;
  $('gh-updated').textContent=date(last);
  $('gh-updated-relative').textContent=last?('GitHub 上次成功更新 · '+relTime(last)):'尚未成功更新过';
  $('gh-attempt').textContent='上次尝试：'+date(attempt);
  const next=(last&&enabled)?new Date(Date.parse(last)+hours*3600*1000):null;
  $('gh-next').textContent=enabled
    ?(next?('下次预计：'+date(next)+'（每 '+hours+' 小时自动刷新）'):'下次预计：—')
    :'自动刷新已关闭';
  $('gh-nodes').textContent=(sub.node_count??'—')+'';
  $('gh-sources').textContent=(sub.source_count??'—')+'';
  if($('gh-limit'))$('gh-limit').textContent=(sub.node_limit??1000)+'';
  if($('gh-interval'))$('gh-interval').textContent=enabled?('每 '+hours+' 小时'):'已关闭';
  const stale=!!(last&&Date.now()-Date.parse(last)>hours*2*3600*1000);
  const label={updated:'已更新',retained:'保留上次内容',no_data:'暂无内容'}[sub.status]||'等待生成';
  $('gh-status').textContent=stale?('已过期 · '+label):label;
  $('gh-status').className='badge '+((sub.status==='updated'&&!stale)?'pass':(stale?'warn-badge':''));
  $('gh-stale').hidden=!stale;
}
function render(force=false){
 const sub=subData||latest?.subscription;
 $('copy-subscription').disabled=!sub?.node_count;
 $('subscription-status').textContent=({updated:'已自动生成',retained:'保留上次内容',no_data:'暂无内容'})[sub?.status]||'等待生成';
 $('subscription-status').className='badge '+(sub?.status==='updated'?'pass':'');
 $('subscription-summary').textContent=sub?.node_count?`合并 ${sub.source_count} 个来源 · ${sub.node_count} 个去重节点（上限 ${sub.node_limit}）${sub.mainland_removed?`，已按名称剔除大陆节点 ${sub.mainland_removed} 个（港澳台保留）`:''}。上次成功更新：${date(sub.last_successful_update)}。最近尝试：${date(sub.last_attempt)}。${sub.status==='retained'?'本轮未取得新内容，链接仍提供上次结果。':''}`:'自动订阅尚未生成，请查看最近任务状态。';
 renderStatusCard();
 window.radarManage?.renderSettings();
 const task=currentTask();const key=[task?.id,task?.finished,task?.status,task?.phase].join(':');if(!force&&key===rendered)return;rendered=key;
 const sources=returned(task);const displayed=(window.radarManage?.overlay(task)||task?.slots||sources).map((s,i)=>({...s,id:s.id||'slot-'+(s.slot||i+1)}));const links=listed(task);$('returned').textContent=`${sources.length}/8`;$('count').textContent=`${sources.length}/8`;$('copy-all').textContent=`复制全部 (${links.length})`;$('copy-all').disabled=!links.length;
 $('inspected').textContent=task?.audit?.length??'—';$('maintenance').textContent=`${task?.settings?.maintenance_days||7} 天`;$('method').textContent=task?.settings?.recheck?'两次检查':'单次检查';$('downloaded').textContent=`订阅下载 ${(Number(task?.bytes||0)/1048576).toFixed(1)} MB`;
 const labels={completed:'已完成',blocked:'未完整完成',cancelled:'已停止',not_run:'等待首次运行'};$('status').textContent=labels[task?.status]||'等待运行';$('status').className='badge '+(task?.status==='completed'?'pass':'');
 $('phase').textContent=task?.phase||'点击“运行新一轮”，在 GitHub 任务页启动首次核对。';$('task-time').textContent=`检查时间：${date(task?.finished||task?.created)}`;
 $('run-log').hidden=!task?.run_url;$('run-log').href=safeLink(task?.run_url||WORKFLOW);$('stale').hidden=!task?.finished||Date.now()-Date.parse(task.finished)<24*60*60*1000;
 $('results').innerHTML=displayed.length?displayed.map((source,i)=>{const alert=window.radarManage?.markAlert?.(source);return `<article class="source-card${alert?' good-alert':''}" ${alert?`title="好用来源本轮有问题（未删除）：${esc(alert)}"`:''} data-name="${esc(source.name)}" data-status="${source.status||''}" data-kind="${source.custom?'custom':'auto'}" data-updated="${sourceUpdatedAt(source)?'yes':'no'}"><div class="source-heading"><div><span class="source-index">${'①②③④⑤⑥⑦⑧'[(source.slot||i+1)-1]}</span><h3>${esc(source.name)}</h3></div>${source.url?`<a class="icon-btn open-source" href="${esc(safeLink(source.url))}" target="_blank" rel="noopener noreferrer" title="打开链接" aria-label="打开链接">${window.radarIcon('open')}</a>`:''}</div><p class="source-meta">${Number(source.total_nodes||0)} 个节点${source.mode==='pinned'||source.pinned?' · 手动固定':''} · <span class="upd">◷ 来源更新：${sourceUpdatedAt(source)?esc(shortDate(sourceUpdatedAt(source)))+' · '+relTime(sourceUpdatedAt(source)):'<span class="unknown">未知</span>'}</span></p>${overlapNotesHtml(source)}${source.url?'':'<p class="source-url">暂无地址，刷新时自动补位</p>'}<div class="source-actions"><button class="button quiet small icon-btn copy-one" data-index="${i}" title="复制链接" aria-label="复制链接"${source.url?'':' disabled'}>${window.radarIcon('copy')}</button>${window.radarManage?.controls(source)||''}</div><details class="source-details" data-id="${esc(source.id)}"${expanded.has(task.id+':'+source.id)?' open':''}><summary title="查看详情" aria-label="查看详情">${window.radarIcon('eye')}</summary>${sourceDetails(source)}</details></article>`}).join(''):'<div class="empty"><div class="radar">⌖</div><h3>暂无符合文件筛选条件的订阅</h3><p>首次使用请先运行任务。数量不足时会按实际结果显示。</p></div>';
 document.querySelectorAll('.copy-one').forEach(button=>button.addEventListener('click',()=>copyText(displayed[Number(button.dataset.index)].url)));
 document.querySelectorAll('.source-details').forEach(detail=>detail.addEventListener('toggle',()=>{if(!detail.isConnected)return;const id=task.id+':'+detail.dataset.id;if(detail.open)expanded.add(id);else expanded.delete(id)}));
 window.radarManage?.bind();
 const chosen=new Set(sources.map(s=>s.id));const audit=(task?.audit||[]).filter(s=>!chosen.has(s.id));
 $('audit-list').innerHTML=audit.length?audit.map(s=>`<div class="audit-row"><strong>${esc(s.name)}</strong><p>${esc(s.reason||s.maintenance?.reason||s.status)}</p><details><summary>检查明细</summary>${sourceDetails(s)}</details></div>`).join(''):'<p class="detail-copy">本轮没有其他检查记录。</p>';
 const platforms=task?.discovery?.platforms;$('coverage').textContent=platforms?Object.entries(platforms).map(([name,value])=>`${name}：${value.succeeded}/${value.attempted} 组查询成功，检查 ${value.projects} 个项目`).join('；'):'搜索 GitHub 多语言和 GitLab 的公开项目。实际覆盖范围取决于接口访问情况。';
 $('dedup').textContent=task?.dedup_scope||'旧云端及本地私人历史未迁移，完整历史去重仍有缺口。';
}
async function get(path){const r=await fetch(path,{cache:'no-store'});if(!r.ok)throw Error(`HTTP ${r.status}`);return r.json()}
async function refresh(force=false){if(loading)return;loading=true;$('refresh').disabled=true;try{
 await window.radarManage?.sync();window.radarManage?.renderSettings();
 const report=await get(`./data/latest.json?t=${Date.now()}`);if(report.schema_version!==1||!Array.isArray(report.results))throw Error('报告格式不符');
 const changed=latest?.id!==report.id;latest=report;
 /* 订阅元数据优先读 subscription.json（GitHub Pages 与密码工作台都会代理它）；
    读不到就用 latest.json 里自带的 subscription，不影响主流程。 */
 try{const meta=await get(`./data/subscription.json?t=${Date.now()}`);if(meta&&meta.schema_version===1)subData=meta;}catch(e){/* 保留上次的 subData / latest.subscription */}
 if(!subData&&latest?.subscription)subData=latest.subscription;
 /* 同步回 latest.subscription，让 manage.js 里现成的
    latest?.subscription?.node_count / last_request 判断也能用到。 */
 if(subData&&latest&&!latest.subscription)latest.subscription=subData;
 if(changed||!tasks.length||force){const history=await get(`./data/history.json?t=${Date.now()}`);tasks=Array.isArray(history)?history:[];$('history').innerHTML='<option value="">最近一轮</option>'+tasks.map(t=>`<option value="${esc(t.id)}">${esc(date(t.finished||t.created))} · ${returned(t).length} 条</option>`).join('');if(tasks.some(t=>t.id===selected))$('history').value=selected;else selected=''}
 $('connection').textContent=report.status==='not_run'?'网页已就绪，等待首次运行。':'已读取最近发布的结果和已保存来源。提交核对后请查看任务状态，完成后此页自动更新。';$('connection').className='connection';render(force||changed);
 }catch(error){$('connection').textContent='暂时无法读取最新结果，请稍后刷新或查看 GitHub 任务记录。'+(latest?' 当前保留上次读取的结果。':'');$('connection').className='connection error';if(!latest)render()}finally{loading=false;$('refresh').disabled=false}}
document.addEventListener('DOMContentLoaded',()=>{refresh();setInterval(()=>{if(!document.hidden)refresh()},30000)});

/* ===== 第二版新增：分区导航高亮 + 来源搜索筛选 + 回到顶部（只做加法） ===== */
function initConsoleNav(){
  var links=Array.prototype.slice.call(document.querySelectorAll('.nav-link'));
  var views=Array.prototype.slice.call(document.querySelectorAll('.view'));
  if(!('IntersectionObserver' in window)||!links.length||!views.length)return;
  var spy=new IntersectionObserver(function(entries){
    entries.forEach(function(e){
      if(!e.isIntersecting)return;
      var id='#'+e.target.id;
      links.forEach(function(a){ if(a.getAttribute('href')===id)a.setAttribute('aria-current','true'); else a.removeAttribute('aria-current'); });
    });
  },{rootMargin:'-120px 0px -55% 0px'});
  views.forEach(function(v){spy.observe(v)});
}
function applySourceFilter(){
  var qEl=document.getElementById('source-search'),
      kindEl=document.getElementById('filter-kind'),
      statusEl=document.getElementById('filter-status'),
      countEl=document.getElementById('filter-count'),
      emptyEl=document.getElementById('filter-empty');
  if(!qEl||!kindEl||!statusEl)return;
  var q=qEl.value.trim().toLowerCase(),
      kind=kindEl.value, status=statusEl.value;
  var cards=Array.prototype.slice.call(document.querySelectorAll('#results .source-card, #custom-sources .source-card'));
  var shown=0;
  cards.forEach(function(card){
    var text=(card.textContent||'').toLowerCase(),
        inCustom=!!card.closest('#custom-sources'),
        isCustom=inCustom||card.getAttribute('data-kind')==='custom',
        okQ=!q||text.indexOf(q)!==-1,
        okKind=kind==='all'||(kind==='custom'?isCustom:!isCustom),
        okStatus=true;
    if(status==='ok')okStatus=text.indexOf('文件通过')!==-1;
    else if(status==='waiting')okStatus=text.indexOf('等待核对')!==-1||text.indexOf('待保存')!==-1;
    else if(status==='unknown')okStatus=text.indexOf('未知')!==-1;
    var show=okQ&&okKind&&okStatus;
    card.hidden=!show;
    if(show)shown++;
  });
  if(countEl)countEl.textContent=cards.length?('显示 '+shown+' / '+cards.length+' 条来源'):'';
  if(emptyEl)emptyEl.hidden=!(cards.length&&shown===0);
}
function initSourceFilter(){
  var qEl=document.getElementById('source-search');
  if(!qEl)return;
  ['input','change'].forEach(function(ev){
    qEl.addEventListener(ev,applySourceFilter);
    var k=document.getElementById('filter-kind'); if(k)k.addEventListener('change',applySourceFilter);
    var s=document.getElementById('filter-status'); if(s)s.addEventListener('change',applySourceFilter);
  });
  ['results','custom-sources'].forEach(function(id){
    var el=document.getElementById(id);
    if(el&&'MutationObserver' in window)new MutationObserver(function(){applySourceFilter()}).observe(el,{childList:true,subtree:true});
  });
  applySourceFilter();
}
function initToTop(){
  var btn=document.getElementById('to-top');
  if(!btn)return;
  var reduce=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  btn.hidden=false;
  btn.addEventListener('click',function(){window.scrollTo({top:0,behavior:reduce?'auto':'smooth'})});
}

/* ===== 第三版新增：分区折叠（只做加法） ===== */
function initSectionFold(){
  document.querySelectorAll('.view').forEach(function(sec){
    var toggle=sec.querySelector('.section-toggle');
    if(!toggle)return;
    toggle.addEventListener('click',function(){
      var collapsed=sec.classList.toggle('collapsed');
      toggle.setAttribute('aria-expanded',String(!collapsed));
    });
  });
  /* 点导航跳到已折叠的分区时，先把它展开，否则只会落到折叠按钮上。 */
  document.querySelectorAll('.nav-link').forEach(function(a){
    a.addEventListener('click',function(){
      var target=document.querySelector(a.getAttribute('href'));
      if(target&&target.classList.contains('collapsed')){
        target.classList.remove('collapsed');
        var t=target.querySelector('.section-toggle');
        if(t)t.setAttribute('aria-expanded','true');
      }
    });
  });
}
document.addEventListener('DOMContentLoaded',function(){initConsoleNav();initSourceFilter();initToTop();initSectionFold();});
