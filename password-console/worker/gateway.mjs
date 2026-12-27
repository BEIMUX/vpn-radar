const REPOSITORY='BEIMUX/vpn-radar',ORIGIN='https://beimux.github.io/vpn-radar/';
const encoder=new TextEncoder();
const json=(value,status=200,headers={})=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json; charset=utf-8','cache-control':'no-store',...headers}});
const b64=bytes=>{let s='';for(const x of bytes)s+=String.fromCharCode(x);return btoa(s).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'')};
const unb64=value=>Uint8Array.from(atob(value.replace(/-/g,'+').replace(/_/g,'/')+'='.repeat((4-value.length%4)%4)),c=>c.charCodeAt(0));
const random=n=>b64(crypto.getRandomValues(new Uint8Array(n)));
const same=(a,b)=>{if(a.length!==b.length)return false;let x=0;for(let i=0;i<a.length;i++)x|=a[i]^b[i];return x===0};
async function vaultKey(env,usage,algorithm='AES-GCM'){return crypto.subtle.importKey('raw',unb64(env.VAULT_KEY),algorithm==='HMAC'?{name:'HMAC',hash:'SHA-256'}:{name:algorithm},false,usage)}
export async function passwordHash(password,salt){const key=await crypto.subtle.importKey('raw',encoder.encode(password),'PBKDF2',false,['deriveBits']);return new Uint8Array(await crypto.subtle.deriveBits({name:'PBKDF2',salt:unb64(salt),iterations:100000,hash:'SHA-256'},key,256))}
export async function session(role,version,env,expires){const data=b64(encoder.encode(JSON.stringify({role,version,expires,nonce:random(12)})));const signature=await crypto.subtle.sign('HMAC',await vaultKey(env,['sign'],'HMAC'),encoder.encode(data));return data+'.'+b64(new Uint8Array(signature))}
export async function verifySession(value,role,version,env,now=Date.now()){
 try{const [data,sig]=value.split('.');if(!await crypto.subtle.verify('HMAC',await vaultKey(env,['verify'],'HMAC'),unb64(sig),encoder.encode(data)))return false;const payload=JSON.parse(new TextDecoder().decode(unb64(data)));return payload.role===role&&payload.version===version&&Number.isFinite(payload.expires)&&payload.expires>now}catch{return false}
}
function cookie(name,value,age){return `${name}=${value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${age}`}
function cookies(req){return Object.fromEntries((req.headers.get('cookie')||'').split(';').map(s=>s.trim().split(/=(.*)/s).slice(0,2)).filter(a=>a.length===2))}
async function stored(env,key){const row=await env.DB.prepare('SELECT value FROM radar_state WHERE key = ?').bind(key).first();return row?JSON.parse(row.value):null}
async function put(env,key,value){await env.DB.prepare('INSERT INTO radar_state (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value').bind(key,JSON.stringify(value)).run()}
async function limited(req,env,role){const ip=req.headers.get('cf-connecting-ip')||req.headers.get('oai-authenticated-user-id')||'unknown';const hash=b64(new Uint8Array(await crypto.subtle.digest('SHA-256',encoder.encode(ip))));const key='attempt:'+role+':'+hash;const old=await stored(env,key);const value=old&&old.expires>Date.now()?old:{count:0,expires:Date.now()+15*60*1000};value.count++;await put(env,key,value);return value.count>15}
async function body(req,limit=1000000){const text=await req.text();if(encoder.encode(text).length>limit)throw Error('请求内容过大');return JSON.parse(text)}
export function validConfig(config){
 if(!config||typeof config!=='object'||!Array.isArray(config.slots)||config.slots.length!==8)throw Error('需保留八个自动槽位');
 if(!Number.isInteger(config.max_nodes)||config.max_nodes<1||config.max_nodes>5000)throw Error('节点上限须为 1–5000');
 if(config.automatic_source_max_nodes===undefined)config.automatic_source_max_nodes=200;
 if(!Number.isInteger(config.automatic_source_max_nodes)||config.automatic_source_max_nodes<10||config.automatic_source_max_nodes>2000)throw Error('自动来源单条节点上限须为 10–2000 的整数');
 delete config.preferred_source_max_nodes;
 if(!Number.isInteger(config.refresh_hours)||config.refresh_hours<1||config.refresh_hours>168||typeof config.refresh_enabled!=='boolean')throw Error('刷新设置无效');
 subscriptionTitle(config);
 const custom=config.custom_sources||[];if(!Array.isArray(custom)||custom.length>42)throw Error('自添来源最多 42 条');
 const seen=new Set();for(const [i,s] of [...config.slots,...custom].entries()){
  if(s.url){const u=new URL(s.url);if(!['http:','https:'].includes(u.protocol)||u.username||u.password||!['','80','443'].includes(u.port)||s.url.length>4096)throw Error('订阅地址无效')}
  if(i>=8){if(!s.url||!Number.isInteger(s.slot)||s.slot<9||s.slot>50||seen.has(s.slot))throw Error('自添编号无效');seen.add(s.slot)}
 }
 const marks=config.source_marks||[];if(!Array.isArray(marks)||marks.length>1000)throw Error('来源标记最多 1000 条');
 for(const m of marks){if(!m||typeof m!=='object'||!['good','bad'].includes(m.mark))throw Error('来源标记应为好用或不好用');
  const u=new URL(m.url);if(!['http:','https:'].includes(u.protocol)||u.username||u.password||!['','80','443'].includes(u.port)||m.url.length>4096)throw Error('标记来源地址无效');
  if(typeof (m.name??'')!=='string'||(m.name??'').length>100||typeof (m.repo??'')!=='string'||(m.repo??'').length>200)throw Error('标记来源名称无效')}
 config.source_marks=marks;
 return config;
}
export function subscriptionTitle(config){const value=config.subscription_title??'';if(typeof value!=='string'||value.length>64||/[\u0000-\u001f\u007f]/.test(value))throw Error('订阅标题须为不超过 64 字的单行文字');return value.trim()||'星河订阅'}
const stable=value=>JSON.stringify(value&&typeof value==='object'&&!Array.isArray(value)?Object.fromEntries(Object.keys(value).sort().map(k=>[k,JSON.parse(stable(value[k]))])):Array.isArray(value)?value.map(v=>JSON.parse(stable(v))):value);
const hex=bytes=>Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
export async function configEntryHash(value){return hex(new Uint8Array(await crypto.subtle.digest('SHA-256',encoder.encode(stable(value)))))}
export async function verifyGithubOIDC(token,audience,fetcher=(...args)=>globalThis.fetch(...args),now=Date.now()){
 try{
  if(!token){console.warn('radar-task-auth: missing-signature');return false}
  if(token.length>16000)return false;const [h,p,signature]=token.split('.');const header=JSON.parse(new TextDecoder().decode(unb64(h))),claims=JSON.parse(new TextDecoder().decode(unb64(p)));
  if(header.alg!=='RS256'||typeof header.kid!=='string')return false;
  const seconds=now/1000;if(![claims.exp,claims.iat,claims.nbf].every(Number.isFinite)||claims.exp>seconds+600){console.warn('radar-task-auth: invalid-time',{now:seconds,iat:claims.iat,nbf:claims.nbf,exp:claims.exp});return false;}if(claims.iss!=='https://token.actions.githubusercontent.com'||claims.aud!==audience||claims.exp<=seconds||claims.nbf>seconds+30||claims.iat>seconds+30||claims.iat<seconds-600){console.warn('radar-task-auth: claim-time-or-audience',{now:seconds,iat:claims.iat,exp:claims.exp,aud:claims.aud,expected:audience});return false;}
  if(claims.repository!==REPOSITORY||String(claims.repository_id)!=='1482313861'||claims.ref!=='refs/heads/main'||claims.workflow_ref!==REPOSITORY+'/.github/workflows/check.yml@refs/heads/main'||!['push','schedule','workflow_dispatch'].includes(claims.event_name))return false;
  const response=await fetcher('https://token.actions.githubusercontent.com/.well-known/jwks',{redirect:'manual'});if(!response.ok){console.warn('radar-task-auth: jwks-http-'+response.status);return false;}
  const jwk=(await response.json()).keys.find(k=>k.kid===header.kid&&k.kty==='RSA');if(!jwk){console.warn('radar-task-auth: key-not-found');return false;}
  const key=await crypto.subtle.importKey('jwk',jwk,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);const valid=await crypto.subtle.verify('RSASSA-PKCS1-v1_5',key,unb64(signature),encoder.encode(h+'.'+p));if(!valid)console.warn('radar-task-auth: signature-mismatch');return valid;
 }catch(error){console.warn('radar-task-auth: exception',error.name,String(error.message).replace(/[A-Za-z0-9_-]{100,}/g,'[redacted]').slice(0,200));return false}
}
async function state(env){const row=await env.DB.prepare('SELECT value FROM radar_state WHERE key = ?').bind('settings').first();return row?{value:JSON.parse(row.value),raw:row.value}:{value:null,raw:null}}
async function update(env,old,next){const result=await env.DB.prepare('UPDATE radar_state SET value = ? WHERE key = ? AND value = ?').bind(JSON.stringify(next),'settings',old.raw).run();return result.meta?.changes===1}
async function enqueueRefresh(env,current){const next={...current.value,config:{...current.value.config,refresh_request:Math.max(Date.now(),(current.value.config.refresh_request||0)+1)}};if(!await update(env,current,next))return null;return next}
const configResponse=settings=>({sha:settings.revision,content:btoa(Array.from(encoder.encode(JSON.stringify(settings.config,null,2)+'\n'),b=>String.fromCharCode(b)).join(''))});
function safe(response){const headers=new Headers(response.headers);headers.set('cache-control','no-store');headers.set('x-content-type-options','nosniff');headers.set('referrer-policy','no-referrer');headers.set('content-security-policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'self'");return new Response(response.body,{status:response.status,headers})}
export async function handle(req,env,assets,fetcher=(...args)=>globalThis.fetch(...args)){
 try{
  const u=new URL(req.url),path=u.pathname;
  if(!['GET','HEAD'].includes(req.method)&&!path.startsWith('/api/worker/')&&req.headers.get('origin')!==u.origin)return safe(json({error:'拒绝跨站操作'},403));
  const current=await state(env),settings=current.value;
  if(path==='/subscription.txt'){
   if(!['GET','HEAD'].includes(req.method))return safe(json({error:'不支持此操作'},405));
   if(!settings)return safe(json({error:'工作台尚未初始化'},503));
   const result=await fetcher(ORIGIN+'sub.txt?t='+Date.now(),{method:req.method,redirect:'manual',headers:{'cache-control':'no-cache'}});
   if(!result.ok)return safe(json({error:'订阅文件暂不可读取，请稍后更新'},502));
   const title=subscriptionTitle(settings.config),encoded=btoa(Array.from(encoder.encode(title),b=>String.fromCharCode(b)).join(''));
   return safe(new Response(req.method==='HEAD'?null:result.body,{headers:{'content-type':'text/plain; charset=utf-8','profile-title':'base64:'+encoded,'content-disposition':`attachment; filename="radar-subscription.txt"; filename*=UTF-8''${encodeURIComponent(title+'.txt').replace(/['()*]/g,c=>'%'+c.charCodeAt(0).toString(16).toUpperCase())}`}}));
  }
  if(path.startsWith('/api/worker/')){
   const token=req.headers.get('x-radar-task-token')||(req.headers.get('authorization')||'').replace(/^Bearer /,'');if(!await verifyGithubOIDC(token,u.origin,fetcher))return safe(json({error:'任务签名无效'},403));
   if(!settings)return safe(json({ready:false}));
   if(path==='/api/worker/config'&&req.method==='GET')return safe(json({ready:true,config:settings.config}));
   if(path==='/api/worker/request'&&req.method==='POST'){
    const next=await enqueueRefresh(env,current);if(!next)return safe(json({error:'配置已变化，请稍后重试'},409));return safe(json({ready:true,request:next.config.refresh_request}));
   }
   if(path==='/api/worker/status'&&req.method==='POST'){
    const data=await body(req,10000),runId=String(data.run_id||'');
    if(!['checking','publishing','completed','failed','cancelled'].includes(data.phase)||!/^\d{1,20}$/.test(runId)||!Number.isSafeInteger(data.request)||data.request<0)throw Error('任务状态无效');
    const prior=await stored(env,'run_status');
    if(prior&&(BigInt(runId)<BigInt(prior.run_id)||(runId===prior.run_id&&data.request<prior.request)))return safe(json({ready:true,ignored:true}));
    await put(env,'run_status',{phase:data.phase,run_id:runId,request:data.request,updated:Date.now(),run_url:`https://github.com/${REPOSITORY}/actions/runs/${runId}`});
    return safe(json({ready:true}));
   }
   if(path==='/api/worker/cleanup'&&req.method==='POST'){
    // Custom sources are never deleted automatically. This legacy cleanup
    // endpoint is a no-op safeguard: only the user deleting a custom source
    // manually in the console may remove it.
    await body(req).catch(()=>({}));
    return safe(json({ready:true,removed:0}));
   }
   return safe(json({error:'操作不存在'},404));
  }
  if(path==='/setup'&&req.method==='GET'){
   if(settings)return Response.redirect(u.origin+'/login',303);return safe(new Response(assets['setup.html'],{headers:{'content-type':'text/html; charset=utf-8'}}));
  }
  if(['/entry.css','/entry.js'].includes(path))return safe(new Response(assets[path.slice(1)],{headers:{'content-type':path.endsWith('.css')?'text/css':'text/javascript'}}));
  if(path==='/api/setup'&&req.method==='POST'){
   if(settings)return safe(json({error:'已完成初始化'},409));
   const data=await body(req,10000);if(typeof data.setup_key!=='string'||!same(new Uint8Array(await crypto.subtle.digest('SHA-256',encoder.encode(data.setup_key))),unb64(env.SETUP_HASH)))return safe(json({error:'首次设置链接无效，请使用聊天中提供的专属链接'},403));if(typeof data.view_password!=='string'||typeof data.manage_password!=='string'||data.view_password.length<8||data.manage_password.length<8||data.view_password===data.manage_password)throw Error('请填写两个不同且至少 8 位的密码');
   const initialResponse=await fetcher('https://raw.githubusercontent.com/BEIMUX/vpn-radar/main/config.json?setup='+Date.now(),{redirect:'manual',headers:{'cache-control':'no-cache'}});if(!initialResponse.ok)throw Error('暂时无法读取现有设置，请稍后重试');const initialConfig=validConfig(await initialResponse.json());
   const viewSalt=random(16),manageSalt=random(16);const value={version:1,view_salt:viewSalt,view_hash:b64(await passwordHash(data.view_password,viewSalt)),manage_salt:manageSalt,manage_hash:b64(await passwordHash(data.manage_password,manageSalt)),revision:random(18),config:{...initialConfig,refresh_request:Date.now()}};
   const written=await env.DB.prepare('INSERT OR IGNORE INTO radar_state (key,value) VALUES (?,?)').bind('settings',JSON.stringify(value)).run();if(written.meta?.changes===0)return safe(json({error:'已被初始化，请登录'},409));return safe(json({ok:true,next:'/login'}));
  }
  if(!settings)return path.startsWith('/api/')?safe(json({error:'请先完成首次配置'},503)):Response.redirect(u.origin+'/setup',303);
  if(path==='/login')return safe(new Response(assets['login.html'],{headers:{'content-type':'text/html; charset=utf-8'}}));
  if(path==='/api/login'&&req.method==='POST'){
   if(await limited(req,env,'view'))return safe(json({error:'尝试过多，请 15 分钟后再试'},429));
   const data=await body(req,10000);if(typeof data.password!=='string'||!same(await passwordHash(data.password,settings.view_salt),unb64(settings.view_hash)))return safe(json({error:'访问密码不正确'},401));
   return safe(json({ok:true},200,{'set-cookie':cookie('radar_view',await session('view',settings.version,env,Date.now()+7*86400000),7*86400)}));
  }
  const c=cookies(req),view=await verifySession(c.radar_view||'','view',settings.version,env);
  if(!view)return path.startsWith('/api/')?safe(json({error:'请先输入访问密码'},401)):Response.redirect(u.origin+'/login',303);
  if(path==='/api/state'&&req.method==='GET')return safe(json({config:settings.config,sha:settings.revision,run:await stored(env,'run_status')}));
  if(path==='/api/manage-login'&&req.method==='POST'){
   if(await limited(req,env,'manage'))return safe(json({error:'尝试过多，请 15 分钟后再试'},429));
   const data=await body(req,10000);if(typeof data.password!=='string'||!same(await passwordHash(data.password,settings.manage_salt),unb64(settings.manage_hash)))return safe(json({error:'管理密码不正确'},401));
   return safe(json({ok:true},200,{'set-cookie':cookie('radar_manage',await session('manage',settings.version,env,Date.now()+15*60000),15*60)}));
  }
  if(path==='/api/manage-logout'&&req.method==='POST')return safe(json({ok:true},200,{'set-cookie':cookie('radar_manage','',0)}));
  if(path==='/api/config'||path==='/api/run'){
   if(!await verifySession(c.radar_manage||'','manage',settings.version,env))return safe(json({error:'请先输入管理密码'},403));
   if(path==='/api/config'&&req.method==='GET')return safe(json(configResponse(settings)));
   if(path==='/api/config'&&req.method==='PUT'){
    const data=await body(req);const config=validConfig(JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(data.content.replace(/\s/g,'')),x=>x.charCodeAt(0)))));
    const manualDeletions=Array.isArray(data.manual_custom_deletions)?data.manual_custom_deletions:[];
    const keptKeys=new Set((config.custom_sources||[]).map(s=>s.slot+'|'+s.url));
    const missing=(settings.config.custom_sources||[]).filter(s=>!keptKeys.has(s.slot+'|'+s.url));
    const unmarked=missing.filter(s=>!manualDeletions.some(d=>d&&d.slot===s.slot&&d.url===s.url));
    if(unmarked.length)return safe(json({error:'自添来源不能被自动删除：保存内容缺少 '+unmarked.length+' 条已有自添来源，已拒绝保存，请刷新后重试'},409));
    if(data.sha!==settings.revision)return safe(json({error:'设置已经变化，请重新解锁后再保存'},409));const next={...settings,revision:random(18),config:{...config,refresh_request:Math.max(Date.now(),(settings.config.refresh_request||0)+1)}};if(!await update(env,current,next))return safe(json({error:'设置已经变化，请重新解锁后再保存'},409));return safe(json({...configResponse(next),content:{sha:next.revision},config:next.config}));
   }
   if(path==='/api/run'&&req.method==='POST'){
    const next=await enqueueRefresh(env,current);if(!next)return safe(json({error:'配置已变化，请再点击一次'},409));return safe(json({ok:true,request:next.config.refresh_request,sha:next.revision,config:next.config}));
   }
   return safe(json({error:'不支持此操作'},405));
  }
  if(req.method!=='GET')return safe(json({error:'不支持此操作'},405));
  if(path.startsWith('/data/')&&/^\/data\/(latest|history|subscription)\.json$/.test(path)){
   const result=await fetcher(ORIGIN+path.slice(1)+'?t='+Date.now(),{redirect:'manual',headers:{'cache-control':'no-cache'}});if(!result.ok)return safe(json({error:'暂时无法读取已发布结果'},502));return safe(new Response(result.body,{headers:{'content-type':'application/json; charset=utf-8'}}));
  }
  if(path==='/runtime.js')return safe(new Response(assets['runtime.js'],{headers:{'content-type':'text/javascript'}}));
  const file=path==='/'?'index.html':path.slice(1);if(Object.hasOwn(assets,file))return safe(new Response(assets[file],{headers:{'content-type':file.endsWith('.html')?'text/html; charset=utf-8':file.endsWith('.js')?'text/javascript':'text/css'}}));
  return safe(json({error:'页面不存在'},404));
 }catch(error){return safe(json({error:error.message||'操作失败'},error.status===409?409:400))}
}
