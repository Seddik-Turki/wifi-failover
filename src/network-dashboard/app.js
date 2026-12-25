const byId = id => document.getElementById(id);
const labels = {wifi: "Wi-Fi", cell: "Phone", other: "Another adapter"};
const colors = {wifi: "#92baff", cell: "#ffc585", total: "#77f0cb"};
const localTime = new Intl.DateTimeFormat([], {timeZone: "Africa/Tunis", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
const eventTime = new Intl.DateTimeFormat([], {timeZone: "Africa/Tunis", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});
let direction = "down";
let current;
let mergeMode;
let mobileLinks = [];
let testing = false;
const tests = {};
const testButtons = [...document.querySelectorAll("[data-test]")];
const identity = (k,info) => k === "wifi" ? info?.name : JSON.stringify([info?.transport,info?.adapter,info?.device]);
function displayTests() {
  for (const button of testButtons) {
    const k = button.dataset.test, info = current?.links?.[k], test = tests[k];
    const same = test && test.id === identity(k,info);
    const status = byId(k+"-test");
    const regular = k==="wifi" || info?.transport==="Wi-Fi";
    const size = regular ? "5.5 MB" : "350 kB";
    button.disabled = testing || !info?.connected || !fresh(current.sampledAt,18000);
    button.textContent = same && test.pending ? "Testing…" : "Test speed";
    button.title = "Cloudflare download and upload · " + size + " plus overhead";
    status.textContent = same ? test.text : size + (regular ? " · Cloudflare" : " · Mobile data");
    status.title = same ? test.detail || "" : button.title;
  }
}
for (const button of testButtons) {
  button.addEventListener("click",async () => {
    if (testing) return;
    const key=button.dataset.test, info=current.links[key], id=identity(key,info);
    const result=tests[key]={id,pending:true,text:"Measuring download and upload…"};
    testing=true;
    displayTests();
    try {
      const url="/test/"+(key==="wifi" ? "wifi" : info.transport);
      const response=await fetch(url,{method:"POST",headers:{"X-Network-Test":"manual"},signal:AbortSignal.timeout(50000)});
      if(!response.ok)throw new Error();
      const test=await response.json();
      const fmt=v=>v ? v.mbps.toFixed(2) : "—";
      result.text=test.error || (!test.down && !test.up ? "Test failed · Try again" :
        "↓ "+fmt(test.down)+"   ↑ "+fmt(test.up)+" Mbps · "+eventTime.format(new Date(test.at)));
      result.detail=[test.down,test.up].map((v,i)=>(i?"Upload":"Download")+" · "+(v ? v.bytes.toLocaleString()+" bytes in "+v.seconds.toFixed(3)+" s" : "unavailable")).join("\n");
    } catch {result.text="Test unavailable · Try again";}
    finally {result.pending=false;testing=false;displayTests();}
  });
}

const clock = value => value ? (Date.now()-Date.parse(value)>86400000 ? new Date(value).toLocaleDateString("en-GB",{day:"numeric",month:"short"}) : localTime.format(new Date(value))) : "—";
const fresh = (value, limit) => value && Date.now() - Date.parse(value) < limit;

function setStatus(id, label, active = false) {
  const element = byId(id);
  element.textContent = label;
  element.classList.toggle("active", active);
}

function rate(id, value, bytes, seconds) {
  const element = byId(id);
  const scale = value > 0 && value < 0.1 ? (value < .001 ? 1e6 : 1000) : 1;
  element.textContent = value == null ? "—" : (value*scale).toFixed(2);
  element.title = value == null ? "Waiting for a complete reading" :
    value.toFixed(6)+" Mbps"+(seconds ? " · "+bytes.toLocaleString()+" bytes in "+seconds.toFixed(3)+" s" : "");
  if (value != null) {
    const unit = document.createElement("small");
    unit.textContent = scale===1 ? "Mbps" : scale===1000 ? "kbps" : "bps";
    element.append(unit);
  }
}

function volume(bytes) {
  if (bytes == null) return "—";
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(2)} GB`;
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(2)} MB`;
  return `${(bytes / 1e3).toFixed(1)} kB`;
}

function drawChart() {
  const graph = byId("chart");
  const bounds = graph.getBoundingClientRect();
  if (!bounds.width) return;
  const scale = window.devicePixelRatio || 1;
  graph.width = Math.round(bounds.width * scale);
  graph.height = Math.round(bounds.height * scale);
  const ctx = graph.getContext("2d");
  ctx.scale(scale, scale);
  const width = bounds.width;
  const height = bounds.height;
  const left = 39, right = width - 10, top = 10, bottom = height - 25;
  const ending = Date.now();
  const oldest = Date.parse(current?.history?.[0]?.t) || ending;
  const minutes = Math.min(5, Math.max(1, Math.ceil((ending - oldest)/60000)));
  const beginning = ending - minutes * 60000;
  document.querySelector(".meta span:last-child").textContent = "Last " + minutes + " min · Mbps";
  const points = (current?.history || []).filter(row => Date.parse(row.t) >= beginning);
  const maxRate = Math.max(0.1, ...points.map(row => row.total?.[direction] ?? 0));
  const magnitude = 10 ** Math.floor(Math.log10(maxRate));
  const ceiling = Math.ceil(maxRate / magnitude) * magnitude;
  const timeX = stamp => left + (Date.parse(stamp) - beginning) / (ending - beginning) * (right - left);
  const rateY = value => bottom - (value / ceiling) * (bottom - top);
  ctx.lineWidth = 1;
  ctx.font = '11px "Segoe UI", sans-serif';
  ctx.fillStyle = "#aec4be";
  for (let level = 0; level <= 4; level++) {
    const value = ceiling * level / 4;
    const y = rateY(value);
    ctx.strokeStyle = "#2a403e";
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText(Number(value.toFixed(2)).toString(), left - 7, y + 4);
  }
  const steps = width < 550 ? 2 : minutes === 5 ? 5 : 4;
  for (let index = 0; index <= steps; index++) {
    const x = left + index * (right - left) / steps;
    const seconds = minutes * 60 * (steps - index) / steps;
    ctx.textAlign = index === steps ? "right" : "center";
    ctx.fillText(!seconds ? "Now" : seconds%60 ? seconds+"s ago" : seconds/60+"m ago", x, height - 5);
  }
  for (const link of ["total", "wifi", "cell"]) {
    const fill = ctx.createLinearGradient(0, top, 0, bottom);
    fill.addColorStop(0, "#77f0cb55");
    fill.addColorStop(1, "#77f0cb03");
    ctx.strokeStyle = colors[link];
    ctx.lineWidth = link === "total" ? 3 : 1.7;
    ctx.lineJoin = "round";
    ctx.setLineDash(link === "wifi" ? [5, 5] : []);
    let start, last;
    function finish() {
      if (!last) return;
      ctx.stroke();
      if (link === "total") {
        ctx.lineTo(last.x, bottom);
        ctx.lineTo(start, bottom);
        ctx.fillStyle = fill;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.arc(last.x,last.y,link==="total" ? 4 : 2,0,2*Math.PI);
      ctx.fillStyle = colors[link];
      ctx.fill();
      last = null;
    }
    for (const point of points) {
      const speed = point[link]?.[direction];
      const t = Date.parse(point.t);
      if (last && t-last.t>18000) finish();
      if (speed == null) { finish(); continue; }
      const x = Math.min(timeX(point.t), right), y = rateY(speed);
      if (!last) { start = x; ctx.beginPath(); ctx.moveTo(x,y); }
      else ctx.lineTo(x,y);
      last = {x,y,t};
    }
    finish();
  }
  if (!points.some(p => p.total?.[direction] != null)) {
    ctx.fillStyle = "#aec4be";
    ctx.textAlign = "center";
    ctx.fillText("Waiting for traffic samples…", (right + left) / 2, height / 2);
  }
}

function showQuality(link, quality) {
  const count = quality?.samples ?? 0;
  const ms = (v, digits) => v == null ? "—" : v.toFixed(digits) + " ms";
  byId(link+"-ping").textContent = ms(quality?.ping, 0);
  byId(link+"-jitter").textContent = ms(quality?.jitter, 1);
  byId(link+"-loss").textContent = quality?.loss == null ? "—" : Number(quality.loss.toFixed(1)) + "%";
  const status = byId(link+"-echo");
  status.textContent = quality?.error ? "Ping unavailable" : !quality ? "No samples" : !count ? "Waiting for pings" :
    "1.1.1.1 · " + quality.misses + " missed of " + count + (quality.ping == null ? " · No reply" : " pings");
  byId(link+"-quality").title = "Latest ping to 1.1.1.1 · Jitter averages changes between consecutive replies · Loss counts missed replies over up to 20 pings. ICMP may be filtered.";
}

function render(data) {
  current = data;
  displayTests();
  const ready = fresh(data.sampledAt, 18000);
  const phone = data.links?.cell;
  labels.wifi = data.links?.wifi?.name || "Wi-Fi";
  const regular = phone?.transport==="Wi-Fi";
  const matching = regular ? [] : mobileLinks.filter(x => phone?.adapter ? x.name===phone.adapter : x.kind===phone?.transport);
  const carrier = phone?.connected && matching.length===1 ? matching[0].carrier : "";
  labels.cell = [phone?.device || "Phone",carrier].filter(Boolean).join(" · ");
  byId("cell-name").title = regular ? "Detected from the Windows network name. Custom phone names need a mobileProfiles entry in phone.json." : carrier ? "Detected via the tether’s public internet address" : "Carrier unavailable";
  byId("stamp").textContent = ready ? eventTime.format(new Date(data.sampledAt)) : "";
  const transport = phone?.connected ? phone.transport || "Phone" : "Phone";
  byId("transport").textContent = regular ? "Wi-Fi · "+phone.adapter : transport === "Hotspot" ? "Wi-Fi hotspot · "+phone.adapter :
    transport === "Bluetooth" ? "Bluetooth PAN" : transport + " tethering";
  byId("usage-label").parentElement.hidden = regular;
  byId("usage-label").textContent = "Phone data observed";
  byId("usage-label").title = "Traffic between dashboard readings since the service started. Includes upload and download.";
  for (const key of ["wifi","cell"]) {
    byId(key+"-key").textContent = byId(key+"-name").textContent = labels[key];
  }
  byId("live").classList.toggle("ready", Boolean(ready));
  byId("live-label").textContent = ready ? "Live" : "Waiting for adapter data";
  const system = mergeMode === "system";
  byId("route").textContent = system ? "net-merge" : ready ? labels[data.route] || "Unavailable" : "Checking…";
  const busy = [];
  for (const link of ["wifi", "cell"]) {
    const info = data.links?.[link];
    const probe = data.probes?.[link];
    showQuality(link, ready && info?.connected ? info.quality : null);
    const primary = !system && ready && data.route === link;
    setStatus(`${link}-status`, !ready ? "Checking" : primary ? "Default route" : info?.connected ? "Link up" : "Disconnected", primary);
    if (link === "cell" && ready && phone?.connected && !regular && transport!=="Hotspot" && !phone.confirmed && phone.device && phone.device!=="Phone") {
      byId("cell-status").textContent += " · Saved name";
    }
    rate(`${link}-down`, ready ? info?.down : null,info?.received,info?.seconds);
    rate(`${link}-up`, ready ? info?.up : null,info?.sent,info?.seconds);
    if (ready && (info?.down ?? 0) + (info?.up ?? 0) > 0) busy.push(link);
    const speed = probe?.probeMbps == null ? "" : `${probe.probeMbps.toFixed(2)} Mbps at ${clock(probe.speedAt)}`;
    const checked = probe?.checkedAt ? `${probe.healthy ? "Passed" : "Failed"} at ${clock(probe.checkedAt)}` : "No recent test";
    byId(`${link}-probe`).textContent = info?.counterError ? "Traffic counters unavailable" :
      speed ? `Last probe ${speed} · ${checked}` : `Connectivity · ${checked}`;
  }
  const warning = ready && phone?.usbError;
  byId("cell-probe").classList.toggle("warning", Boolean(warning));
  if (warning) byId("cell-probe").textContent = "Windows can’t identify a USB device. Try another data cable or port.";
  else if (ready && !phone?.connected) byId("cell-probe").textContent = "Connect your phone hotspot, Bluetooth PAN or USB tether.";
  else if (ready && regular && !phone.counterError) byId("cell-probe").textContent = "Wi-Fi profile · Mobile quota inactive";
  else if (ready && transport==="Hotspot" && !phone.counterError) byId("cell-probe").textContent =
    matching.length===1 && matching[0].health ? "Hotspot connectivity · "+matching[0].health : "Connected to hotspot";
  const both = busy.length === 2;
  setStatus("combined-status", !ready ? "Checking" : both ? "Both carrying traffic" : busy.length ? busy[0] === "wifi" ? "Wi-Fi traffic" : transport + " traffic" : "Idle", both);
  rate("total-down", ready ? data.total?.down : null);
  rate("total-up", ready ? data.total?.up : null);
  if (ready && data.total?.down == null) byId("combined-status").textContent =
    phone?.counterError || data.links?.wifi?.counterError ? "Incomplete counters" : "Waiting for readings";
  else if (ready && data.links?.wifi?.seconds || ready && phone?.seconds)
    byId("combined-status").textContent += " · " + (data.links?.wifi?.seconds ?? phone.seconds).toFixed(1) + " s average";
  const monitorActive = fresh(data.monitorAt, 60000);
  const managing = monitorActive && data.monitorManaged && (!data.monitorMode || data.monitorMode === transport);
  let mode = !monitorActive ? "No recent update" : data.phoneOnly ? "Waiting for Wi-Fi" :
    managing ? (data.route === "cell" ? transport + " active" : transport + " on standby") : "Monitoring available link";
  if (managing && data.route === "cell" && data.monitorEvidence === "wifi")
    mode = "Wi-Fi recovering · " + data.consecutive + "/3";
  if (managing && data.route === "wifi" && data.monitorEvidence === "outage")
    mode = "Checking Wi-Fi outage";
  if (managing && data.route === "wifi" && data.downloadHold) mode = "Wi-Fi active · Download in progress";
  setStatus("switch-mode", system ? "Managed by net-merge" : mode, system || managing || (monitorActive && data.phoneOnly));
  const adaptive = ready && data.proxies?.adaptive;
  setStatus("adaptive-mode", adaptive ? (data.proxyRemaining == null ? "Listening" : `${volume(data.proxyRemaining)} backup left`) : "Off", adaptive);
  const nativeMode = system ? "System-wide" : mergeMode === "app" ? "Proxy apps" : "";
  setStatus("netmerge-mode", nativeMode || (ready && data.proxies?.netMerge ? "Listening" : "Off"), Boolean(nativeMode || ready && data.proxies?.netMerge));
  byId("netmerge-mode").parentElement.hidden = !nativeMode && !data.proxies?.netMerge;
  const tunnel = ready && data.tunnel;
  const tunnelStatus = tunnel?.down != null ? `↓ ${tunnel.down.toFixed(2)} · ↑ ${tunnel.up.toFixed(2)} Mbps` : "Tunnel up";
  setStatus("speedify-mode", tunnel ? tunnelStatus : "Off", Boolean(tunnel));
  byId("usage").textContent = volume(data.cellBytes);
  byId("usage").title = data.cellBytes == null ? "" : data.cellBytes.toLocaleString()+" bytes observed since service start";
  const events = data.events || [];
  byId("events").replaceChildren(...events.slice(0, 4).map(event => {
    const item = document.createElement("li");
    const label = document.createElement("span");
    const time = document.createElement("time");
    label.textContent = event.route === "wifi" ? "Returned to Wi-Fi" : "Switched to " + (event.transport || "USB");
    time.dateTime = event.time;
    time.textContent = new Date(event.time).toLocaleDateString("en-GB",{day:"numeric",month:"short"})+" · "+eventTime.format(new Date(event.time));
    item.append(label, time);
    return item;
  }));
  if (!events.length) {
    const item = document.createElement("li");
    item.textContent = "No recent route changes";
    byId("events").append(item);
  }
  drawChart();
}

async function refresh() {
  try {
    if (document.hidden) return;
    const response = await fetch(location.port==="48178"?"/api/overview":"/api/status", {cache: "no-store", signal: AbortSignal.timeout(4000)});
    if (!response.ok) throw new Error("Dashboard data is unavailable");
    const data = await response.json();
    render(data);
  } catch {
    render({});
    byId("live").classList.remove("ready");
    byId("live-label").textContent = "Connection to dashboard lost";
  } finally {
    setTimeout(refresh, 5000);
  }
}

for (const button of document.querySelectorAll("[data-direction]")) {
  button.addEventListener("click", () => {
    direction = button.dataset.direction;
    for (const option of document.querySelectorAll("[data-direction]")) {
      option.setAttribute("aria-pressed", String(option === button));
    }
    byId("chart").setAttribute("aria-label", `Live ${button.textContent.toLowerCase()} traffic chart for Wi-Fi, phone, and combined usage`);
    drawChart();
  });
}
const themeButton = byId("theme");
function applyTheme(light) {
  document.documentElement.classList.toggle("light", light);
  themeButton.title = light ? "Switch to dark mode" : "Switch to light mode";
  themeButton.setAttribute("aria-label", themeButton.title);
}
// Both local dashboard ports share the same host.
let useLight = false;
try { useLight = document.cookie.split("; ").includes("networkTheme=light"); } catch {}
applyTheme(useLight);
themeButton.addEventListener("click", () => {
  const light = !document.documentElement.classList.contains("light");
  applyTheme(light);
  try {
    document.cookie = "networkTheme=" + (light ? "light" : "dark") + "; Max-Age=31536000; Path=/; SameSite=Strict";
  } catch {}
});
window.addEventListener("resize", drawChart);
refresh();

const mergeApi = "http://127.0.0.1:48178/api/";
const quotaDialog = byId("quota-dialog");
const amount = byId("quota-mb");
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
  const form = document.querySelector('#quota-form');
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
let quotaKey, mergeRequest = 0;
function editLimit(link) {
  quotaKey = link.quota.key;
  byId("quota-title").textContent = "Daily limit · " + link.name;
  updateUsage(link.quota);
  selectCap(link.quota.limit == null ? "unlimited" : link.quota.limit / 1e6);
  byId("quota-error").textContent = "";
  previewLimit();
  quotaDialog.showModal();
}
byId("quota-cancel").onclick = () => quotaDialog.close();
byId("quota-form").onsubmit = async event => {
  event.preventDefault();
  const mb = selectedMB();
  if (mb !== null && !Number.isInteger(mb)) return;
  try {
    const response = await fetch(mergeApi+"quota", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({key:quotaKey,mb}),signal:AbortSignal.timeout(4000)
    });
    if (!response.ok || (await response.json()).limit !== (mb===null?null:mb*1e6)) throw Error();
    quotaDialog.close();
    await loadMerge();
  } catch { byId("quota-error").textContent = "Couldn't save. Check that Merge is running."; }
};
function limitButton(link, short) {
  const button = document.createElement("button");
  const cap = link.quota.limit;
  button.textContent = short ? "Daily limit" :
    link.name+" · Daily limit · "+(cap == null ? "Unlimited" : cap===0 ? "Paused" : cap%1e9===0 ? cap/1e9+" GB" : cap/1e6+" MB");
  button.dataset.control = (short ? "cell-" : "summary-")+link.quota.key;
  button.onclick = () => editLimit(link);
  return button;
}
function mergeChart(history) {
  const canvas = byId("merge-chart"), ctx = canvas.getContext("2d");
  const w = canvas.clientWidth, h = canvas.clientHeight, ratio = devicePixelRatio || 1;
  canvas.width = w*ratio;
  canvas.height = h*ratio;
  ctx.scale(ratio,ratio);
  const peak = Math.max(1,...history.flat());
  [colors.total,colors.wifi].forEach((color,k) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    history.forEach((pair,i) => ctx.lineTo((90-history.length+i)*w/89,h-5-pair[k]*(h-10)/peak));
    ctx.stroke();
  });
}
function renderMerge(data) {
  const previous = mobileLinks.map(x=>[x.name,x.kind,x.carrier]);
  mobileLinks = (data?.links || []).filter(x=>x.quota);
  const changed = JSON.stringify(previous)!==JSON.stringify(mobileLinks.map(x=>[x.name,x.kind,x.carrier]));
  if (quotaDialog.open) {
    const entry = data?.links?.find(x=>x.quota?.key===quotaKey);
    if (!entry && data?.ready) quotaDialog.close();
    if (entry) {
      updateUsage(entry.quota);
      previewLimit();
    }
  }
  if (changed || mergeMode !== data?.engine) {
    mergeMode = data?.engine;
    if (current) render(current);
  }
  const focus = document.activeElement?.dataset?.control;
  if (data) byId("merge-panel").hidden = false;
  byId("merge-details").hidden = !data?.ready;
  const cell = byId("cell-quota");
  cell.hidden = true;
  cell.replaceChildren();
  const limits = byId("limits");
  limits.replaceChildren();
  if (!data?.ready) {
    byId("merge-summary").textContent = data ? "Waiting for adapters" : "Merge offline · Limits unavailable";
    return;
  }
  const phones = [...new Map(data.links.filter(x=>x.quota).map(x=>[x.quota.key,x])).values()];
  const usage = phones.reduce((total,x) => total+x.quota.used,0);
  byId("merge-usage").textContent = phones.length ? "Connected phones today · "+volume(usage) : "No mobile links";
  const pair = rates => "↓ "+rates[0].toFixed(2)+"   ↑ "+rates[1].toFixed(2)+" Mbps";
  const rates = pair(data.history.at(-1) || [0,0]);
  const engineName = {system:"net-merge · System-wide",app:"net-merge · Proxy apps",fallback:"Local proxy · Recovering"};
  const preferred = data.links.filter(x=>x.role==="Preferred").map(x=>x.name);
  const shared = preferred.length ? " · Shared router · Prefer "+preferred.join(", ") : "";
  byId("merge-summary").textContent = (engineName[data.engine]||"Merge")+shared+" · "+data.links.filter(x=>x.active).length+" of "+data.links.length+" in use · "+rates;
  byId("merge-total").textContent = "Last 90 s · Download (mint) / upload (blue) · "+rates+
    " · Session ↓ "+volume(data.total[0])+" ↑ "+volume(data.total[1]);
  mergeChart(data.history);
  for (const phone of phones) {
    limits.append(limitButton(phone,false));
    const primary = current?.links?.cell;
    const match = primary?.adapter ? data.links.some(x=>x.quota?.key===phone.quota.key && x.name===primary.adapter) :
      primary?.connected && phone.kind===primary.transport && phones.filter(x=>x.kind===phone.kind).length===1;
    if (!match || primary?.transport==="Wi-Fi") continue;
    const q = phone.quota;
    cell.hidden = false;
    cell.append(limitButton(phone,true),volume(q.used)+" today · "+
      (q.limit == null ? "Unlimited" : volume(q.remaining)+" left"));
  }
  if (focus) Array.from(document.querySelectorAll("[data-control]")).find(b=>b.dataset.control===focus)?.focus({preventScroll:true});
  byId("merge-links").replaceChildren(...data.links.map(x=>{
    const article = document.createElement("article");
    const line = (tag,text) => {
      const item = document.createElement(tag);
      item.textContent = text;
      article.append(item);
    };
    line("strong",[x.name,x.kind,x.carrier,x.state==="Limit reached"?x.state:x.health||x.state].filter(Boolean).join(" · "));
    if (x.role) line("p",x.role+" · Shared router"+(x.linkMbps ? " · "+x.linkMbps+" Mbps Wi-Fi link" : ""));
    line("p","Merge "+pair(x.speed)+" · "+x.active+" flows");
    line("p","Since connection ↓ "+volume(x.down)+" ↑ "+volume(x.up));
    if (x.physical.every(v=>v!=null)) line("p","Adapter "+pair(x.physical));
    const q = x.quality || {};
    const value = (n,u)=> n==null ? "—" : n.toFixed(1)+u;
    line("p","Ping "+value(q.ping," ms")+" · Jitter "+value(q.jitter," ms")+" · Loss "+value(q.loss,"%")+" ("+(q.samples||0)+")");
    if (x.quota) line("p",volume(x.quota.used)+" today · "+(x.quota.limit==null?"Unlimited":volume(x.quota.remaining)+" left"));
    return article;
  }));
}
async function loadMerge() {
  const request = ++mergeRequest;
  try {
    const response = await fetch(mergeApi+"status",{cache:"no-store",signal:AbortSignal.timeout(3000)});
    const data = await response.json();
    if (request === mergeRequest) renderMerge(data);
  } catch { if (request === mergeRequest) renderMerge(null); }
}
async function pollMerge() {
  if (!document.hidden) await loadMerge();
  setTimeout(pollMerge,3000);
}
pollMerge();
