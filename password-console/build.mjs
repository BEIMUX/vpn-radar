import fs from 'node:fs';
const assets=Object.fromEntries(fs.readdirSync('assets').map(name=>[name,fs.readFileSync('assets/'+name,'utf8')]));
assets['runtime.js']='globalThis.RADAR_PASSWORD_MODE=true;';
fs.rmSync('dist',{recursive:true,force:true});fs.mkdirSync('dist/server',{recursive:true});fs.mkdirSync('dist/.openai',{recursive:true});
fs.writeFileSync('dist/server/index.js','const ASSETS='+JSON.stringify(assets)+';\n'+fs.readFileSync('worker/gateway.mjs','utf8')+'\nexport default {fetch(request,env){return handle(request,env,ASSETS)}};\n');
// .openai/hosting.json 是 ChatGPT Sites 时代的遗留文件，Cloudflare 部署用不到；
// 有它就一起打进 dist，没有也不影响打包，方便以后彻底去掉 Sites 绑定。
if (fs.existsSync('.openai/hosting.json')) fs.copyFileSync('.openai/hosting.json','dist/.openai/hosting.json');
fs.cpSync('drizzle','dist/drizzle',{recursive:true});console.log('Built password console Worker with protected assets and schema migrations.');
