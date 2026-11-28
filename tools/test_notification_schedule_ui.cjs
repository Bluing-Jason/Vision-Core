'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),http=require('node:http'),path=require('node:path');
const ROOT=path.resolve(__dirname,'..');
const pw=require(path.join(process.env.VISIONCORE_NODE_MODULES||path.join(process.env.USERPROFILE,'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'),'playwright'));
const tenants=[{id:1,name:'Customer A',status:'active'},{id:2,name:'Customer B',status:'active'}],saved=new Map();
let user={id:1,username:'qa',display_name:'QA Admin',role:'super_admin',is_super:true},posts=[],conflict=false,saveDelay=0,count=0;
function policy(tid){if(!saved.has(tid))saved.set(tid,{enabled:false,timezone:'Asia/Hong_Kong',slots:[],version:0,updated_at:null});return saved.get(tid);}
function settings(tid){return {schedule:policy(tid),email:{enabled:true,event_types:[],include_synced:false,version:0,recipients:['qa@example.invalid'],recipient_entries:[{address:'qa@example.invalid',enabled:true,alerts:true,language:'en'}],host:'smtp.invalid',port:587,security:'starttls',username:'',sender:'qa@example.invalid',password_configured:true},telegram:{enabled:true,event_types:[],include_synced:false,version:0,recipients:['-123'],recipient_entries:[{address:'-123',enabled:true,alerts:true,language:'en'}],bot_token_configured:true}};}
function json(res,value,status=200){res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(value));}
const server=http.createServer(async(req,res)=>{
 try{
  const u=new URL(req.url,'http://localhost'),p=u.pathname;let raw='';for await(const c of req)raw+=c;const body=raw?JSON.parse(raw):null,tid=Number(u.searchParams.get('tenant_id')||1);
  if(!p.startsWith('/api/')){const f=path.resolve(ROOT,'static',p==='/'?'index.html':p.slice(1));if(!f.startsWith(path.join(ROOT,'static')+path.sep)||!fs.existsSync(f)){res.writeHead(404);return res.end();}res.writeHead(200,{'Content-Type':f.endsWith('.js')?'text/javascript':'text/html'});return res.end(fs.readFileSync(f));}
  if(p==='/api/v1/me')return json(res,user);
  if(p==='/api/v1/tenants')return json(res,{tenants:user.tenant_id?tenants.filter(t=>t.id===user.tenant_id):tenants});
  if(p==='/api/v1/notifications/cameras')return json(res,{cameras:[]});
  if(p==='/api/v1/notifications/settings')return json(res,settings(tid));
  if(p==='/api/v1/notifications/logs')return json(res,{logs:[],total:0});
  if(p==='/api/v1/notifications/schedule'){
   posts.push({tid,body});if(conflict)return json(res,{detail:'通知時段已被其他人修改，請重新載入'},409);
   const value={...body,version:body.version+1,updated_at:'2026-11-09T00:00:00Z',slots:body.slots.map(r=>({...r,...(r.all_day?{start:'00:00',end:'00:00'}:{})}))};saved.set(tid,value);
   if(saveDelay)await new Promise(r=>setTimeout(r,saveDelay));return json(res,value);
  }
  if(p==='/api/v1/devices')return json(res,{devices:[]});
  if(p==='/api/v1/events')return json(res,{events:[],total:0});
  if(p==='/api/v1/dashboard/summary')return json(res,{events_24h:0,pending:0,high_severity_24h:0,incomplete:0,queue_depth:0,devices:{online:0,offline:0},hourly:[],types_24h:[]});
  return json(res,{});
 }catch(e){json(res,{detail:'Synthetic fixture error'},500);}
});
let browser,page,base,nav=0;const errors=[],external=[];
async function check(name,fn){await fn();count++;console.log('PASS '+name);}
async function open(){await page.goto(base+'/?scheduleqa='+(++nav)+'#notifications');try{await page.waitForFunction(()=>NT_SCHEDULE!==null,{},{timeout:10000});}catch(e){console.error('Page errors:',errors);console.error(await page.locator('body').innerText());throw e;}}
async function days(index,selected){const row=page.locator('.nt-schedule-row').nth(index);for(let d=0;d<7;d++)await row.locator(`[data-schedule-day="${d}"]`).setChecked(selected.includes(d));}
async function time(index,part,value){const input=page.locator('.nt-schedule-row').nth(index).locator('.nt-schedule-'+part);await input.fill(value);await input.press('Tab');}
async function save(){await page.locator('#ntScheduleSave').click();await page.waitForFunction(()=>!document.querySelector('#ntScheduleSave').disabled);}
async function run(){
 await new Promise(r=>server.listen(0,'127.0.0.1',r));base='http://127.0.0.1:'+server.address().port;
 browser=await pw.chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true});
 page=await browser.newPage({viewport:{width:1440,height:1100}});
 await page.route('**/*',r=>{if(r.request().url().startsWith(base))return r.continue();external.push(r.request().url());return r.abort();});
 await page.addInitScript(()=>window.EventSource=class{close(){}});page.on('pageerror',e=>errors.push(e.message));
 await check('Customer-wide schedule defaults to all hours with editing disabled',async()=>{await open();assert.equal(await page.locator('#nt-schedule-enabled').isChecked(),false);assert.equal(await page.locator('#ntScheduleEditor').evaluate(n=>n.disabled),true);assert.match(await page.locator('#ntScheduleState').textContent(),/全天/);});
 await check('Enabling adds weekday defaults and supports Sunday overnight hours',async()=>{await page.locator('#nt-schedule-enabled').check();assert.equal(await page.locator('.nt-schedule-row').count(),1);await days(0,[6]);await time(0,'start','20:00');await time(0,'end','08:00');assert.deepEqual(await page.evaluate(()=>NT_SCHEDULE.slots[0].days),[6]);});
 await check('Interface language changes preserve schedule and notification credential drafts',async()=>{await page.locator('#nt-email-password').fill('SMTP_DRAFT_ONLY');await page.locator('#nt-telegram-token').fill('123:TG_DRAFT_ONLY');const before=await page.evaluate(()=>structuredClone(NT_SCHEDULE));await page.evaluate(()=>VisionI18n.setLanguage('en'));assert.deepEqual(await page.evaluate(()=>NT_SCHEDULE),before);assert.equal(await page.locator('#ntScheduleCard h3').innerText(),'Customer default notification schedule');assert.equal(await page.locator('#nt-email-password').inputValue(),'SMTP_DRAFT_ONLY');});
 await check('Multiple windows and per-day full-day mode keep canonical values',async()=>{await page.evaluate(()=>ntScheduleAdd());await days(1,[1]);await page.locator('.nt-schedule-all-day').nth(1).check();assert.equal(await page.locator('.nt-schedule-start').nth(1).isDisabled(),true);});
 await check('Empty weekdays are rejected locally without saving',async()=>{await days(1,[]);const n=posts.length;await save();assert.equal(posts.length,n);assert.match(await page.locator('.toast').last().innerText(),/Select at least one weekday/);await days(1,[1]);});
 await check('Saving sends only this customer schedule, preserves credential drafts and shows success',async()=>{await save();assert.equal(posts.at(-1).tid,1);const b=posts.at(-1).body;assert.equal(b.enabled,true);assert.equal(b.timezone,'Asia/Hong_Kong');assert.deepEqual(b.slots[0],{days:[6],start:'20:00',end:'08:00',all_day:false});assert.equal(b.slots[1].all_day,true);assert.doesNotMatch(JSON.stringify(b),/SMTP_DRAFT|TG_DRAFT/);assert.equal(await page.locator('#ntScheduleCard').count(),1);assert.equal(await page.locator('#nt-email-password').inputValue(),'SMTP_DRAFT_ONLY');assert.equal(await page.evaluate(()=>NT_SCHEDULE.version),1);});
 await check('All-day can be switched back and conflicts keep the unsaved schedule',async()=>{await page.locator('.nt-schedule-all-day').nth(1).uncheck();assert.equal(await page.locator('.nt-schedule-start').nth(1).inputValue(),'09:00');conflict=true;await time(0,'start','21:00');await save();assert.equal(await page.locator('.nt-schedule-start').first().inputValue(),'21:00');assert.match(await page.locator('.toast').last().innerText(),/Another user changed/);conflict=false;});
 await check('A delayed save response cannot overwrite another customer schedule',async()=>{saveDelay=350;await page.locator('#ntScheduleSave').click();await page.locator('#ntTenant').selectOption('2');await page.waitForFunction(()=>NT_SCHEDULE?.version===0&&document.querySelector('#ntTenant').value==='2');await page.waitForTimeout(450);assert.equal(await page.evaluate(()=>NT_SCHEDULE.enabled),false);assert.equal(await page.locator('#nt-telegram-token').inputValue(),'');saveDelay=0;});
 await check('Saved schedule reloads for its own customer and disabling keeps ranges',async()=>{await page.locator('#ntTenant').selectOption('1');await page.waitForFunction(()=>NT_SCHEDULE?.version===2);assert.equal(await page.locator('.nt-schedule-start').first().inputValue(),'21:00');await page.locator('#nt-schedule-enabled').uncheck();await save();assert.equal(saved.get(1).enabled,false);assert.equal(saved.get(1).slots.length,2);});
 await check('Mobile editor fits the viewport and exposes both notification channels',async()=>{await page.locator('#nt-schedule-enabled').check();await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);const dir=path.join(ROOT,'tools/minimax-build');await page.locator('#ntScheduleCard').screenshot({path:path.join(dir,'notification-schedule-mobile.png')});await page.setViewportSize({width:1440,height:1100});await page.locator('#ntScheduleCard').screenshot({path:path.join(dir,'notification-schedule-desktop.png')});assert.equal(await page.locator('#nt-email-language-0').inputValue(),'en');});
 await check('Logout clears schedule and ignores pending save responses',async()=>{saveDelay=250;await page.locator('#ntScheduleSave').click();await page.evaluate(()=>showLogin());await page.waitForTimeout(350);assert.equal(await page.evaluate(()=>NT_SCHEDULE),null);assert.equal(await page.locator('#ntScheduleCard').count(),0);});
 assert.deepEqual(errors,[]);assert.deepEqual(external,[]);console.log('\n'+count+' notification schedule browser checks passed.');
}
run().catch(e=>{console.error(e.stack||e);process.exitCode=1;}).finally(async()=>{await browser?.close();server.closeAllConnections?.();await new Promise(r=>server.close(r));});
