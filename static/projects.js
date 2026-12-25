'use strict';
$('bomMeaning').insertAdjacentHTML('afterend', `
<div id="createBox" hidden><p class="hint">确认全部非排除行后创建项目。按审核时的套数汇总，创建时不会预留或扣库。</p>
<div class="toolbar"><label>项目 / 制作批次<input id="projectName" maxlength="100" placeholder="例如：采集板 V2 · 第一批"></label>
<button id="createProject" class="primary compact">从 BOM 建项目</button></div></div>`);
$('stockEvents').insertAdjacentHTML('beforebegin', `
<details><summary>单料出库与库内损耗</summary>
<p class="hint">单料出库将生成独立项目，后续可在项目内退料。库内损耗直接扣减未预留库存。</p>
<div class="toolbar"><label>出库项目 / 批次<input id="outName" maxlength="100"></label><label>数量<input id="outQty" type="number" min="1" step="1"></label>
<label>原因<input id="outNote" maxlength="500"></label></div>
<div class="row"><button id="singleOut">单料出库</button><button id="stockLoss">登记库内损耗</button></div></details>`);
document.body.insertAdjacentHTML('beforeend', `
<main class="wide" id="panel-projects" hidden>
<section class="card"><h1>项目与领料</h1>
<p class="sub">从已确认的 BOM 创建项目，或在库存详情中单料出库。预留只占用可用量，领料才扣减在库量。</p>
<div class="toolbar"><label>项目记录<select id="projectPicker"></select></label><button class="compact" id="refreshProject">刷新项目</button></div>
<div id="projectMessage" role="status" class="manage-msg"></div>
<div id="projectView" hidden>
<h2 id="projectTitle"></h2><div id="projectMeta" class="hint"></div>
<div id="projectStats" class="stats"></div>
<div id="actionBox">
<div class="toolbar"><label>操作<select id="moveAction"><option value="issue">领料出库</option><option value="reserve">预留库存</option><option value="release">释放预留</option><option value="return">退料入库</option><option value="loss">已领物料报损</option></select></label>
<button id="fillMove">填入本次可操作量</button><button id="clearMove" class="compact">清空数量</button></div>
<p id="moveHint" class="hint"></p></div>
<div class="scroll-table" id="projectLines"></div>
<div id="commitBox"><label>操作说明（报损、结项必填）<input id="moveNote" maxlength="500"></label>
<div class="row"><button class="primary" id="commitMove">确认批量操作</button><button id="closeProject">结项并释放预留</button></div></div>
<h2 style="margin-top:24px">项目流水</h2><div id="projectHistory" class="scroll-table"></div>
</div></section>
<section class="card"><h2>数据备份与恢复</h2>
<p class="hint">备份保存在电脑数据目录的 backups 文件夹。建议另存到外部磁盘。恢复仅在电脑本地执行，写入全新目录。</p>
<button id="backupNow">立即备份</button><div role="status" class="manage-msg" id="backupMessage"></div>
<details><summary>最近备份和恢复方法</summary><div id="backupFiles"></div>
<p class="hint">停止服务后，在项目目录运行 python backup.py restore "备份文件完整路径" restored-data，再用 .\\start.ps1 -DataDir .\\restored-data 启动恢复副本。查看 README 了解校验、切换与回退方法。</p>
</details></section></main>`);

