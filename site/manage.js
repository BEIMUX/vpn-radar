'use strict';
(()=>{
 const API=`https://api.github.com/repos/${REPOSITORY}/contents/config.json`;
 const circles='①②③④⑤⑥⑦⑧';
 let token='',baseConfig,baseSha='',draft,editingSlot=0,saving=false,attempt=0,savedDraft=true;
 const clone=value=>JSON.parse(JSON.stringify(value));
 const message=value=>$('manage-status').textContent=value;
 function slots(){return draft?.slots||[]}
 function validateUrl(value){const u=new URL(value);if(!['http:','https:'].includes(u.protocol)||u.username||u.password||!['','80','443'].includes(u.port)||value.length>4096||/[\u0000-\u001f\u007f]/.test(value))throw Error('请填写公开 HTTP(S) 订阅地址，端口限 80/443');return value}
 function encode(value){const bytes=new TextEncoder().encode(JSON.stringify(value,null,2)+'\n');let s='';for(const b of bytes)s+=String.fromCharCode(b);return btoa(s)}
 function decode(value){return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(value.replace(/\s/g,'')),c=>c.charCodeAt(0))))}
 async function api(method,body){
  const response=await fetch(API+(method==='GET'?'?ref=main':''),{method,cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',headers:{Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28',Authorization:`Bearer ${token}`,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
  if(!response.ok)throw Error(response.status===401?'GitHub 凭证无效或已过期':response.status===403?'GitHub 拒绝访问，请检查此仓库 Contents 读写权限或接口限流':response.status===409?'设置已被修改，请重新连接后再保存':`GitHub 请求失败（${response.status}）`);
  return response.json();
 }
 function initialSlots(config){return Array.from({length:8},(_,i)=>({...config.slots?.[i]||{mode:'auto',url:'',name:''}}))}
 function overlay(task){
  if(!task?.slots)return null;
  if(!draft||selected)return task.slots;
  return task.slots.map((source,i)=>{
   const spec=slots()[i];
   if(spec.mode==='pinned')return {...(source.url===spec.url?source:{slot:i+1,status:savedDraft?'pending':'draft',checks:[],reason:'替换后的地址尚未完成本轮核对'}),mode:'pinned',url:spec.url,name:spec.name||`订阅${circles[i]}`};
   if((draft.excluded_sources||[]).some(e=>e.url.replace(/\/$/,'')===source.url?.replace(/\/$/,'')))return {slot:i+1,mode:'auto',name:`订阅${circles[i]}`,url:'',status:savedDraft?'pending':'draft',checks:[],reason:'删除后下次刷新自动寻找新来源补位'};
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
 function circle(n){return String.fromCodePoint(n<=20?0x2460+n-1:n<=35?0x3251+n-21:0x32b1+n-36)}
 function customList(){
  const published=latest?.custom_sources||[];
  if(!draft)return published;
  return (draft.custom_sources||[]).map(spec=>({...published.find(s=>s.slot===spec.slot&&s.url===spec.url)||{checks:[],status:savedDraft?'pending':'draft'},...spec,custom:true}));
 }
 function renderCustom(){
  const values=customList();$('add-source-submit').disabled=!draft||saving||!!selected;$('copy-custom-all').disabled=!values.length;
  $('custom-sources').innerHTML=values.length?values.map(s=>`<article class="source-card custom-card"><div class="source-heading"><h3>${circle(s.slot)} ${esc(s.name)}</h3><span class="badge ${s.status==='content_checked'?'pass':''}">${s.status==='content_checked'?'文件通过 · 未实测':s.status==='check_failed'?'文件不可用 · 不替换':s.status==='draft'?'待保存':'等待核对'}</span></div><p class="source-url">${esc(s.url)}</p><p class="source-meta">自添来源 · 可解析 ${Number(s.total_nodes||0)} 个节点</p><div class="source-actions"><button class="button quiet small copy-custom" data-slot="${s.slot}">复制链接</button><button class="button quiet small delete-custom" data-slot="${s.slot}"${!draft||saving?' disabled':''}>删除来源</button></div><details class="custom-details" data-slot="${s.slot}"${expanded.has('custom:'+s.slot)?' open':''}><summary>查看详情</summary>${sourceDetails(s)}</details></article>`).join(''):'<p class="detail-copy">尚未添加独立来源。自动 8 条之外的自添来源会列在这里。</p>';
  document.querySelectorAll('.copy-custom').forEach(button=>button.onclick=()=>copyText(values.find(s=>s.slot===Number(button.dataset.slot)).url));
  document.querySelectorAll('.delete-custom').forEach(button=>button.onclick=()=>{if(!draft||saving)return;const number=Number(button.dataset.slot);exclude(values.find(s=>s.slot===number));draft.custom_sources=draft.custom_sources.filter(s=>s.slot!==number);savedDraft=false;message(`已移除独立来源 ${circle(number)}，点击“保存并刷新”后生效，不自动补位。`);render(true)});
  document.querySelectorAll('.custom-details').forEach(detail=>detail.addEventListener('toggle',()=>{if(!detail.isConnected)return;const key='custom:'+detail.dataset.slot;if(detail.open)expanded.add(key);else expanded.delete(key)}));
 }
 function controls(source){if(!source.slot)return '';const disabled=!draft||selected?' disabled':'';return `<button class="button quiet small replace-slot" data-slot="${source.slot}"${disabled}>替换</button><button class="button quiet small delete-slot" data-slot="${source.slot}"${disabled}>删除并补位</button>`}
 function bind(){
  document.querySelectorAll('.delete-slot').forEach(button=>button.onclick=()=>{
   if(!draft||saving)return;const n=Number(button.dataset.slot);savedDraft=false;exclude(currentSource(n));draft.slots[n-1]={mode:'auto',url:'',name:''};message(`已移除 ${circles[n-1]}，点击“保存并刷新”后自动补位。`);render(true);
  });
  document.querySelectorAll('.replace-slot').forEach(button=>button.onclick=()=>{
   if(!draft||saving)return;editingSlot=Number(button.dataset.slot);const source=currentSource(editingSlot);
   $('replace-title').textContent=`替换订阅 ${circles[editingSlot-1]}`;$('replace-url').value=source.url||'';$('replace-name').value=source.name||'';$('replace-error').textContent='';$('replace-dialog').showModal();
  });
 }
 function renderSettings(){
  const settings=latest?.settings||{};const hours=settings.refresh_hours||6;
  $('schedule-summary').textContent=(settings.refresh_enabled===false?'自动刷新已关闭。':`自动刷新间隔：${hours} 小时。`)+ 'GitHub 每小时检查是否到期，可能稍晚执行；保存设置会立即请求一轮刷新。';
  $('manage-form').hidden=!draft;$('manage-connect').hidden=!!draft;renderCustom();
 }
 $('manage-connect').onclick=()=>{$('auth-error').textContent='';$('auth-dialog').showModal()};
 $('auth-cancel').onclick=()=>{$('github-token').value='';$('auth-dialog').close()};
 $('auth-dialog').addEventListener('close',()=>{$('github-token').value='';if(!draft){attempt++;token=''}});
 $('auth-form').onsubmit=async event=>{
  event.preventDefault();const currentAttempt=++attempt;$('auth-submit').disabled=true;token=$('github-token').value.trim();$('github-token').value='';
  try{const file=await api('GET');if(currentAttempt!==attempt)return;baseConfig=decode(file.content);baseSha=file.sha;savedDraft=true;draft=clone(baseConfig);draft.slots=initialSlots(baseConfig);draft.excluded_sources=draft.excluded_sources||[];draft.custom_sources=draft.custom_sources||[];
   $('max-nodes').value=baseConfig.max_nodes||1000;$('refresh-hours').value=baseConfig.refresh_hours||6;$('refresh-enabled').checked=baseConfig.refresh_enabled!==false;selected='';$('history').value='';$('auth-dialog').close();message('管理已连接。修改后点击“保存并刷新”；凭证仅保留在当前标签页内存。');render(true);
  }catch(error){if(currentAttempt===attempt){token='';draft=null;$('auth-error').textContent=error.message}}finally{$('auth-submit').disabled=false}
 };
 $('replace-cancel').onclick=()=>$('replace-dialog').close();
 $('replace-form').onsubmit=event=>{
  event.preventDefault();if(!draft||saving)return;
  try{setPinned(editingSlot,$('replace-url').value,$('replace-name').value);$('replace-dialog').close();message(`已替换 ${circles[editingSlot-1]}，点击“保存并刷新”后生效。`);render(true);
  }catch(error){$('replace-error').textContent=error.message}
 };
 $('copy-custom-all').onclick=()=>copyText(customList().map(s=>s.url).join('\n'));
 $('add-source-form').onsubmit=event=>{
  event.preventDefault();if(!draft||saving||selected)return;
  try{const url=validateUrl($('add-source-url').value.trim());const list=draft.custom_sources||[];
   if(list.some(s=>s.url===url))throw Error('已添加过此独立来源');
   if(slots().some(s=>s.mode==='pinned'&&s.url===url))throw Error('固定槽位已使用此地址，请避免重复');
   const number=Array.from({length:42},(_,i)=>i+9).find(n=>!list.some(s=>s.slot===n));if(!number)throw Error('独立来源已达到 42 条上限');
   list.push({slot:number,url,name:$('add-source-name').value.trim().slice(0,100)||`我的来源${circle(number)}`});draft.custom_sources=list;savedDraft=false;
   $('add-source-error').textContent='';message(`已添加独立来源 ${circle(number)}，不占自动名额。点击“保存并刷新”后生效。`);$('add-source-url').value='';$('add-source-name').value='';render(true);
  }catch(error){$('add-source-error').textContent=error.message}
 };
 $('manage-reset').onclick=()=>{if(saving)return;savedDraft=true;draft=clone(baseConfig);draft.slots=initialSlots(baseConfig);$('max-nodes').value=baseConfig.max_nodes||1000;$('refresh-hours').value=baseConfig.refresh_hours||6;$('refresh-enabled').checked=baseConfig.refresh_enabled!==false;message('已撤销未保存的修改。');render(true)};
 $('manage-disconnect').onclick=()=>{if(saving)return;token='';draft=null;baseConfig=null;baseSha='';message('已退出管理；当前标签页中的 GitHub 凭证已清除。');render(true)};
 $('manage-save').onclick=async()=>{
  if(!draft||saving)return;const hours=Number($('refresh-hours').value),maximum=Number($('max-nodes').value);
  if(!Number.isInteger(hours)||hours<1||hours>168){message('刷新间隔须为 1–168 小时的整数。');return}
  if(!Number.isInteger(maximum)||maximum<1||maximum>5000){message('节点总数上限须为 1–5000 的整数。');return}
  if((draft.excluded_sources||[]).length>1000){message('删除记录已达上限，请先整理 config.json 中的排除清单。');return}
  saving=true;$('manage-save').disabled=true;document.querySelectorAll('.replace-slot,.delete-slot').forEach(b=>b.disabled=true);
  try{
   const current=await api('GET');if(current.sha!==baseSha)throw Error('GitHub 设置已被其他页面修改。请退出后重新连接，避免覆盖新设置。');
   const update=clone(draft);update.max_nodes=maximum;update.refresh_hours=hours;update.refresh_enabled=$('refresh-enabled').checked;
   const result=await api('PUT',{message:'Update managed subscription slots and refresh settings',branch:'main',sha:baseSha,content:encode(update)});
   savedDraft=true;baseSha=result.content.sha;baseConfig=clone(update);draft=clone(update);message('已保存到 GitHub，后台正在排队刷新。完成后此页自动显示新结果，客户端订阅地址不变。');
  }catch(error){message('保存失败：'+error.message)}finally{saving=false;$('manage-save').disabled=false;render(true)}
 };
 window.radarManage={overlay,controls,bind,renderSettings};renderSettings();
})();
