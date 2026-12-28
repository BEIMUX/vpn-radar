const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),assert=require('assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',args:['--no-sandbox']});
 const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true,bypassCSP:true}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 const root=path.resolve(__dirname,'..'),origin='https://beimux.github.io',api='https://api.github.com/repos/BEIMUX/vpn-radar/contents/config.json';
 const sources=Array.from({length:8},(_,i)=>({id:'s'+i,slot:i+1,name:'Source '+(i+1),url:i===0?'https://raw.githubusercontent.com/owner/repo/main/sub.txt':`https://s${i+1}.example/sub`,repo:'source'+i+'/nodes',mode:'auto',status:'content_checked',format:'URI / Base64',maintenance:{recent:true},checks:[{parse_ok:true}],total_nodes:5,...(i===0?{mark:'good',custom_overlap_notes:[{custom_name:'我的来源⑫',custom_slot:12,same_file:false,overlap_nodes:5,source_nodes:112,custom_nodes:10,overlap_ratio_of_custom:0.5,overlap_ratio_of_source:0.0446,overlap_ratio_of_smaller:0.5},{custom_name:'自添乙',custom_slot:10,same_file:true,overlap_nodes:112,source_nodes:112,custom_nodes:112,overlap_ratio_of_custom:1,overlap_ratio_of_source:1,overlap_ratio_of_smaller:1}]}:{})}));
 const report={schema_version:1,id:'r1',finished:new Date().toISOString(),status:'completed',settings:{refresh_hours:6,refresh_enabled:true,maintenance_days:7},slots:sources,results:sources,audit:sources,subscription:{node_count:40,source_count:8,node_limit:1000,status:'updated'}};
 let config={refresh_hours:6,refresh_enabled:true,continuous_subscription:true,slots:Array.from({length:8},()=>({mode:'auto',url:'',name:''})),excluded_sources:[]},sha='first-sha',writes=[],deny=false,unauthorized=false;
 const headers={'access-control-allow-origin':origin,'access-control-allow-methods':'GET,PUT,OPTIONS','access-control-allow-headers':'authorization,content-type,x-github-api-version,accept','content-type':'application/json'};
 await page.route(api+'**',async route=>{
  const req=route.request();if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
  assert.equal(req.headers().authorization,'Bearer TEST_ONLY_MEMORY_CREDENTIAL');
  if(unauthorized)return route.fulfill({status:401,headers,json:{message:'Bad credentials'}});
  if(req.method()==='GET')return route.fulfill({headers,json:{sha,content:Buffer.from(JSON.stringify(config)).toString('base64')}});
  const body=req.postDataJSON();assert.equal(req.method(),'PUT');assert.equal(body.branch,'main');assert.equal(body.sha,sha);assert.ok(!req.postData().includes('TEST_ONLY_MEMORY_CREDENTIAL'));
  if(deny)return route.fulfill({status:403,headers,json:{message:'Forbidden'}});
  config=JSON.parse(Buffer.from(body.content,'base64').toString('utf8'));writes.push(config);sha='saved-sha';return route.fulfill({headers,json:{content:{sha},commit:{sha:'commit-sha'}}});
 });
 await page.route(origin+'/vpn-radar/**',async route=>{
  const name=new URL(route.request().url()).pathname.replace('/vpn-radar/','');
  if(name==='data/latest.json')return route.fulfill({json:report});if(name==='data/history.json')return route.fulfill({json:[report]});
  const files={'':['ui/console.html','text/html'],'app.js':['site/app.js','text/javascript'],'manage.js':['site/manage.js','text/javascript'],'style.css':['site/style.css','text/css']};
  if(files[name])return route.fulfill({body:fs.readFileSync(path.join(root,files[name][0])),contentType:files[name][1]});return route.abort();
 });
 await page.goto(origin+'/vpn-radar/');await page.waitForSelector('#results .source-card');
 assert.equal(await page.locator('#results .source-card').count(),8);
 assert.equal(await page.locator('#results .source-card').first().locator('.overlap-note').count(),2);
 assert.match(await page.locator('#results .source-card').first().locator('.overlap-note').first().innerText(),/与自添『我的来源⑫』重合 5 个节点（占自添来源 50%、占本来源 4\.5%），因标记好用保留/);
 assert.match(await page.locator('#results .source-card').first().locator('.overlap-note').nth(1).innerText(),/与自添『自添乙』为同一文件\/镜像重复，重合 112 个节点（占自添来源 100%、占本来源 100%），因标记好用保留/);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 assert.match(await page.evaluate(()=>overlapNotesHtml({custom:true,custom_overlap_notes:[{custom_name:'我的来源⑫',same_file:false,overlap_nodes:5,overlap_ratio_of_custom:0.5,overlap_ratio_of_source:0.05}]})),/与自添『我的来源⑫』重合 5 个节点（占自添来源 50%、占本来源 5%），自添来源保留，不自动删除/);assert.equal(await page.locator('.source-url').count(),8);assert.equal(await page.locator('.delete-slot:disabled').count(),8);
 await page.locator('#section-manage .section-toggle').click();await page.locator('#manage-connect').click();await page.locator('#github-token').fill('TEST_ONLY_MEMORY_CREDENTIAL');await page.locator('#auth-submit').click();await page.locator('#manage-form').waitFor({state:'visible'});
 assert.equal(await page.locator('#github-token').inputValue(),'');assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
 await page.locator('#add-source-fold summary').click();await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{readText:async()=> 'https://cdn.jsdelivr.net/gh/owner/repo@main/sub.txt\n我的独立来源 https://my-independent.example/sub\nhttps://my-independent.example/sub\nhttps://batch-second.example/sub'},configurable:true}));await page.locator('#paste-custom-sources').click();assert.match(await page.locator('#add-source-url').inputValue(),/batch-second/);await page.locator('#add-source-submit').click();assert.equal(await page.locator('.custom-card').count(),3);assert.match(await page.locator('.custom-card h3').first().innerText(),/⑨/);assert.match(await page.locator('#add-source-error').innerText(),/已添加 3 条/);assert.match(await page.locator('#add-source-error').innerText(),/其中 1 条与当前自动来源重复，已按自添优先保存，下一轮将去掉自动那条并换源补位/);
 await page.locator('#add-source-url').fill('https://raw.githubusercontent.com/owner/repo/main/sub.txt');await page.locator('#add-source-submit').click();assert.match(await page.locator('#add-source-error').innerText(),/已添加过跳过 1/);assert.equal(await page.locator('.custom-card').count(),3);
 await page.locator('#add-source-url').fill('https://my-independent.example/sub');await page.locator('#add-source-submit').click();assert.match(await page.locator('#add-source-error').innerText(),/已添加过跳过 1/);assert.equal(await page.locator('.custom-card').count(),3);
 await page.locator('.delete-slot[data-slot="2"]').click();assert.match(await page.locator('#results .source-card').nth(1).innerText(),/暂无地址/);
 await page.locator('.replace-slot[data-slot="5"]').click();await page.locator('#replace-url').fill('https://my-public.example/sub');await page.locator('#replace-name').fill('我的订阅 <img src=x onerror=alert(1)>');await page.locator('#replace-form button[type=submit]').click();
 assert.equal(await page.locator('#results .source-card').nth(4).locator('.check-line').count(),0);assert.equal(await page.locator('img').count(),0);await page.locator('#results .source-card').nth(4).locator('.source-details summary').click();assert.match(await page.locator('#results .source-card').nth(4).innerText(),/my-public.example/);
 await page.locator('#refresh-hours').fill('12');await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('已保存到 GitHub'));
 assert.equal(writes.length,1);assert.equal(config.refresh_hours,12);assert.equal(config.slots.length,8);assert.equal(config.slots[1].mode,'auto');assert.equal(config.slots[1].url,'');assert.equal(config.slots[4].mode,'pinned');assert.equal(config.slots[4].url,'https://my-public.example/sub');assert.equal(config.excluded_sources.length,2);assert.equal(config.max_nodes,1000);assert.equal(config.automatic_source_max_nodes,200);assert.equal(await page.locator('#automatic-source-max-nodes').inputValue(),'200');assert.equal(config.custom_sources.length,3);assert.equal(config.custom_sources[0].slot,9);assert.equal(config.custom_sources[0].url,'https://cdn.jsdelivr.net/gh/owner/repo@main/sub.txt');assert.equal(config.custom_sources[1].slot,10);assert.equal(config.custom_sources[1].url,'https://my-independent.example/sub');assert.equal(config.custom_sources[2].slot,11);
 await page.locator('#automatic-source-max-nodes').fill('9');await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('自动来源单条节点上限须为 10–2000'));assert.equal(writes.length,1);assert.equal(config.automatic_source_max_nodes,200);
 await page.locator('#automatic-source-max-nodes').fill('150');await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('已保存到 GitHub'));assert.equal(writes.length,2);assert.equal(config.automatic_source_max_nodes,150);
 await page.locator('.delete-custom').first().click();assert.equal(await page.locator('.custom-card').count(),2);assert.equal(await page.locator('.delete-slot').count(),8);
 deny=true;await page.locator('#refresh-hours').fill('3');await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('保存失败'));assert.equal(writes.length,2);assert.equal(await page.locator('#refresh-hours').inputValue(),'3');
 deny=false;sha='external-change';await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('其他页面修改'));assert.equal(writes.length,2);
 await page.locator('#manage-reset').click();assert.equal(await page.locator('#refresh-hours').inputValue(),'12');assert.equal(await page.locator('#automatic-source-max-nodes').inputValue(),'150');assert.equal(await page.locator('.custom-card').count(),3);assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 sha='saved-sha';await page.locator('.mark-good[data-slot="1"]').click();assert.match(await page.locator('#source-marks').innerText(),/好用 · 受保护/);await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('已保存到 GitHub'));assert.equal(config.source_marks.length,1);assert.equal(config.source_marks[0].mark,'good');assert.equal(config.custom_sources.length,3);
 assert.equal(await page.locator('.mark-good[data-slot="1"] svg').count(),1);
 assert.equal((await page.locator('.mark-good[data-slot="1"]').innerText()).trim(),'');
 assert.equal(await page.locator('#results .source-card').first().evaluate(el=>el.classList.contains('good-alert')),false);
 report.audit=[...sources,{url:sources[0].url,status:'check_failed',reason:'拉取失败'}];
 report.custom_sources=[{slot:9,url:'https://cdn.jsdelivr.net/gh/owner/repo@main/sub.txt',status:'check_failed',reason:'拉取失败',total_nodes:0,checks:[]}];
 await page.locator('#refresh').click();await page.waitForFunction(()=>document.querySelector('#results .source-card')?.classList.contains('good-alert'));
 assert.equal(await page.locator('#source-marks .mark-name.mark-alert').count(),1);
 assert.match(await page.locator('#results .source-card').first().getAttribute('title'),/拉取失败/);
 assert.equal(await page.locator('.custom-card.good-alert').count(),1);
 report.audit=sources;report.custom_sources=[];
 await page.locator('#refresh').click();await page.waitForFunction(()=>!document.querySelector('#results .source-card')?.classList.contains('good-alert'));
 assert.equal(await page.locator('#source-marks .mark-name.mark-alert').count(),0);
 assert.equal(await page.locator('.custom-card.good-alert').count(),0);
 assert.equal(await page.locator('.custom-card .source-heading .open-source').count(),await page.locator('.custom-card').count());
 assert.equal(await page.locator('.custom-card .source-actions svg').count(),(await page.locator('.custom-card').count())*4);
 assert.equal((await page.locator('#custom-sources').innerText()).includes('文件通过'),false);
 await page.locator('.unmark-source').click();assert.match(await page.locator('#source-marks').innerText(),/还没有标记/);await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('已保存到 GitHub'));assert.equal(config.source_marks.length,0);assert.equal(config.custom_sources.length,3);
 await page.screenshot({path:'/tmp/vpn-manager-mobile.png',fullPage:true});
 await page.locator('#manage-disconnect').click();assert.equal(await page.locator('.delete-slot:disabled').count(),8);assert.equal(await page.locator('#manage-form').isHidden(),true);
 unauthorized=true;await page.locator('#manage-connect').click();assert.equal(await page.locator('#github-token').inputValue(),'');await page.locator('#github-token').fill('TEST_ONLY_MEMORY_CREDENTIAL');await page.locator('#auth-submit').click();await page.waitForFunction(()=>document.querySelector('#auth-error').textContent.includes('凭证无效'));assert.equal(await page.locator('#manage-form').isHidden(),true);
 await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{readText:()=>Promise.reject(Error('denied'))},configurable:true}));await page.locator('#auth-cancel').click();await page.locator('#paste-custom-sources').click();assert.match(await page.locator('#paste-custom-help').innerText(),/长按/);
 assert.deepEqual(errors,[]);await passwordConsole(browser,root);await browser.close();console.log('Mobile management passed: 8 addresses, delete/refill, pin replacement, interval save, 403 recovery, concurrent edits, no credential storage, escaping and mobile layout.');
})().catch(error=>{console.error(error);process.exit(1)});

