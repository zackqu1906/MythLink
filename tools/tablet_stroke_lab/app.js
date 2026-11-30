/* All recorded points are measured contacts; guides are never labels. */
'use strict';
const $ = id => document.getElementById(id);
const token = new URLSearchParams(location.hash.slice(1)).get('token') || '';
const tasks = [
  ['横向移位','依次轻点 1 → 2 → 3 → 4；点与点之间抬起手指。',[[[.2,.4]],[[.8,.4]],[[.3,.65]],[[.65,.65]]]],
  ['纵向移位','依次轻点 1 → 2 → 3 → 4；每次离屏后再落下。',[[[.4,.2]],[[.4,.8]],[[.65,.3]],[[.65,.65]]]],
  ['斜向移位','依次轻点四个位置，自然抬手，不沿屏幕滑动。',[[[.2,.2]],[[.8,.8]],[[.8,.2]],[[.2,.8]]]],
  ['二','按编号写两横，注意第一横末端到第二横起点的抬手。',[[[.3,.35],[.7,.35]],[[.2,.65],[.8,.65]]]],
  ['十','先横后竖；每笔写完抬手，再移到下一笔起点。',[[[.2,.4],[.8,.4]],[[.5,.2],[.5,.8]]]],
  ['三','按编号从上到下写三横。',[[[.3,.25],[.7,.25]],[[.35,.5],[.65,.5]],[[.2,.75],[.8,.75]]]],
  ['人','先撇后捺，按灰线方向自然书写。',[[[.55,.2],[.45,.5],[.2,.8]],[[.5,.4],[.65,.65],[.8,.8]]]],
  ['土','先横、再竖、最后下横，保留自然抬手。',[[[.3,.4],[.7,.4]],[[.5,.2],[.5,.75]],[[.2,.75],[.8,.75]]]]
];
let status={}, sync=null, trial=null, pointer=null, path=null, stroke=0, busy=false, saving=false;
let pending=[];
try {pending=JSON.parse(localStorage.getItem('tablet-stroke-pending')||'[]');} catch (_) {}
const message = s => {$('message').textContent=s;};
async function api(route, data){
  const r=await fetch('/api/'+route,{method:data?'POST':'GET',headers:{'X-Lab-Token':token,'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined,signal:AbortSignal.timeout(30000)});
  const v=await r.json(); if(!r.ok) throw Error(v.error||r.statusText); return v;
}
function persist(){localStorage.setItem('tablet-stroke-pending',JSON.stringify(pending));$('pending').textContent=pending.length+' 次';}
function uid(){const a=new Uint8Array(16);crypto.getRandomValues(a);a[6]=(a[6]&15)|64;a[8]=(a[8]&63)|128;const h=[...a].map(v=>v.toString(16).padStart(2,'0')).join('');return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;}
function controls(){
  const ready=status.phase==='recording' && status.age_ms<1500 && sync && performance.now()-sync.at<120000;
  $('begin').disabled=!!trial||!ready||busy||saving;
  $('save').disabled=!trial||pointer!==null||trial.events.length<2||!!trial.invalid||saving;
  $('redo').disabled=!trial||saving; $('task').disabled=!!trial||saving;
  $('sync').disabled=!!trial||busy; $('connect').disabled=['recording','connecting'].includes(status.phase)||busy;
  $('stop').disabled=!!trial||!['recording','connecting'].includes(status.phase);
  $('pad').classList.toggle('active',!!trial&&!trial.invalid);
}
async function clockSync(){
  const probes=[];
  for(let i=0;i<7;i++){const a=performance.now();const r=await api('clock');const b=performance.now();probes.push({a,b,host_ms:r.host_ms,rtt:b-a,offset:r.host_ms-(a+b)/2});}
  const best=probes.reduce((a,b)=>a.rtt<b.rtt?a:b);
  sync={...best,at:performance.now(),probes};$('syncState').textContent=best.rtt.toFixed(1)+' ms'; controls();
}
function svg(tag,attrs,parent){const e=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);parent.appendChild(e);return e;}
function prompt(){
  const i=+$('task').value,t=tasks[i];$('title').textContent=t[0];$('instruction').textContent=t[1];$('progress').textContent=`${i+1} / ${tasks.length}`;$('guide').replaceChildren();$('ink').replaceChildren();stroke=0;
  t[2].forEach((points,n)=>{svg('polyline',{points:points.map(p=>p.map(v=>v*1000).join(',')).join(' '),fill:'none',stroke:'#c6cec0','stroke-width':17,'stroke-linecap':'round','stroke-linejoin':'round'},$('guide'));const [x,y]=points[0].map(v=>v*1000);svg('circle',{cx:x,cy:y,r:12,fill:'#904431'},$('guide'));svg('text',{x:x-28,y:y-28,fill:'#904431','font-size':32},$('guide')).textContent=n+1;});
}
function geometry(){const b=$('pad').getBoundingClientRect();return {left:b.left,top:b.top,width:b.width,height:b.height,dpr:devicePixelRatio,viewport:[innerWidth,innerHeight]};}
function point(e,kind){
  const matrix=$('pad').getScreenCTM().inverse();const p=$('pad').createSVGPoint();p.x=e.clientX;p.y=e.clientY;const q=p.matrixTransform(matrix);
  let t=e.timeStamp; if(t>1e12)t-=performance.timeOrigin;
  return {kind,client_ms:t,host_ms:t+trial.clock.offset,x:q.x/1000,y:q.y/1000,pressure:e.pressure,pointer_type:e.pointerType,contact_width:e.width,contact_height:e.height};
}
function record(e,kind){const p=point(e,kind);trial.events.push(p);if(kind==='down'){svg('circle',{cx:p.x*1000,cy:p.y*1000,r:5,fill:'#293c35'},$('ink'));path=svg('polyline',{points:'',fill:'none',stroke:'#293c35','stroke-width':8,'stroke-linecap':'round','stroke-linejoin':'round'},$('ink'));stroke++;}if(path)path.setAttribute('points',path.getAttribute('points')+` ${p.x*1000},${p.y*1000}`);$('strokeCount').textContent=`${stroke} 笔 · ${trial.events.length} 个触点`;}
function invalidate(reason){if(trial){trial.invalid=reason;message(reason+'；请重写本次。');controls();}}
$('pad').addEventListener('pointerdown',e=>{if(!trial||trial.invalid||saving)return;e.preventDefault();if(pointer!==null){invalidate('检测到多指触摸');return;}pointer=e.pointerId;$('pad').setPointerCapture(pointer);record(e,'down');controls();});
$('pad').addEventListener('pointermove',e=>{if(pointer!==e.pointerId||!trial||trial.invalid)return;const list=e.getCoalescedEvents?e.getCoalescedEvents():[];for(const c of list.length?list:[e])record(c,'move');});
for(const kind of ['pointerup','pointercancel'])$('pad').addEventListener(kind,e=>{if(pointer!==e.pointerId||!trial)return;record(e,kind==='pointerup'?'up':'cancel');pointer=null;if(kind==='pointercancel')invalidate('系统取消了触摸');controls();});
$('pad').addEventListener('lostpointercapture',()=>{if(pointer!==null){pointer=null;invalidate('触摸捕获丢失');}});
document.addEventListener('visibilitychange',()=>{if(document.hidden)invalidate('页面进入后台');});
window.addEventListener('resize',()=>invalidate('屏幕尺寸或方向改变'));
window.addEventListener('beforeunload',e=>{if(trial||pending.length){e.preventDefault();e.returnValue='';}});
function action(id,fn){let running=false;$(id).onclick=async()=>{if(running)return;running=true;$(id).disabled=true;try{await fn();}catch(e){message(e.message);}finally{running=false;controls();}};}
action('connect',async()=>{busy=true;controls();message('正在扫描并连接，请等待…');try{status=await api('connect',{name:$('device').value});await clockSync();message('等待原始 IMU。连接后即可开始书写。');}finally{busy=false;}});
action('sync',async()=>{busy=true;controls();try{await clockSync();message('时钟已同步。仍需通过触屏动作核对 BLE 固定延迟。');}finally{busy=false;}});
action('begin',async()=>{await clockSync();const s=await api('status');if(s.phase!=='recording'||s.age_ms>1500)throw Error('IMU 尚未就绪');status=s;trial={schema:1,id:uid(),session_id:s.session_id,task_index:+$('task').value,prompt:tasks[+$('task').value],notes:$('notes').value,input_method:'ring_finger_touch',width_mm:$('width').value?Number($('width').value):null,geometry:geometry(),clock:JSON.parse(JSON.stringify(sync)),started_client_ms:performance.now(),events:[]};prompt();message('已开始。先静止 2 秒，再按编号写；完成后保存。');});
action('redo',()=>{trial=null;pointer=null;prompt();message('已丢弃本题触点；连续 IMU 保留。点击“开始这一题”重新采集。');});
async function upload(){
  while(pending.length){await api('trial',pending[0]);pending.shift();persist();}
}
action('save',async()=>{
  saving=true;controls();
  try{trial.ended_client_ms=performance.now();trial.final_geometry=geometry();pending.push(trial);try{persist();}catch(e){pending.pop();throw Error('浏览器存储已满，未清除本题。请先下载备份或重试上传。');}trial=null;pointer=null;await upload();$('task').value=(+$('task').value+1)%tasks.length;prompt();message('已保存到电脑。下一题准备好后点击开始。');}
  catch(e){if(!trial)message('数据留在本机待上传。'+e.message);else throw e;}
  finally{saving=false;}
});
action('retry',async()=>{if(saving)return;saving=true;try{await upload();message('待存数据已全部上传。');}finally{saving=false;}});
action('export',()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify({pending,current:trial},null,2)],{type:'application/json'}));a.download='tablet-stroke-backup.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);});
action('stop',async()=>{await api('stop',{});message('正在保存会话并断开戒指。');});
$('task').onchange=prompt;
tasks.forEach((t,i)=>{const o=document.createElement('option');o.value=i;o.textContent=t[0];$('task').appendChild(o);});
prompt();$('pending').textContent=pending.length+' 次';
async function poll(){try{status=await api('status');$('connection').textContent=({idle:'电脑已连接 · 戒指待连接',connecting:'正在连接戒指…',recording:'正在连续采集 IMU',stopped:'会话已保存 · 已断开',error:'采集已中断'})[status.phase];$('imu').textContent=status.count.toLocaleString()+' 帧';if(status.error)message(status.error);if(trial&&(status.session_id!==trial.session_id||status.phase!=='recording'||status.age_ms>1500))invalidate('IMU 中断或会话改变');}catch(e){$('connection').textContent='电脑连接中断';if(trial)invalidate('电脑连接中断');}controls();setTimeout(poll,1000);}
poll();
