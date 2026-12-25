const $ = id => document.getElementById(id);
const key = new URLSearchParams(location.search).get('key') || sessionStorage.getItem('pairKey') || '';
if (key) sessionStorage.setItem('pairKey', key);
let queue = [null, null, null, null], selected = -1, busy = false, querying = false;
let decoding = false;
let stream = null, lastRaw = '', lastSeen = 0, revision = 0, draftWarnings = [];
try { const q = JSON.parse(localStorage.getItem('b1QueueV2')); if (Array.isArray(q) && q.length === 4) queue = q; } catch {}
function msg(s, error = false) { $('message').textContent = s; $('message').className = 'msg' + (error ? ' error' : ''); }
async function api(path, data) {
  const r = await fetch('/api/' + path, { method: data === undefined ? 'GET' : 'POST', headers: { 'X-Pairing-Key': key, 'Content-Type': 'application/json' }, body: data === undefined ? undefined : JSON.stringify(data) });
  const j = await r.json(); if (!r.ok) throw Error(j.error || '请求失败'); return j;
}
const lines = () => ['line1', 'line2', 'line3'].map(id => $(id).value.trim());
const count = () => queue.filter(Boolean).length;
function persist() { localStorage.setItem('b1QueueV2', JSON.stringify(queue)); }
function drawQueue() {
  $('slots').replaceChildren();
  queue.forEach((item, i) => {
    const b = document.createElement('button'); b.className = 'slot' + (selected === i ? ' active' : '');
    b.disabled = busy;
    const title = document.createElement('span'); title.className = 'slot-number'; title.textContent = ['左上', '右上', '左下', '右下'][i]; b.append(title);
    if (item) for (const text of item.lines) { const p = document.createElement('span'); p.textContent = text || ' '; b.append(p); }
    else { const p = document.createElement('span'); p.className = 'sub'; p.textContent = '空位 · 下次扫码填入'; b.append(p); }
    b.onclick = () => { selected = i; const l = queue[i]?.lines || ['', '', '']; ['line1', 'line2', 'line3'].forEach((id, j) => $(id).value = l[j]); draftWarnings = queue[i]?.warnings || []; $('draftWarning').textContent = draftWarnings.join('；'); drawQueue(); };
    $('slots').append(b);
  });
  $('queueCount').textContent = count() + ' / 4';
  $('print').textContent = `打印这一版 · ${count()} 张${count() < 4 ? '，其余空白' : ''}`;
  $('remove').disabled = selected < 0 || !queue[selected] || busy;
  $('add').textContent = selected >= 0 && queue[selected] ? '保存到所选位置' : '加入待打印';
  $('add').disabled = busy; $('lookup').disabled = busy || querying || decoding; $('live').disabled = busy || decoding; $('photo').disabled = busy || decoding || querying;
}
let previewSettings, calibrationSettings;
async function preview() {
  previewSettings=null; const n = ++revision; $('print').disabled = true;
  if (!count()) { $('preview').hidden = true; $('empty').hidden = false; return; }
  try {
    const j = await api('preview', { labels: queue.map(x => x?.lines || null) });
    if (n !== revision) return;
    previewSettings=j.settings;
    $('preview').src = 'data:image/png;base64,' + j.image; $('preview').hidden = false; $('empty').hidden = true; $('print').disabled = busy;
  } catch (e) { msg(e.message, true); }
}
async function commitDraft(automatic = false) {
  const l = lines(); if (!l[0] || !/^C\d+$/i.test(l[2])) throw Error('请填写第一行参数及有效立创编号');
  let slot = selected >= 0 ? selected : queue.findIndex(x => !x);
  if (slot < 0) throw Error('四格已满，请先打印或选择一格替换');
  const proposed = queue.map(x => x?.lines || null); proposed[slot] = l;
  await api('preview', { labels: proposed }); // Reject overflow before changing the saved queue.
  queue[slot] = { lines: l, warnings: automatic ? draftWarnings : [] }; selected = -1;
  persist(); drawQueue(); await preview();
  msg(`已加入 ${l[2]}，当前 ${count()} / 4`);
  if (count() === 4 && $('auto').checked && queue.every(x => !x.warnings?.length)) await print();
}
async function lookup(raw = $('raw').value, registered = false) {
  if (querying || busy) return;
  if (count() === 4 && selected < 0) { msg('四格已满，请先打印，或点击一格后扫码替换', true); return; }
  querying = true; drawQueue(); msg(registered?'已识别，正在查询商城资料…':'正在查询元器件资料…');
  try {
    const j = await api('lookup', { raw });
    if (j.receipt && !registered) {
      showReceipt(j.receipt);
      if (!j.receipt.registered) {msg(j.receipt.batch_message,true);return;}
    }
    ['line1', 'line2', 'line3'].forEach((id, i) => $(id).value = j.lines[i]);
    draftWarnings = j.warnings || []; $('draftWarning').textContent = draftWarnings.join('；');
    if (draftWarnings.length) msg('已查到资料，请补充确认后点击“加入待打印”：' + draftWarnings.join('；'), true);
    else await commitDraft(true);
  } catch (e) { msg((registered?'已识别，查询或排版未完成：':'')+e.message, true); }
  finally { querying = false; drawQueue(); }
}
function setBusy(value) {
  busy = value;
  for (const id of ['line1', 'line2', 'line3', 'raw', 'auto', 'save', 'probe', 'clear']) $(id).disabled = value;
  drawQueue();
}
async function followJob(id, snapshot) {
  for (let i = 0; i < 90; i++) {
    await new Promise(r => setTimeout(r, 1000));
    const s = await api('jobs/' + id);
    if (s.status === 'completed') {
      // Pending labels remain until the printer confirms the page completed.
      if (JSON.stringify(queue) === JSON.stringify(snapshot)) queue = [null, null, null, null];
      localStorage.removeItem('b1PendingJob'); persist(); selected = -1;
      msg(`打印完成：${s.labels} 张标签。可以继续扫码。`); return;
    }
    if (s.status === 'error' || s.status === 'missing') {
      localStorage.removeItem('b1PendingJob');
      throw Error(s.error || '服务已重启，无法确认上次任务。请检查出纸，待打印内容已保留。');
    }
  }
  throw Error('暂时无法确认打印结果，待打印内容已保留。请检查出纸后刷新查看任务状态。');
}
async function print() {
  if (busy || !count() || !previewSettings) return;
  const snapshot = structuredClone(queue); setBusy(true); $('print').disabled = true;
  msg('正在打印这一版，等待打印机确认…');
  try {
    const j = await api('print', { settings:previewSettings, labels: snapshot.map(x => x?.lines || null) });
    localStorage.setItem('b1PendingJob', JSON.stringify({ id: j.id, snapshot }));
    await followJob(j.id, snapshot);
  } catch (e) { msg(e.message, true); }
  finally { setBusy(false); drawQueue(); await preview(); }
}
function decode(source, w, h) {
  const scale = Math.min(1, 1600 / Math.max(w, h)), c = document.createElement('canvas');
  c.width = Math.round(w * scale); c.height = Math.round(h * scale);
  const ctx = c.getContext('2d', { willReadFrequently: true }); ctx.drawImage(source, 0, 0, c.width, c.height);
  const px = ctx.getImageData(0, 0, c.width, c.height); return jsQR(px.data, c.width, c.height, { inversionAttempts: 'attemptBoth' });
}
function showReceipt(r) {
  const s=r.quantity_conflict?'二维码已登记，但数量与上次不同，请在库存中核对':r.duplicate?'已入库，此码重复扫描未增加数量':r.quantity_added===null?'已登记物料，数量待补充':`已入库 ${r.quantity_added} 个`;
  $('receiptState').textContent=r.code+' · '+(r.batch_message||s)+(r.decode_ms==null?'':' · 解码 '+(r.decode_ms/1000).toFixed(2)+' 秒');
}
async function scanned(raw, explicit = false, receipt = null) {
  if (!explicit && raw === lastRaw) { lastSeen = Date.now(); return; }
  if (querying || busy) { if(receipt) showReceipt(receipt); return; }
  lastRaw = raw; lastSeen = Date.now(); $('raw').value = raw;
  let result;
  try { result=receipt || await api('scan',{raw}); showReceipt(result); if(!result.registered){msg(result.batch_message,true);return;} } catch(e) {msg('入库登记失败：'+e.message,true);return;}
  navigator.vibrate?.(70); await lookup(result.code, true);
}
function uploadPhoto(file) {
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();
    xhr.open('POST','/api/decode');
    xhr.setRequestHeader('Content-Type','application/octet-stream');
    xhr.setRequestHeader('X-Pairing-Key',key);
    xhr.responseType='json';
    xhr.timeout=45000;
    xhr.upload.onprogress=e=>{
      if(e.lengthComputable)msg('照片上传中 '+Math.round(e.loaded/e.total*100)+'%');
    };
    xhr.upload.onload=()=>msg('上传完成，电脑正在识别二维码…');
    xhr.onerror=xhr.ontimeout=()=>reject(Error('传输中断或超时，请先核对库存和 Wi-Fi 连接'));
    xhr.onload=()=>{
      if(xhr.status===200 && xhr.response)resolve(xhr.response);
      else reject(Error(xhr.response?.error||'照片上传失败，请刷新页面并检查配对'));
    };
    xhr.send(file);
  });
}
$('photo').onchange = async e => {
  const f=e.target.files[0]; if(!f || decoding)return;
  decoding=true;
  stop();drawQueue();
  $('receiptState').textContent='';
  try {
    if(f.size>20*1024*1024)throw Error('照片超过 20 MB，请用普通拍照模式');
    msg('正在上传照片到本机…');
    const result=await uploadPhoto(f);
    await scanned(result.raw,true,{...result.receipt,decode_ms:result.decode_ms});
  }catch(e){msg(e.message,true);}
  finally{e.target.value='';decoding=false;drawQueue();}
};
function stop() { stream?.getTracks().forEach(t => t.stop()); stream = null; $('video').hidden = true; $('stop').hidden = true; }
$('live').onclick = async () => {
  if (!navigator.mediaDevices?.getUserMedia) { msg('此连接使用拍照扫码：点击上方拍摄按钮。连续取景需 HTTPS 安全连接。'); $('photo').click(); return; }
  try {
    stop(); stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 1280 } }, audio: false });
    $('video').srcObject = stream; $('video').hidden = false; $('stop').hidden = false; await $('video').play();
    const tick = () => {
      if (!stream) return;
      const v = $('video');
      if (v.readyState >= 2 && !busy && !querying) {
        const q = decode(v, v.videoWidth, v.videoHeight);
        if (q) scanned(q.data); else if (Date.now() - lastSeen > 1200) lastRaw = '';
      }
      setTimeout(tick, 400);
    }; tick(); msg('对准二维码，每袋加入一格；移开二维码后可再次扫码');
  } catch (e) { stop(); msg('无法开启相机：' + e.message, true); }
};
$('stop').onclick = stop; window.addEventListener('pagehide', stop);
$('lookup').onclick = () => lookup(); $('print').onclick = print;
$('add').onclick = async () => { try { await commitDraft(); } catch (e) { msg(e.message, true); } };
$('remove').onclick = async () => { if (selected >= 0 && !busy) { queue[selected] = null; selected = -1; persist(); drawQueue(); await preview(); } };
$('clear').onclick = async () => { if (!busy) { queue = [null, null, null, null]; selected = -1; persist(); drawQueue(); await preview(); msg('待打印列表已清空'); } };
$('new').onclick = () => { selected = -1; ['line1', 'line2', 'line3'].forEach(id => $(id).value = ''); draftWarnings = []; $('draftWarning').textContent = ''; drawQueue(); };
$('save').onclick = async () => { try { const b = {}; for (const id of ['port', 'density', 'font', 'offset_x', 'offset_y']) b[id] = $(id).value; const saved=await api('settings', b);
  for(const id of ['offset_x','offset_y']) $(id).value=saved[id];
  $('calPrint').disabled=$('correct').disabled=true;
  $('calBox').hidden=true; msg('打印设置已保存'); await preview(); } catch (e) { msg(e.message, true); } };
