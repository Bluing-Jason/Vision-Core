'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),http=require('node:http'),path=require('node:path');
const ROOT=path.resolve(__dirname,'..');
const pw=require(path.join(process.env.VISIONCORE_NODE_MODULES||path.join(process.env.USERPROFILE,'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'),'playwright'));
const tenants=[{id:1,name:'QA A'},{id:2,name:'QA B'}],settings=new Map();let requests=[],posts=[],testCalls=0,delay=0,conflict=false;
let user={id:1,role:'super_admin',is_super:true,tenant_id:null,display_name:'QA Admin'};
const event={id:103,tenant_id:1,event_types:['吸煙'],description:'來源原文，不得改寫',event_time:'2026-10-26T04:00:00Z',status:'completed',review_status:'pending',media:[],objects:[],actions:[],msg_flags:{},privacy:{image_enabled:false,video_enabled:false,version:0},minimax:{status:'ready',model:'MiniMax-M3',zh:'一人站在旁邊。',en:'A person is standing nearby.'}};
function cfg(tid){return {tenant_id:tid,enabled:false,api_key_set:false,base_url:'https://api.minimax.io/v1',model:'MiniMax-M3',version:0,...settings.get(tid),can_edit:['super_admin','customer_admin'].includes(user.role)||!!user.minimax_access};}
function json(res,data,status=200){res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(data));}
const server=http.createServer(async(req,res)=>{
 try{
  const url=new URL(req.url,'http://localhost'),p=url.pathname;let raw='';for await(const chunk of req)raw+=chunk;const body=raw?JSON.parse(raw):null;
  requests.push(p);
  if(!p.startsWith('/api/')){const name=p==='/'?'index.html':p.slice(1),file=path.resolve(ROOT,'static',name);if(!file.startsWith(path.join(ROOT,'static')+path.sep)||!fs.existsSync(file)){res.writeHead(404);return res.end();}res.writeHead(200,{'Content-Type':name.endsWith('.js')?'text/javascript':'text/html'});return res.end(fs.readFileSync(file));}
  if(p==='/api/v1/me')return json(res,user);
  if(p==='/api/v1/auth/logout')return json(res,{ok:true});
  if(p==='/api/v1/dashboard/summary')return json(res,{events_24h:0,pending:0,high_severity_24h:0,incomplete:0,queue_depth:0,devices:{online:0,offline:0},hourly:[],types_24h:[]});
  if(p==='/api/v1/events')return json(res,{events:[event],total:1});
  if(p==='/api/v1/events/103')return json(res,event);
  if(p==='/api/v1/events/english')return json(res,{events:[]});
  if(p==='/api/v1/devices')return json(res,{devices:[]});
  if(p==='/api/v1/users')return json(res,{users:[{id:2,role:'viewer',tenant_id:1,username:'qa_viewer',face_privacy_access:false,minimax_access:false}],assignable_roles:[],can_pick_tenant:true});
  if(p==='/api/v1/users/2'&&req.method==='PATCH'){posts.push({p,body});return json(res,{ok:true});}
  if(p==='/api/v1/tenants')return json(res,{tenants});
  if(p==='/api/v1/minimax/options')return json(res,{tenants:user.tenant_id?tenants.filter(t=>t.id===user.tenant_id):tenants,default_tenant_id:user.tenant_id||1,can_pick_tenant:!user.tenant_id});
  if(p==='/api/v1/minimax'){
   const tid=Number(body?.tenant_id||url.searchParams.get('tenant_id')||1);
   if(req.method==='POST'){posts.push({p,body});if(conflict)return json(res,{detail:'設定已被其他帳號更新，請重新載入後再儲存'},409);settings.set(tid,{...body,api_key_set:body.clear_key?false:!!body.api_key||cfg(tid).api_key_set,version:cfg(tid).version+1});return json(res,cfg(tid));}
   const result=cfg(tid);if(tid===1&&delay)await new Promise(r=>setTimeout(r,delay));return json(res,result);
  }
  if(p==='/api/v1/minimax/test'){testCalls++;return json(res,{ok:true,analysis:{zh:'連線成功。',en:'Connection succeeded.'}});}
  if(p==='/api/v1/face-privacy/options')return json(res,{tenants,default_tenant_id:1,can_pick_tenant:true});
  if(p==='/api/v1/face-privacy')return json(res,{tenant_id:1,image_enabled:false,video_enabled:false,version:0,can_edit:true,runtime:{ready:false,reason:'face_runtime_missing',video_ready:false}});
  return json(res,{});
 }catch(e){return json(res,{detail:'Synthetic fixture error'},500);}
});
let browser,page,context,base,count=0,nav=0;const errors=[];
async function check(name,fn){await fn();count++;console.log('PASS '+name);}
async function open(){await page.goto(base+'/?mmqa='+(++nav)+'#minimax');await page.waitForFunction(()=>MM.settings!==null,{},{timeout:10000});}
async function run(){
 await new Promise(r=>server.listen(0,'127.0.0.1',r));base='http://127.0.0.1:'+server.address().port;
 browser=await pw.chromium.launch({executablePath:process.env.VISIONCORE_CHROME||'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true});
 context=await browser.newContext({viewport:{width:1440,height:1000}});
 await context.route('**/*',route=>route.request().url().startsWith(base)?route.continue():route.abort());
 await context.addInitScript(()=>{window.EventSource=class{constructor(){window.__stream=this;}close(){}};window.__emit=m=>window.__stream?.onmessage?.({data:JSON.stringify(m)});});
 page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
 await check('AI Image Analysis labels retain the existing connection settings and default off',async()=>{await open();await page.evaluate(()=>VisionI18n.setLanguage('zh-HK'));assert.equal(await page.locator('#navMinimax').innerText(),'AI圖片分析');assert.equal(await page.locator('#p-minimax h2').innerText(),'AI圖片分析');assert.equal(await page.locator('#p-minimax h3').innerText(),'AI圖片分析');assert.equal(await page.locator('#navMinimax').isVisible(),true);assert.equal(await page.locator('#mmEnabled').isChecked(),false);assert.equal(await page.locator('#mmKey').inputValue(),'');assert.equal(await page.locator('#mmSave').isDisabled(),true);assert.equal(await page.locator('#mmTest').isDisabled(),true);});
 await check('Chinese and English switch preserves the unsaved key, model and switch',async()=>{await page.locator('#mmKey').fill('fixture-key');await page.locator('label.fp-switch:has(#mmEnabled)').click();await page.locator('#mmModel').selectOption('MiniMax-M3.1-Flash');await page.evaluate(()=>VisionI18n.setLanguage('en'));assert.equal(await page.locator('#navMinimax').innerText(),'AI Image Analysis');assert.equal(await page.locator('#p-minimax h2').innerText(),'AI Image Analysis');assert.equal(await page.locator('#p-minimax h3').innerText(),'AI Image Analysis');assert.equal(await page.locator('#mmKey').inputValue(),'fixture-key');assert.equal(await page.locator('#mmEnabled').isChecked(),true);assert.match(await page.locator('#p-minimax').textContent(),/future|new events/);assert.equal(await page.locator('#mmSave').isEnabled(),true);});
 await check('Saving posts scoped settings then clears the secret field',async()=>{await page.locator('#mmSave').click();await page.waitForFunction(()=>MM.settings?.version===1&&!MM.busy);const body=posts.at(-1).body;assert.equal(body.tenant_id,1);assert.equal(body.api_key,'fixture-key');assert.equal(body.model,'MiniMax-M3.1-Flash');assert.equal(await page.locator('#mmKey').inputValue(),'');assert.equal(await page.locator('#mmTest').isEnabled(),true);});
 await check('Test connection uses only the saved-configuration endpoint',async()=>{await page.locator('#mmTest').click();await page.waitForFunction(()=>!MM.busy);assert.equal(testCalls,1);assert.match(await page.locator('#mmMessage').textContent(),/succeeded/);});
 await check('API key is not repopulated on page reload',async()=>{await open();assert.equal(await page.locator('#mmKey').inputValue(),'');assert.match(await page.locator('#mmKeyState').textContent(),/saved/);});
 await check('Save conflict retains draft data without overwriting the saved state',async()=>{conflict=true;await page.locator('#mmKey').fill('new-draft');await page.locator('#mmSave').click();await page.waitForFunction(()=>!MM.busy);assert.equal(await page.locator('#mmKey').inputValue(),'new-draft');assert.match(await page.locator('#mmMessage').textContent(),/Another account/);conflict=false;});
 await check('Rapid tenant changes ignore delayed old responses and clear keys',async()=>{delay=250;await page.evaluate(()=>{void loadMinimaxSettings(1);document.querySelector('#mmTenant').value='2';void loadMinimaxSettings(2);});await page.waitForFunction(()=>MM.settings?.tenant_id===2);await page.waitForTimeout(350);assert.equal(await page.evaluate(()=>MM.settings.tenant_id),2);assert.equal(await page.locator('#mmKey').inputValue(),'');delay=0;});
 await check('Feature permission dialog contains a scoped MiniMax card',async()=>{await page.evaluate(()=>go('users'));await page.waitForFunction(()=>FACE_USERS.length>0);await page.evaluate(()=>openFacePermissions(2));assert.equal(await page.locator('#fpUserMinimax').isChecked(),false);await page.locator('#fpUserMinimax').check();await page.locator('#fpPermissionSave').click();await page.waitForFunction(()=>document.querySelector('#facePermissionsModal').hidden);assert.equal(posts.at(-1).body.minimax_access,true);});
 await check('Analysis results retain bilingual descriptions without the provider/model status line',async()=>{await page.evaluate(()=>go('events'));await page.waitForFunction(()=>DETAIL_DATA?.id===103);assert.match(await page.locator('#eventMeta').textContent(),/A person is standing nearby/);assert.doesNotMatch(await page.locator('#eventMeta').textContent(),/MiniMax|Original record preserved/i);await page.evaluate(()=>VisionI18n.setLanguage('zh-HK'));assert.match(await page.locator('#eventMeta').textContent(),/一人站在旁邊/);assert.doesNotMatch(await page.locator('#eventMeta').textContent(),/MiniMax|原始記錄已保留/);assert.match(await page.locator('[data-event-original-panel]').textContent(),/來源原文，不得改寫/);});
 await check('A settings change leaves historical media DOM and source intact',async()=>{await page.evaluate(()=>{const host=document.querySelector('#stageVideo');host.innerHTML='<video id="historyVideo"></video>';const v=document.querySelector('#historyVideo');v.src='/history-fixture';window.__historyVideo=v;});const before=requests.filter(x=>x==='/api/v1/events/103').length;await page.evaluate(()=>__emit({type:'privacy.settings.changed',data:{tenant_id:1,version:99,image_enabled:true,video_enabled:true}}));await page.waitForTimeout(100);assert.equal(await page.evaluate(()=>document.querySelector('#historyVideo')===window.__historyVideo),true);assert.match(await page.locator('#historyVideo').getAttribute('src'),/history-fixture/);assert.equal(requests.filter(x=>x==='/api/v1/events/103').length,before);});
 await check('Delegated viewer has only its own tenant and support is read-only',async()=>{user={id:2,role:'viewer',tenant_id:1,minimax_access:true};await open();assert.equal(await page.locator('#mmTenantField').isVisible(),false);assert.equal(await page.locator('#mmTenant option').count(),1);user={id:3,role:'support',is_super:true,tenant_id:null};await open();assert.equal(await page.locator('#mmKey').isDisabled(),true);assert.equal(await page.locator('#mmTest').isDisabled(),true);});
 await check('Mobile layout fits and logout removes keys and old customer state',async()=>{user={id:1,role:'super_admin',is_super:true,tenant_id:null};await open();await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);const dir=path.join(ROOT,'tools/minimax-build');fs.mkdirSync(dir,{recursive:true});await page.screenshot({path:path.join(dir,'minimax-mobile.png')});await page.setViewportSize({width:1440,height:1000});await page.screenshot({path:path.join(dir,'minimax-desktop.png')});await page.locator('#mmKey').fill('ephemeral-draft');await page.evaluate(()=>showLogin());assert.equal(await page.locator('#mmKey').inputValue(),'');assert.equal(await page.evaluate(()=>MM.settings),null);});
 assert.deepEqual(errors,[]);console.log('\n'+count+' MiniMax/history browser checks passed.');
}
run().catch(e=>{console.error(e.stack||e);process.exitCode=1;}).finally(async()=>{await browser?.close();server.closeAllConnections?.();await new Promise(r=>server.close(r));});
