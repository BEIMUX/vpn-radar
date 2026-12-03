'use strict';
(()=>{
 const API=`https://api.github.com/repos/${REPOSITORY}/contents/config.json`;
 const circles='①②③④⑤';
 let token='',baseConfig,baseSha='',draft,editingSlot=0,saving=false,attempt=0,savedDraft=true;
 const clone=value=>JSON.parse(JSON.stringify(value));
 const message=value=>$('manage-status').textContent=value;
 function slots(){return draft?.slots||[]}
 function validateUrl(value){const u=new URL(value);if(!['http:','https:'].includes(u.protocol)||u.username||u.password||!['','80','443'].includes(u.port)||value.length>4096)throw Error('请填写公开 HTTP(S) 订阅地址，端口限 80/443');return value}
 function encode(value){const bytes=new TextEncoder().encode(JSON.stringify(value,null,2)+'\n');let s='';for(const b of bytes)s+=String.fromCharCode(b);return btoa(s)}
 function decode(value){return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(value.replace(/\s/g,'')),c=>c.charCodeAt(0))))}
 async function api(method,body){
  const response=await fetch(API+(method==='GET'?'?ref=main':''),{method,cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',headers:{Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28',Authorization:`Bearer ${token}`,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
  if(!response.ok)throw Error(response.status===401?'GitHub 凭证无效或已过期':response.status===403?'GitHub 拒绝访问，请检查此仓库 Contents 读写权限或接口限流':response.status===409?'设置已被修改，请重新连接后再保存':`GitHub 请求失败（${response.status}）`);
  return response.json();
 }
 function initialSlots(config){return Array.from({length:SOURCE_LIMIT},(_,i)=>({...config.slots?.[i]||{mode:'auto',url:'',name:''}}))}
 function overlay(task){
  if(!task?.slots)return null;
  if(!draft||selected)return task.slots.slice(0,SOURCE_LIMIT);
  return task.slots.slice(0,SOURCE_LIMIT).map((source,i)=>{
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
  $('manage-form').hidden=!draft;$('manage-connect').hidden=!!draft;
 }
 $('manage-connect').onclick=()=>{$('auth-error').textContent='';$('auth-dialog').showModal()};
 $('auth-cancel').onclick=()=>{$('github-token').value='';$('auth-dialog').close()};
 $('auth-dialog').addEventListener('close',()=>{$('github-token').value='';if(!draft){attempt++;token=''}});
 $('auth-form').onsubmit=async event=>{
  event.preventDefault();const currentAttempt=++attempt;$('auth-submit').disabled=true;token=$('github-token').value.trim();$('github-token').value='';
  try{const file=await api('GET');if(currentAttempt!==attempt)return;baseConfig=decode(file.content);baseSha=file.sha;savedDraft=true;draft=clone(baseConfig);draft.slots=initialSlots(baseConfig);draft.excluded_sources=draft.excluded_sources||[];
   $('refresh-hours').value=baseConfig.refresh_hours||6;$('refresh-enabled').checked=baseConfig.refresh_enabled!==false;selected='';$('history').value='';$('auth-dialog').close();message('管理已连接。修改后点击“保存并刷新”；凭证仅保留在当前标签页内存。');render(true);
  }catch(error){if(currentAttempt===attempt){token='';draft=null;$('auth-error').textContent=error.message}}finally{$('auth-submit').disabled=false}
 };
 $('replace-cancel').onclick=()=>$('replace-dialog').close();
 $('replace-form').onsubmit=event=>{
  event.preventDefault();if(!draft||saving)return;
  try{const url=validateUrl($('replace-url').value.trim());
   if((overlay(latest)||[]).some(s=>s.slot!==editingSlot&&s.url===url))throw Error('其他槽位已使用此地址，请避免重复');
   savedDraft=false;const previous=currentSource(editingSlot);if(previous.url!==url)exclude(previous);
   draft.slots[editingSlot-1]={mode:'pinned',url,name:$('replace-name').value.trim().slice(0,100)||`手动订阅${circles[editingSlot-1]}`};$('replace-dialog').close();message(`已替换 ${circles[editingSlot-1]}，点击“保存并刷新”后生效。`);render(true);
  }catch(error){$('replace-error').textContent=error.message}
 };
 $('manage-reset').onclick=()=>{if(saving)return;savedDraft=true;draft=clone(baseConfig);draft.slots=initialSlots(baseConfig);$('refresh-hours').value=baseConfig.refresh_hours||6;$('refresh-enabled').checked=baseConfig.refresh_enabled!==false;message('已撤销未保存的修改。');render(true)};
 $('manage-disconnect').onclick=()=>{if(saving)return;token='';draft=null;baseConfig=null;baseSha='';message('已退出管理；当前标签页中的 GitHub 凭证已清除。');render(true)};
 $('manage-save').onclick=async()=>{
  if(!draft||saving)return;const hours=Number($('refresh-hours').value);
  if(!Number.isInteger(hours)||hours<1||hours>168){message('刷新间隔须为 1–168 小时的整数。');return}
  if((draft.excluded_sources||[]).length>1000){message('删除记录已达上限，请先整理 config.json 中的排除清单。');return}
  saving=true;$('manage-save').disabled=true;document.querySelectorAll('.replace-slot,.delete-slot').forEach(b=>b.disabled=true);
  try{
   const current=await api('GET');if(current.sha!==baseSha)throw Error('GitHub 设置已被其他页面修改。请退出后重新连接，避免覆盖新设置。');
   const update=clone(draft);update.refresh_hours=hours;update.refresh_enabled=$('refresh-enabled').checked;
   const result=await api('PUT',{message:'Update managed subscription slots and refresh settings',branch:'main',sha:baseSha,content:encode(update)});
   savedDraft=true;baseSha=result.content.sha;baseConfig=clone(update);draft=clone(update);message('已保存到 GitHub，后台正在排队刷新。完成后此页自动显示新结果，客户端订阅地址不变。');
  }catch(error){message('保存失败：'+error.message)}finally{saving=false;$('manage-save').disabled=false;render(true)}
 };
 window.radarManage={overlay,controls,bind,renderSettings};renderSettings();
})();