$('probe').onclick = async () => { try { msg('正在检测 B1…'); const s = await api('probe', {}); $('printerState').textContent = s.model + ' · ' + s.port + ' · ' + s.paper; msg('B1 和四联纸已确认'); } catch (e) { msg(e.message, true); } };
(async () => {
  drawQueue();
  try {
    const s = await api('status');
    for (const p of s.ports) { const o = document.createElement('option'); o.value = p.port; o.textContent = p.port + ' · ' + p.name; $('port').append(o); }
    for (const id of ['port', 'density', 'font', 'offset_x', 'offset_y']) $(id).value = s.settings[id];
    $('pair').src = 'data:image/png;base64,' + s.pair_qr; $('phoneLink').textContent = s.phone_url;
    $('phoneLink').href = s.phone_url;
    $('otherLinks').replaceChildren();
    for (const link of s.phone_links || []) {
      const a = document.createElement('a'); a.href = link.url; a.textContent = link.interface + '：' + new URL(link.url).host;
      a.style.display = 'block'; a.style.marginTop = '8px'; $('otherLinks').append(a);
    }
    const pending = JSON.parse(localStorage.getItem('b1PendingJob') || 'null');
    if (pending) { setBusy(true); msg('正在检查上次打印任务…'); try { await followJob(pending.id, pending.snapshot); } finally { setBusy(false); } }
    await preview();
  } catch (e) { msg('连接失败：' + e.message, true); }
})();

