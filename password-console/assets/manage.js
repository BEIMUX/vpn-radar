'use strict';
(()=>{
 const PASSWORD_MODE=globalThis.RADAR_PASSWORD_MODE===true;
 const API=PASSWORD_MODE?'/api/config':`https://api.github.com/repos/${REPOSITORY}/contents/config.json`;
 const circles='①②③④⑤⑥⑦⑧';
 let token='',baseConfig,baseSha='',draft,liveConfig,liveSha='',runState,editingSlot=0,renamingSource=null,saving=false,queueing=false,afterUnlock=null,attempt=0,savedDraft=true,titleEdited=false,manualCustomDeletions=[];
 const clone=value=>JSON.parse(JSON.stringify(value));
 const message=value=>$('manage-status').textContent=value;
 function slots(){return draft?.slots||[]}
 function effectiveConfig(){return draft||liveConfig}
 function automaticLimit(config){return config.automatic_source_max_nodes??200}
 function applyFields(config){$('max-nodes').value=config.max_nodes||1000;if($('automatic-source-max-nodes'))$('automatic-source-max-nodes').value=automaticLimit(config);$('refresh-hours').value=config.refresh_hours||6;$('refresh-enabled').checked=config.refresh_enabled!==false;if($('subscription-title')&&!titleEdited)$('subscription-title').value=config.subscription_title||'星河订阅'}
 async function loadDraft(){
  const file=await api('GET');baseConfig=decode(file.content);baseSha=file.sha;savedDraft=true;draft=clone(baseConfig);draft.slots=initialSlots(draft);draft.excluded_sources=draft.excluded_sources||[];draft.custom_sources=draft.custom_sources||[];draft.source_marks=draft.source_marks||[];
  if(PASSWORD_MODE){liveConfig=clone(baseConfig);liveSha=baseSha}applyFields(baseConfig);selected='';$('history').value='';render(true);
 }
 async function withManagement(action){
  if(saving||selected)return;
  if(draft){
   if(PASSWORD_MODE){try{const file=await api('GET');if(file.sha!==baseSha){if(!savedDraft){message('保存失败：设置已被其他页面修改，请刷新页面后重试。');return}baseConfig=decode(file.content);baseSha=file.sha;draft=clone(baseConfig);draft.slots=initialSlots(draft);applyFields(draft)}}catch(error){message(error.message);return}}
   return action();
  }
  if(PASSWORD_MODE){try{await loadDraft()}catch(error){message(error.message);return}return action()}
  afterUnlock=action;$('manage-connect').click();
 }
 async function sync(){
  if(!PASSWORD_MODE)return;
  const response=await fetch('/api/state',{cache:'no-store'}),value=await response.json();
  if(!response.ok)throw Error(value.error||'暂时无法读取已保存来源');
  liveConfig=value.config;liveSha=value.sha;runState=value.run;
  if(draft&&savedDraft&&!saving&&baseSha!==liveSha){baseConfig=clone(liveConfig);baseSha=liveSha;draft=clone(liveConfig);draft.slots=initialSlots(draft);applyFields(draft)}
 }
 function renderQueue(){
  if(!PASSWORD_MODE||!$('queue-status'))return;
  const requested=Number(liveConfig?.refresh_request||0),handled=Number(latest?.subscription?.last_request||0),run=runState;
  const relevant=run&&run.request>=requested,active=relevant&&['checking','publishing'].includes(run.phase),pending=requested>handled;
  let title='暂无待处理任务',detail='“提交新一轮核对”会请求后台重新检查订阅；“查看最新结果”只读取结果，不运行任务。';
  if(active){title=run.phase==='checking'?'正在核对订阅':'正在发布结果';detail='后台已经开始，完成后此页自动显示新结果。'}
  else if(relevant&&['failed','cancelled'].includes(run.phase)){title=run.phase==='failed'?'最近任务失败':'最近任务已取消';detail='尚未生成新结果，可以重新提交，或查看任务记录。'}
  else if(pending&&relevant&&run.phase==='completed'){title='核对完成，正在读取新结果';detail='后台已发布，请稍候或点击“查看最新结果”。'}
  else if(pending){const delayed=Date.now()-requested>15*60000;title=delayed?'等待后台（已延迟）':'已提交，等待后台';detail=`提交时间：${date(requested)}。后台计划每 5 分钟查看一次请求；GitHub 可能延迟，当前还未开始。无需重复点击。`}
  else if(handled){title='最近一轮已完成';detail='“提交新一轮核对”重新检查订阅；“查看最新结果”只读取已发布结果。'}
  $('queue-status').textContent=title;$('queue-detail').textContent=detail;$('start').disabled=queueing||saving||active;$('start').textContent=queueing?'正在提交…':active?'核对进行中…':'新一轮核对';
  $('queue-log').href=safeLink(relevant?run.run_url:WORKFLOW);
 }
 function validateUrl(value){const u=new URL(value);if(!['http:','https:'].includes(u.protocol)||u.username||u.password||!['','80','443'].includes(u.port)||value.length>4096||/[\u0000-\u001f\u007f]/.test(value))throw Error('请填写公开 HTTP(S) 订阅地址，端口限 80/443');return value}
 function encode(value){const bytes=new TextEncoder().encode(JSON.stringify(value,null,2)+'\n');let s='';for(const b of bytes)s+=String.fromCharCode(b);return btoa(s)}
 function decode(value){return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(value.replace(/\s/g,'')),c=>c.charCodeAt(0))))}
 async function api(method,body){
  const response=await fetch(API+(method==='GET'?'?ref=main':''),{method,cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',headers:{Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28',...(!PASSWORD_MODE?{Authorization:`Bearer ${token}`}:{ }),...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
  if(PASSWORD_MODE&&!response.ok){const value=await response.json().catch(()=>({}));const error=Error(value.error||'登录已过期，请重新进入工作台');error.status=response.status;throw error}
  if(!response.ok)throw Error(response.status===401?'GitHub 凭证无效或已过期':response.status===403?'GitHub 拒绝访问，请检查此仓库 Contents 读写权限或接口限流':response.status===409?'设置已被修改，请重新连接后再保存':`GitHub 请求失败（${response.status}）`);
  return response.json();
 }
 function initialSlots(config){return Array.from({length:8},(_,i)=>({...config.slots?.[i]||{mode:'auto',url:'',name:''}}))}
 function overlay(task){
  if(!task?.slots)return null;
  const config=effectiveConfig();if(!config||selected)return task.slots;
  return task.slots.map((source,i)=>{
   const spec=config.slots?.[i]||{mode:'auto'};
   if(spec.mode==='pinned')return {...(source.url===spec.url?source:{slot:i+1,status:savedDraft?'pending':'draft',checks:[],reason:'替换后的地址尚未完成本轮核对'}),mode:'pinned',url:spec.url,name:spec.name||`订阅${circles[i]}`};
   if((config.excluded_sources||[]).some(e=>e.url.replace(/\/$/,'')===source.url?.replace(/\/$/,'')))return {slot:i+1,mode:'auto',name:`订阅${circles[i]}`,url:'',status:savedDraft?'pending':'draft',checks:[],reason:'删除后下次核对自动寻找新来源补位'};
   return {...source,mode:'auto'};
  });
 }
 function currentSource(number){return (overlay(latest)||latest?.slots||[]).find(s=>s.slot===number)||{slot:number,url:'',name:''}}
 function exclude(source){
  if(!source.url)return;
  draft.excluded_sources=draft.excluded_sources||[];
  if(!draft.excluded_sources.some(e=>e.url===source.url))draft.excluded_sources.push({url:source.url,repo:source.repo||''});
 }
 function setPinned(number,value,name){
  const url=validateUrl(value.trim());
  if((overlay(latest)||[]).some(s=>s.slot!==number&&s.url===url))throw Error('其他槽位已使用此地址，请避免重复');
  savedDraft=false;const previous=currentSource(number);if(previous.url!==url)exclude(previous);
  draft.slots[number-1]={mode:'pinned',url,name:name.trim().slice(0,100)||`手动订阅${circles[number-1]}`};
 }
 function urlKey(value){const u=new URL(value);u.hash='';u.pathname=u.pathname.replace(/\/+$/,'')||'/';return u.href}
 function fileKey(value){
  const u=new URL(value),parts=u.pathname.split('/').filter(Boolean).map(part=>{try{return decodeURIComponent(part)}catch{return part}});
  if(u.hostname==='raw.githubusercontent.com'&&parts.length>=4){const tail=parts.slice(2),rest=tail[0]==='refs'&&tail[1]==='heads'?tail.slice(2):tail;if(rest.length>=2)return ['github',parts[0]+'/'+parts[1],rest[0],rest.slice(1).join('/')].join('|').toLowerCase()}
  if(u.hostname==='github.com'&&parts.length>=5&&parts[2]==='raw')return ['github',parts[0]+'/'+parts[1],parts[3],parts.slice(4).join('/')].join('|').toLowerCase();
  if(u.hostname==='gitlab.com'){const i=parts.indexOf('-');if(i>=2&&parts[i+1]==='raw'&&parts.length>i+3)return ['gitlab',parts.slice(0,i).join('/'),parts[i+2],parts.slice(i+3).join('/')].join('|').toLowerCase()}
  if(['cdn.jsdelivr.net','fastly.jsdelivr.net','testingcf.jsdelivr.net'].includes(u.hostname)&&parts.length>=4&&parts[0]==='gh'){const at=parts[2].lastIndexOf('@');if(at>0&&at<parts[2].length-1)return ['github',parts[1]+'/'+parts[2].slice(0,at),parts[2].slice(at+1),parts.slice(3).join('/')].join('|').toLowerCase()}
  return '';
 }
 function identityKeys(value){const keys=new Set(['url:'+urlKey(value)]),file=fileKey(value);if(file)keys.add('file:'+file);return keys}
 function automaticKeys(){const keys=new Set();for(const source of (overlay(latest)||latest?.slots||[]))if(source.url&&source.mode!=='pinned')for(const key of identityKeys(source.url))keys.add(key);return keys}
 function sourceMarks(){return effectiveConfig()?.source_marks||[]}
 function markFor(source){if(!source?.url)return null;const keys=identityKeys(source.url);return sourceMarks().find(m=>[...identityKeys(m.url)].some(k=>keys.has(k)))?.mark||null}
 const ALERT_STATUSES=new Set(['check_failed','maintenance_filtered','source_too_large']);
 function markAlert(source){
  // A good-marked (protected) source that failed this round is not deleted;
  // its link turns red until it recovers. Unmarked failures never turn red.
  if(!source?.url||markFor(source)!=='good')return null;
  const keys=identityKeys(source.url);
  const records=[...(latest?.audit||[]),...(latest?.results||[])];
  const hit=records.find(r=>r.url&&[...identityKeys(r.url)].some(k=>keys.has(k))&&ALERT_STATUSES.has(r.status));
  return hit?(hit.reason||hit.maintenance?.reason||hit.status):null;
 }
 function setMark(source,mark){
  const keys=identityKeys(source.url);
  draft.source_marks=(draft.source_marks||[]).filter(m=>![...identityKeys(m.url)].some(k=>keys.has(k)));
  if(mark)draft.source_marks.push({url:source.url,name:(source.name||'').slice(0,100),repo:source.repo||'',mark});
  savedDraft=false;
 }
 function renderMarks(){
  const box=$('source-marks');if(!box)return;
  const marks=sourceMarks(),disabled=saving||!!selected||(!draft&&!PASSWORD_MODE);
  box.innerHTML=marks.length?marks.map((m,i)=>{const alert=m.mark==='good'?markAlert(m):null;return `<div class="mark-row"><span class="badge ${m.mark==='good'?'pass':''}">${m.mark==='good'?'好用 · 受保护':'不好用 · 已排除'}</span><a class="mark-name${alert?' mark-alert':''}" href="${esc(m.url)}" target="_blank" rel="noopener noreferrer"${alert?` title="好用来源本轮有问题（未删除）：${esc(alert)}"`:''}>${esc(m.name||m.url)}</a><button class="button quiet small icon-btn unmark-source" data-index="${i}" title="取消标记" aria-label="取消标记"${disabled?' disabled':''}>${window.radarIcon('x')}</button></div>`}).join(''):'<p class="detail-copy">还没有标记。自动来源卡片上可标记“好用”或“不好用”：好用的受保护、不被自动替换；不好用的不再进入候选池。</p>';
  document.querySelectorAll('.unmark-source').forEach(button=>button.onclick=()=>{const target=sourceMarks()[Number(button.dataset.index)];if(!target)return;withManagement(async()=>{setMark(target,null);message('已取消标记，正在保存。');render(true);if(PASSWORD_MODE)await saveChanges()})});
 }
 function pruneDraftDuplicates(){
  // Existing custom sources are never deleted automatically, not even when
  // they duplicate an automatic or another custom source. Only the user
  // clicking the delete button on a custom card may remove one.
  return 0;
 }
 function circle(n){return String.fromCodePoint(n<=20?0x2460+n-1:n<=35?0x3251+n-21:0x32b1+n-36)}
 function customList(){
  const published=latest?.custom_sources||[];
  const config=effectiveConfig();if(!config)return published;
  return (config.custom_sources||[]).map(spec=>({...published.find(s=>s.slot===spec.slot&&s.url===spec.url)||{checks:[],status:savedDraft?'pending':'draft'},...spec,custom:true}));
 }
 function renderCustom(){
  $('custom-cleanup-summary').textContent='自添来源不会被自动删除：拉取失败或与自动来源重复时都会保留，只有你手动点“删除来源”才会移除。';
  const values=customList();$('add-source-submit').disabled=(!draft&&!PASSWORD_MODE)||saving||!!selected;$('copy-custom-all').disabled=!values.length;
  if($('custom-queue-count'))$('custom-queue-count').textContent=values.length;
  const disabled=saving||!!selected||(!draft&&!PASSWORD_MODE);
  $('custom-sources').innerHTML=values.length?values.map(s=>`<article class="source-card custom-card${s.status==='check_failed'?' good-alert':''}"${s.status==='check_failed'?` title="自添来源本轮有问题（未删除）：${esc(s.reason||'拉取或解析失败')}"`:''}><div class="source-heading"><h3>${circle(s.slot)} ${esc(s.name)}</h3><a class="icon-btn open-source" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer" title="打开链接" aria-label="打开链接">${window.radarIcon('open')}</a></div><p class="source-url">${esc(s.url)}</p><p class="source-meta">自添来源 · 可解析 ${Number(s.total_nodes||0)} 个节点</p>${typeof overlapNotesHtml==='function'?overlapNotesHtml(s):''}<p class="source-updated"><span class="clock">◷</span>${(typeof sourceUpdatedAt==='function'&&sourceUpdatedAt(s))?('来源更新：'+esc(sourceUpdatedText(s))):'来源更新：<span class="unknown">未知</span>'}</p><div class="source-actions"><button class="button quiet small icon-btn delete-custom" data-slot="${s.slot}" title="删除来源" aria-label="删除来源"${disabled?' disabled':''}>${window.radarIcon('trash')}</button><button class="button quiet small icon-btn details-custom" data-slot="${s.slot}" type="button" title="查看详情" aria-label="查看详情" aria-expanded="${expanded.has('custom:'+s.slot)}">${window.radarIcon('eye')}</button><button class="button quiet small icon-btn rename-custom" data-slot="${s.slot}" title="重命名" aria-label="重命名"${disabled?' disabled':''}>${window.radarIcon('pencil')}</button><button class="button quiet small icon-btn copy-custom" data-slot="${s.slot}" title="复制来源" aria-label="复制来源">${window.radarIcon('copy')}</button></div><div class="custom-details source-details" data-slot="${s.slot}"${expanded.has('custom:'+s.slot)?' open':''}${expanded.has('custom:'+s.slot)?'':' hidden'}>${sourceDetails(s)}</div></article>`).join(''):'<p class="detail-copy">尚未添加独立来源。自动 8 条之外的自添来源会列在这里。</p>';
  document.querySelectorAll('.copy-custom').forEach(button=>button.onclick=()=>copyText(values.find(s=>s.slot===Number(button.dataset.slot)).url));
  document.querySelectorAll('.delete-custom').forEach(button=>button.onclick=()=>{const number=Number(button.dataset.slot),target=values.find(s=>s.slot===number);withManagement(async()=>{if(!draft.custom_sources.some(s=>s.slot===number&&s.url===target.url)){message('该来源已发生变化，请刷新后重试。');return}exclude(target);manualCustomDeletions.push({slot:number,url:target.url});draft.custom_sources=draft.custom_sources.filter(s=>s.slot!==number||s.url!==target.url);savedDraft=false;message(`已移除独立来源 ${circle(number)}，不自动补位。`);render(true);if(PASSWORD_MODE)await saveChanges()})});
  document.querySelectorAll('.rename-custom').forEach(button=>button.onclick=()=>{const source=values.find(s=>s.slot===Number(button.dataset.slot));withManagement(()=>{renamingSource={slot:source.slot,url:source.url};$('rename-source-name').value=source.name||'';$('rename-source-error').textContent='';$('rename-source-dialog').showModal()})});
  document.querySelectorAll('.details-custom').forEach(button=>button.onclick=()=>{const key='custom:'+button.dataset.slot;const panel=button.closest('.custom-card')?.querySelector('.custom-details');if(!panel)return;const willOpen=panel.hidden;panel.hidden=!willOpen;if(willOpen){panel.setAttribute('open','');expanded.add(key)}else{panel.removeAttribute('open');expanded.delete(key)}button.setAttribute('aria-expanded',String(willOpen))});
 }
 function controls(source){if(!source.slot)return '';const disabled=saving||selected||(!draft&&!PASSWORD_MODE)?' disabled':'';const mark=source.mode==='pinned'||source.pinned?null:markFor(source);const markButtons=source.url&&source.mode!=='pinned'&&!source.pinned?`<button class="button quiet small icon-btn mark-good${mark==='good'?' mark-active':''}" data-slot="${source.slot}" title="${mark==='good'?'已标记好用（再点取消）':'标记好用'}" aria-label="${mark==='good'?'已标记好用，再点取消':'标记好用'}" aria-pressed="${mark==='good'}"${disabled}>${window.radarIcon('good')}</button><button class="button quiet small icon-btn mark-bad${mark==='bad'?' mark-active':''}" data-slot="${source.slot}" title="${mark==='bad'?'已标记不好用（再点取消）':'标记不好用'}" aria-label="${mark==='bad'?'已标记不好用，再点取消':'标记不好用'}" aria-pressed="${mark==='bad'}"${disabled}>${window.radarIcon('bad')}</button>`:'';return markButtons+`<button class="button quiet small icon-btn replace-slot" data-slot="${source.slot}" title="替换" aria-label="替换"${disabled}>${window.radarIcon('replace')}</button><button class="button quiet small icon-btn delete-slot" data-slot="${source.slot}" title="删除并补位" aria-label="删除并补位"${disabled}>${window.radarIcon('trash')}</button>`}
 function bind(){
  document.querySelectorAll('.mark-good,.mark-bad').forEach(button=>button.onclick=()=>{const n=Number(button.dataset.slot),target=currentSource(n),wanted=button.classList.contains('mark-good')?'good':'bad';withManagement(async()=>{
   if(!target.url||(currentSource(n).url||'')!==target.url){message('该槽位已发生变化，请刷新后重新操作。');return}
   const next=markFor(target)===wanted?null:wanted;setMark(target,next);
   message(next==='good'?'已标记好用：该来源受保护，不会被自动替换，正在保存。':next==='bad'?'已标记不好用：该来源不再进入候选池，正在保存。':'已取消标记，正在保存。');
   render(true);if(PASSWORD_MODE)await saveChanges();
  })});
  document.querySelectorAll('.delete-slot').forEach(button=>button.onclick=()=>{const n=Number(button.dataset.slot),target=currentSource(n);withManagement(async()=>{
   if((currentSource(n).url||'')!==(target.url||'')){message('该槽位已发生变化，请刷新后重新操作。');return}savedDraft=false;exclude(target);draft.slots[n-1]={mode:'auto',url:'',name:''};message(`已移除 ${circles[n-1]}，正在保存并提交自动补位。`);render(true);if(PASSWORD_MODE){if(await saveChanges())toast(`已删除 ${circles[n-1]} 并提交自动补位`)}
  })});
  document.querySelectorAll('.replace-slot').forEach(button=>button.onclick=()=>{
   const n=Number(button.dataset.slot);withManagement(()=>{editingSlot=n;const source=currentSource(editingSlot);
   $('replace-title').textContent=`替换订阅 ${circles[editingSlot-1]}`;$('replace-url').value=source.url||'';$('replace-name').value=source.name||'';$('replace-error').textContent='';$('replace-dialog').showModal()});
  });
 }
 function renderSettings(){
  const settings=latest?.settings||{};const hours=settings.refresh_hours||6;
  const actual=liveConfig||settings;
  $('schedule-summary').textContent=(actual.refresh_enabled===false?'自动刷新已关闭。':`已保存的自动核对间隔：${actual.refresh_hours||hours} 小时。`)+ '后台计划每 5 分钟检查是否到期，GitHub 可能延迟。';
  $('manage-form').hidden=!draft;if($('manage-connect'))$('manage-connect').hidden=!!draft;if($('history-edit-hint'))$('history-edit-hint').hidden=!selected;renderCustom();renderMarks();renderQueue();
  if($('subscription-title')){
   if(!titleEdited)$('subscription-title').value=actual.subscription_title||'星河订阅';
   const title=actual.subscription_title||'星河订阅',url=$('subscription-url').value,encoded=btoa(Array.from(new TextEncoder().encode(url),b=>String.fromCharCode(b)).join(''));
   $('subscription-title-summary').textContent=`当前保存的订阅标题：${title}`;
   $('import-shadowrocket').href='sub://'+encoded+'#'+encodeURIComponent(title);$('copy-named-subscription').disabled=!latest?.subscription?.node_count;
   $('save-subscription-title').disabled=saving||!!selected;
  }
 }
 if($('manage-connect'))$('manage-connect').onclick=()=>{$('auth-error').textContent='';$('auth-dialog').showModal()};
 if($('auth-cancel'))$('auth-cancel').onclick=()=>{afterUnlock=null;$('github-token').value='';$('auth-dialog').close()};
 if($('auth-dialog'))$('auth-dialog').addEventListener('close',()=>{afterUnlock=null;$('github-token').value='';if(!draft){attempt++;token=''}});
 if($('auth-form'))$('auth-form').onsubmit=async event=>{
  event.preventDefault();const currentAttempt=++attempt,pendingDraft=draft&&!savedDraft?clone(draft):null,pendingFields={hours:$('refresh-hours').value,maximum:$('max-nodes').value,automatic:$('automatic-source-max-nodes')?.value,enabled:$('refresh-enabled').checked};$('auth-submit').disabled=true;token=$('github-token').value.trim();$('github-token').value='';
  try{
   const file=await api('GET');if(currentAttempt!==attempt)return;if(pendingDraft&&baseSha!==file.sha)throw Error('设置已被其他页面修改，请先撤销未保存修改再重新连接。');baseConfig=decode(file.content);baseSha=file.sha;savedDraft=!pendingDraft;draft=pendingDraft||clone(baseConfig);draft.slots=initialSlots(draft);draft.excluded_sources=draft.excluded_sources||[];draft.custom_sources=draft.custom_sources||[];draft.source_marks=draft.source_marks||[];
   if(PASSWORD_MODE){liveConfig=clone(baseConfig);liveSha=baseSha}applyFields(baseConfig);if(pendingDraft){$('refresh-hours').value=pendingFields.hours;$('max-nodes').value=pendingFields.maximum;if($('automatic-source-max-nodes')&&pendingFields.automatic!==undefined)$('automatic-source-max-nodes').value=pendingFields.automatic;$('refresh-enabled').checked=pendingFields.enabled}selected='';$('history').value='';const action=afterUnlock;afterUnlock=null;$('auth-dialog').close();message('管理已连接。修改后点击“保存设置并排队核对”；凭证仅保留在当前标签页内存。');render(true);
   if(action)await action();
  }catch(error){if(currentAttempt===attempt){token='';$('auth-error').textContent=error.message}}finally{$('auth-submit').disabled=false}
 };
 $('replace-cancel').onclick=()=>$('replace-dialog').close();
 $('replace-form').onsubmit=async event=>{
  event.preventDefault();if(!draft||saving)return;
  try{setPinned(editingSlot,$('replace-url').value,$('replace-name').value);$('replace-dialog').close();message(`已替换 ${circles[editingSlot-1]}。`);render(true);if(PASSWORD_MODE)await withManagement(saveChanges);
  }catch(error){$('replace-error').textContent=error.message}
 };
 $('copy-custom-all').onclick=()=>copyText(customList().map(s=>s.url).join('\n'));
 $('paste-custom-sources').onclick=async()=>{
  try{if(!navigator.clipboard?.readText)throw Error();const text=await navigator.clipboard.readText();
   if(text.length>200000){$('paste-custom-help').textContent='剪贴板内容过长，请只粘贴订阅地址。';return}
   $('add-source-url').value=text;$('add-source-url').focus();$('paste-custom-help').textContent='已粘贴剪贴板内容，检查后点击“添加并保存来源”。';
  }catch{$('add-source-url').focus();$('paste-custom-help').textContent='浏览器不允许直接读取剪贴板。请长按输入框 → 粘贴，同样支持批量添加。'}
 };
 async function addBatch(){
  if(!draft||saving||selected)return;
  try{
   if($('add-source-url').value.length>200000)throw Error('内容过长，请只粘贴订阅地址');
   const automatic=automaticKeys();let pruned=pruneDraftDuplicates(),autoDuplicate=0,goodDuplicate=0,existing=0,invalid=0,full=0,added=0;
   const list=draft.custom_sources||[],seen=new Set(list.flatMap(s=>[...identityKeys(s.url)])),baseName=$('add-source-name').value.trim();
   const lines=$('add-source-url').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
   for(const line of lines){
    const matches=[...line.matchAll(/https?:\/\/[^\s<>"']+/gi)];
    if(!matches.length){invalid++;continue}
    for(const match of matches){
     let url;try{url=validateUrl(match[0])}catch{invalid++;continue}
     const keys=identityKeys(url);if([...keys].some(key=>seen.has(key))){existing++;continue}
     const number=Array.from({length:42},(_,i)=>i+9).find(n=>!list.some(s=>s.slot===n));if(!number){full++;continue}
     const label=matches.length===1?line.slice(0,match.index).trim().replace(/[：:]+$/,''):'';
     list.push({slot:number,url,name:(label||baseName||( `我的来源${circle(number)}`)).slice(0,100)});for(const key of keys)seen.add(key);added++;if([...keys].some(key=>automatic.has(key))){const match=(overlay(latest)||latest?.slots||[]).find(src=>src.url&&[...identityKeys(src.url)].some(key=>keys.has(key)));if(match&&markFor(match)==='good')goodDuplicate++;else autoDuplicate++}
    }
   }
   draft.custom_sources=list;if(added||pruned)savedDraft=false;
   const result=`已添加 ${added} 条${autoDuplicate?`；其中 ${autoDuplicate} 条与当前自动来源重复，已按自添优先保存，下一轮将去掉自动那条并换源补位`:''}${goodDuplicate?`；其中 ${goodDuplicate} 条与已标记好用的自动来源重复，好用保护优先，下一轮该自动来源仍保留，卡片上会备注重合情况`:''}，已添加过跳过 ${existing} 条，无效 ${invalid} 条${full?`，容量不足 ${full} 条`:''}。`;
   $('add-source-error').textContent=result;message(result+(PASSWORD_MODE?' 正在保存…':' 点击“保存设置并排队核对”后生效。'));
   if(!invalid&&!full){$('add-source-url').value='';$('add-source-name').value=''}render(true);
   if(PASSWORD_MODE&&(added||pruned)){const ok=await saveChanges();$('add-source-error').textContent=result+(ok?' 已保存并提交核对；下方可查看来源队列。':' 保存失败，来源仍为待保存，请查看管理提示后重试。')}
  }catch(error){$('add-source-error').textContent=error.message}
 }
 $('add-source-form').onsubmit=event=>{event.preventDefault();if(saving||selected)return;withManagement(addBatch)};
 $('manage-reset').onclick=()=>{if(saving)return;savedDraft=true;draft=clone(baseConfig);draft.slots=initialSlots(baseConfig);$('max-nodes').value=baseConfig.max_nodes||1000;if($('automatic-source-max-nodes'))$('automatic-source-max-nodes').value=automaticLimit(baseConfig);$('refresh-hours').value=baseConfig.refresh_hours||6;$('refresh-enabled').checked=baseConfig.refresh_enabled!==false;message('已撤销未保存的修改。');render(true)};
 if($('manage-disconnect'))$('manage-disconnect').onclick=()=>{if(saving)return;token='';draft=null;baseConfig=null;baseSha='';message('已退出管理；当前标签页中的 GitHub 凭证已清除。');render(true)};
 async function saveChanges(){
  if(!draft||saving)return;const hours=Number($('refresh-hours').value),maximum=Number($('max-nodes').value),automaticMaximum=Number($('automatic-source-max-nodes')?.value??200);
  if(!Number.isInteger(hours)||hours<1||hours>168){message('刷新间隔须为 1–168 小时的整数。');return}
  if(!Number.isInteger(maximum)||maximum<1||maximum>5000){message('节点总数上限须为 1–5000 的整数。');return}
  if(!Number.isInteger(automaticMaximum)||automaticMaximum<10||automaticMaximum>2000){message('自动来源单条节点上限须为 10–2000 的整数。');return}
  if((draft.excluded_sources||[]).length>1000){message('删除记录已达上限，请先整理 config.json 中的排除清单。');return}
  saving=true;$('manage-save').disabled=true;document.querySelectorAll('.replace-slot,.delete-slot').forEach(b=>b.disabled=true);
  try{
   const current=await api('GET');if(current.sha!==baseSha)throw Error('设置已被其他页面修改。请刷新页面后重试，避免覆盖新设置。');
   const removedDuplicates=pruneDraftDuplicates();const update=clone(draft);update.max_nodes=maximum;update.automatic_source_max_nodes=automaticMaximum;delete update.preferred_source_max_nodes;update.refresh_hours=hours;update.refresh_enabled=$('refresh-enabled').checked;if($('subscription-title'))update.subscription_title=$('subscription-title').value.trim()||'星河订阅';
   const result=await api('PUT',{message:'Update managed subscription slots and refresh settings',branch:'main',sha:baseSha,content:encode(update),...(PASSWORD_MODE?{manual_custom_deletions:manualCustomDeletions}:{})});manualCustomDeletions=[];
   savedDraft=true;titleEdited=false;baseSha=result.content.sha;baseConfig=clone(result.config||update);draft=clone(baseConfig);if(PASSWORD_MODE){liveConfig=clone(baseConfig);liveSha=baseSha}message((PASSWORD_MODE?'已保存到工作台并提交核对，请查看顶部任务状态。':'已保存到 GitHub，后台正在排队刷新。')+'完成后此页自动显示新结果，客户端订阅地址不变。');return true;
  }catch(error){message('保存失败：'+error.message);return false}finally{saving=false;$('manage-save').disabled=false;render(true)}
 }
 $('manage-save').onclick=()=>withManagement(saveChanges);
 if($('subscription-title')){
  $('subscription-title').oninput=()=>{titleEdited=true};
  $('save-subscription-title').onclick=()=>withManagement(saveChanges);
  $('copy-named-subscription').onclick=()=>copyText($('import-shadowrocket').href,'已复制带订阅标题的导入链接');
 }
 if($('rename-source-dialog')){
  $('rename-source-cancel').onclick=()=>$('rename-source-dialog').close();
  $('rename-source-form').onsubmit=event=>{event.preventDefault();const target=renamingSource,name=$('rename-source-name').value.trim();if(!name){$('rename-source-error').textContent='请填写来源名称';return}$('rename-source-dialog').close();withManagement(async()=>{const source=draft.custom_sources?.find(s=>s.slot===target.slot&&s.url===target.url);if(!source){message('该来源已发生变化，请重新打开重命名。');return}source.name=name.slice(0,100);savedDraft=false;render(true);if(PASSWORD_MODE)await saveChanges()})};
 }
 for(const id of ['max-nodes','automatic-source-max-nodes','refresh-hours','refresh-enabled'])$(id).addEventListener('input',()=>{savedDraft=false});
 if(PASSWORD_MODE)$('start').onclick=event=>{event.preventDefault();withManagement(async()=>{
  if(!savedDraft||titleEdited){message('正在先保存修改，再提交核对。');await saveChanges();return}
  queueing=true;renderQueue();
  try{const response=await fetch('/api/run',{method:'POST'}),value=await response.json();if(!response.ok)throw Error(value.error||'提交失败');liveConfig=value.config;liveSha=value.sha;baseConfig=clone(value.config);baseSha=value.sha;draft=clone(value.config);message('新一轮核对已提交。请查看顶部的等待或执行状态。');toast('核对请求已提交，等待后台处理')}
  catch(error){message(error.message);toast(error.message)}finally{queueing=false;render(true)}
 })};
 window.radarManage={overlay,controls,bind,renderSettings,sync,markAlert};renderSettings();if(PASSWORD_MODE)loadDraft().then(()=>message('已进入工作台，可直接修改设置；删除、替换和重命名直接保存，其他设置修改后点击“保存设置并排队核对”。')).catch(error=>message(error.message));
})();
