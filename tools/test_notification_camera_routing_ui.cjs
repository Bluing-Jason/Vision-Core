'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),http=require('node:http'),path=require('node:path');
const ROOT=path.resolve(__dirname,'..');
const pw=require(path.join(process.env.VISIONCORE_NODE_MODULES||path.join(process.env.USERPROFILE,'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'),'playwright'));
const key=id=>id+':'+String(id).padStart(24,'0');
const tenants=[{id:1,name:'Customer A',status:'active'},{id:2,name:'Customer B',status:'active'}];
const cameras={1:[{id:11,key:key(11),name:'CAM1',source_vid:'01',server_name:'Device A'},
 {id:12,key:key(12),name:'CAM2',source_vid:'02',server_name:'Device A'},
 {id:13,key:key(13),name:'CAM1',source_vid:'01',server_name:'Device B'}],
 2:[{id:21,key:key(21),name:'Private camera B',source_vid:'01',server_name:'Device C'}]};
let user={id:1,username:'qa_admin',display_name:'QA Admin',role:'super_admin',is_super:true,tenant_id:null};
let posts=[],requests=[],delay=0,conflict=false,failCameras=false,nav=0;
const stored=new Map();
function settings(tid){
 if(!stored.has(tid))stored.set(tid,{email:{enabled:true,event_types:[],include_synced:false,version:0,recipients:['a@example.invalid'],recipient_entries:[{address:'a@example.invalid',enabled:true,alerts:true}],host:'smtp.invalid',port:587,security:'starttls',username:'',sender:'qa@example.invalid',password_configured:true},
 telegram:{enabled:true,event_types:[],include_synced:false,version:0,recipients:['-101','-102'],recipient_entries:[{address:'-101',enabled:true,alerts:true},{address:'-102',enabled:true,alerts:true}],bot_token_configured:true}});
 return stored.get(tid);
}
function json(res,value,status=200){res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(value));}
const server=http.createServer(async(req,res)=>{
 try {
  const url=new URL(req.url,'http://localhost'),p=url.pathname;let raw='';for await(const c of req)raw+=c;const body=raw?JSON.parse(raw):null;
  requests.push({p,body});
  if(!p.startsWith('/api/')){const file=path.resolve(ROOT,'static',p==='/'?'index.html':p.slice(1));if(!file.startsWith(path.join(ROOT,'static')+path.sep)||!fs.existsSync(file)){res.writeHead(404);return res.end();}res.writeHead(200,{'Content-Type':file.endsWith('.js')?'text/javascript':'text/html'});return res.end(fs.readFileSync(file));}
  if(p==='/api/v1/me')return json(res,user);
  if(p==='/api/v1/auth/logout')return json(res,{ok:true});
  if(p==='/api/v1/tenants')return json(res,{tenants:user.tenant_id?tenants.filter(t=>t.id===user.tenant_id):tenants});
  if(p==='/api/v1/devices')return json(res,{devices:[]});
  if(p==='/api/v1/events')return json(res,{events:[],total:0});
  if(p==='/api/v1/dashboard/summary')return json(res,{events_24h:0,pending:0,high_severity_24h:0,incomplete:0,queue_depth:0,devices:{online:0,offline:0},hourly:[],types_24h:[]});
  const tid=Number(url.searchParams.get('tenant_id')||1);
  if(p==='/api/v1/notifications/cameras'){
   if(tid===1&&delay)await new Promise(r=>setTimeout(r,delay));
   if(failCameras)return json(res,{detail:'無法載入鏡頭通道，請重新載入通知設定後再試'},503);
   return json(res,{cameras:cameras[tid]});
  }
  if(p==='/api/v1/notifications/settings')return json(res,settings(tid));
  if(p.startsWith('/api/v1/notifications/settings/')){
   const ch=p.split('/').at(-1);posts.push({tid,ch,body});
   if(conflict)return json(res,{detail:'設定已被其他人修改，請重新載入'},409);
   const next={...settings(tid)[ch],...body,version:settings(tid)[ch].version+1};delete next.password;delete next.bot_token;
   settings(tid)[ch]=next;return json(res,next);
  }
  if(p==='/api/v1/notifications/logs')return json(res,{logs:[],total:0});
  if(p.startsWith('/api/v1/notifications/test/'))return json(res,{message:'測試通知已排隊，請查看發送紀錄'});
  return json(res,{});
 }catch(e){json(res,{detail:'Synthetic fixture error'},500);}
});
let browser,page,base,count=0;const errors=[],external=[];
async function check(name,fn){await fn();count++;console.log('PASS '+name);}
async function open(){await page.goto(base+'/?cameraqa='+(++nav)+'#notifications');await page.waitForFunction(()=>NT!==null,{},{timeout:10000});}
async function scope(ch,i){await page.locator(`#nt-${ch}-rows .nt-scope`).nth(i).evaluate(n=>n.open=true);}
async function choose(ch,i,mode){await scope(ch,i);await page.locator(`#nt-${ch}-scope-mode-${i}`).selectOption(mode);}
async function camera(ch,i,id,checked=true){await page.locator(`#nt-${ch}-scope-body-${i} input[data-camera-key="${key(id)}"]`).setChecked(checked);}
async function save(ch){await page.evaluate(ch=>saveNotification(ch,document.querySelector('#nt-'+ch+'-rows').parentElement.querySelector('button.btn.primary')),ch);}
async function run(){
 await new Promise(r=>server.listen(0,'127.0.0.1',r));base='http://127.0.0.1:'+server.address().port;
 browser=await pw.chromium.launch({executablePath:'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',headless:true});
 page=await browser.newPage({viewport:{width:1440,height:1100}});
 await page.route('**/*',async route=>{if(!route.request().url().startsWith(base)){external.push(route.request().url());return route.abort();}return route.continue();});
 await page.addInitScript(()=>{window.EventSource=class {constructor(){}close(){}}});page.on('pageerror',e=>errors.push(e.message));
 await check('Existing recipients default to all cameras and names include device and exact VID',async()=>{
  await open();assert.equal(await page.locator('#nt-telegram-scope-summary-0').textContent(),'全部通道');
  assert.equal(await page.locator('#nt-telegram-language-0').inputValue(),'zh-Hant');
  await choose('telegram',0,'selected');const text=await page.locator('#nt-telegram-scope-body-0').textContent();
  assert.match(text,/Device A · CAM1 \[VID 01\]/);assert.match(text,/Device B · CAM1 \[VID 01\]/);
  assert.equal(await page.locator('#nt-telegram-scope-body-0 [data-camera-key]').count(),3);
 });
 await check('An empty selected scope is rejected locally instead of widening delivery',async()=>{
  const before=posts.length;await save('telegram');assert.equal(posts.length,before);
  assert.match(await page.locator('.toast').last().textContent(),/至少選擇/);
 });
 await check('Each recipient and Email/Telegram have independent multiple-camera selections',async()=>{
  await camera('telegram',0,11);await camera('telegram',0,13);
  await choose('telegram',1,'selected');await camera('telegram',1,12);
  await choose('email',0,'selected');await camera('email',0,12);
  await page.locator('#nt-telegram-language-0').selectOption('en');
  await page.locator('#nt-telegram-language-1').selectOption('zh-Hant');
  await page.locator('#nt-email-language-0').selectOption('en');
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.telegram.map(r=>r.language)),['en','zh-Hant']);
  assert.equal(await page.evaluate(()=>NT_ROWS.email[0].language),'en');
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.telegram.map(r=>r.camera_keys)),[[key(11),key(13)],[key(12)]]);
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.email[0].camera_keys),[key(12)]);
 });
 await check('Language switching preserves source names, scopes, search, switches and unsaved credentials',async()=>{
  await page.locator('#nt-email-password').fill('unsaved-smtp-fixture');await page.locator('#nt-telegram-token').fill('123:unsaved-fixture');
  await page.locator('#nt-telegram-scope-body-0 .nt-camera-search').fill('Device B');
  const before=await page.evaluate(()=>structuredClone(NT_ROWS));
  await page.evaluate(()=>VisionI18n.setLanguage('en'));
  assert.equal(await page.locator('#nt-telegram-scope-summary-0').textContent(),'Selected cameras (2)');
  assert.equal(await page.locator('#nt-telegram-scope-mode-0').inputValue(),'selected');
  assert.deepEqual(await page.evaluate(()=>NT_ROWS),before);
  assert.equal(await page.locator('#nt-email-password').inputValue(),'unsaved-smtp-fixture');
  assert.equal(await page.locator('#nt-telegram-token').inputValue(),'123:unsaved-fixture');
  assert.equal(await page.locator('#nt-telegram-scope-body-0 .nt-camera-search').inputValue(),'Device B');
  assert.equal(await page.locator('#nt-telegram-scope-body-0 .nt-camera-option:visible').count(),1);
 });
 await check('Saving sends scoped identities without changing the other channel draft',async()=>{
  await save('telegram');const sent=posts.at(-1);
  assert.equal(sent.tid,1);assert.equal(sent.ch,'telegram');assert.equal(sent.body.bot_token,'123:unsaved-fixture');
  assert.deepEqual(sent.body.recipient_entries.map(r=>r.camera_keys),[[key(11),key(13)],[key(12)]]);
  assert.deepEqual(sent.body.recipient_entries.map(r=>r.language),['en','zh-Hant']);
  assert.equal(await page.locator('#nt-telegram-token').inputValue(),'');
  assert.equal(await page.locator('#nt-email-password').inputValue(),'unsaved-smtp-fixture');
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.email[0].camera_keys),[key(12)]);
 });
 await check('Explicit All cameras clears a saved restriction and reload restores saved selections',async()=>{
  await choose('telegram',0,'all');await save('telegram');assert.equal(posts.at(-1).body.recipient_entries[0].camera_keys,null);
  await open();await scope('telegram',1);assert.equal(await page.locator('#nt-telegram-scope-mode-1').inputValue(),'selected');
  assert.equal(await page.locator('#nt-telegram-language-0').inputValue(),'en');
  assert.equal(await page.locator(`#nt-telegram-scope-body-1 [data-camera-key="${key(12)}"]`).isChecked(),true);
 });
 await check('Save conflicts preserve the recipient selections and credential draft',async()=>{
  conflict=true;await page.locator('#nt-telegram-token').fill('123:conflict-fixture');await camera('telegram',1,13);
  await save('telegram');assert.equal(await page.locator('#nt-telegram-token').inputValue(),'123:conflict-fixture');
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.telegram[1].camera_keys),[key(12),key(13)]);conflict=false;
 });
 await check('Refreshing camera options preserves drafts and marks removed channels without choosing All',async()=>{
  cameras[1]=cameras[1].filter(c=>c.id!==12);
  await page.evaluate(()=>ntReloadCameras(document.querySelector('#ntSettings button[onclick="ntReloadCameras(this)"]')));
  await scope('telegram',1);assert.match(await page.locator('#nt-telegram-scope-body-1').textContent(),/Removed or replaced camera/);
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.telegram[1].camera_keys),[key(12),key(13)]);
  assert.equal(await page.locator('#nt-telegram-token').inputValue(),'123:conflict-fixture');
 });
 await check('Rapid customer changes discard delayed old options and remove prior credentials',async()=>{
  delay=300;await page.evaluate(()=>{document.querySelector('#ntTenant').value='1';void loadNotificationSettings();document.querySelector('#ntTenant').value='2';void loadNotificationSettings();});
  await page.waitForFunction(()=>NT_CAMERAS.length===1&&NT_CAMERAS[0].id===21);await page.waitForTimeout(400);
  assert.equal(await page.locator('#ntTenant').inputValue(),'2');assert.equal(await page.evaluate(()=>NT_CAMERAS[0].id),21);
  assert.equal(await page.locator('#nt-telegram-token').inputValue(),'');delay=0;
 });
 await check('A failed camera request does not expose an editable unrestricted form',async()=>{
  failCameras=true;await page.evaluate(()=>loadNotificationSettings());
  assert.equal(await page.evaluate(()=>NT),null);assert.equal(await page.locator('#nt-telegram-rows').count(),0);
  assert.match(await page.locator('#ntSettings').textContent(),/could not be loaded/);failCameras=false;
 });
 await check('Customer administrators only see their own customer and the mobile page fits',async()=>{
  user={id:4,role:'customer_admin',is_super:false,tenant_id:1,username:'qa_customer_admin'};await open();
  assert.equal(await page.locator('#ntTenant option').count(),1);await choose('telegram',0,'selected');await camera('telegram',0,13);
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  const dir=path.join(ROOT,'tools/minimax-build');await page.locator('#nt-telegram-rows .nt-row').first().screenshot({path:path.join(dir,'camera-routing-mobile.png')});
  await page.setViewportSize({width:1440,height:1100});await page.locator('#nt-telegram-rows').screenshot({path:path.join(dir,'camera-routing-desktop.png')});
 });
 await check('Logout clears options, selections and secret DOM and ignores delayed settings responses',async()=>{
  delay=250;await page.evaluate(()=>{void loadNotificationSettings();showLogin();});await page.waitForTimeout(350);
  assert.equal(await page.evaluate(()=>NT),null);assert.deepEqual(await page.evaluate(()=>NT_CAMERAS),[]);
  assert.deepEqual(await page.evaluate(()=>NT_ROWS),{email:[],telegram:[]});assert.equal(await page.locator('#nt-email-password').count(),0);
 });
 assert.deepEqual(errors,[]);assert.deepEqual(external,[]);console.log('\n'+count+' camera-routing browser checks passed.');
}
run().catch(e=>{console.error(e.stack||e);process.exitCode=1;}).finally(async()=>{await browser?.close();server.closeAllConnections?.();await new Promise(r=>server.close(r));});
