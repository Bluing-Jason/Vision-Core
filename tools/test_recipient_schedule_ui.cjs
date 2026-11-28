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
async function recipientTime(ch,i){await page.locator(`#nt-${ch}-rows .nt-recipient-time`).nth(i).evaluate(n=>n.open=true);}
async function custom(ch,i){await recipientTime(ch,i);await page.locator(`#nt-${ch}-time-body-${i} .nt-recipient-time-mode`).selectOption('custom');}
async function setTime(ch,i,part,value){const input=page.locator(`#nt-${ch}-time-body-${i} .nt-recipient-${part}`).first();await input.fill(value);await input.press('Tab');}
async function run(){
 await new Promise(r=>server.listen(0,'127.0.0.1',r));base='http://127.0.0.1:'+server.address().port;
 browser=await pw.chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true});
 page=await browser.newPage({viewport:{width:1440,height:1100}});
 await page.route('**/*',route=>{if(route.request().url().startsWith(base))return route.continue();external.push(route.request().url());return route.abort();});
 await page.addInitScript(()=>window.EventSource=class{close(){}});page.on('pageerror',e=>errors.push(e.message));
 await check('Every Email/Telegram recipient has an empty note and inherited schedule by default',async()=>{
  await open();assert.equal(await page.locator('#nt-telegram-note-0').inputValue(),'');assert.equal(await page.locator('#nt-email-note-0').inputValue(),'');
  await recipientTime('telegram',0);assert.equal(await page.locator('#nt-telegram-time-body-0 .nt-recipient-time-mode').inputValue(),'inherit');
 });
 await check('Recipient notes are escaped and survive row rerender without creating markup',async()=>{
  await page.locator('#nt-telegram-note-0').fill('張先生／日班');await page.locator('#nt-telegram-note-1').fill('夜班保安組');
  await page.locator('#nt-email-note-0').fill('<img src=x onerror="window.__noteXss=1">');
  await page.evaluate(()=>ntRenderRows('email'));assert.equal(await page.locator('#nt-email-note-0').inputValue(),'<img src=x onerror="window.__noteXss=1">');
  assert.equal(await page.locator('#nt-email-rows img').count(),0);assert.equal(await page.evaluate(()=>window.__noteXss),undefined);
 });
 await check('Two Telegram IDs and Email can have independent daytime/overnight windows',async()=>{
  await custom('telegram',0);await custom('telegram',1);await setTime('telegram',1,'start','20:00');await setTime('telegram',1,'end','08:00');
  await custom('email',0);await setTime('email',0,'start','12:00');await setTime('email',0,'end','16:00');
  assert.deepEqual(await page.evaluate(()=>NT_ROWS.telegram.map(r=>[r.schedule.slots[0].start,r.schedule.slots[0].end])),[['09:00','18:00'],['20:00','08:00']]);
 });
 await check('Language and camera changes preserve all notes and custom schedule drafts',async()=>{
  await choose('telegram',0,'selected');await camera('telegram',0,11);await page.locator('#nt-telegram-language-0').selectOption('en');
  await page.locator('#nt-telegram-token').fill('123:UNSAVED_DRAFT');const before=await page.evaluate(()=>structuredClone(NT_ROWS));
  await page.evaluate(()=>VisionI18n.setLanguage('en'));assert.deepEqual(await page.evaluate(()=>NT_ROWS),before);
  await recipientTime('telegram',0);assert.equal(await page.locator('#nt-telegram-time-body-0 .nt-recipient-time-mode option:checked').innerText(),'Custom recipient schedule');
  assert.equal(await page.locator('#nt-telegram-note-0').inputValue(),'張先生／日班');
 });
 await check('Invalid custom weekdays prevent a save without losing the note',async()=>{
  await page.evaluate(()=>NT_ROWS.telegram[0].schedule.slots[0].days=[]);const n=posts.length;await save('telegram');assert.equal(posts.length,n);
  assert.equal(await page.locator('#nt-telegram-note-0').inputValue(),'張先生／日班');await page.evaluate(()=>NT_ROWS.telegram[0].schedule.slots[0].days=[0,1,2,3,4]);
 });
 await check('Save sends note, language, camera scope and separate windows together',async()=>{
  await save('telegram');const b=posts.at(-1).body;assert.equal(b.recipient_entries[0].note,'張先生／日班');assert.equal(b.recipient_entries[1].note,'夜班保安組');
  assert.equal(b.recipient_entries[0].language,'en');assert.deepEqual(b.recipient_entries[0].camera_keys,[key(11)]);assert.equal(b.recipient_entries[1].schedule.slots[0].start,'20:00');
  assert.equal(await page.locator('#nt-telegram-token').inputValue(),'');assert.equal(await page.evaluate(()=>NT_ROWS.email[0].schedule.slots[0].start),'12:00');
 });
 await check('Reload restores saved notes/windows and independent 24/7 is available',async()=>{
  await open();assert.equal(await page.locator('#nt-telegram-note-1').inputValue(),'夜班保安組');await recipientTime('telegram',1);
  assert.equal(await page.locator('#nt-telegram-time-body-1 .nt-recipient-start').inputValue(),'20:00');
  await page.locator('#nt-telegram-time-body-1 .nt-recipient-time-enabled').uncheck();assert.equal(await page.evaluate(()=>NT_ROWS.telegram[1].schedule.enabled),false);
 });
 await check('Explicit inherit removes the override while retaining the identifying note',async()=>{
  await recipientTime('telegram',0);await page.locator('#nt-telegram-time-body-0 .nt-recipient-time-mode').selectOption('inherit');await save('telegram');
  assert.equal(posts.at(-1).body.recipient_entries[0].schedule,null);assert.equal(posts.at(-1).body.recipient_entries[0].note,'張先生／日班');
 });
 await check('Conflicts preserve new note and timing drafts',async()=>{
  conflict=true;await page.locator('#nt-telegram-note-0').fill('New unsaved note');await save('telegram');
  assert.equal(await page.locator('#nt-telegram-note-0').inputValue(),'New unsaved note');assert.equal(await page.evaluate(()=>NT_ROWS.telegram[1].schedule.enabled),false);conflict=false;
 });
 await check('Desktop and mobile recipient cards fit with note and timing editors',async()=>{
  await page.locator('#nt-telegram-note-0').fill('張先生／日班');await custom('telegram',0);await page.evaluate(()=>document.querySelectorAll('.toast').forEach(n=>n.remove()));
  const dir=path.join(ROOT,'tools/minimax-build');await page.locator('#nt-telegram-rows .nt-row').first().screenshot({path:path.join(dir,'recipient-schedule-desktop.png')});
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  await page.locator('#nt-telegram-rows .nt-row').first().screenshot({path:path.join(dir,'recipient-schedule-mobile.png')});await page.setViewportSize({width:1440,height:1100});
 });
 await check('Customer switching and logout clear identifying and timing drafts',async()=>{
  delay=250;await page.evaluate(()=>{document.querySelector('#ntTenant').value='1';void loadNotificationSettings();document.querySelector('#ntTenant').value='2';void loadNotificationSettings();});
  await page.waitForFunction(()=>NT_CAMERAS.length===1&&NT_CAMERAS[0].id===21);await page.waitForTimeout(350);
  assert.equal(await page.locator('#nt-telegram-note-0').inputValue(),'');assert.equal(await page.evaluate(()=>NT_ROWS.telegram[0].schedule),null);
  await page.evaluate(()=>showLogin());assert.deepEqual(await page.evaluate(()=>NT_ROWS),{email:[],telegram:[]});assert.equal(await page.locator('#nt-telegram-note-0').count(),0);
 });
 assert.deepEqual(errors,[]);assert.deepEqual(external,[]);console.log('\n'+count+' recipient note/schedule browser checks passed.');
}
run().catch(e=>{console.error(e.stack||e);process.exitCode=1;}).finally(async()=>{await browser?.close();server.closeAllConnections?.();await new Promise(r=>server.close(r));});