async function passwordConsole(browser,root){
 const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true,bypassCSP:true}),origin='https://radar.test',errors=[];page.on('pageerror',e=>errors.push(e.message));
 const sources=Array.from({length:8},(_,i)=>({id:'s'+i,slot:i+1,name:'Auto '+i,url:`https://s${i+1}.example/sub`,mode:'auto',status:'content_checked',format:'URI / Base64',maintenance:{recent:true},checks:[],total_nodes:5}));
 let config={slots:Array.from({length:8},()=>({mode:'auto',url:'',name:''})),custom_sources:[{slot:9,url:'https://persisted.example/sub',name:'Saved before visit'}],excluded_sources:[],max_nodes:1000,refresh_hours:2,refresh_enabled:true,refresh_request:1000},sha='s1',run=null,runCalls=0,writeCalls=0;
 let report={schema_version:1,id:'r1',finished:new Date().toISOString(),status:'completed',settings:{},slots:sources,results:sources,custom_sources:[],audit:[],subscription:{node_count:40,source_count:8,node_limit:1000,status:'updated',last_request:0}};
 await page.route(origin+'/**',async route=>{
  const req=route.request(),name=new URL(req.url()).pathname.slice(1);
  if(name==='api/state')return route.fulfill({json:{config,sha,run}});
  if(name==='api/manage-login'||name==='api/manage-logout')return route.abort();
  if(name==='api/config'){
   if(req.method()==='GET')return route.fulfill({json:{sha,content:Buffer.from(JSON.stringify(config)).toString('base64')}});
   const value=req.postDataJSON();assert.equal(value.sha,sha);config=JSON.parse(Buffer.from(value.content,'base64').toString());config.refresh_request=Date.now();sha='s'+(++writeCalls+1);return route.fulfill({json:{content:{sha},config}});
  }
  if(name==='api/run'){runCalls++;config.refresh_request=Date.now();return route.fulfill({json:{ok:true,request:config.refresh_request,sha,config}})}
  if(name==='data/latest.json')return route.fulfill({json:report});if(name==='data/history.json')return route.fulfill({json:[report]});
  if(name==='runtime.js')return route.fulfill({body:'globalThis.RADAR_PASSWORD_MODE=true;',contentType:'text/javascript'});
  const file=name||'index.html';if(['index.html','app.js','manage.js','style.css'].includes(file))return route.fulfill({body:fs.readFileSync(path.join(root,'password-console/assets',file)),contentType:file.endsWith('.html')?'text/html':file.endsWith('.js')?'text/javascript':'text/css'});return route.abort();
 });
 await page.goto(origin+'/');await page.waitForSelector('.custom-card');assert.equal(await page.locator('#custom-queue-count').innerText(),'1');assert.match(await page.locator('.custom-card').innerText(),/Saved before visit/);await page.waitForFunction(()=>!document.querySelector('#manage-form').hidden);assert.equal(await page.locator('#manage-connect').count(),0);assert.equal(await page.locator('#auth-dialog').count(),0);
 await page.locator('#add-source-fold summary').click();await page.locator('#add-source-url').fill('https://s1.example/sub\nMy extra https://new.example/sub');await page.locator('#add-source-submit').click();await page.waitForFunction(()=>document.querySelector('#add-source-error').textContent.includes('已保存并提交'));
 assert.equal(writeCalls,1);assert.equal(config.custom_sources.length,3);assert.equal(config.custom_sources[1].slot,10);assert.equal(config.custom_sources[1].url,'https://s1.example/sub');assert.equal(config.custom_sources[2].slot,11);assert.equal(await page.locator('.custom-card').count(),3);assert.match(await page.locator('#add-source-error').innerText(),/自添优先保存/);assert.match(await page.locator('#queue-status').innerText(),/已提交/);
 await page.reload();await page.waitForFunction(()=>document.querySelectorAll('.custom-card').length===3&&!document.querySelector('#manage-form').hidden);
 await page.locator('#refresh').click();assert.equal(runCalls,0);assert.equal(writeCalls,1);
 assert.equal(await page.locator('#subscription-url').inputValue(),origin+'/subscription.txt');
 await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.namedImport=text}},configurable:true}));
 await page.locator('#subscription-title').fill('我的星河 🌟');await page.locator('#save-subscription-title').click();await page.waitForFunction(()=>document.querySelector('#subscription-title-summary').textContent.includes('我的星河 🌟'));
 assert.equal(config.subscription_title,'我的星河 🌟');assert.equal(config.automatic_source_max_nodes,200);assert.equal(writeCalls,2);
 await page.locator('#copy-named-subscription').click();const named=await page.evaluate(()=>window.namedImport);assert.ok(named.startsWith('sub://'));const [encoded,label]=named.slice(6).split('#');assert.equal(Buffer.from(encoded,'base64').toString(),origin+'/subscription.txt');assert.equal(decodeURIComponent(label),'我的星河 🌟');
 const oldCustomUrl=config.custom_sources[0].url;
 await page.locator('.rename-custom[data-slot="9"]').click();await page.locator('#rename-source-name').fill('我的常用来源');await page.locator('#rename-source-form button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('.custom-card h3').textContent.includes('我的常用来源'));await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('已保存到工作台'));
 assert.equal(config.custom_sources[0].name,'我的常用来源');assert.equal(config.custom_sources[0].url,oldCustomUrl);assert.equal(config.custom_sources[0].slot,9);assert.equal(writeCalls,3);
 await page.reload();await page.waitForFunction(()=>document.querySelector('.custom-card h3').textContent.includes('我的常用来源'));assert.equal(await page.locator('#subscription-title').inputValue(),'我的星河 🌟');assert.equal(await page.locator('.delete-slot:disabled').count(),0);
 await page.locator('.delete-slot[data-slot="2"]').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('已保存到工作台'));
 assert.equal(writeCalls,4);assert.equal(config.slots[1].mode,'auto');assert.equal(config.slots[1].url,'');assert.ok(config.excluded_sources.some(s=>s.url==='https://s2.example/sub'));assert.match(await page.locator('#results .source-card').nth(1).innerText(),/暂无地址/);
 await page.locator('.rename-custom[data-slot="9"]').click();await page.locator('#rename-source-dialog').waitFor({state:'visible'});await page.locator('#rename-source-cancel').click();assert.equal(writeCalls,4);
 await page.locator('#section-manage .section-toggle').click();

 await page.locator('#start').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('新一轮核对已提交'));assert.equal(runCalls,1);
 run={request:config.refresh_request,phase:'checking',run_url:'https://github.com/BEIMUX/vpn-radar/actions/runs/123'};await page.locator('#refresh').click();await page.waitForFunction(()=>document.querySelector('#queue-status').textContent==='正在核对订阅');assert.equal(await page.locator('#start').isDisabled(),true);
 run.phase='completed';report={...report,id:'r2',subscription:{...report.subscription,last_request:config.refresh_request}};await page.locator('#refresh').click();await page.waitForFunction(()=>document.querySelector('#queue-status').textContent==='最近一轮已完成');assert.equal(await page.locator('#start').isDisabled(),false);
 await page.locator('#refresh-hours').fill('3');config={...config,refresh_hours:4};sha='other-page';await page.locator('#refresh').click();assert.equal(await page.locator('#refresh-hours').inputValue(),'3');await page.locator('#manage-save').click();await page.waitForFunction(()=>document.querySelector('#manage-status').textContent.includes('其他页面修改'));assert.equal(writeCalls,4);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);assert.deepEqual(errors,[]);await page.close();console.log('Password workbench passed: saved queue visible after entry, bulk autosave without management password, persistence after reopen, resume manual request, named Shadowrocket subscription, custom rename, delete/refill autosave, read-only refresh, progress and concurrent-edit protection.');
}
