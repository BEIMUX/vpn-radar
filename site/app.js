'use strict';
const REPOSITORY='BEIMUX/vpn-radar';
const WORKFLOW=`https://github.com/${REPOSITORY}/actions/workflows/check.yml`;
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function safeLink(value){try{const u=new URL(value);return ['https:','http:'].includes(u.protocol)?u.href:'#'}catch{return '#'}}
function date(value){if(!value||!Number.isFinite((typeof value==='number'?value:Date.parse(value))))return '—';return new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}
let latest, tasks=[], selected='', loading=false, rendered='';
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
function sourceDetails(source){return `<p class="detail-copy">检查时间：${esc(date(source.fetched))}<br>维护证据：${esc(source.maintenance?.evidence||'未确认')}<br>${esc(source.maintenance?.reason||source.reason||'')}<br>可解析 ${Number(source.total_nodes||0)} 个，不支持 ${Number(source.unsupported||0)} 个</p>${(source.checks||[]).map((c,i)=>`<p class="check-line">第 ${i+1} 次：${c.parse_ok?'下载和解析通过':'未通过'} · ${esc(date(c.started))}${c.error?`<br>${esc(c.error)}`:''}</p>`).join('')}<p class="detail-copy">节点在线率：未验证<br>节点下载速度：未验证<br>Shadowrocket：${esc(source.shadowrocket||'实际导入未验证')}<br>v2rayN：${esc(source.v2rayn||'实际导入未验证')}</p>${source.reason?`<p class="detail-copy">${esc(source.reason)}</p>`:''}${source.change?`<p class="detail-copy">复查时新增 ${Number(source.change.added||0)} 个，移除 ${Number(source.change.removed||0)} 个节点。</p>`:''}<a href="${esc(safeLink(source.page||source.url))}" target="_blank" rel="noopener noreferrer">来源页面 ↗</a>`}
function render(force=false){
 const sub=latest?.subscription;
 $('copy-subscription').disabled=!sub?.node_count;
 $('subscription-status').textContent=({updated:'已自动生成',retained:'保留上次内容',no_data:'暂无内容'})[sub?.status]||'等待生成';
 $('subscription-status').className='badge '+(sub?.status==='updated'?'pass':'');
 $('subscription-summary').textContent=sub?.node_count?`合并 ${sub.source_count} 个来源 · ${sub.node_count} 个去重节点（上限 ${sub.node_limit}）。上次成功更新：${date(sub.last_successful_update)}。最近尝试：${date(sub.last_attempt)}。${sub.status==='retained'?'本轮未取得新内容，链接仍提供上次结果。':''}`:'自动订阅尚未生成，请查看最近任务状态。';
 window.radarManage?.renderSettings();
 const task=currentTask();const key=[task?.id,task?.finished,task?.status,task?.phase].join(':');if(!force&&key===rendered)return;rendered=key;
 const sources=returned(task);const displayed=(window.radarManage?.overlay(task)||task?.slots||sources).map((s,i)=>({...s,id:s.id||'slot-'+(s.slot||i+1)}));const links=listed(task);$('returned').textContent=`${sources.length}/8`;$('count').textContent=`${sources.length}/8`;$('copy-all').textContent=`复制全部 (${links.length})`;$('copy-all').disabled=!links.length;
 $('inspected').textContent=task?.audit?.length??'—';$('maintenance').textContent=`${task?.settings?.maintenance_days||7} 天`;$('method').textContent=task?.settings?.recheck?'两次检查':'单次检查';$('downloaded').textContent=`订阅下载 ${(Number(task?.bytes||0)/1048576).toFixed(1)} MB`;
 const labels={completed:'已完成',blocked:'未完整完成',cancelled:'已停止',not_run:'等待首次运行'};$('status').textContent=labels[task?.status]||'等待运行';$('status').className='badge '+(task?.status==='completed'?'pass':'');
 $('phase').textContent=task?.phase||'点击“运行新一轮”，在 GitHub 任务页启动首次核对。';$('task-time').textContent=`检查时间：${date(task?.finished||task?.created)}`;
 $('run-log').hidden=!task?.run_url;$('run-log').href=safeLink(task?.run_url||WORKFLOW);$('stale').hidden=!task?.finished||Date.now()-Date.parse(task.finished)<24*60*60*1000;
 $('results').innerHTML=displayed.length?displayed.map((source,i)=>`<article class="source-card"><div class="source-heading"><div><span class="source-index">${'①②③④⑤⑥⑦⑧'[(source.slot||i+1)-1]}</span><h3>${esc(source.name)}</h3></div><span class="badge ${source.status==='content_checked'?'pass':''}">${source.status==='content_checked'?'文件通过 · 未实测':source.status==='draft'?'待保存':'等待核对 / 补位'}${source.mode==='pinned'||source.pinned?' · 固定':''}</span></div><p class="source-url">${esc(source.url||'暂无地址，刷新时自动补位')}</p><p class="source-meta">${esc(source.discovered_via||'公开来源')} · ${Number(source.total_nodes||0)} 个节点 · ${source.mode==='pinned'||source.pinned?'手动固定':source.selection_priority==='backup'?'大订阅后备':source.selection_priority==='preferred'?'小订阅优先':'文件检查'}<br>文件更新：${esc(date(source.maintenance?.updated_at))}</p><div class="source-actions"><button class="button quiet small copy-one" data-index="${i}"${source.url?'':' disabled'}>复制链接</button><a href="${esc(safeLink(source.url))}" target="_blank" rel="noopener noreferrer"${source.url?'':' hidden'}>打开订阅 ↗</a>${window.radarManage?.controls(source)||''}</div><details class="source-details" data-id="${esc(source.id)}"${expanded.has(task.id+':'+source.id)?' open':''}><summary>查看详情</summary>${sourceDetails(source)}</details></article>`).join(''):'<div class="empty"><div class="radar">⌖</div><h3>暂无符合文件筛选条件的订阅</h3><p>首次使用请先运行任务。数量不足时会按实际结果显示。</p></div>';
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
 if(changed||!tasks.length||force){const history=await get(`./data/history.json?t=${Date.now()}`);tasks=Array.isArray(history)?history:[];$('history').innerHTML='<option value="">最近一轮</option>'+tasks.map(t=>`<option value="${esc(t.id)}">${esc(date(t.finished||t.created))} · ${returned(t).length} 条</option>`).join('');if(tasks.some(t=>t.id===selected))$('history').value=selected;else selected=''}
 $('connection').textContent=report.status==='not_run'?'网页已就绪，等待首次运行。':'已读取最近发布的结果和已保存来源。提交核对后请查看任务状态，完成后此页自动更新。';$('connection').className='connection';render(force||changed);
 }catch(error){$('connection').textContent='暂时无法读取最新结果，请稍后刷新或查看 GitHub 任务记录。'+(latest?' 当前保留上次读取的结果。':'');$('connection').className='connection error';if(!latest)render()}finally{loading=false;$('refresh').disabled=false}}
document.addEventListener('DOMContentLoaded',()=>{refresh();setInterval(()=>{if(!document.hidden)refresh()},30000)});
