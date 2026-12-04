const fs=require('fs'),vm=require('vm'),assert=require('assert');
class Element{
 constructor(){this.hidden=false;this.value='';this.children=[];this.listeners={};this.textContent='';this.disabled=false;}
 addEventListener(event,handler){this.listeners[event]=handler;}
 append(...items){this.children.push(...items);}
 replaceChildren(){this.children=[];}
 focus(){}
}
const elems={};const timers=[];const storage=new Map();const calls=[];
let mode='ok',state={question:1,generation:1,open:true},attempt=0;
const questions=[1,2].map(number=>({number,title:'示例题'+number,choices:'ABCDEFG'.split('').map(key=>({key,label:key,description:'说明'}))}));
const ctx={URLSearchParams,AbortController,Uint8Array,crypto:require('crypto').webcrypto,Date,Math,console,
 location:{search:'?session=test',hash:'',pathname:'/meeting-poll/'},
 history:{replaceState(_a,_b,url){ctx.location.hash=url==='#thanks'?'#thanks':'';}},
 document:{getElementById(id){return elems[id]??=(new Element());},createElement(){return new Element();}},
 localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v)},
 sessionStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
 setTimeout(fn,ms){timers.push({fn,ms});return timers.length;},clearTimeout(){},
 fetch:async(url,opts)=>{
  calls.push({url,body:opts?.body});
  if(url.endsWith('questions.json'))return{ok:true,status:200,json:async()=>questions};
  if(url.includes('/api/state'))return{ok:true,status:200,json:async()=>state};
  attempt++;
  if(mode==='busy'&&attempt===1)return{ok:false,status:503,headers:{get:()=>1},json:async()=>({error:'busy'})};
  if(mode==='reject')return{ok:false,status:400,headers:{get:()=>null},json:async()=>({error:'请重新作答'})};
  if(mode==='unconfirmed')return{ok:true,status:200,json:async()=>({})};
  return{ok:true,status:200,json:async()=>({ok:true})};
 }};
vm.createContext(ctx);vm.runInContext(require('child_process').execFileSync('python',['-c',"import ast,pathlib; t=ast.parse(pathlib.Path('meeting_poll.py').read_text()); a=next(n.value for n in t.body if isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id=='ASSETS' for x in n.targets)); print(ast.literal_eval(a)['phone.js'][0])"],{cwd:__dirname,encoding:'utf8'}),ctx);
const run=code=>vm.runInContext(code,ctx);const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 await tick();await run('poll()');assert.equal(elems['answer-page'].hidden,false);
 const input=elems.choices.children[6].children[0];input.checked=true;input.listeners.change();
 assert.equal(elems['other-box'].hidden,false);elems.other.value='中文自主填写';
 mode='reject';await elems.vote.listeners.submit({preventDefault(){}});
 assert.equal(elems['answer-page'].hidden,false);assert.notEqual(ctx.location.hash,'#thanks');
 mode='busy';attempt=0;let completed=false;
 const submission=elems.vote.listeners.submit({preventDefault(){}}).then(()=>completed=true);
 await tick();assert.equal(elems.submit.disabled,true);
 // Release only the retry delay, not the request abort or polling timer.
 const retry=timers.findLast(t=>t.ms>=800&&t.ms<=1200);assert(retry);retry.fn();await submission;
 assert(completed);assert.equal(ctx.location.hash,'#thanks');assert.equal(elems['answer-page'].hidden,true);
 assert.equal(elems['thanks-page'].hidden,false);
 const bodies=calls.filter(c=>c.url.endsWith('/api/vote')).slice(-2).map(c=>c.body);
 assert.equal(bodies[0],bodies[1]);assert.equal(JSON.parse(bodies[0]).other,'中文自主填写');
 await run('poll()');assert.equal(elems['thanks-page'].hidden,false);
 elems['edit-answer'].listeners.click();assert.equal(elems['answer-page'].hidden,false);
 mode='ok';await elems.vote.listeners.submit({preventDefault(){}});assert.equal(elems['thanks-page'].hidden,false);
 state={question:2,generation:1,open:true};await run('poll()');assert.equal(elems['answer-page'].hidden,false);
 assert.equal(elems['thanks-page'].hidden,true);assert(elems.title.textContent.includes('示例题2'));
 // A per-question reset must also leave the thank-you view, even on the same q.
 run('receipt={question:2,generation:1};showThanks()');state={question:2,generation:2,open:true};await run('poll()');
 assert.equal(elems['answer-page'].hidden,false);
 console.log('Passed: G same-question input, confirmed thank-you transition, rejection stays on form, immutable retry, edit, next question and reset. DOM was simulated.');
})().catch(e=>{console.error(e);process.exitCode=1;});