let activeProject=null, projectRequest=0;
const moveInfo={
  issue:'优先使用本项目预留，再使用未预留的现货。可分批领料，缺料行可留空。',
  reserve:'仅预留本项目尚未领用、尚未预留的需求量，不影响在库数量。',
  release:'释放后，该数量可以分配给其他项目。',
  return:'将项目现持物料退回仓库，退回后不自动预留。',
  loss:'仅登记项目已领物料损耗，不再扣库。报损后可补领。'
};
function maxMove(r,action){
  const remaining=r.required-r.held;
  switch(action){
    case 'issue':return Math.min(remaining,r.available+r.reserved);
    case 'reserve':return Math.min(remaining-r.reserved,r.available);
    case 'release':return r.reserved;
    default:return r.held;
  }
}
function drawLines(){
  const p=activeProject, action=$('moveAction').value;
  $('moveHint').textContent=moveInfo[action];
  const headers=['料号','库位','需求','在库','可用','本项目预留','累计领料','已退','损耗',p.closed?'结项用量':'现持'];
  if(!p.closed)headers.push('缺料','本次数量');
  const rows=p.lines.map(r=>{
    const cells=[r.code,r.location,r.required,r.stock,r.available,r.reserved,r.issued,r.returned,r.lost,r.held];
    if(!p.closed){
      const input=el('input');
      input.type='number';input.min='1';input.step='1';input.max=maxMove(r,action);
      input.dataset.code=r.code;input.disabled=input.max==='0';input.placeholder='最多 '+input.max;
      input.setAttribute('aria-label',r.code+' '+humanKind(action));
      cells.push(el('span',r.shortage,r.shortage?'short':''),input);
    }
    return cells;
  });
  $('projectLines').replaceChildren(table(headers,rows));
}
function drawProject(p){
  activeProject=p;
  $('projectView').hidden=false;
  $('projectTitle').textContent=p.name+(p.closed?' · 已结项':' · 进行中');
  $('projectMeta').textContent=(p.filename?p.filename+' · '+p.boards+' 套':'单料出库')+' · 创建于 '+dateText(p.created);
  $('actionBox').hidden=$('commitBox').hidden=!!p.closed;
  $('moveNote').value='';
  $('projectStats').replaceChildren();
  for(const [key,label] of [['required','计划用量'],['reserved','预留'],['held',p.closed?'结项用量':'项目现持'],['lost','累计损耗'],['shortage','当前缺料']]){
    if(p.closed && key==='shortage')continue;
    const card=el('div');card.append(el('strong',p.lines.reduce((sum,r)=>sum+r[key],0)),el('span',label));
    $('projectStats').append(card);
  }
  drawLines();
  $('projectHistory').replaceChildren(table(['时间','操作','物料与数量','说明'],p.history.map(h=>[
    dateText(h.created),humanKind(h.action),Object.entries(h.quantities).map(([code,n])=>code+' × '+n).join('，'),h.note
  ])));
}
async function refreshProjects(id=$('projectPicker').value){
  const request=++projectRequest;
  $('projectView').hidden=true;
  manageMessage('projectMessage','');
  try{
    const {projects}=await api('projects');
    if(request!==projectRequest)return;
    const picker=$('projectPicker');
    picker.replaceChildren(...projects.map(p=>new Option(p.name+(p.closed?' · 已结项':''),p.id)));
    if(!projects.length){manageMessage('projectMessage','暂无项目，请先在表格审核页确认 BOM 并创建项目。');return;}
    if(projects.some(p=>p.id===id))picker.value=id;
    const p=await api('projects/'+picker.value);
    if(request===projectRequest)drawProject(p);
  }catch(e){manageMessage('projectMessage',e.message,true);}
}
function openProject(id){
  tabView('projects',id);
}
$('createProject').onclick=async()=>{
  const name=$('projectName').value.trim();
  if(!name){manageMessage('importMessage','请填写项目名称',true);return;}
  try{
    const p=await api('projects',{name,bom_id:importRecord.id,expected_updated:importRecord.updated});
    $('projectName').value='';openProject(p.id);
  }catch(e){manageMessage('importMessage',e.message,true);}
};
$('projectPicker').onchange=()=>refreshProjects();
$('refreshProject').onclick=()=>refreshProjects();
$('moveAction').onchange=$('clearMove').onclick=drawLines;
$('fillMove').onclick=()=>{
  for(const input of $('projectLines').querySelectorAll('input:not(:disabled)'))input.value=input.max;
};
async function submitMove(action){
  const p=activeProject, note=$('moveNote').value.trim(), quantities={};
  try{
    if(action!=='close'){
      for(const input of $('projectLines').querySelectorAll('input:not(:disabled)')){
        if(input.validity.badInput || !input.checkValidity())throw Error(input.dataset.code+' 数量应为 1 到 '+input.max+' 的整数');
        if(input.value)quantities[input.dataset.code]=input.valueAsNumber;
      }
      if(!Object.keys(quantities).length)throw Error('请先填入数量');
    }
    if(['close','loss'].includes(action)&&!note)throw Error('请填写操作说明');
    const summary=action==='close'?'释放剩余预留并锁定该项目。请先退回余料，结项后不能退料。':
      humanKind(action)+'，共 '+Object.keys(quantities).length+' 种、'+Object.values(quantities).reduce((a,b)=>a+b,0)+' 个。';
    if(!confirm(p.name+' · '+summary+'确定继续？'))return;
    const updated=await api('projects/'+p.id+'/move',{action,note,quantities,expected_updated:p.updated});
    if($('projectPicker').value!==p.id)return;
    drawProject(updated);
    $('projectPicker').selectedOptions[0].textContent=updated.name+(updated.closed?' · 已结项':'');
    manageMessage('projectMessage',humanKind(action)+'已登记');
  }catch(e){manageMessage('projectMessage',e.message,true);}
}
$('commitMove').onclick=()=>submitMove($('moveAction').value);
$('closeProject').onclick=()=>submitMove('close');
async function directOut(action){
  const item=inventorySelected,quantity=$('outQty').valueAsNumber;
  if(!Number.isSafeInteger(quantity)||quantity<1||quantity>item.available){
    manageMessage('stockMessage','请填写不超过可用量的正整数',true);return;
  }
  if(!confirm(humanKind(action)+' '+item.code+' × '+quantity+'，确认扣减库存？'))return;
  try{
    const result=await api('inventory/'+item.code+'/out',{action,quantity,name:$('outName').value,
      note:$('outNote').value,expected_updated:item.updated});
    await loadStockDetail(item.code);await loadInventory();
    if(result.project)openProject(result.project);
    else manageMessage('stockMessage','已记录库内损耗');
  }catch(e){manageMessage('stockMessage',e.message,true);}
}
$('singleOut').onclick=()=>directOut('issue');
$('stockLoss').onclick=()=>directOut('warehouse_loss');
async function listBackups(){
  try{
    const {files,warning}=await api('backups');
    $('backupFiles').replaceChildren(...files.map(f=>el('div',f)));
    if(warning)manageMessage('backupMessage',warning,true);
  }catch(e){manageMessage('backupMessage',e.message,true);}
}
$('backupNow').onclick=async()=>{
  $('backupNow').disabled=true;
  try{
    const b=await api('backups',{});
    manageMessage('backupMessage','已备份至 backups/'+b.filename);
    await listBackups();
  }catch(e){manageMessage('backupMessage',e.message,true);}
  finally{$('backupNow').disabled=false;}
};
listBackups();
