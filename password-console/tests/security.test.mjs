import test from 'node:test';import assert from 'node:assert/strict';
import {handle,session,verifySession,configEntryHash,verifyGithubOIDC,subscriptionTitle,validConfig} from '../worker/gateway.mjs';
const origin='https://radar.test',enc=new TextEncoder();
const b64=x=>Buffer.from(x).toString('base64url');
class DB{rows=new Map();prepare(sql){const db=this;let args=[];return {bind(...v){args=v;return this},async first(){return db.rows.has(args[0])?{value:db.rows.get(args[0])}:null},async run(){if(sql.startsWith('UPDATE')){const [next,key,old]=args;if(db.rows.get(key)!==old)return {meta:{changes:0}};db.rows.set(key,next);return {meta:{changes:1}}}const [key,value]=args;if(sql.startsWith('INSERT OR IGNORE')&&db.rows.has(key))return {meta:{changes:0}};db.rows.set(key,value);return {meta:{changes:1}}}}}}
const config=()=>({slots:Array.from({length:8},()=>({mode:'auto',url:'',name:''})),custom_sources:[],max_nodes:1000,refresh_hours:6,refresh_enabled:true});
async function fixture(){const key='test-setup-key-not-a-production-secret',env={DB:new DB(),VAULT_KEY:b64(crypto.getRandomValues(new Uint8Array(32))),SETUP_HASH:b64(await crypto.subtle.digest('SHA-256',enc.encode(key)))};const assets={'initial-config.json':JSON.stringify(config()),'setup.html':'SETUP FORM','login.html':'LOGIN FORM','index.html':'PROTECTED DASHBOARD','app.js':'PROTECTED CODE','entry.js':'PUBLIC ENTRY','entry.css':'PUBLIC STYLE','runtime.js':'PASSWORD MODE'};const call=(path,method='GET',data=null,cookie='',extra={})=>handle(new Request(origin+path,{method,headers:{...(method!=='GET'?{origin,'content-type':'application/json'}:{}),...(cookie?{cookie}:{}),...extra},...(data?{body:JSON.stringify(data)}:{})}),env,assets,async()=>new Response(JSON.stringify(config()),{headers:{'content-type':'application/json'}}));const setup=()=>call('/api/setup','POST',{setup_key:key,view_password:'test-view-password',manage_password:'test-manage-password'});return {key,env,assets,call,setup}}
const cookie=r=>r.headers.get('set-cookie').split(';')[0];
async function signedIn(f){assert.equal((await f.setup()).status,200);const view=await f.call('/api/login','POST',{password:'test-view-password'});const v=cookie(view);const admin=await f.call('/api/manage-login','POST',{password:'test-manage-password'},v);return {v,both:v+'; '+cookie(admin)}}
test('setup key required, setup one-time, no plaintext passwords persisted',async()=>{const f=await fixture();assert.equal((await f.call('/api/setup','POST',{setup_key:'bad',view_password:'12345678',manage_password:'87654321'})).status,403);assert.equal((await f.setup()).status,200);const raw=f.env.DB.rows.get('settings');assert.ok(!raw.includes('test-view-password'));assert.ok(!raw.includes('test-manage-password'));assert.equal((await f.setup()).status,409)});
test('dashboard and data require view password; management independently requires management password',async()=>{const f=await fixture();const {v,both}=await signedIn(f);assert.equal((await f.call('/')).status,303);assert.equal((await f.call('/app.js')).status,303);assert.equal((await f.call('/data/latest.json')).status,303);assert.equal((await f.call('/api/config')).status,401);assert.equal((await f.call('/api/config','GET',null,v)).status,403);assert.equal(await (await f.call('/','GET',null,v)).text(),'PROTECTED DASHBOARD');assert.equal((await f.call('/api/config','GET',null,both)).status,200)});
test('password cookies are HttpOnly, secure and role/expiry/signature bound',async()=>{const f=await fixture();await f.setup();const r=await f.call('/api/login','POST',{password:'test-view-password'});assert.match(r.headers.get('set-cookie'),/HttpOnly; Secure; SameSite=Strict/);assert.equal((await f.call('/api/manage-login','POST',{password:'wrong'},cookie(r))).status,401);const value=await session('view',1,f.env,Date.now()+1000);assert.equal(await verifySession(value,'manage',1,f.env),false);assert.equal(await verifySession(value,'view',1,f.env,Date.now()+2000),false);assert.equal(await verifySession(value+'x','view',1,f.env),false)});
test('configuration writes need correct revision and same origin, and queue refresh without GitHub token',async()=>{const f=await fixture();const {both}=await signedIn(f);const current=await (await f.call('/api/config','GET',null,both)).json();const c=config();c.refresh_hours=12;const value={sha:current.sha,content:Buffer.from(JSON.stringify(c)).toString('base64')};assert.equal((await f.call('/api/config','PUT',value,both,{origin:'https://evil.test'})).status,403);assert.equal((await f.call('/api/config','PUT',value,both)).status,200);assert.equal((await f.call('/api/config','PUT',value,both)).status,409);assert.equal(JSON.parse(f.env.DB.rows.get('settings')).config.refresh_hours,12);assert.ok(JSON.parse(f.env.DB.rows.get('settings')).config.refresh_request>0)});
test('invalid configuration rejected without changing saved settings',async()=>{const f=await fixture();const {both}=await signedIn(f);const before=f.env.DB.rows.get('settings'),current=await(await f.call('/api/config','GET',null,both)).json(),bad=config();bad.max_nodes=0;assert.equal((await f.call('/api/config','PUT',{sha:current.sha,content:Buffer.from(JSON.stringify(bad)).toString('base64')},both)).status,400);assert.equal(f.env.DB.rows.get('settings'),before)});
test('entry hashing agrees with Python cleanup canonical JSON',async()=>{assert.equal(await configEntryHash({url:'https://example.com/sub',slot:9,name:'中文'}),'d78e9eaeb36d3f1fb71a421491a3308d87be0fbb20143dd3c9045343cc4dcbcd')});
const pair=await crypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);const jwk={...await crypto.subtle.exportKey('jwk',pair.publicKey),kid:'test-key'};const keyFetch=async(url,options)=>{assert.equal(options.redirect,'manual');return new Response(JSON.stringify({keys:[jwk]}),{headers:{'content-type':'application/json'}})};
async function jwt(overrides={}){const now=Math.floor(Date.now()/1000),head=b64(JSON.stringify({alg:'RS256',kid:'test-key'})),body=b64(JSON.stringify({iss:'https://token.actions.githubusercontent.com',aud:origin,iat:now,nbf:now-1,exp:now+300,repository:'BEIMUX/vpn-radar',repository_id:'1482313861',ref:'refs/heads/main',workflow_ref:'BEIMUX/vpn-radar/.github/workflows/check.yml@refs/heads/main',event_name:'schedule',...overrides}));return head+'.'+body+'.'+b64(await crypto.subtle.sign('RSASSA-PKCS1-v1_5',pair.privateKey,enc.encode(head+'.'+body)))}
test('only signed main-branch jobs from the exact repository/workflow can read or clean settings',async()=>{assert.equal(await verifyGithubOIDC(await jwt(),origin,keyFetch),true);for(const value of [{repository:'attacker/fork'},{aud:'https://other.test'},{ref:'refs/pull/1/merge'},{workflow_ref:'BEIMUX/vpn-radar/.github/workflows/other.yml@refs/heads/main'},{event_name:'pull_request'},{exp:0},{iat:0}])assert.equal(await verifyGithubOIDC(await jwt(value),origin,keyFetch),false);assert.equal(await verifyGithubOIDC((await jwt())+'x',origin,keyFetch),false)});
test('worker cleanup never deletes custom sources',async()=>{const f=await fixture();await f.setup();const saved=JSON.parse(f.env.DB.rows.get('settings'));const item={slot:9,url:'https://custom.example/sub',name:'Original'};saved.config.custom_sources=[item,{slot:10,url:'https://ok.example/sub',name:'Keep'}];f.env.DB.rows.set('settings',JSON.stringify(saved));const token=await jwt(),operations=[{slot:9,config_hash:await configEntryHash(item)}];const response=await handle(new Request(origin+'/api/worker/cleanup',{method:'POST',headers:{authorization:'Bearer '+token,'content-type':'application/json'},body:JSON.stringify({operations})}),f.env,f.assets,keyFetch);assert.equal(response.status,200);assert.equal((await response.json()).removed,0);assert.deepEqual(JSON.parse(f.env.DB.rows.get('settings')).config.custom_sources,saved.config.custom_sources)});
test('saving settings cannot silently drop custom sources; manual deletion marker allows it',async()=>{const f=await fixture();const {both}=await signedIn(f);const saved=JSON.parse(f.env.DB.rows.get('settings'));saved.config.custom_sources=[{slot:9,url:'https://mine.example/sub',name:'Mine'},{slot:10,url:'https://ok.example/sub',name:'Keep'}];f.env.DB.rows.set('settings',JSON.stringify(saved));const current=await(await f.call('/api/config','GET',null,both)).json();const c=config();c.custom_sources=[{slot:10,url:'https://ok.example/sub',name:'Keep'}];c.automatic_source_max_nodes=200;const content=Buffer.from(JSON.stringify(c)).toString('base64');const rejected=await f.call('/api/config','PUT',{sha:current.sha,content},both);assert.equal(rejected.status,409,await rejected.text());assert.equal(JSON.parse(f.env.DB.rows.get('settings')).config.custom_sources.length,2);const ok=await f.call('/api/config','PUT',{sha:current.sha,content,manual_custom_deletions:[{slot:9,url:'https://mine.example/sub'}]},both);assert.equal(ok.status,200);assert.deepEqual(JSON.parse(f.env.DB.rows.get('settings')).config.custom_sources,c.custom_sources)});
test('saved source queue is readable with only access password and never exposes password hashes',async()=>{
 const f=await fixture(),{v}=await signedIn(f),saved=JSON.parse(f.env.DB.rows.get('settings'));
 saved.config.custom_sources=[{slot:9,name:'My source',url:'https://custom.example/sub'}];f.env.DB.rows.set('settings',JSON.stringify(saved));
 assert.equal((await f.call('/api/state')).status,401);
 const response=await f.call('/api/state','GET',null,v),value=await response.json();assert.equal(response.status,200);assert.deepEqual(value.config.custom_sources,saved.config.custom_sources);
 for(const key of ['view_hash','view_salt','manage_hash','manage_salt','VAULT_KEY'])assert.ok(!JSON.stringify(value).includes(key));
});
test('requesting another check needs management password, returns queue id, and preserves config revision',async()=>{
 const f=await fixture(),{v,both}=await signedIn(f),before=JSON.parse(f.env.DB.rows.get('settings'));
 assert.equal((await f.call('/api/run','POST',null,v)).status,403);
 assert.equal((await f.call('/api/run','POST',null,both,{origin:'https://evil.test'})).status,403);
 const response=await f.call('/api/run','POST',null,both),value=await response.json();assert.equal(response.status,200);assert.ok(value.request>before.config.refresh_request);assert.equal(value.sha,before.revision);assert.equal(value.config.refresh_request,value.request);
});
test('only signed jobs publish progress and older runs cannot overwrite newer progress',async()=>{
 const f=await fixture(),{v,both}=await signedIn(f);
 assert.equal((await f.call('/api/worker/status','POST',{phase:'completed',run_id:'2',request:1},both)).status,403);
 const token=await jwt();
 const post=data=>handle(new Request(origin+'/api/worker/status',{method:'POST',headers:{'x-radar-task-token':token,'content-type':'application/json'},body:JSON.stringify(data)}),f.env,f.assets,keyFetch);
 assert.equal((await post({phase:'checking',run_id:'200',request:123})).status,200);
 assert.equal((await post({phase:'anything',run_id:'201',request:123})).status,400);
 assert.equal((await post({phase:'completed',run_id:'199',request:123})).status,200);
 assert.equal((await post({phase:'completed',run_id:'200',request:123})).status,200);
 const value=await(await f.call('/api/state','GET',null,v)).json();assert.deepEqual(value.run,{phase:'completed',run_id:'200',request:123,run_url:'https://github.com/BEIMUX/vpn-radar/actions/runs/200',updated:value.run.updated});
});
test('maintenance verification queues the same refresh operation without changing sources, settings or revision',async()=>{
 const f=await fixture();await f.setup();const before=JSON.parse(f.env.DB.rows.get('settings'));
 assert.equal((await f.call('/api/worker/request','POST')).status,403);
 const token=await jwt({event_name:'workflow_dispatch'});
 const r=await handle(new Request(origin+'/api/worker/request',{method:'POST',headers:{'x-radar-task-token':token}}),f.env,f.assets,keyFetch);
 assert.equal(r.status,200);const value=await r.json(),after=JSON.parse(f.env.DB.rows.get('settings'));
 assert.ok(value.request>before.config.refresh_request);assert.equal(value.request,after.config.refresh_request);
 assert.deepEqual({...after,config:{...after.config,refresh_request:before.config.refresh_request}},before);
});
test('named subscription exposes only the existing public file with safe UTF-8 title headers',async()=>{
 const f=await fixture();await f.setup();const settings=JSON.parse(f.env.DB.rows.get('settings'));settings.config.subscription_title='我的星河 🌟';f.env.DB.rows.set('settings',JSON.stringify(settings));
 const payload='dHJvamFuOi8vZXhhbXBsZQ==\n',calls=[];
 const fetcher=async(url,options)=>{calls.push({url,options});return new Response(options.method==='HEAD'?null:payload)};
 const response=await handle(new Request(origin+'/subscription.txt'),f.env,f.assets,fetcher);
 assert.equal(response.status,200);assert.equal(await response.text(),payload);
 assert.equal(Buffer.from(response.headers.get('profile-title').slice(7),'base64').toString('utf8'),'我的星河 🌟');
 assert.ok(response.headers.get('content-disposition').includes(encodeURIComponent('我的星河 🌟.txt')));
 assert.ok(calls[0].url.startsWith('https://beimux.github.io/vpn-radar/sub.txt?t='));assert.deepEqual(calls[0].options.headers,{'cache-control':'no-cache'});assert.equal(calls[0].options.redirect,'manual');
 const head=await handle(new Request(origin+'/subscription.txt',{method:'HEAD'}),f.env,f.assets,fetcher);assert.equal(head.status,200);assert.equal(await head.text(),'');
 assert.equal((await f.call('/api/state')).status,401);assert.equal((await f.call('/api/config')).status,401);
});
test('subscription title has a neutral default and rejects header injection or excessive lengths',async()=>{
 assert.equal(subscriptionTitle({}),'星河订阅');assert.equal(subscriptionTitle({subscription_title:'  '}),'星河订阅');
 for(const value of ['bad\r\nInjected: true','x'.repeat(65),123])assert.throws(()=>subscriptionTitle({subscription_title:value}));
 const f=await fixture(),{both}=await signedIn(f),current=await(await f.call('/api/config','GET',null,both)).json(),bad={...config(),subscription_title:'bad\nname'};
 assert.equal((await f.call('/api/config','PUT',{sha:current.sha,content:Buffer.from(JSON.stringify(bad)).toString('base64')},both)).status,400);
});

test('automatic source node limit defaults to 200, migrates old field and rejects invalid values',()=>{
 const old=config();old.preferred_source_max_nodes=100;
 assert.equal(validConfig(old).automatic_source_max_nodes,200);
 assert.equal('preferred_source_max_nodes' in old,false);
 assert.equal(validConfig({...config(),automatic_source_max_nodes:10}).automatic_source_max_nodes,10);
 assert.equal(validConfig({...config(),automatic_source_max_nodes:2000}).automatic_source_max_nodes,2000);
 for(const value of [9,2001,200.5,'200',null])assert.throws(()=>validConfig({...config(),automatic_source_max_nodes:value}),/自动来源单条节点上限/);
 assert.equal(validConfig({...config(),source_marks:[{url:'https://a.example/sub',name:'A',repo:'',mark:'good'}]}).source_marks[0].mark,'good');
 assert.throws(()=>validConfig({...config(),source_marks:[{url:'https://a.example/sub',mark:'maybe'}]}),/来源标记/);
 assert.throws(()=>validConfig({...config(),source_marks:[{url:'javascript:alert(1)',mark:'bad'}]}),/标记来源地址/);
});