$('calPreview').onclick=async()=>{
  try {
    const res=await api('preview',{calibration:true});
    if(busy)return;
    $('correct').disabled=true;
    calibrationSettings=res.settings;
    $('calImage').src='data:image/png;base64,'+res.image;
    $('calBox').hidden=false;
    $('calPrint').disabled=false;
    msg('校准页使用已保存偏移 '+res.settings.offset_x+' / '+res.settings.offset_y+' mm');
  }catch(e){msg(e.message,true);}
};
$('calPrint').onclick=async()=>{
  if(busy || querying || !confirm('打印一版校准页？待打印标签会保留。'))return;
  setBusy(true);
  try {
    $('calPreview').disabled=true;
    const job=await api('print',{calibration:true,settings:calibrationSettings});
    for(let i=0;i<90;i++){
      await new Promise(resolve=>setTimeout(resolve,1000));
      const state=await api('jobs/'+job.id);
      if(state.status==='completed'){
        $('correct').disabled=false;
        msg('校准页已打印，请测量十字中心的偏差。');return;
      }
      if(state.status!=='printing')throw Error(state.error||'任务状态未知，请检查出纸');
    }
    throw Error('等待校准超时，请检查出纸');
  }catch(e){msg(e.message,true);}
  finally{$('calPreview').disabled=false;setBusy(false);}
};
$('correct').onclick=()=>{
  const offsets=['errorX','errorY'].map((id,i)=>
    Math.round((calibrationSettings[['offset_x','offset_y'][i]]-$(id).valueAsNumber)*8)/8);
  if(offsets.some(v=>!Number.isFinite(v)||Math.abs(v)>3)){
    msg('请填写两项偏差，校正后的偏移须在 ±3 mm 内。',true);return;
  }
  [$('offset_x').value,$('offset_y').value]=offsets;
  msg('已填入校正值，请保存后重新试印。');
};
