// 비교 평가 수집기: 전송 전 예약·응답 원본 우선 보존·사용량 누락 시 중단.
const fs=require('node:fs'); const path=require('node:path');
const root=path.resolve(__dirname,'../../..');
if(!process.argv.includes('--execute')){console.log('준비: python3 evaluation/v3/web/preflight.py\n유료 실행 승인 후: node evaluation/v3/web/browser-runner.cjs --execute');process.exit(0);}
const {chromium}=require(require.resolve('@playwright/test',{paths:[path.join(root,'frontend')]}));
const {installTurnCapture}=require('./capture-response.cjs');
const dir=path.resolve(root,JSON.parse(fs.readFileSync(path.join(root,'evaluation/v3/.cache/web-latest.json'),'utf8')).run_dir);
const crypto=require('node:crypto');
const preflight=JSON.parse(fs.readFileSync(dir+'/preflight.json','utf8'));
function checkFrozenInputs(){
 for(const [path,expected] of Object.entries(preflight.code_hashes)){if(crypto.createHash('sha256').update(fs.readFileSync(root+'/'+path)).digest('hex')!==expected)throw Error('Code changed; evaluation blocked');}
 for(const [path,expected] of Object.entries(preflight.set_hashes)){if(crypto.createHash('sha256').update(fs.readFileSync(root+'/'+path)).digest('hex')!==expected)throw Error('Comparison set changed; evaluation blocked');}
}
if(!fs.existsSync(dir+'/budget.json'))throw Error('Budget approval not recorded');
const ledgerPath=dir+'/budget.json';let ledger=fs.existsSync(ledgerPath)?JSON.parse(fs.readFileSync(ledgerPath,'utf8')):{attempted_turns:0,cost_usd:0,blocked:false};
const budgetLimit=ledger.budget_stop_usd,turnLimit=ledger.max_total_attempts;
if(!Number.isFinite(budgetLimit)||budgetLimit<=0||!Number.isInteger(turnLimit)||turnLimit<=0)throw Error('Invalid budget/call guard');
const base=preflight.base_url,projectId=preflight.project_id;
if(!['localhost','127.0.0.1','[::1]'].includes(new URL(base).hostname))throw Error('Local evaluation only');
let browser,page,rows=fs.existsSync(dir+'/observations.json')?JSON.parse(fs.readFileSync(dir+'/observations.json','utf8')):[],total=rows.length?rows[rows.length-1].total_cost_usd||0:0,blocked=ledger.blocked||ledger.in_flight||ledger.attempted_turns>=turnLimit||ledger.cost_usd+(ledger.unknown_cost_reserve_usd||0)>=budgetLimit;total=ledger.cost_usd;
(async()=>{
 browser=await chromium.launch({headless:true});
 page=await browser.newPage({viewport:{width:1280,height:900}});
 const capture=await installTurnCapture(page);
 await page.goto(base+'/login');
 const line=fs.readFileSync(root+'/.env','utf8').split('\n').find(x=>x.startsWith('SEED_PASSWORD='));
 if(!line)throw Error('기존 개발 환경의 SEED_PASSWORD가 필요합니다.');
 let pw=line.slice(line.indexOf('=')+1).trim().replace(/^(["'])(.*)\1$/,'$2');
 await page.locator('#li-email').fill(preflight.email);await page.locator('#li-pw').fill(pw);pw='';
 const authResponse=page.waitForResponse(r=>r.url().includes('/auth/login')&&r.request().method()==='POST',{timeout:20000}); await page.getByRole('button',{name:'로그인',exact:true}).click(); const auth=await authResponse; try{await page.waitForURL(u=>!u.pathname.startsWith('/login'),{timeout:5000});}catch{console.log(JSON.stringify({login_status:auth.status(),error:await page.locator('[role=alert]').innerText().catch(()=>'no visible error')}));await browser.close();process.exit(1);}
 console.log(JSON.stringify({ready:true,url:page.url()}));
 const rl=fs.readFileSync(dir+'/commands.jsonl','utf8').trim().split('\n');
 for await (const line of rl) {try{const c=JSON.parse(line);let out;
 if(blocked&&c.op!=='stop')throw Error('Previous failure blocked evaluation'); if(c.op==='new'){await page.route('**/api/ai/threads?*',async route=>{if(route.request().method()==='GET')await route.fulfill({status:200,contentType:'application/json',body:'[]'});else await route.continue();});await page.goto(base+'/projects/'+projectId+'/assistant?step=2');await page.getByRole('textbox',{name:'재재에게 물을 말'}).waitFor();await page.waitForTimeout(700);out={newConversation:true};}
 else if(c.op==='goto'){await page.goto(c.url);await page.waitForTimeout(1000);out={url:page.url(),text:(await page.locator('body').innerText()).slice(0,16000)};}
 else if(c.op==='inspect'){out={url:page.url(),text:(await page.locator('body').innerText()).slice(0,18000),fields:await page.locator('input,textarea,button').evaluateAll(es=>es.map(e=>({tag:e.tagName,type:e.type,text:e.innerText,placeholder:e.placeholder,aria:e.getAttribute('aria-label'),disabled:e.disabled})))};}
 else if(c.op==='get'){const r=await page.request.get(base+c.path);const data=await r.json();fs.writeFileSync(dir+'/project-before.json',JSON.stringify(data,null,2));out={status:r.status(),rev:data.rev,project_id:data.id};if(r.status()!==200)throw Error('Project unavailable');}
 else if(c.op==='click'){await page.getByRole(c.role||'button',{name:c.name,exact:true}).click();out={text:(await page.locator('body').innerText()).slice(0,16000)};}
 else if(c.op==='turn'){
  checkFrozenInputs();
  if(blocked||total+(ledger.unknown_cost_reserve_usd||0)>=budgetLimit||ledger.attempted_turns>=turnLimit)throw Error('Budget/call guard blocked');
  if(rows.some(x=>x.id===c.id))throw Error('Duplicate ID blocked'); if(rows.length>=turnLimit)throw Error('Turn limit');
  if(!/^[A-Za-z0-9_-]+\/[1-9][0-9]*$/.test(c.id))throw Error('Invalid evaluation ID');
  const outputBase=dir+'/'+c.id.replaceAll('/','-');
  const box=page.getByRole('textbox',{name:c.box}); await box.fill(c.text);
  const responsePromise=capture.waitFor(c.text,outputBase);
  ledger.attempted_turns++;ledger.in_flight=c.id;fs.writeFileSync(ledgerPath,JSON.stringify(ledger,null,2));
  const start=Date.now();await page.getByRole('button',{name:'보내기',exact:true}).click();
  const captured=await responsePromise;const raw=captured.raw;
  const events=raw.split(/\n\n/).map(s=>{let event=s.match(/^event:\s*(.+)$/m)?.[1];let data=s.match(/^data:\s*(.+)$/m)?.[1];try{return {event,data:JSON.parse(data)}}catch{return null}}).filter(Boolean);
  const analysis=events.find(e=>e.event==='local_analysis')?.data; const done=events.find(e=>e.event==='done')?.data;
  const usage=analysis?.usage_diagnostics;const cost=usage?.usage?.cost_usd;
  if(typeof cost==='number')total+=cost;else blocked=true;
  if(captured.status!==200)blocked=true; if(!Array.isArray(analysis?.searches)||analysis.searches.some(s=>typeof s.elapsed_ms!=="number"||!Number.isFinite(s.elapsed_ms)))blocked=true;
  if(!usage?.usage_complete||usage?.failed_attempts||usage?.unobserved_calls||typeof cost!=='number'||!analysis?.decisions||!done||done.mode!=='llm')blocked=true;
  await page.waitForTimeout(300);
  ledger.cost_usd=total;ledger.blocked=blocked;ledger.in_flight=null;fs.writeFileSync(ledgerPath,JSON.stringify(ledger,null,2));
  const req=captured.request; const prior=rows.at(-1); const nth=Number(c.id.split('/')[1]); if(req.text!==c.text||req.context?.screen!==preflight.screen||req.context?.project_id!==projectId||(nth===1?req.chat_id!==null:req.chat_id!==prior?.done?.chat_id))blocked=true; const row={id:c.id,text:c.text,status:captured.status,browser_ms:captured.captured_at-start,response_timings:captured.timings,request:req,analysis,done,ui:await page.locator('body').innerText(),total_cost_usd:total,blocked};rows.push(row);ledger.blocked=blocked;fs.writeFileSync(ledgerPath,JSON.stringify(ledger,null,2));
  fs.writeFileSync(dir+'/observations.json',JSON.stringify(rows,null,2));
  await page.screenshot({path:dir+'/'+c.id.replaceAll('/','-')+'.png',fullPage:true});
  out={id:row.id,status:row.status,mode:row.done?.mode,route:row.done?.route,provider_attempts:usage?.attempt_count,total_cost_usd:total,blocked};
 }else if(c.op==='stop'){ledger.blocked=true;ledger.collection_complete=rows.length===turnLimit&&!blocked;fs.writeFileSync(ledgerPath,JSON.stringify(ledger,null,2));await browser.close();console.log(JSON.stringify({stopped:true,turns:rows.length,total,blocked}));process.exit(0)}
 console.log(JSON.stringify(out));
 }catch(e){blocked=true;ledger.blocked=true;fs.writeFileSync(ledgerPath,JSON.stringify(ledger,null,2));console.log(JSON.stringify({blocked,error:'수집 실패. 장부와 부분 결과를 보존하고 재전송하지 마세요.'}));await browser.close();process.exit(1);}}
})().catch(async()=>{ledger.blocked=true;fs.writeFileSync(ledgerPath,JSON.stringify(ledger,null,2));if(browser)await browser.close();console.error('평가 실행 실패. 로그인/브라우저/로컬 서버를 확인하고 부분 결과를 보존하세요.');process.exitCode=1;});
