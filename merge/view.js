const $ = s => document.querySelector(s);
const fmt = (x, digits=2) => x == null ? '—' : x.toFixed(digits);
const mb = x => fmt(x/1e6);
const unit = (n,u) => n == null ? '—' : fmt(n,1)+' '+u;
let latest;
const amount = $('#amount');
const choices = document.querySelector(".choices");
const preset = () => choices.querySelector("input:checked").value;
let quotaUsed = 0;
let quotaNote = '';
function updateUsage(q) {
  quotaUsed = q.used;
  quotaNote = q.daily !== undefined && q.daily !== q.limit
    ? ' Today only. Tomorrow’s limit is ' + (q.daily == null ? 'unlimited' : q.daily/1e6 + ' MB') + '. Saving replaces both limits.' : '';
}
function previewLimit() {
  const form = document.querySelector('#quota');
  const note = form.querySelector('p');
  const cap = selectedMB();
  const used = quotaUsed / 1e6;
  const fmtMB = n => n.toLocaleString('en-US', {maximumFractionDigits: 2}) + ' MB';
  const blocked = Number.isInteger(cap) && cap > 0 && cap <= used;
  note.classList.toggle('warning', blocked);
  let result = 'Enter a daily total in whole MB.';
  if (cap === null) result = 'Unlimited until you change it.';
  else if (cap === 0) result = 'Paused until you change it.';
  else if (blocked) result = '0 MB left. To resume today, choose at least ' + fmtMB(Math.floor(used)+1) + ' or Unlimited.';
  else if (Number.isInteger(cap) && cap > 0) result = fmtMB(cap-used) + ' left today.';
  note.textContent = fmtMB(used) + ' used today. ' + result + ' Usage resets at midnight.' + quotaNote;
}
choices.addEventListener('change', previewLimit);
function selectCap(value) {
  const match = Array.from(choices.querySelectorAll("input")).find(x=>x.value===String(value));
  (match || choices.querySelector('[value="custom"]')).checked = true;
  amount.value = match ? "" : value;
  amount.required = !match || value==="custom";
}
choices.onchange = () => {
  const custom = preset()==="custom";
  amount.required = custom;
  if (custom) amount.focus();
  else amount.value = "";
};
amount.oninput = () => {
  choices.querySelector('[value="custom"]').checked = true;
  amount.required = true;
  previewLimit();
};
function selectedMB() {
  const value = preset();
  return value==="unlimited" ? null : value==="custom" ? amount.valueAsNumber : Number(value);
}
function edit(link){
  $('#phone').textContent=link.name;
  $('#quota').dataset.key=link.quota.key;
  updateUsage(link.quota);
  selectCap(link.quota.limit==null?'unlimited':link.quota.limit/1e6);
  $('#error').textContent='';
  previewLimit();
  $('dialog').showModal();
}
$('#cancel').onclick=()=>$('dialog').close();
$('#quota').onsubmit=async event=>{
  event.preventDefault();
  const key=$('#quota').dataset.key, mb=selectedMB();
  if(mb!==null && !Number.isInteger(mb)) return;
  try{
    const r=await fetch('/api/quota',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key,mb})});
    if(!r.ok || (await r.json()).limit !== (mb===null?null:mb*1e6)) throw Error();
    $('dialog').close();
    render(await (await fetch('/api/status')).json());
  }catch{ $('#error').textContent='Could not confirm the saved limit. Check the dashboard.'; }
};
function theme(light){
  document.documentElement.classList.toggle('light',light);
  $('#theme').textContent = light ? 'Dark mode' : 'Light mode';
  if(latest) chart(latest.history);
}
theme(localStorage.theme==='light');
$('#theme').onclick = () => {
  const light = !document.documentElement.classList.contains('light');
  localStorage.theme = light ? 'light' : 'dark';
  theme(light);
};
function chart(history){
  const c=$('canvas'), w=c.clientWidth, h=c.clientHeight, ratio=devicePixelRatio;
  c.width=w*ratio; c.height=h*ratio;
  const ctx=c.getContext('2d'), css=getComputedStyle(c);
  ctx.scale(ratio,ratio);
  ctx.fillStyle=css.getPropertyValue('--line');
  for(let y=4;y<h;y+=(h-10)/4) ctx.fillRect(0,y,w,1);
  const max=Math.max(1,...history.flat());
  $('#scale').textContent='Scale 0–'+fmt(max)+' Mbps';
  ['--a','--b'].forEach((key,k)=>{
    ctx.beginPath();
    history.forEach((pair,i)=>ctx.lineTo((90-history.length+i)*w/89,h-6-pair[k]/max*(h-10)));
    ctx.strokeStyle=css.getPropertyValue(key);ctx.lineWidth=2.5;ctx.stroke();
  });
}
function render(data){
  const focused=document.activeElement?.dataset?.quotaFocus;
  latest=data;
  if ($('dialog').open) {
    const entry = data?.links?.find(x=>x.quota?.key===$('#quota').dataset.key);
    if (entry) {
      updateUsage(entry.quota);
      previewLimit();
    }
  }
  const links=data.links, active=links.filter(l=>l.active).length;
  $('#status').textContent=data.ready ? '● Live · '+new Date().toLocaleTimeString() : 'Waiting for adapter scanner…';
  const mode={system:'net-merge · System-wide',app:'net-merge · Proxy apps',fallback:'Local proxy · Recovering'};
  $('#count').textContent=(mode[data.engine]||'Merge')+' · '+active+' in use / '+links.length+' connected';
  const [down,up]=data.history.at(-1)||[null,null];
  $('#down').textContent=fmt(down);$('#up').textContent=fmt(up);
  $('#total').textContent='Session ↓ '+mb(data.total[0])+' MB   ↑ '+mb(data.total[1])+' MB';
  const phones=[...new Map(links.filter(l=>l.quota).map(l=>[l.quota.key,l])).values()];
  $('#used').textContent=mb(phones.reduce((n,l)=>n+l.quota.used,0));
  $('#limit').textContent=phones.length+' phone'+(phones.length===1?'':'s')+' connected · '+phones.filter(l=>l.quota.limit==null).length+' unlimited';
  $('#limits').replaceChildren(...phones.map(l=>{
    const button=document.createElement('button');
    button.dataset.quotaFocus='summary-'+l.quota.key;
    const cap=l.quota.limit;
    button.textContent=l.name+' · Daily limit · '+(cap==null?'Unlimited':cap===0?'Paused':cap%1e9===0?cap/1e9+' GB':cap/1e6+' MB');
    button.onclick=()=>edit(l);
    return button;
  }));
  chart(data.history);
  $('#cards').replaceChildren(...links.map(l=>{
    const card=$('#card').content.cloneNode(true);
    const put=(s,t)=>card.querySelector(s).textContent=t;
    put('strong',l.quota?[l.kind==='Phone'?'Phone':l.kind+' phone',l.name,l.carrier].filter(Boolean).join(' · '):l.name);put('.pill',l.state);
    const q=l.quality||{};
    put('.meta',l.kind+(l.role?' · Shared router · '+l.role:'')+' · '+l.active+' tunnels · '+(q.error?'Ping unavailable':(q.samples||0)+' samples'));
    card.querySelectorAll('b').forEach((b,i)=>b.textContent=fmt(l.speed[i]));
    card.querySelectorAll('.stats strong').forEach((b,i)=>b.textContent=unit([q.ping,q.jitter,q.loss][i],i===2?'%':'ms'));
    put('.details','Adapter ↓ '+fmt(l.physical[0])+'   ↑ '+fmt(l.physical[1])+' Mbps');
    put('.usage','Merge since connection ↓ '+mb(l.down)+'   ↑ '+mb(l.up)+' MB');
    if(l.quota){
      const {used,limit,remaining}=l.quota;
      card.querySelector('.quota').hidden=false;
      put('.quota span',mb(used)+' MB today · '+(limit==null?'Unlimited':mb(remaining)+' of '+mb(limit)+' MB left'));
      const bar=card.querySelector('progress');
      bar.hidden=limit==null;
      bar.value=limit ? Math.min(1,used/limit) : 1;
      const button=card.querySelector('button');
      button.dataset.quotaFocus='card-'+l.quota.key;
      button.onclick=()=>edit(l);
    }
    return card;
  }));
  if(!links.length) $('#cards').textContent='Waiting for a Wi-Fi or tethering adapter with an IPv4 gateway.';
  if(focused) Array.from(document.querySelectorAll('[data-quota-focus]')).find(b=>b.dataset.quotaFocus===focused)?.focus({preventScroll:true});
}
async function refresh(){
  try{
    if(!document.hidden){
      const r=await fetch('/api/status',{signal:AbortSignal.timeout(3000)});
      render(await r.json());
    }
  }catch{ $('#status').textContent='Offline · last readings frozen'; }
  setTimeout(refresh,1500);
}
refresh();
