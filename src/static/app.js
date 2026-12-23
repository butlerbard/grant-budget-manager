const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
let S={data:null,page:'home',project:null,importPreview:null,expenseImportPreview:null,search:'',homeStatus:'active'};
const budgetDataChannel='project-finance-budget-data-v1';
const systemRuntime={ready:false,stopped:false,healthTimer:0,healthFailures:0,nativeFetch:window.fetch.bind(window)};
function setSystemGuard(state,title,message,secondary=''){const guard=$('#systemGuard');if(!guard)return;guard.dataset.state=state;guard.hidden=false;const card=guard.querySelector('.system-guard-card');card.innerHTML=`<div class="system-guard-spinner" aria-hidden="true"></div><h1 id="systemGuardTitle">${esc(title)}</h1><p id="systemGuardMessage">${esc(message)}</p>${secondary?`<p class="system-guard-secondary">${esc(secondary)}</p>`:''}`;document.body.setAttribute('aria-busy','true')}
function showSystemStopped(startup=false){if(systemRuntime.stopped)return;systemRuntime.stopped=true;systemRuntime.ready=false;if(systemRuntime.healthTimer)clearInterval(systemRuntime.healthTimer);setSystemGuard('stopped',startup?'無法連接經費管理程式':'經費管理程式已停止回應','請關閉目前分頁，重新執行「啟動經費管理.bat」。','關閉分頁後，尚未儲存的表單資料將無法保留。若中斷前剛按下儲存，重新啟動後請先檢查紀錄是否已建立，避免重複新增。')}
function showSystemLoadFailure(){if(systemRuntime.stopped)return;systemRuntime.stopped=true;setSystemGuard('stopped','經費管理資料載入失敗','請關閉目前分頁，重新執行「啟動經費管理.bat」。','如果再次發生，請記下錯誤畫面並回報。')}
function showStartupError(info){systemRuntime.stopped=true;document.body.classList.add('startup-blocked');if(info.kind==='newer'){setSystemGuard('stopped','請更新程式',`這份資料由較新版本建立（資料版本 ${info.version}，程式支援到 ${info.supported_version}）。為避免寫壞資料，已停止開啟。`);return}setSystemGuard('stopped','資料升級失敗，已還原','新版程式轉換資料時發生錯誤。資料已還原為升級前的狀態，沒有遺失。請先改用舊版程式，並把下列檔案交給維護者。',`升級前備份：${info.backup||''}\n錯誤訊息：${info.detail||''}`)}
function isLocalApiRequest(input){try{const raw=typeof input==='string'?input:input?.url||'';const u=new URL(raw,location.href);return u.origin===location.origin&&u.pathname.startsWith('/api/')}catch{return false}}
window.fetch=async function(input,init){try{return await systemRuntime.nativeFetch(input,init)}catch(error){if(systemRuntime.ready&&!systemRuntime.stopped&&error?.name!=='AbortError'&&isLocalApiRequest(input))showSystemStopped();throw error}};
const wait=(ms)=>new Promise(resolve=>setTimeout(resolve,ms));
async function waitForLocalServer(timeoutMs=20000){const until=Date.now()+timeoutMs;while(Date.now()<until){const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),1200);try{const response=await systemRuntime.nativeFetch(`/api/health?check=${Date.now()}`,{cache:'no-store',signal:controller.signal});if(response.ok)return true}catch{}finally{clearTimeout(timer)}await wait(450)}return false}
function startHealthMonitor(){if(systemRuntime.healthTimer)clearInterval(systemRuntime.healthTimer);systemRuntime.healthFailures=0;systemRuntime.healthTimer=setInterval(async()=>{if(!systemRuntime.ready||systemRuntime.stopped)return;const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),1400);try{const response=await systemRuntime.nativeFetch(`/api/health?check=${Date.now()}`,{cache:'no-store',signal:controller.signal});if(!response.ok)throw Error('Health check failed');systemRuntime.healthFailures=0}catch{systemRuntime.healthFailures++;if(systemRuntime.healthFailures>=2)showSystemStopped()}finally{clearTimeout(timer)}},2500)}
async function startApp(){setSystemGuard('loading','正在載入經費管理資料','請稍候，載入完成後會自動進入系統。');if(!await waitForLocalServer()){showSystemStopped(true);return}try{await load();if(!S.data||!Array.isArray(S.data.projects))throw Error('載入資料格式不正確');systemRuntime.ready=true;const guard=$('#systemGuard');if(guard)guard.hidden=true;document.body.removeAttribute('aria-busy');startHealthMonitor()}catch(error){if(error.startupError)showStartupError(error.startupError);else showSystemLoadFailure()}}
if(storageGet('tablePageSizeVersion')!=='4'){storageSet('tablePageSize','50');storageSet('tablePageSizeVersion','4')}
const money=n=>new Intl.NumberFormat('zh-TW',{minimumFractionDigits:0,maximumFractionDigits:2}).format(Number(n||0));
const numericMoney=x=>Number(String(x?.value??x??0).replaceAll(',','')||0);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const proj=()=>S.data?.projects.find(x=>x.id==S.project);
const budgets=()=>S.data?.budgets.filter(x=>x.project_id==S.project)||[];
const expenses=()=>S.data?.expenses.filter(x=>x.project_id==S.project)||[];
// 僅供顯示，以後端為準。用於尚未送出的核銷表單與匯入預覽。
function previewPendingState(x,form=false){if(form)return !validDate(x.submitted_date)||!validDate(x.voucher_date)||isoDate(x.submitted_date)>localToday();const valid=v=>/^\d{4}-\d{2}-\d{2}$/.test(String(v||''));return !x.voided&&(!valid(x.submitted_date)||!valid(x.voucher_date)||x.submitted_date>localToday())}
// 僅供顯示，以後端為準。
function budgetExpenseSplit(item,rows=expenses()){const related=rows.filter(x=>Number(x.budget_item_id)===Number(item.id)&&!x.voided);return{confirmed:related.filter(x=>x.status==='confirmed').reduce((sum,x)=>sum+Number(x.amount||0),0),pending:related.filter(x=>x.status==='pending').reduce((sum,x)=>sum+Number(x.amount||0),0)}}
const transfers=()=>S.data?.transfers.filter(x=>x.project_id==S.project)||[];
let sources=['補助款','自籌款'];
async function loadWithBackground(){let r=await fetch('/api/data');if(!r.ok){const failure=await r.json(),error=Error(failure.error||'無法載入專案資料');error.startupError=failure.startup_error;throw error}S.data=await r.json();if(!S.data||!Array.isArray(S.data.projects))throw Error('專案資料格式不正確');if(S.project&&!S.data.projects.some(p=>p.id==S.project))S.project=null;sources=S.data.options?.[String(S.project)]?.source||[];drawProjectPicker();if(S.data.settings?.theme_choice)setTheme(S.data.settings.theme_choice,false);try{const channel=new BroadcastChannel(budgetDataChannel);channel.postMessage({type:'data-updated'});channel.close()}catch{}}
function drawProjectPicker(){sources=S.data.options?.[String(S.project)]?.source||[];const p=$('#projectPick');p.innerHTML=`<option value="" ${S.project?'':'selected'}>請選擇專案</option>`+(S.data.projects.map(x=>`<option value="${x.id}" ${x.id==S.project?'selected':''}>${esc(x.code)} · ${esc(x.name)}</option>`).join('')||'');}
async function api(data){const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});let v=await r.json();if(!r.ok){const error=Error(v.error||'操作失敗');error.httpStatus=r.status;throw error}return v}
let toastTimer=0;
function toast(s){const t=$('#toast');t.innerHTML=`<span>${esc(s)}</span><button type="button" aria-label="關閉提示" onclick="this.parentElement.classList.remove('show')">×</button>`;t.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.classList.remove('show'),8000);const form=$('#modalRoot form');if(form&&!String(s).startsWith('已')){let error=$('#modalSaveError');if(!error){error=document.createElement('div');error.id='modalSaveError';error.className='note warn';error.setAttribute('role','alert');form.insertAdjacentElement('afterend',error);const clear=()=>{error.hidden=true};form.addEventListener('input',clear);form.addEventListener('change',clear)}error.textContent=s;error.hidden=false}}
function fmtRatio(n){return n==null?'—':n===Infinity?'超支':(Math.round(Math.abs(n)*10000+1e-9)/100).toFixed(2)+'%'}
// 審查修正（2026-12-12）：預算 0 但有花費時比例無法計算，顯示紅字「超支」而不是「—」。
function spendRatio(spent,budget){return budget>0?spent/budget:spent>0?Infinity:null}
function rateCell(v){return `<td class="percent ${v===Infinity?'negative':''}">${fmtRatio(v)}</td>`}
function pageHead(title,sub,actions=''){return `<div class="page-head"><div><div class="eyebrow">PROJECT FINANCE</div><h1>${title}</h1><p>${sub}</p></div><div class="head-actions">${actions}</div></div>`}
function tableAlignmentPreset(page){
 const center={選取:'center','🔒':'center',操作:'center'},text={經費類別:'left',經費屬性:'left',預算科目:'left',單位:'left',備註:'left',批次說明:'left'},moneyColumns={初始預算:'right',流入:'right',流出:'right',流用後預算:'right',已核銷:'right',待核銷:'right',對帳餘額:'right',可用餘額:'right',金額:'right',流用金額:'right',核銷金額:'right'};
 const presets={home:{專案名稱:'left',執行起日:'center',執行迄日:'center',真實執行率:'center',預估執行率:'center'},budget:{...text,...moneyColumns},expenses:{...text,...moneyColumns,登錄日期:'center',憑證日期:'center',刪除時間:'center','經費類別／單位／屬性／科目':'left',付款對象分配:'left',刪除前狀態:'left'},transfers:{...text,...moneyColumns,流用日期:'center','流出單位／預算科目':'left','流入單位／預算科目':'left'},application:{...text,變更前預算:'right',變更後預算:'right',增減:'right'},options:{...text},email:{類型:'left','姓名／稱呼':'left',Email:'left',所屬單位:'left',寄送時間:'left',收件人:'left',結果:'left'}};
 return {...center,...(presets[page]||{})}
}
function table(headers,rows,opts={}){const key=opts.key||`${S.page}:${headers.join('|')}`;const pageName=({home:'所有專案',overview:'專案總覽',budget:'專案經費',expenses:'核銷紀錄',transfers:'經費流用',estimate:'補充保費估算',application:'經費流用變更',email:'Email報表',options:'選項資料'})[S.page]||'資料';const fieldNames=headers.filter(h=>h&&h!=='選取'&&h!=='操作').slice(0,3);const caption=opts.caption||pageName+'資料表'+(fieldNames.length?'，主要欄位為'+fieldNames.join('、'):'');return `<div class="table-component" data-table-key="${esc(key)}" data-align="${esc(JSON.stringify({...tableAlignmentPreset(S.page),...(opts.align||{})}))}" data-table-mode="${opts.mode||(opts.pageSize?"overview":"standard")}" data-page-size="${opts.pageSize||''}" data-no-page="${opts.noPage?'1':''}" data-scroll-table="${opts.scroll?'1':''}" data-no-align="${opts.noAlign?'1':'0'}" data-narrow-fit="${opts.narrowFit||0}"><div class="table-wrap"><table class="table" style="--col-count:${headers.length}"><caption class="visually-hidden">${esc(caption)}</caption><thead><tr>${headers.map((h,i)=>`<th scope="col" class="${h==='操作'||(!h&&i===headers.length-1)?'action-col':''} ${h==='選取'?'select-col':h==='🔒'?'lock-col':''} ${opts.narrowHide?.includes(h)?'col-narrow-hide':''}" ${h==='選取'?'data-column-label="選取"':''}>${h==='選取'&&opts.selectAll?`<input type="checkbox" aria-label="全選本頁" onchange="toggleVisibleChecks(this,'${opts.selectAll}')">`:h&&h!=='操作'&&h!=='選取'&&h!=='🔒'&&S.page!=='budget'&&opts.sort!==false?`<button type="button" class="sort-button" aria-label="依${esc(h)}排序">${h}<span class="sort-indicator">↕</span></button>`:h}</th>`).join('')}</tr></thead><tbody>${rows||''}</tbody></table></div><div class="table-pagination"></div></div>`}
function tabCount(value){const count=Number(value)||0;return `<span class="tab-count" aria-label="${count} 筆" title="${count} 筆">${count>999?'999+':count}</span>`}
function noProject(){return `${pageHead('開始管理專案','建立專案後，開始設定預算與經費紀錄。')}<div class="panel empty"><p>目前尚無專案</p><button class="primary" onclick="projectModal()">＋ 建立第一個專案</button></div>`}
function browseProject(id){S.project=Number(id);S.page='overview';drawProjectPicker();render()}
function planStatus(p,now=localToday()){if(p.end_date&&now>p.end_date)return 'done';if(p.start_date&&now<p.start_date)return 'future';return 'active'}
function localToday(){const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`}
function addCalendarMonths(date,months){const d=new Date(`${date}T12:00:00`),day=d.getDate();d.setDate(1);d.setMonth(d.getMonth()+months);d.setDate(Math.min(day,new Date(d.getFullYear(),d.getMonth()+1,0).getDate()));return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`}
function viewHome(){
 const all=S.data.projects||[],status=S.homeStatus||'active',todayDate=localToday(),cutoff=addCalendarMonths(todayDate,3),counts={active:0,future:0,done:0,all:all.length};
 all.forEach(p=>counts[planStatus(p,todayDate)]++);
 const plans=all.filter(p=>status==='all'||planStatus(p,todayDate)===status).sort((a,b)=>{const as=planStatus(a,todayDate),bs=planStatus(b,todayDate),rank={active:0,future:1,done:2};if(status==='all'&&rank[as]!==rank[bs])return rank[as]-rank[bs];return (a.end_date||'9999-12-31').localeCompare(b.end_date||'9999-12-31')||a.name.localeCompare(b.name,'zh-Hant')});
 const rows=plans.map(p=>{
  const e=S.data.expenses.filter(x=>x.project_id==p.id&&!x.voided),confirmed=e.filter(x=>x.status==='confirmed').reduce((sum,x)=>sum+Number(x.amount||0),0),forecast=e.reduce((sum,x)=>sum+Number(x.amount||0),0);
  const denominator=Number(p.total_budget||0),realRate=spendRatio(confirmed,denominator),forecastRate=spendRatio(forecast,denominator),soon=planStatus(p,todayDate)!=='done'&&p.end_date&&p.end_date>=todayDate&&p.end_date<=cutoff;
  return `<tr><td>${soon?'<span class="deadline-badge" title="專案將於三個月內到期" aria-label="專案將於三個月內到期">⏱️</span> ':''}<b>${esc(p.name)}</b><div class="muted">${esc(p.code)}</div></td><td>${esc(showDate(p.start_date))}</td><td>${esc(showDate(p.end_date))}</td>${rateCell(realRate)}${rateCell(forecastRate)}<td class="action-col"><button class="smallbtn" type="button" onclick="browseProject(${p.id})">瀏覽</button></td></tr>`
 }).join('');
 return `${pageHead('所有專案','按「瀏覽」進入專案；⏱️ 表示三個月內到期。',`<button class="primary" onclick="projectModal()">＋ 新增專案</button>`)}<div class="panel"><div class="home-toolbar-row"><div class="toolbar status-tabs">${[['active','執行中'],['future','未執行'],['done','已完成'],['all','總覽']].map(([k,label])=>`<button class="status-tab ${status===k?'active':''}" onclick="S.homeStatus='${k}';render()">${label} ${tabCount(counts[k])}</button>`).join('')}</div><div class="toolbar home-export"><label>匯出狀態 <select id="homeExportStatus"><option value="active" ${status==='active'?'selected':''}>執行中</option><option value="future" ${status==='future'?'selected':''}>未執行</option><option value="done" ${status==='done'?'selected':''}>已完成</option><option value="all" ${status==='all'?'selected':''}>總覽</option></select></label><label>格式 <select id="homeExportFormat"><option value="xlsx">Excel</option><option value="md">Markdown</option><option value="pdf">PDF</option></select></label><button class="secondary" type="button" onclick="exportProjects()">匯出專案</button></div></div>${table(['專案名稱','執行起日','執行迄日','真實執行率（占專案總額）','預估執行率（占專案總額）','操作'],rows||'<tr><td colspan="6" class="empty">此狀態沒有專案</td></tr>',{key:'home:projects'})}</div>`
}
async function exportProjects(){const status=$('#homeExportStatus').value,format=$('#homeExportFormat').value,pdfWindow=format==='pdf'?window.open('about:blank','_blank'):null;if(format==='pdf'&&!pdfWindow){toast('瀏覽器封鎖了報表預覽，請允許此網站開啟視窗');return}try{const r=await fetch(`/api/export-projects?status=${encodeURIComponent(status)}&format=${encodeURIComponent(format)}`);if(!r.ok){const e=await r.json();throw Error(e.error||'匯出失敗')}const blob=await r.blob();if(format==='pdf'){pdfWindow.location.replace(URL.createObjectURL(blob));return}const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=`所有專案_${{active:'執行中',future:'未執行',done:'已完成',all:'總覽'}[status]}.${format==='md'?'md':'xlsx'}`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}catch(e){pdfWindow?.close();toast(e.message)}}
function columnLabel(th){const sort=th.querySelector('.sort-button');return th.dataset.columnLabel||(sort?sort.childNodes[0].textContent.trim():th.textContent.trim())}
function defaultAlignment(label,key=''){if(/^(選取|🔒|操作)$/.test(label))return 'center';if(key==='home:projects')return label==='專案名稱'?'left':'center';if(key.startsWith('overview:')){if(/執行率/.test(label))return 'center';if(/預算|核銷|餘額/.test(label))return 'right';return 'left'}if(label==='列次')return 'center';if(S.page!=='email'&&/日期|刪除時間/.test(label))return 'center';if(/^(經費類別|經費屬性|預算科目|單位|批次說明|備註|納入科目)$/.test(label)||/單位／預算科目|經費類別／單位／屬性／科目|付款對象分配|刪除前狀態/.test(label))return 'left';if(/執行率|百分比|比率/.test(label))return 'center';if(/預算|金額|餘額|逐筆保費|差額|流入|流出|核銷/.test(label))return 'right';return 'left'}
function storageGet(key,fallback=''){try{return localStorage.getItem(key)??fallback}catch{return fallback}}
function storageSet(key,value){try{localStorage.setItem(key,value)}catch{}}
function fullBudgetColumns(){return storageGet('showFullBudgetColumns','0')==='1'}
function budgetColumnToggle(){return `<label class="budget-column-toggle"><input type="checkbox" ${fullBudgetColumns()?'checked':''} onchange="storageSet('showFullBudgetColumns',this.checked?'1':'0');render()">顯示完整欄位</label>`}
function applyTableAlignment(box){const t=box.querySelector('table'),key=box.dataset.tableKey,settings=S.data?.settings?.table_alignments?.[key]||{},defaults=JSON.parse(box.dataset.align||'{}');[...t.tHead.rows[0].cells].forEach((th,i)=>{th.style.textAlign='center';const align=settings[i]||'auto',label=columnLabel(th),value=align==='auto'?(defaults[i]||defaults[label]||defaultAlignment(label,key)):align;[...t.tBodies[0].rows].forEach(row=>{const cell=row.cells[i];if(cell&&!cell.hasAttribute('colspan'))cell.style.textAlign=value})})}
function openTableAlignment(box){const key=box.dataset.tableKey,headers=[...box.querySelectorAll('thead th')].map(columnLabel),current=S.data.settings?.table_alignments?.[key]||{};const options=[['auto','依資料類型'],['left','靠左'],['center','置中'],['right','靠右']];const fields=headers.map((h,i)=>`<div class="field"><label>${esc(h||`欄位 ${i+1}`)}</label><select name="align_${i}">${options.map(([v,label])=>`<option value="${v}" ${(current[i]||'auto')===v?'selected':''}>${label}</option>`).join('')}</select></div>`).join('');modal('表格欄位對齊',`<form id="tableAlignForm" class="formgrid">${fields}</form><ul class="hint hint-list"><li>只套用於目前這張表</li><li>「依資料類型」：文字靠左、金額靠右、日期與操作置中</li></ul>`,async()=>{const form=$('#tableAlignForm'),saved={...(S.data.settings.table_alignments||{})},columns={};headers.forEach((_,i)=>columns[i]=form.elements[`align_${i}`].value);saved[key]=columns;await api({op:'table_alignments_save',alignments:saved});S.data.settings.table_alignments=saved;closeModal(true);render();toast('欄位對齊已儲存')},{saveText:'儲存設定'})}
function updateTableWorkspaceMode(){const listPages=['home','budget','expenses','transfers','estimate','options'];const emailTab=$('[data-email-tab][aria-selected="true"]')?.dataset.emailTab;const emailListPage=S.page==='email'&&emailTab!=='settings';document.body.classList.toggle('table-workspace-page',listPages.includes(S.page)||(S.page==='application'&&!!S.flowReport)||emailListPage)}

function fitTableColumns(box,table,body,baseWidths){
  const wrap=box.querySelector('.table-wrap');
  const headers=[...table.tHead.rows[0].cells];
  headers.forEach((th,i)=>{
   if(!/^(.*日期|.*金額|初始預算|流入|流出|流用後預算|已核銷|待核銷|對帳餘額|可用餘額|.*執行率.*)$/.test(columnLabel(th)))return;
   [...body.rows].forEach(row=>row.cells[i]?.classList.add('nowrap-col'))
  });
  const visible=headers.map((th,i)=>getComputedStyle(th).display==='none'?-1:i).filter(i=>i>=0);
  const narrow=window.matchMedia('(max-width:850px)').matches;
  const narrowActionWidth=Number(box.dataset.narrowFit)||0;
  const narrowFit=narrow&&narrowActionWidth>0;
  const widths=baseWidths.slice();
  const textRange=document.createRange();
  visible.forEach(i=>{
   const h=columnLabel(headers[i]);
   if(/日期/.test(h))widths[i]=Math.max(widths[i],112);
   else if(/^(.*金額|初始預算|流入|流出|流用後預算|已核銷|待核銷|對帳餘額|可用餘額)$/.test(h))widths[i]=Math.max(widths[i],136);
   [...body.rows].forEach(row=>{
   const cell=row.cells[i];
   if(!cell?.classList.contains('nowrap-col')||cell.hasAttribute('colspan'))return;
   textRange.selectNodeContents(cell);
   const contentWidth=Math.max(0,...[...textRange.getClientRects()].map(rect=>rect.width));
   widths[i]=Math.max(widths[i],Math.ceil(contentWidth+24))})
  });
  const movable=visible.filter(i=>!headers[i].classList.contains('select-col')&&!headers[i].classList.contains('lock-col')&&!headers[i].classList.contains('action-col'));
  let flex=movable;
  if(narrowFit){
    const fixed=visible.filter(i=>!movable.includes(i));
    fixed.forEach(i=>{widths[i]=headers[i].classList.contains('select-col')?44:headers[i].classList.contains('lock-col')?28:narrowActionWidth||widths[i]});
    const flexibleWidth=Math.max(0,wrap.clientWidth-fixed.reduce((sum,i)=>sum+widths[i],0))/Math.max(1,movable.length);
    movable.forEach(i=>{widths[i]=flexibleWidth});
  }else if(box.closest('#content')&&['expenses','transfers'].includes(S.page)){
    flex=movable.filter(i=>!/^(.*日期|.*金額|初始預算|流入|流出|流用後預算|已核銷|待核銷|對帳餘額|可用餘額|.*執行率.*)$/.test(columnLabel(headers[i])));
    const fixedWidth=visible.filter(i=>!flex.includes(i)).reduce((sum,i)=>sum+widths[i],0);
    const textWidth=flex.reduce((sum,i)=>sum+widths[i],0);
    const available=Math.max(0,wrap.clientWidth-fixedWidth);
    if(textWidth>available){
      const minimum=i=>/備註|用途|付款對象/.test(columnLabel(headers[i]))?88:72;
      const minimumTotal=flex.reduce((sum,i)=>sum+minimum(i),0);
      const remaining=Math.max(0,available-minimumTotal);
      const weight=flex.reduce((sum,i)=>sum+Math.max(0,baseWidths[i]-minimum(i)),0)||1;
      flex.forEach(i=>{widths[i]=minimum(i)+remaining*Math.max(0,baseWidths[i]-minimum(i))/weight});
    }
  }
  const baseTotal=visible.reduce((sum,i)=>sum+widths[i],0);
  const tableWidth=narrowFit?wrap.clientWidth:Math.max(wrap.clientWidth,baseTotal);
  box.dataset.horizontalOverflow=tableWidth>wrap.clientWidth+1?'1':'0';
  const extra=flex.length?Math.max(0,tableWidth-baseTotal)/flex.length:0;
  table.style.width=`${tableWidth}px`;
  table.style.minWidth=`${tableWidth}px`;
  baseWidths.forEach((_,i)=>{
    const width=visible.includes(i)?widths[i]+(flex.includes(i)?extra:0):0;
    if(i===0)box.style.setProperty('--first-sticky-width',`${width}px`);
    headers[i].style.width=`${width}px`;
    [...body.rows].forEach(row=>{if(row.cells[i]&&!row.cells[i].hasAttribute('colspan'))row.cells[i].style.width=`${width}px`});
  });
}

function setupMainTableToolbar(box,leading,settingsButton){
  const selectors={home:'.home-toolbar-row',budget:'.list-filter-row',expenses:'.list-filter-row',transfers:'.transfer-toolbar-line',estimate:'.estimate-filters',options:'.option-workspace-tabs',email:'.email-recipient-actions,.email-log-actions'};
  const panel=box.closest('.email-recipient-panel,.email-log-panel')||box.closest('.option-workspace')||box.closest('.panel');
  let toolbar=panel?.querySelector(selectors[S.page]||'.missing-toolbar');
  if(!toolbar)return false;
  if(S.page==='options'||S.page==='email'){const shell=document.createElement('div');toolbar.parentNode.insertBefore(shell,toolbar);if(S.page==='options')shell.append(toolbar);toolbar=shell}
  toolbar.classList.add('table-workspace-toolbar');
  const main=document.createElement('div');main.className='table-toolbar-main';
  while(toolbar.firstChild)main.append(toolbar.firstChild);
  const tabs=document.createElement('div');tabs.className='table-toolbar-tabs';
  if(S.page==='budget'){
    const allocation=panel.querySelector(':scope > .allocation-summary');if(allocation)main.prepend(allocation);
    const modeTabs=panel.querySelector(':scope > .budget-mode-tabs');if(modeTabs)tabs.append(modeTabs);
  }
  if(S.page==='email'){const workspaceTabs=panel.closest('.email-workspace')?.querySelector(':scope > .workspace-tabs');if(workspaceTabs)tabs.append(workspaceTabs)}
  const statusTabs=main.querySelector(':scope > .status-tabs, :scope > .transfer-status-tabs, :scope > .option-workspace-tabs');
  if(statusTabs)tabs.append(statusTabs);
  if(S.page==='estimate'){
    const filters=document.createElement('div');filters.className='estimate-toolbar-filters';
    while(main.firstChild)filters.append(main.firstChild);
    const rate=$('#content .page-head .head-actions button[onclick="defaultRateModal()"]');
    if(rate)main.append(rate);
    main.append(filters);
  }
  main.hidden=!main.childElementCount;
  toolbar.append(main);
  toolbar.append(tabs);
  const selected=document.createElement('div');selected.className='table-toolbar-selected';selected.hidden=true;
  if(leading){selected.append(leading);const count=document.createElement('span');count.className='table-selected-count';selected.prepend(count);const clear=document.createElement('button');clear.type='button';clear.className='secondary';clear.textContent='取消選取';clear.onclick=()=>{box.querySelectorAll('tbody input[type="checkbox"]:checked').forEach(input=>{input.checked=false});const master=box.querySelector('thead input[type="checkbox"]');if(master){master.checked=false;master.indeterminate=false}updateToolbarSelection(box)};selected.append(clear)}
  toolbar.append(selected);
  const actions=document.createElement('div');actions.className='table-toolbar-actions';
  const view=document.createElement('details');view.className='table-view-menu';
  view.innerHTML='<summary aria-label="其他功能">其他功能 ▾</summary><div class="table-view-panel"></div>';
  const menu=view.querySelector('.table-view-panel');
  if(S.page==='budget'){const toggle=$('#content .page-head .budget-column-toggle');if(toggle)menu.append(toggle)}
  if(box.dataset.noAlign!=='1'){const button=settingsButton.querySelector('button');button.textContent='欄位對齊…';menu.append(button)}
  if(S.page==='expenses'){const log=$('#content .page-head .head-actions .secondary');if(log)menu.append(log)}
  if(S.page==='estimate'){const exportButton=$('#content .page-head .head-actions button[onclick="exportEstimate()"]');if(exportButton)menu.append(exportButton)}
  if(menu.childElementCount)actions.append(view);
  const add=S.page==='email'?null:$('#content .page-head .head-actions .primary');if(add)actions.append(add);
  if(S.page==='email'){const recipientAdd=leading?.querySelector('.secondary');if(recipientAdd){recipientAdd.classList.replace('secondary','primary');actions.append(recipientAdd)}}
  toolbar.append(actions);
  tabs.hidden=!tabs.childElementCount;
  view.addEventListener('keydown',event=>{if(event.key==='Escape'){view.open=false;view.querySelector('summary').focus();event.stopPropagation()}});
  document.addEventListener('click',event=>{if(!view.contains(event.target))view.open=false},{signal:tableToolbarAbort.signal});
  menu.addEventListener('click',event=>{if(event.target.closest('button'))view.open=false});
  updateToolbarSelection(box);
  return true;
}
let tableToolbarAbort=new AbortController();
function updateToolbarSelection(box){const toolbar=(box?.closest('.email-recipient-panel,.email-log-panel')||box?.closest('.option-workspace')||box?.closest('.panel'))?.querySelector('.table-workspace-toolbar');if(!toolbar)return;const count=box.querySelectorAll('tbody input[type="checkbox"]:checked:not(:disabled)').length;const selected=toolbar.querySelector('.table-toolbar-selected'),main=toolbar.querySelector('.table-toolbar-main'),tabs=toolbar.querySelector('.table-toolbar-tabs');if(selected?.querySelector('.table-action-group')){selected.hidden=count===0;main.hidden=!main.childElementCount;tabs.hidden=count>0||!tabs.childElementCount;selected.querySelector('.table-selected-count').textContent=`已選 ${count} 筆`}updateStickyOffsets();syncFloatingHeader()}

function setupTables(){
  $$('.table-component').forEach((box,tableIndex)=>{
    if(box.dataset.tableReady==='1')return;box.dataset.tableReady='1';box.querySelector('.table-wrap')?.addEventListener('scroll',syncFloatingHeader,{passive:true});
    const table=box.querySelector('table'),body=table.tBodies[0],pager=box.querySelector('.table-pagination');pager.setAttribute('role','navigation');pager.setAttribute('aria-label','表格下方分頁');const hiddenColumns=[...table.tHead.rows[0].cells].map((th,i)=>th.classList.contains('col-narrow-hide')?i:-1).filter(i=>i>=0);[...body.rows].forEach(row=>hiddenColumns.forEach(i=>{if(row.cells[i]&&!row.cells[i].hasAttribute('colspan'))row.cells[i].classList.add('col-narrow-hide')}));table.querySelectorAll('thead th').forEach(th=>{if(th.querySelector('.sort-button'))th.setAttribute('aria-sort','none')});table.querySelectorAll('tbody input[type="checkbox"]').forEach(input=>{if(input.labels?.length||input.hasAttribute('aria-labelledby')||(input.hasAttribute('aria-label')&&input.getAttribute('aria-label')!=='選取寄送紀錄'))return;const row=input.closest('tr');if(!row)return;const description=[...row.cells].filter(cell=>!cell.contains(input)&&!cell.classList.contains('action-col')).map(cell=>cell.innerText.trim()).filter(Boolean).slice(0,2).join('，');if(description)input.setAttribute('aria-label',`選取 ${description}`)});const settingsButton=document.createElement('div');settingsButton.className='table-controls';settingsButton.innerHTML='<button type="button" class="table-settings" title="設定這張表各欄位的對齊方式">欄位對齊</button>';settingsButton.querySelector('button').onclick=()=>openTableAlignment(box);const previous=box.previousElementSibling,leading=previous?.classList.contains('table-action-group')?previous:null;const actionRow=document.createElement('div');actionRow.className='table-actions-row';if(S.page==='home')actionRow.classList.add('home-table-actions');if(!box.closest('#content')||!['home','budget','expenses','transfers','estimate','options','email'].includes(S.page)||!setupMainTableToolbar(box,leading,settingsButton)){if(leading){leading.parentNode.insertBefore(actionRow,leading);actionRow.append(leading)}else box.parentNode.insertBefore(actionRow,box);if(box.dataset.noAlign!=='1')actionRow.append(settingsButton)}applyTableAlignment(box);const baseWidths=[...table.tHead.rows[0].cells].map((th,i)=>{const h=columnLabel(th),w=/^選取$/.test(h)?44:/^🔒$/.test(h)?28:/操作/.test(h)?72:/備註|用途|付款對象/.test(h)?200:/日期/.test(h)?96:/預算|金額|餘額|執行|流入|流出/.test(h)?108:/來源|單位|屬性|科目|同單位同屬性/.test(h)?112:90;if(h==='選取')th.classList.add('select-col');if(h==='🔒')th.classList.add('lock-col');[...body.rows].forEach(r=>{if(r.cells[i]&&h==='選取')r.cells[i].classList.add('select-col');if(r.cells[i]&&h==='🔒')r.cells[i].classList.add('lock-col')});return w});const updateColumnWidths=()=>fitTableColumns(box,table,body,baseWidths);box.__fitTableColumns=updateColumnWidths;updateColumnWidths();let rows=[...body.rows],viewPageKey=`${S.project||0}:${box.dataset.tableKey}`,storedPages={};try{storedPages=JSON.parse(localStorage.getItem('budgetTablePages')||'{}')}catch{}let page=Math.max(1,Number(storedPages[viewPageKey])||1),fixedSize=Number(box.dataset.pageSize)||0,noPage=box.dataset.noPage==='1',size=fixedSize||Number(storageGet('tablePageSize','50')),sortCol=-1,sortDir=1,stickyCol=[...table.tHead.rows[0].cells].findIndex(x=>x.classList.contains('action-col'));if(stickyCol>=0)rows.forEach(r=>r.cells[stickyCol]?.classList.add('action-col'));
    const draw=()=>{if(noPage){rows.forEach(r=>r.hidden=false);pager.innerHTML='';syncTableHeaderCheckbox(box);return}const pages=size?Math.max(1,Math.ceil(rows.length/size)):1;page=Math.min(page,pages);storedPages[viewPageKey]=page;storageSet('budgetTablePages',JSON.stringify(storedPages));const start=size?(page-1)*size:0,end=size?Math.min(start+size,rows.length):rows.length;rows.forEach((r,i)=>r.hidden=i<start||i>=end);syncTableHeaderCheckbox(box);const total=rows.filter(r=>!r.querySelector('.empty')).length,lo=total?start+1:0,shownEnd=total?Math.min(end,total):0,paginationMarkup=`<span class="page-count">顯示 ${lo}–${shownEnd} / ${total} 筆</span>${fixedSize?`<span>每頁 ${fixedSize} 筆</span>`:`<label>每頁<select class="page-size"><option value="50" ${size===50?'selected':''}>50</option><option value="100" ${size===100?'selected':''}>100</option><option value="0" ${size===0?'selected':''}>全部</option></select>筆</label>`}<div class="page-buttons"><button type="button" class="page-button" data-page="${Math.max(1,page-1)}" ${page<=1?'disabled':''}>上一頁</button>${Array.from({length:pages},(_,i)=>i+1).filter(n=>n===1||n===pages||Math.abs(n-page)<=1).map((n,i,a)=>`${i&&n-a[i-1]>1?'<span>…</span>':''}<button type="button" class="page-button ${n===page?'current':''}" data-page="${n}">${n}</button>`).join('')}<button type="button" class="page-button" data-page="${Math.min(pages,page+1)}" ${page>=pages?'disabled':''}>下一頁</button></div>`;pager.innerHTML=paginationMarkup;if(!fixedSize)pager.querySelector('.page-size').onchange=e=>{size=Number(e.target.value);storageSet('tablePageSize',String(size));page=1;draw()};pager.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>{page=Number(b.dataset.page);draw();box.querySelector('.table-wrap')?.scrollIntoView({behavior:'smooth',block:'start'})})};
    table.querySelectorAll('thead th').forEach((th,col)=>{const btn=th.querySelector('.sort-button');if(!btn)return;btn.onclick=()=>{sortDir=sortCol===col?-sortDir:1;sortCol=col;rows.sort((a,b)=>{let x=a.cells[col],y=b.cells[col];if(x.classList.contains('num'))return (numericMoney(x.innerText)-numericMoney(y.innerText))*sortDir;let xv=x.innerText.trim(),yv=y.innerText.trim();let xd=Date.parse(xv.replaceAll('/','-')),yd=Date.parse(yv.replaceAll('/','-'));if(Number.isFinite(xd)&&Number.isFinite(yd))return (xd-yd)*sortDir;return xv.localeCompare(yv,'zh-Hant',{numeric:true,sensitivity:'base'})*sortDir});rows.forEach(r=>body.appendChild(r));table.querySelectorAll('thead th').forEach((header,index)=>{if(header.querySelector('.sort-button'))header.setAttribute('aria-sort',index===col?(sortDir===1?'ascending':'descending'):'none')});table.querySelectorAll('.sort-indicator').forEach(x=>x.textContent='↕');th.querySelector('.sort-indicator').textContent=sortDir===1?'↑':'↓';page=1;draw()}});draw();
  });
}
window.addEventListener('resize',()=>$$('.table-component').forEach(box=>box.__fitTableColumns?.()));
function updateStickyOffsets(){const top=$('.top'),toolbar=$('#content .table-workspace-toolbar'),topHeight=top?.getBoundingClientRect().height||0,toolbarHeight=toolbar?.getBoundingClientRect().height||0;document.body.style.setProperty('--topbar-height',`${topHeight}px`);document.body.style.setProperty('--table-head-top',`${topHeight+toolbarHeight}px`)}
window.addEventListener('resize',updateStickyOffsets);
let floatingHeaderBox=null,floatingHeaderSource=null;
function syncFloatingHeader(){const top=parseFloat(getComputedStyle(document.body).getPropertyValue('--table-head-top'))||200,box=$$('#content .table-component[data-horizontal-overflow="1"]').find(x=>{const r=x.querySelector('.table-wrap').getBoundingClientRect(),h=x.querySelector('thead').getBoundingClientRect().height;return r.top<top&&r.bottom>top+h});if(!box){if(floatingHeaderBox)floatingHeaderBox.hidden=true;floatingHeaderSource=null;return}if(!floatingHeaderBox){floatingHeaderBox=document.createElement('div');floatingHeaderBox.className='floating-table-head';floatingHeaderBox.setAttribute('aria-hidden','true');floatingHeaderBox.addEventListener('click',e=>{const th=e.target.closest('th'),index=th?.cellIndex;if(index==null||!e.target.closest('.sort-button'))return;floatingHeaderSource?.tHead.rows[0].cells[index]?.querySelector('.sort-button')?.click();floatingHeaderSource=null;syncFloatingHeader()});floatingHeaderBox.addEventListener('change',e=>{if(!e.target.matches('input[type="checkbox"]'))return;const original=floatingHeaderSource?.tHead.rows[0].cells[e.target.closest('th').cellIndex]?.querySelector('input[type="checkbox"]');if(!original)return;original.checked=e.target.checked;original.dispatchEvent(new Event('change',{bubbles:true}))});document.body.append(floatingHeaderBox)}const wrap=box.querySelector('.table-wrap'),table=wrap.querySelector('table'),rect=wrap.getBoundingClientRect();if(floatingHeaderSource!==table||floatingHeaderBox.firstElementChild?.style.width!==table.style.width){floatingHeaderBox.innerHTML='';const copy=table.cloneNode(false);copy.append(table.tHead.cloneNode(true));copy.style.width=table.style.width;copy.style.minWidth=table.style.minWidth;copy.querySelectorAll('[onchange]').forEach(x=>x.removeAttribute('onchange'));copy.querySelectorAll('button,input').forEach(x=>x.tabIndex=-1);floatingHeaderBox.append(copy);floatingHeaderSource=table}floatingHeaderBox.hidden=false;floatingHeaderBox.style.top=`${top}px`;floatingHeaderBox.style.left=`${rect.left}px`;floatingHeaderBox.style.width=`${rect.width}px`;floatingHeaderBox.firstElementChild.style.transform=`translateX(${-wrap.scrollLeft}px)`;alignFloatingStickyCells(table)}
// 浮動表頭是複製品，左右固定欄（選取、科目、操作）不會跟著原表黏住；依原表頭每格實際位置補位移。
function alignFloatingStickyCells(table){const cells=[...(floatingHeaderBox?.firstElementChild?.tHead?.rows[0]?.cells||[])],orig=[...(table.tHead?.rows[0]?.cells||[])];cells.forEach(x=>{x.style.transform='';x.style.zIndex=''});const deltas=cells.map((x,i)=>orig[i]?orig[i].getBoundingClientRect().left-x.getBoundingClientRect().left:0);cells.forEach((x,i)=>{if(Math.abs(deltas[i])>0.5){x.style.transform=`translateX(${deltas[i]}px)`;x.style.zIndex='calc(var(--z-table-lock) + 2)'}})}
window.addEventListener('scroll',syncFloatingHeader,{passive:true});
window.addEventListener('resize',syncFloatingHeader);
document.addEventListener('change',e=>{if(floatingHeaderSource&&e.target.closest?.('.table-component')?.querySelector('table')===floatingHeaderSource){floatingHeaderSource=null;syncFloatingHeader()}});
new MutationObserver(()=>setupTables()).observe($('#content'),{childList:true,subtree:true});
function optList(kind){return S.data.options?.[String(S.project)]?.[kind]||[]}
function ownerJump(encoded){S.page='budget';S.budgetFilterPreset={ownerFilter:decodeURIComponent(encoded)};render()}
// 從需注意跳到預算明細，包含只有對帳餘額為負的科目。
function budgetItemJump(id){const x=budgets().find(item=>Number(item.id)===Number(id));if(!x)return;S.page='budget';S.budgetMode='detail';S.budgetStatus='all';S.budgetFilterPreset={ownerFilter:x.owner,sourceFilter:x.source,categoryFilter:x.category,subjectFilter:x.subject,budgetSearch:''};render()}
function viewApplication(){let report=S.flowReport,from=report?.date_from||localToday(),to=report&&report.date_to!==report.date_from?report.date_to:'';let rows=report?.rows||[];return `${pageHead('經費流用變更','選日期並按「查詢」，整理流用前後的金額。',report?``:'')}<div class="panel report-filters"><form id="flowReportForm" class="toolbar">${field('起日','report_start',from,'','date')}${field('迄日','report_end',to,'','date')}<button type="button" class="primary" onclick="loadFlowChanges()">查詢</button></form><ul class="hint hint-list"><li>只填一個日期：查該日</li><li>填起訖日期：合併區間內所有有效流用</li><li>變更前：起始日前的預算</li><li>變更後：結束日流用完成後的預算</li></ul></div>${report?`<div class="panel"><div class="panel-title"><div><h2>${esc(showDate(report.date_from))}${report.date_to!==report.date_from?' 至 '+esc(showDate(report.date_to)):''} 經費流用變更</h2><p>只列出預算總額有變動的科目；按經費類別及經費屬性分類，合併各單位金額。</p></div><button type="button" class="secondary flow-export" data-action="export-flow-changes">匯出此次查詢（Excel）</button></div>${table(['經費類別','經費屬性','預算科目','變更前預算','變更後預算','增減'],rows.map(x=>`<tr><td>${esc(x.source)}</td><td>${esc(x.category)}</td><td>${esc(x.subject)}</td><td class="num">${money(x.before)}</td><td class="num">${money(x.after)}</td><td class="num ${x.change<0?'negative':'positive'}">${x.change>0?'+':''}${money(x.change)}</td></tr>`).join('')||'<tr><td colspan="6" class="empty">選取期間內沒有科目總額變更</td></tr>')}</div>`:''}`}


function viewExport(){let owners=optList('owner');return `${pageHead('匯出資料','下載報表寄給單位或對帳；先選匯出內容。')}<div class="panel"><div class="panel-title"><div><h2>匯出內容與格式</h2><p>選擇資料範圍、報表類型、檔案格式及輸出方式。</p></div></div><div class="export-section"><h3>匯出內容</h3><div class="field"><label>資料範圍 <span class="field-mark required">必填</span></label><select id="exportScope" onchange="toggleExportOwners()"><option value="overall">專案彙總：專案經費總表、核銷與流用</option><option value="owners">所選單位：經費與核銷紀錄</option><option value="all">專案彙總＋所選單位（分工作表）</option></select></div><div id="exportOwnerOptions" class="field export-spaced-field" style="display:none"><label>單位 <span class="field-mark required">選填；匯出單位資料時必填</span></label><button type="button" id="toggleAllOwners" class="secondary" onclick="toggleAllExportOwners()">全選單位</button><div id="exportOwners" class="checkbox-list">${owners.map(o=>`<label><input type="checkbox" value="${esc(o)}">${esc(o)}</label>`).join('')}</div><div class="hint">勾選要匯出的單位，可複選。</div></div><ul class="hint hint-list"><li>專案彙總：專案經費總表、核銷彙總、流用紀錄</li><li>所選單位：經費總表、核銷明細、流用紀錄</li></ul></div><hr class="divider"><div class="export-section"><h3>格式與檔案方式</h3><div class="field"><label>報表類型 <span class="field-mark required">每次預設一般報表</span></label><select id="exportReportType"><option value="general" selected>一般報表</option><option value="reconciliation">對帳報表</option></select><ul class="hint hint-list"><li>對帳報表只列已核銷與已流用，不含待核銷及規劃中</li><li>Email 不提供對帳報表</li></ul></div><div class="field"><label>檔案格式 <span class="field-mark required">必填</span></label><select id="exportFormat" onchange="toggleExportMode()"><option value="xlsx">Excel（.xlsx）</option><option value="md">Markdown（.md）</option><option value="pdf">PDF（系統產生預覽）</option></select></div><div id="exportModeBox" class="field export-spaced-field" style="display:none"><label>單位檔案方式 <span class="field-mark required">必填</span></label><select id="exportMode"><option value="combined">合併同一份檔案（每個單位各自工作表）</option><option value="separate">每個單位分開匯出（ZIP 壓縮檔）</option></select></div><div id="exportPdfOrientationBox" class="field export-spaced-field" style="display:none"><label>PDF 紙張方向 <span class="field-mark required">必填</span></label><select id="exportPdfOrientation"><option value="landscape">A4 橫式（預設）</option><option value="portrait">A4 直式</option></select></div><ul class="note export-note hint-list"><li>Excel、Markdown：直接下載</li><li>PDF：開啟報表預覽（預設 A4 橫式），用瀏覽器「另存為 PDF」</li></ul><button class="primary export-submit" onclick="runDataExport()">產生匯出檔案</button></div></div>`}
function toggleExportOwners(){let scope=$('#exportScope')?.value,box=$('#exportOwnerOptions');if(box)box.style.display=scope==='overall'?'none':'';toggleExportMode()}
function toggleAllExportOwners(){const host=$('#exportOwners'),button=$('#toggleAllOwners');if(!host||!button)return;const checks=[...host.querySelectorAll('input[type=checkbox]')],select=checks.some(x=>!x.checked);checks.forEach(x=>x.checked=select);button.textContent=select?'取消全選':'全選單位'}
function toggleExportMode(){let pdf=$('#exportFormat')?.value==='pdf',box=$('#exportModeBox'),orientation=$('#exportPdfOrientationBox');if(box)box.style.display=pdf||$('#exportScope')?.value!=='owners'?'none':'';if(orientation)orientation.style.display=pdf?'':'none'}

function expenseOwners(source){return source?optList('owner'):[]}
function expenseCategories(source,owner){return source&&owner?optList('category'):[]}
function expenseSubjects(source,owner,category=''){return source&&owner&&category?optList('subject'):[]}
function setChoiceOptions(input,values,prompt,preferred=null,displayLabels={}){if(!input)return;let all=[...new Set(values.filter(Boolean))],box=input.closest('.choice-control'),list=box?.querySelector('.choice-list'),base=input.id||`choice_${input.name}`;if(preferred){all=[...all.filter(x=>preferred.has(x)),...all.filter(x=>!preferred.has(x))];displayLabels={...Object.fromEntries(all.filter(x=>!preferred.has(x)).map(x=>[x,`${x}（尚無預算明細）`])),...displayLabels}}input.dataset.choiceLabels=JSON.stringify(displayLabels);input.dataset.choiceValues=JSON.stringify(all);if(box)box.dataset.emptyPrompt=prompt||'目前沒有可選項目';if(list)list.innerHTML=all.map((x,i)=>`${preferred&&!preferred.has(x)&&(i===0||preferred.has(all[i-1]))?'<div class="choice-section-label" role="presentation">以下尚無預算明細</div>':''}<button id="${base}_option_${i}" type="button" class="choice-option" role="option" aria-selected="${x===input.dataset.choiceValue}" data-value="${esc(x)}" tabindex="-1">${esc(displayLabels[x]??x)}</button>`).join('')+'<div class="choice-empty" hidden></div>';const selected=input.dataset.choiceValue||'',oldDisplay=input.dataset.choiceDisplay||'';if(input.value&&!all.includes(selected)||input.value&&input.value!==oldDisplay){input.value='';delete input.dataset.choiceValue;delete input.dataset.choiceDisplay}else if(!input.value){delete input.dataset.choiceValue;delete input.dataset.choiceDisplay}else if(selected){const nextDisplay=displayLabels[selected]??selected;input.dataset.choiceDisplay=nextDisplay;input.value=nextDisplay}const empty=list?.querySelector('.choice-empty');if(empty)empty.textContent=prompt||'沒有符合的選項';const dependency=box?.querySelector('.choice-dependency');if(dependency){dependency.textContent=all.length?'':(prompt||'目前沒有可選項目');dependency.hidden=all.length>0}const toggle=box?.querySelector('.choice-toggle');if(toggle)toggle.disabled=!all.length;input.disabled=!all.length}
function updateExpenseOwners(){let f=$('#expenseForm');if(!f)return;let src=f.elements.source.value;setChoiceOptions(f.elements.owner,expenseOwners(src),'請選擇單位');updateExpenseCategories();updateExpenseSubjects('')}
function updateExpenseCategories(){let f=$('#expenseForm');if(!f)return;setChoiceOptions(f.elements.category,expenseCategories(f.elements.source.value,f.elements.owner.value),'請選擇經費屬性')}
function updateExpenseSubjects(selected){let f=$('#expenseForm');if(!f)return;let el=f.elements.subject;if(selected!==undefined&&selected!==el.value)el.value=selected;const source=f.elements.source.value,owner=f.elements.owner.value,category=f.elements.category.value,preferred=new Set(budgets().filter(x=>x.source===source&&x.owner===owner&&x.category===category).map(x=>x.subject));setChoiceOptions(el,expenseSubjects(source,owner,category),'請選擇預算科目',preferred)}

// 僅供顯示，以後端為準。
function updateExpenseLimit(){
 const f=$('#expenseForm');if(!f)return;
 const id=Number(f.elements.id.value||0),owner=f.elements.owner.value,source=f.elements.source.value,subject=f.elements.subject.value,category=f.elements.category.value,amt=numericMoney(f.elements.amount);
 const old=expenses().find(x=>x.id===id),all=expenses().filter(x=>!x.voided&&x.id!==id),allBudgets=budgets(),line=allBudgets.find(x=>x.source===source&&x.owner===owner&&x.subject===subject&&x.category===category);
 const snapshot=S.data.cap_rooms?.[String(S.project)]||{},comboKey=JSON.stringify([owner,source,category]),groupRoom=snapshot.combo?.[comboKey],ownerRoom=snapshot.owner?.[owner];
 const released=old&&!old.voided?Number(old.amount||0):0,oldCombo=old&&old.owner===owner&&old.source===source&&old.category===category,oldOwner=old&&old.owner===owner;
 const groupLimit=Number(groupRoom||0)+(oldCombo?released:0);
 const ownerLimit=Number(ownerRoom||0)+(oldOwner?released:0);
 const sourceBudget=allBudgets.filter(x=>x.source===source).reduce((s,x)=>s+Number(x.budget||0),0),sourceSpent=all.filter(x=>x.source===source).reduce((s,x)=>s+Number(x.amount||0),0);
 const projectBudget=Math.min(Number(proj()?.total_budget||0),allBudgets.reduce((s,x)=>s+Number(x.budget||0),0)),projectSpent=all.reduce((s,x)=>s+Number(x.amount||0),0);
 const limit=Math.max(0,Math.min(groupLimit,ownerLimit,sourceBudget-sourceSpent,projectBudget-projectSpent));
 const el=$('#expenseLimit');
 if(!el)return;
 if(!(owner&&source&&category&&subject)){el.innerHTML='';return}
 const sameLine=old&&!old.voided&&Number(old.budget_item_id)===Number(line?.id),subjectAvailable=Number(line?.available_balance||0)+(sameLine?Number(old.amount||0):0);
 let first=`「${esc(subject)}」可用 ${money(subjectAvailable)}`;
 if(f.elements.amount.value.trim()!==''&&amt>subjectAvailable){
  const excess=money(amt-subjectAvailable);
  first+=`。<span class="negative">「${esc(subject)}」存檔後會超出 ${excess} 元，之後以流用補足。</span>`;
 }
 let text=`${first}<br>同單位同屬性「${esc(owner)}／${esc(source)}／${esc(category)}」：可用 ${money(groupLimit)}<br><b class="expense-limit-cap">本筆最多可登錄 ${money(limit)} 元（受同單位同屬性、單位或專案總額限制）</b>`;
 if(amt>limit)text+='<br><span class="negative">本筆金額超過可登錄額度。</span>';
 el.innerHTML=text;
}
function payeeRow(x){return `<div class="payee-row"><input name="payee_name" pattern="[^;；]*" title="請勿於付款對象名稱內輸入分號" autocomplete="off" placeholder="付款對象（選填）" aria-label="付款對象（選填）" value="${esc(x.name)}"><input name="payee_amount" class="money-input" data-money="1" inputmode="decimal" autocomplete="off" placeholder="分配金額（選填）" aria-label="分配金額（選填）" value="${esc(x.amount)}"><button type="button" class="smallbtn" aria-label="刪除這位付款對象" onclick="removeInputRow(this.parentElement,'[onclick^=&quot;addPayee&quot;]');updatePayeeSum()">×</button></div>`}
// 新增列後游標移到新列第一格；刪除列後移到相鄰列或新增按鈕，鍵盤不必改用滑鼠。
function addPayee(){const box=$('#payeeRows');box.insertAdjacentHTML('beforeend',payeeRow({name:'',amount:''}));updatePayeeSum();box.lastElementChild?.querySelector('input')?.focus()}
function removeInputRow(row,fallback){const near=row.previousElementSibling||row.nextElementSibling,form=row.closest('form');row.remove();(near?.querySelector('input')||form?.querySelector(fallback))?.focus()}
function updatePayeeSum(){let sum=$$('.payee-row [name=payee_amount]').reduce((s,x)=>s+numericMoney(x),0),want=numericMoney($('#expenseForm [name=amount]'));let n=$('#payeeSum');if(n)n.textContent=`已分配 ${money(sum)} 元${want?`／核銷金額 ${money(want)} 元`:''}`}
// #193 流出選單只看科目自己的可用（編輯時把這筆原金額加回）；真正上限由後端 transfer_limit 試算。
function transferOutAvailable(item,old=null){
 if(!item)return 0;
 const same=side=>old&&old.source===item.source&&old[`${side}_owner`]===item.owner&&old[`${side}_subject`]===item.subject&&old[`${side}_category`]===item.category;
 const amount=Number(old?.amount||0);let value=Number(item.available_balance??item.balance??0);
 if(old?.from_budget_item_id!=null){
  if(same('from'))value+=amount;
  if(same('to'))value-=amount;
 }
 return value;
}
function transferOutOwners(source,old=null,includeUnavailable=false){const values=budgets().filter(x=>x.source===source&&(includeUnavailable||transferOutAvailable(x,old)>0)).map(x=>x.owner);if(old&&old.source===source)values.push(old.from_owner);return [...new Set(values)].filter(Boolean).sort()}
function transferOutAttributes(source,owner,old=null,includeUnavailable=false){const values=budgets().filter(x=>x.source===source&&x.owner===owner&&(includeUnavailable||transferOutAvailable(x,old)>0)).map(x=>x.category);if(old&&old.source===source&&old.from_owner===owner)values.push(old.from_category);return [...new Set(values)].filter(Boolean).sort()}
function transferOutSubjects(source,owner,category,old=null,includeUnavailable=false){const keep=old&&old.source===source&&old.from_owner===owner&&old.from_category===category?old.from_subject:'';const items=budgets().filter(x=>x.source===source&&x.owner===owner&&x.category===category&&x.subject&&(includeUnavailable||x.subject===keep||transferOutAvailable(x,old)>0));if(keep&&!items.some(x=>x.subject===keep))items.push({subject:keep,available_balance:0});return [...new Map(items.sort((a,b)=>transferOutAvailable(b,old)-transferOutAvailable(a,old)||a.subject.localeCompare(b.subject,'zh-Hant')).map(x=>[x.subject,x])).values()].map(x=>x.subject)}
function transferTargetSubjects(source,category,old=null){const values=budgets().filter(x=>x.source===source&&x.category===category).map(x=>x.subject);if(old&&old.source===source&&old.to_category===category)values.push(old.to_subject);return [...new Set(values)].filter(Boolean).sort()}
function transferBudget(source,owner,category,subject){return budgets().find(x=>x.source===source&&x.owner===owner&&x.category===category&&x.subject===subject)}
function openBudgetPanel(defaults={}){const query=new URLSearchParams({project:String(S.project||'')});for(const [key,value] of Object.entries(defaults))if(value)query.set(key,value);const url=`/budget-panel.html?${query}`,features='popup,width=1180,height=760,resizable=yes,scrollbars=yes',panel=window.budgetPanelWindow&&!window.budgetPanelWindow.closed?window.budgetPanelWindow:window.open('', 'projectBudgetDetail',features);if(!panel){toast('瀏覽器封鎖了預算明細視窗，請允許此網站開啟彈出式視窗。');return}window.budgetPanelWindow=panel;try{const current=new URL(panel.location.href,location.href),currentProject=Number(current.searchParams.get('project')||0);if(current.pathname.endsWith('/budget-panel.html')&&currentProject===Number(S.project)){panel.focus();return}panel.location.replace(url)}catch{try{panel.location.href=url}catch{}}panel.focus()}


function ruleBatchModal(){
 const current=S.data.rules.filter(x=>x.project_id==S.project),existing=new Set(current.map(x=>JSON.stringify([x.source,x.category,x.subject]))),groups=new Map(),available=new Set();
 for(const item of budgets()){
  const key=JSON.stringify([item.source,item.category,item.subject]),group=JSON.stringify([item.source,item.category]);
  available.add(key);if(!groups.has(group))groups.set(group,new Map());groups.get(group).set(key,item.subject);
 }
 const checkbox=(key,label)=>`<label><input type="checkbox" name="estimate_rule" value="${esc(key)}" ${existing.has(key)?'checked':''}> ${esc(label)}</label>`;
 const body=[...groups].sort(([a],[b])=>{const left=JSON.parse(a),right=JSON.parse(b);return left[0].localeCompare(right[0],'zh-Hant')||left[1].localeCompare(right[1],'zh-Hant')}).map(([group,subjects])=>{
  const [source,category]=JSON.parse(group);
  return `<fieldset class="estimate-rule-group"><legend>${esc(source)} › ${esc(category)} <span class="estimate-rule-count"></span></legend>${[...subjects].sort((a,b)=>a[1].localeCompare(b[1],'zh-Hant')).map(([key,subject])=>checkbox(key,subject)).join('')}</fieldset>`;
 }).join('');
 const orphan=current.filter(x=>!available.has(JSON.stringify([x.source,x.category,x.subject]))).sort((a,b)=>a.source.localeCompare(b.source,'zh-Hant')||a.category.localeCompare(b.category,'zh-Hant')||a.subject.localeCompare(b.subject,'zh-Hant'));
 const orphanBody=orphan.length?`<fieldset class="estimate-rule-group"><legend>已沒有預算明細的科目 <span class="estimate-rule-count"></span></legend>${orphan.map(x=>checkbox(JSON.stringify([x.source,x.category,x.subject]),`${x.source} › ${x.category} › ${x.subject}`)).join('')}</fieldset>`:'';
 modal('估算科目',`<form id="ruleBatchForm"><ul class="hint hint-list"><li>打勾＝納入估算，取消勾選＝不估算</li><li>全部使用共用倍率 ${Number(S.data.settings?.default_estimate_rate??2.11).toFixed(2)}%</li></ul>${body}${orphanBody||(!body?'<p>目前沒有可選的預算科目。</p>':'')}</form>`,async()=>{
  const checked=$$('#ruleBatchForm [name=estimate_rule]:checked'),selected=new Set(checked.map(x=>x.value));
  if(selected.size===existing.size&&[...selected].every(key=>existing.has(key))){closeModal(true);return false}
  const rules=checked.map(x=>{const [source,category,subject]=JSON.parse(x.value);return{source,category,subject}});
  const result=await api({op:'rule_sync',project_id:S.project,rules});closeModal(true);await load();
  const changes=[result.added?`新增 ${result.added} 個`:'',result.removed?`移除 ${result.removed} 個`:''].filter(Boolean).join('、');
  toast(`已${changes}估算科目`);return false;
 });
 const update=()=>{
  $$('#ruleBatchForm .estimate-rule-group').forEach(group=>{const checks=[...group.querySelectorAll('[name=estimate_rule]')];group.querySelector('.estimate-rule-count').textContent=`已選 ${checks.filter(x=>x.checked).length}／${checks.length}`});
  const selected=new Set($$('#ruleBatchForm [name=estimate_rule]:checked').map(x=>x.value)),added=[...selected].filter(key=>!existing.has(key)).length,removed=[...existing].filter(key=>!selected.has(key)).length;
  $('#saveModal').textContent=added||removed?`儲存（+${added} −${removed}）`:'儲存';
 };
 $$('#ruleBatchForm [name=estimate_rule]').forEach(input=>input.addEventListener('change',update));update();
}
function defaultRateModal(){let n=Number(S.data.settings?.default_estimate_rate??2.11);modal('修改補充保費共用倍率',`<form id="defaultRateForm" class="formgrid">${field('共用倍率（%）','rate_percent',n.toFixed(2),'未來政策調整時修改此處；所有估算科目同步套用',true,'rate')}</form><p class="hint">修改後立即套用於所有納入估算的科目。</p>`,async()=>{await api({op:'default_rate_save',rate_percent:formData('#defaultRateForm').rate_percent});closeModal();await load();toast('共用倍率已更新')})}
function oldOptionModal(id,kind,value){let decoded=value?decodeURIComponent(value):'',r=id?(S.data.optionRows||[]).find(x=>x.id==id):{kind:kind||'owner',value:decoded},kindNames={owner:'單位',subject:'預算科目',category:'經費屬性'},from=(!id&&decoded)?hidden('from_value',decoded):'';let kindField=id||from?`${hidden('kind',r.kind)}<div class="field"><label>資料類型 ${marker(true)}</label><div>${kindNames[r.kind]}</div></div>`:`<div class="field"><label>資料類型 ${marker(true)}</label>${choiceControl('kind',r.kind,Object.keys(kindNames),'資料類型',true,'option_kind',kindNames)}</div>`;modal(id?'編輯選項':'新增選項',`<form id="optionForm" class="formgrid">${hidden('id',r.id||'')}${hidden('project_id',S.project)}${from}${kindField}${field('選項名稱','value',r.value||'',true)}</form><div class="hint">更名會同步更新已使用該選項的預算、核銷或流用紀錄。</div>`,async()=>{let d=formData('#optionForm');await api({op:'reference_save',data:d});if(id){closeModal();await load();toast('選項已儲存');return}await load();const f=$('#optionForm');f.elements.value.value='';modalDirty=false;f.elements.value.focus();toast('已儲存，可繼續新增');return false})}
function optionInputRow(){return `<div class="option-row-wrap"><label>選項名稱 ${marker(true)}</label><div class="payee-row option-row"><input name="option_value" required autocomplete="off" placeholder="選項名稱" aria-label="選項名稱（必填）"><button type="button" class="smallbtn" aria-label="刪除這個選項" onclick="removeInputRow(this.parentElement.parentElement,'[onclick^=&quot;addOptionRow&quot;]')">×</button></div></div>`}
function addOptionRow(){const box=$('#optionRows');box.insertAdjacentHTML('beforeend',optionInputRow());box.lastElementChild?.querySelector('input')?.focus()}

function displayDate(v){return String(v||'').replaceAll('-','/')}
function showDate(v){return v?displayDate(v):'—'}
function localDateTime(v){if(!v)return'—';const d=new Date(String(v).replace(' ','T')+'Z');return Number.isNaN(d.getTime())?v:d.toLocaleString('zh-TW')}
function isoDate(v){const raw=String(v||'').trim(),parts=/^\d{8}$/.test(raw)?[raw.slice(0,4),raw.slice(4,6),raw.slice(6,8)]:raw.replaceAll('-','/').split('/');return parts.length===3?`${parts[0]}-${parts[1].padStart(2,'0')}-${parts[2].padStart(2,'0')}`:raw}
function validDate(v){const raw=String(v||'').trim(),parts=/^\d{8}$/.test(raw)?[raw.slice(0,4),raw.slice(4,6),raw.slice(6,8)]:raw.replaceAll('-','/').split('/');if(parts.length!==3||!/^[0-9]{4}$/.test(parts[0])||parts.slice(1).some(x=>!/^[0-9]{1,2}$/.test(x)))return false;let [y,m,d]=parts.map(Number),x=new Date(Date.UTC(y,m-1,d));return x.getUTCFullYear()===y&&x.getUTCMonth()===m-1&&x.getUTCDate()===d}
function maskDate(el){const folded=foldHalfwidth(el.value);if(folded!==el.value){const pos=el.selectionStart;el.value=folded;if(pos!=null)el.setSelectionRange(pos,pos)}let out=el.value.trim();if(/^\d{5,8}$/.test(out)||/^\d{4}\/\d{3,4}$/.test(out)){const raw=out.replace(/\D/g,'').slice(0,8);out=raw.slice(0,4)+(raw.length>4?'/'+raw.slice(4,6):'')+(raw.length>6?'/'+raw.slice(6,8):'');el.value=out}el.setCustomValidity(!out||validDate(out)?'':'日期請輸入有效的 yyyy/mm/dd、yyyy-m-d 或 yyyymmdd')}
function openDatePicker(btn){let box=btn.parentElement,text=box.querySelector('[data-date]'),picker=box.querySelector('input[type=date]');picker.value=validDate(text.value)?isoDate(text.value):'';try{if(picker.showPicker)picker.showPicker();else picker.click()}catch(_){picker.click()}}
function pickedDate(picker){let text=picker.parentElement.querySelector('[data-date]');text.value=displayDate(picker.value);maskDate(text);text.dispatchEvent(new Event('input',{bubbles:true}))}
function marker(required){return `<span class="field-mark ${required?'required':'optional'}">${required?'必填':'選填'}</span>`}
let fieldA11yCounter=0;
function linkFieldLabels(root=document){root.querySelectorAll('.field').forEach(container=>{const labels=[...container.querySelectorAll('label')].filter(label=>label.closest('.field')===container);if(labels.length!==1||labels[0].htmlFor||labels[0].querySelector('input,select,textarea'))return;const controls=[...container.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([aria-hidden="true"]),select,textarea')].filter(control=>control.closest('.field')===container);if(controls.length!==1)return;const control=controls[0];if(!control.id){const base=`a11y-${(control.name||'field').replace(/[^a-z0-9_-]/gi,'_')}`;let id;do{id=`${base}-${++fieldA11yCounter}`}while(document.getElementById(id));control.id=id}labels[0].htmlFor=control.id})}
function field(label,name,value='',hint='',type='text',placeholder=''){let required=hint===true||hint==='必填',help=typeof hint==='string'&&hint!=='必填'?hint:'';if(type==='date')return `<div class="field"><label>${label} ${marker(required)}</label><div class="date-control"><input name="${name}" data-date="1" type="text" inputmode="numeric" maxlength="10" placeholder="yyyy/mm/dd" value="${esc(displayDate(value))}" autocomplete="off" oninput="maskDate(this)" ${required?'required':''}><button type="button" class="date-picker-button" tabindex="-1" aria-label="選擇日期" onclick="openDatePicker(this)">▦</button><input type="date" class="native-date-picker" tabindex="-1" aria-hidden="true" onchange="pickedDate(this)"></div>${help?`<div class="hint">${help}</div>`:''}</div>`;if(type==='number')return `<div class="field"><label>${label} ${marker(required)}</label><input name="${name}" class="money-input" data-money="1" type="text" inputmode="decimal" value="${esc(value===''?'':money(value))}" autocomplete="off" ${required?'required':''}>${help?`<div class="hint">${help}</div>`:''}</div>`;if(type==='integer')return `<div class="field"><label>${label} ${marker(required)}</label><input name="${name}" type="number" min="1" max="65535" step="1" value="${esc(value)}" autocomplete="off" ${required?'required':''}>${help?`<div class="hint">${help}</div>`:''}</div>`;if(type==='rate')return `<div class="field"><label>${label} ${marker(required)}</label><input name="${name}" type="number" min="0" max="100" step="0.01" value="${esc(value)}" ${placeholder?`placeholder="${esc(placeholder)}"`:''} autocomplete="off" ${required?'required':''}>${help?`<div class="hint">${help}</div>`:''}</div>`;return `<div class="field"><label>${label} ${marker(required)}</label><input name="${name}" type="${type}" value="${esc(value)}" ${placeholder?`placeholder="${esc(placeholder)}"`:''} autocomplete="off" ${required?'required':''}>${help?`<div class="hint">${help}</div>`:''}</div>`}
function textarea(label,name,value=''){return `<div class="field full"><label>${label} ${marker(false)}</label><textarea name="${name}" rows="2">${esc(value)}</textarea></div>`}
function hidden(n,v){return `<input type="hidden" name="${n}" value="${esc(v)}">`}
function choiceControl(name,value,opts,label,required=false,id=`choice_${name.replace(/[^a-z0-9_-]/gi,'_')}`,display={},allowCreate=false){let all=[...new Set(opts.filter(Boolean))],disabled=!all.length&&!allowCreate,title=label.replace(/^\d+\.\s*/,''),selected=String(value||''),selectedDisplay=display[selected]??selected;return `<div class="choice-control"><input class="choice-input" name="${name}" data-choice="${name}" data-choice-value="${esc(selected)}" data-choice-display="${esc(selectedDisplay)}" data-choice-values='${esc(JSON.stringify(all))}' data-choice-label="${esc(title)}" data-choice-labels='${esc(JSON.stringify(display))}' ${allowCreate?`data-choice-create="${name}" data-choice-committed="${esc(selected)}"`:''} role="combobox" aria-autocomplete="list" aria-haspopup="listbox" aria-expanded="false" aria-controls="${id}" value="${esc(selectedDisplay)}" placeholder="${esc(title)}" autocomplete="off" ${required?'required':''} ${disabled?'disabled':''}><button class="choice-toggle" type="button" tabindex="-1" aria-label="開啟${esc(title)}選項" aria-expanded="false" ${disabled?'disabled':''}>▾</button><div class="choice-list" id="${id}" role="listbox" hidden>${all.map((o,i)=>`<button id="${id}_option_${i}" type="button" class="choice-option" role="option" aria-selected="${o===selected}" data-value="${esc(o)}" tabindex="-1">${esc(display[o]??o)}</button>`).join('')}<div class="choice-empty" hidden></div></div><small class="choice-dependency" ${disabled?'':'hidden'}>${disabled?'請先完成前面的選擇':''}</small><small class="choice-create-hint" hidden>請從清單選取，或按「＋ 新增」</small></div>`}
function emailChoiceControl(name,value,opts,label,display={},required=false,id=`email_choice_${name}`){let all=[...new Set(opts.filter(Boolean))],selected=String(value||''),disabled=!all.length,title=label;return `<div class="choice-control email-choice-control"><input class="choice-input" name="${name}" data-choice="${name}" data-email-choice="1" data-choice-value="${esc(selected)}" data-choice-display="${esc(display[selected]||'')}" data-choice-values='${esc(JSON.stringify(all))}' data-choice-label="${esc(title)}" data-choice-labels='${esc(JSON.stringify(display))}' role="combobox" aria-autocomplete="list" aria-haspopup="listbox" aria-expanded="false" aria-controls="${id}" value="${esc(display[selected]||'')}" placeholder="${esc(title)}" autocomplete="off" ${required?'required':''} ${disabled?'disabled':''}><button class="choice-toggle" type="button" tabindex="-1" aria-label="開啟${esc(title)}選項" aria-expanded="false" ${disabled?'disabled':''}>▾</button><div class="choice-list" id="${id}" role="listbox" hidden>${all.map((o,i)=>`<button id="${id}_option_${i}" type="button" class="choice-option" role="option" aria-selected="${o===selected}" data-value="${esc(o)}" tabindex="-1">${esc(display[o]??o)}</button>`).join('')}<div class="choice-empty" hidden></div></div><small class="choice-dependency" ${disabled?'':'hidden'}>${disabled?'請先完成前面的選擇':''}</small></div>`}
function selectField(label,name,value,opts,required=false,allowCreate=false){return `<div class="field"><label>${label} ${marker(required)}</label>${choiceControl(name,value,opts,label,required,undefined,{},allowCreate)}</div>`}
function choiceValue(input){if(!input)return'';const selected=input.dataset.choiceValue||'',display=input.dataset.choiceDisplay||'',options=JSON.parse(input.dataset.choiceValues||'[]');return selected&&options.includes(selected)&&input.value===display?selected:''}
function setChoiceValue(input,value){if(!input)return;const options=JSON.parse(input.dataset.choiceValues||'[]'),selected=String(value||''),labels=input.dataset.choiceLabels?JSON.parse(input.dataset.choiceLabels):{},display=labels[selected]||selected;if(selected&&!options.includes(selected)){input.value='';delete input.dataset.choiceValue;delete input.dataset.choiceDisplay;return}input.dataset.choiceValue=selected;input.dataset.choiceDisplay=display;input.value=display;input.setCustomValidity('');if(input.dataset.choiceCreate){input.dataset.choiceCommitted=selected;input.closest('.choice-control')?.querySelector('.choice-create-hint')?.setAttribute('hidden','')}input.closest('.choice-control')?.querySelectorAll('.choice-option').forEach(option=>option.setAttribute('aria-selected',String(option.dataset.value===selected)))}
function formData(sel,validateChoices=true){let f=$(sel),data=Object.fromEntries(new FormData(f).entries());f?.querySelectorAll('[data-choice]').forEach(x=>{const selected=choiceValue(x);if(!validateChoices){data[x.name]=selected;return}if(x.disabled){if(x.required)throw Error(`請先完成「${x.dataset.choiceLabel||x.name}」的前置欄位，再選擇此欄位`);data[x.name]='';return}if(x.value&&!selected)throw Error(`「${x.value}」尚未選取清單項目，請從「${x.dataset.choiceLabel||x.name}」的選項中選擇`);if(x.required&&!selected)throw Error(`請選擇「${x.dataset.choiceLabel||x.name}」`);if(selected)data[x.name]=selected});f?.querySelectorAll('[data-date]').forEach(x=>data[x.name]=isoDate(x.value));f?.querySelectorAll('[data-money]').forEach(x=>data[x.name]=x.value.trim()?x.value.replaceAll(',','').trim():'');return data}
function choiceText(value){return String(value||'').replace(/[\uFF01-\uFF5E]/g,c=>String.fromCharCode(c.charCodeAt(0)-0xFEE0)).replace(/[\u00A0\u3000]/g,' ').replace(/\p{Cf}/gu,'').toLocaleLowerCase('zh-TW').trim()}
// Same folding as clean_option_name in src/app.py: fullwidth ASCII to halfwidth, NBSP/ideographic space to space, drop format characters, trim.
// Same as fold_halfwidth in src/app.py: fullwidth ASCII (U+FF01-FF5E) to halfwidth, NBSP/ideographic space to space; one character in, one out.
function foldHalfwidth(value){return String(value??'').replace(/[\uFF01-\uFF5E]/g,c=>String.fromCharCode(c.charCodeAt(0)-0xFEE0)).replace(/[\u00A0\u3000]/g,' ')}
function optionNameKey(value){return foldHalfwidth(value).replace(/\p{Cf}/gu,'').trim()}
// #184: browsers reject fullwidth characters in type=email before the server can fold them.
document.addEventListener('input',e=>{const el=e.target;if(!el?.matches?.('input[type=email]')||e.isComposing)return;const folded=foldHalfwidth(el.value);if(folded!==el.value)el.value=folded});
function filterChoiceOptions(input,showAll=false){const box=input?.closest('.choice-control'),list=box?.querySelector('.choice-list');if(!list)return[];input.removeAttribute('aria-activedescendant');const hasSelection=Boolean(input.dataset.choiceValue&&input.value===input.dataset.choiceDisplay),query=showAll&&hasSelection?'':choiceText(input.value),options=[...list.querySelectorAll('.choice-option:not(.choice-create-option)')],visible=[];list.querySelector('.choice-create-option')?.remove();options.forEach(option=>{const labels=input.dataset.choiceLabels?JSON.parse(input.dataset.choiceLabels):{},label=labels[option.dataset.value]||option.textContent,match=!query||choiceText(label).includes(query);option.hidden=!match;if(match)visible.push(option);option.classList.remove('active')});const divider=list.querySelector('.choice-section-label');if(divider)divider.hidden=![...list.querySelectorAll('.choice-option')].some(x=>!x.hidden&&x.compareDocumentPosition(divider)&Node.DOCUMENT_POSITION_PRECEDING);const createValue=optionNameKey(input.value),values=JSON.parse(input.dataset.choiceValues||'[]');if(input.dataset.choiceCreate&&createValue&&!values.some(value=>optionNameKey(value)===createValue)){const create=document.createElement('button');create.type='button';create.id=`${list.id}_create`;create.className='choice-option choice-create-option';create.tabIndex=-1;create.setAttribute('role','option');create.setAttribute('aria-selected','false');create.dataset.createValue=createValue;create.textContent=`＋ 新增${input.dataset.choiceLabel}「${createValue}」`;list.append(create);visible.push(create)}const empty=list.querySelector('.choice-empty');if(empty){empty.hidden=visible.length>0;empty.textContent=query?'沒有符合的選項':(box.dataset.emptyPrompt||'目前沒有可選項目')}return visible}
function closeChoice(box){if(!box)return;const list=box.querySelector('.choice-list'),input=box.querySelector('.choice-input'),toggle=box.querySelector('.choice-toggle'),dialog=box.closest('.modal,.email-flow-dialog');if(list){list.hidden=true;list.classList.remove('choice-fixed');list.style.removeProperty('top');list.style.removeProperty('left');list.style.removeProperty('width')}if(input){input.setAttribute('aria-expanded','false');input.removeAttribute('aria-activedescendant')}toggle?.setAttribute('aria-expanded','false');if(dialog?.dataset.choiceExpanded){dialog.style.height='';delete dialog.dataset.choiceExpanded}}
function scrollChoiceOption(list,option){if(!list||!option)return;const top=option.offsetTop,bottom=top+option.offsetHeight;if(top<list.scrollTop)list.scrollTop=top;else if(bottom>list.scrollTop+list.clientHeight)list.scrollTop=bottom-list.clientHeight}
function openChoice(box,keyboard=false){const input=box?.querySelector('.choice-input'),list=box?.querySelector('.choice-list');if(!input||input.disabled||!list)return;$$('.choice-list:not([hidden])').forEach(x=>{if(x!==list)closeChoice(x.closest('.choice-control'))});const options=filterChoiceOptions(input,true);list.hidden=false;const visible=options.slice(0,5),target=Math.min(212,visible.reduce((sum,x)=>sum+x.getBoundingClientRect().height,0)+(visible.length?12:42)),dialog=box.closest('.modal,.email-flow-dialog');if(dialog&&target){let rect=dialog.getBoundingClientRect(),field=box.getBoundingClientRect(),available=rect.bottom-field.bottom-12,maxHeight=Math.min(window.innerHeight*.9,window.innerHeight-40);if(available<target&&rect.height<maxHeight){dialog.style.height=`${Math.min(maxHeight,rect.height+target-available)}px`;dialog.dataset.choiceExpanded='1';rect=dialog.getBoundingClientRect();field=box.getBoundingClientRect();available=rect.bottom-field.bottom-12}list.style.setProperty('--choice-max-height',`${Math.max(0,Math.min(target,available,window.innerHeight-field.bottom-12))}px`)}else{const field=box.getBoundingClientRect();list.style.setProperty('--choice-max-height',`${Math.max(0,Math.min(target,window.innerHeight-field.bottom-12))}px`)}input.setAttribute('aria-expanded','true');box.querySelector('.choice-toggle')?.setAttribute('aria-expanded','true');if(keyboard){const selected=input.dataset.choiceValue||'',index=options.findIndex(x=>x.dataset.value===selected),active=options[index>=0?index:0];active?.classList.add('active');if(active)input.setAttribute('aria-activedescendant',active.id||'');scrollChoiceOption(list,active)}}
document.addEventListener('input',e=>{const input=e.target.closest('.choice-input');if(!input)return;delete input.dataset.choiceValue;delete input.dataset.choiceDisplay;input.setCustomValidity(input.value?'請從下方清單選擇一個項目。':'');const box=input.closest('.choice-control');filterChoiceOptions(input);openChoice(box)});
document.addEventListener('compositionend',e=>{if(e.target.matches?.('.choice-input')){const input=e.target;delete input.dataset.choiceValue;delete input.dataset.choiceDisplay;input.setCustomValidity(input.value?'請從下方清單選擇一個項目。':'');filterChoiceOptions(input);openChoice(input.closest('.choice-control'))}});
document.addEventListener('focusout',e=>{const box=e.target.closest?.('.choice-control');if(box)setTimeout(()=>{if(box.contains(document.activeElement))return;const input=box.querySelector('.choice-input');if(input?.dataset.choiceCreate&&input.value&&!choiceValue(input)){setChoiceValue(input,input.dataset.choiceCommitted||'');box.querySelector('.choice-create-hint').hidden=false}closeChoice(box)},0)});
document.addEventListener('mousedown',e=>{if(e.button===0&&e.target.closest?.('.choice-option'))e.preventDefault()});
async function createBudgetChoice(input,value){const kind=input.dataset.choiceCreate,label=input.dataset.choiceLabel,box=input.closest('.choice-control'),create=box.querySelector('.choice-create-option');if(create?.disabled)return;if(create)create.disabled=true;try{await api({op:'reference_save_many',project_id:S.project,kind,values:[value]});await load();if(!input.isConnected)return;const options=kind==='source'?sources:optList(kind),saved=options.find(x=>x===value)||options.find(x=>choiceText(x)===choiceText(value))||value;setChoiceOptions(input,options);setChoiceValue(input,saved);closeChoice(box);input.dispatchEvent(new Event('change',{bubbles:true}));input.focus();toast(`已新增${label}「${value}」。要改名或刪除，請到「選項資料」頁。`)}catch(error){if(create?.isConnected)create.disabled=false;toast(error.message)}}
document.addEventListener('click',e=>{const toggle=e.target.closest('.choice-toggle'),option=e.target.closest('.choice-option'),choiceInput=e.target.closest('.choice-input');if(choiceInput){if(!choiceInput.disabled){const box=choiceInput.closest('.choice-control');if(box.querySelector('.choice-list')?.hidden)openChoice(box)}return}if(toggle){const box=toggle.closest('.choice-control'),list=box.querySelector('.choice-list');list.hidden?openChoice(box):closeChoice(box);box.querySelector('.choice-input')?.focus();return}if(option){const box=option.closest('.choice-control'),input=box.querySelector('.choice-input');if(option.classList.contains('choice-create-option')){createBudgetChoice(input,option.dataset.createValue);return}setChoiceValue(input,option.dataset.value);box.querySelectorAll('.choice-option').forEach(x=>x.classList.remove('active'));closeChoice(box);input.dispatchEvent(new Event('change',{bubbles:true}));input.focus();return}if(!e.target.closest('.choice-control'))$$('.choice-list:not([hidden])').forEach(x=>closeChoice(x.closest('.choice-control')))});
document.addEventListener('keydown',e=>{const input=e.target.closest('.choice-input');if(!input)return;const box=input.closest('.choice-control'),list=box.querySelector('.choice-list');let options=[...list.querySelectorAll('.choice-option:not([hidden])')];if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();if(list.hidden){openChoice(box,true);return}if(!options.length)return;const active=Math.max(0,options.findIndex(x=>x.classList.contains('active'))),next=e.key==='ArrowDown'?Math.min(options.length-1,active+1):Math.max(0,active-1);options.forEach(x=>x.classList.remove('active'));options[next]?.classList.add('active');if(options[next]?.id)input.setAttribute('aria-activedescendant',options[next].id);scrollChoiceOption(list,options[next])}else if(e.key==='Enter'&&!list.hidden){e.preventDefault();const exact=options.find(x=>choiceText(x.textContent)===choiceText(input.value)),active=options.find(x=>x.classList.contains('active'));const only=options.length===1&&!options[0].classList.contains('choice-create-option')?options[0]:null;if(active||exact||only)(active||exact||only).click()}else if(e.key==='Tab'&&!list.hidden){const exact=options.find(x=>choiceText(x.textContent)===choiceText(input.value)),active=options.find(x=>x.classList.contains('active')&&!x.classList.contains('choice-create-option')),only=options.length===1&&!options[0].classList.contains('choice-create-option')?options[0]:null,pick=active||exact||only;if(pick){setChoiceValue(input,pick.dataset.value);box.querySelectorAll('.choice-option').forEach(x=>x.classList.remove('active'));closeChoice(box);input.dispatchEvent(new Event('change',{bubbles:true}))}}else if(e.key==='Escape')closeChoice(box)});
// #198 下拉選單清單開著按 Tab：帶入反白選項（或唯一／完全相符的選項）再跳欄；「新增選項」不會因 Tab 建立。
// #198 表單內 Enter 跳到下一個欄位（略過按鈕），最後一欄再按 Enter 移到「儲存」；多行文字仍換行，存檔仍用 Ctrl+S，中文選字的 Enter 不受影響。
document.addEventListener('keydown',e=>{if(e.key!=='Enter'||e.defaultPrevented||e.isComposing||e.keyCode===229||e.ctrlKey||e.altKey||e.metaKey||e.shiftKey)return;const field=e.target.closest?.('#modalRoot form input,#modalRoot form select');if(!field||['button','submit','reset','file'].includes(field.type))return;const dialog=field.closest('.modal');if(!dialog)return;const fields=[...dialog.querySelectorAll('form input:not([type=hidden]):not([type=button]):not([type=submit]):not([type=file]):not(:disabled),form select:not(:disabled),form textarea:not(:disabled)')].filter(x=>x.offsetParent!==null&&x.tabIndex!==-1),next=fields[fields.indexOf(field)+1],save=dialog.querySelector('#saveModal:not([hidden]):not(:disabled)');e.preventDefault();(next||save)?.focus()});
function formatMoneyInput(el,round=false,typing=false){const folded=foldHalfwidth(el.value);if(folded!==el.value){const pos=el.selectionStart;el.value=folded;if(pos!=null)el.setSelectionRange(pos,pos)}el.setCustomValidity('');if(!el.value.trim())return;if(!(typing?/^[\d,]+(?:\.\d*)?$/:/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d*)?$/).test(el.value.trim())){el.setCustomValidity('請輸入有效金額，例如 2000 或 2,000');return}let raw=el.value.replaceAll(',','');let parts=raw.split('.'),whole=(parts.shift()||'').replace(/^0+(?=\d)/,'');let grouped=whole.replace(/\B(?=(\d{3})+(?!\d))/g,',');let next=grouped+(parts.length?'.'+parts.join(''):'');let pos=el.selectionStart||el.value.length,digitsBefore=el.value.slice(0,pos).replace(/[^\d]/g,'').length;el.value=next;if(parts.length&&(!/^0+$/.test(parts.join(''))||!parts.join('')))el.setCustomValidity('金額須為整數元');if(document.activeElement===el){let i=0,count=0;while(i<next.length&&count<digitsBefore){if(/\d/.test(next[i]))count++;i++}el.setSelectionRange(i,i)}}
let modalDirty=false,modalSaving=false,modalPageLock=false,backgroundPageY=0,backgroundLockCount=0,modalReturnFocus=null,emailFlowReturnFocus=null,emailPreviewReturnFocus=null,emailMessageReturnFocus=null;
function lockBackgroundPage(){if(backgroundLockCount++===0){backgroundPageY=window.scrollY;document.body.classList.add('overlay-open');document.body.style.top=`-${backgroundPageY}px`}}
function unlockBackgroundPage(){if(!backgroundLockCount)return;if(--backgroundLockCount===0){document.body.classList.remove('overlay-open');document.body.style.top='';window.scrollTo(0,backgroundPageY)}}

function trapOverlayFocus(e){const dialog=activeOverlayDialog();if(!dialog)return;const focusable=[...dialog.querySelectorAll('button:not(:disabled),[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex]:not([tabindex="-1"])')].filter(x=>x.offsetParent!==null);if(!focusable.length){e.preventDefault();dialog.focus();return}const first=focusable[0],last=focusable[focusable.length-1];if(e.shiftKey&&(document.activeElement===first||!dialog.contains(document.activeElement))){e.preventDefault();last.focus()}else if(!e.shiftKey&&(document.activeElement===last||!dialog.contains(document.activeElement))){e.preventDefault();first.focus()}}
// #198 關於：資料只存本機、免責、授權與 GitHub 連結（最新版本、問題回報）。
const REPO_URL='https://github.com/butlerbard/grant-budget-manager';
function aboutModal(){modal('關於專案經費管理系統',`<div class="about-body"><p><b>專案經費管理系統</b>（grant-budget-manager）</p><h3>資料</h3><ul><li>所有資料只存在這台電腦的資料庫（data 資料夾），不會傳給開發者。</li><li>只有在 Email報表 按下寄送時，才會用你設定的寄信帳號寄給你指定的收件人。</li></ul><h3>使用提醒</h3><ul><li>本系統依現狀提供，不保證計算完全無誤；報表送出前請自行核對。</li><li>請定期下載資料庫備份。</li></ul><h3>授權</h3><ul><li>MIT ＋ Commons Clause：可免費使用、修改、轉送，個人、學校、機關、公司內部使用皆可；不得販售本系統，或以本系統為主要價值收費。完整條款見程式資料夾的 LICENSE 檔。</li><li>免安裝版附帶 Python、reportlab、Pillow、pypdf、keyring 等開放原始碼套件，各依其授權提供。</li></ul><h3>最新版本與問題回報</h3><ul><li><a href="${REPO_URL}/releases" target="_blank" rel="noopener">GitHub Releases</a>：下載最新版</li><li><a href="${REPO_URL}/issues" target="_blank" rel="noopener">GitHub Issues</a>：回報問題或建議</li></ul></div>`,null,{hideSave:true})}
function modal(title,body,save,options={}){
 if(!modalPageLock){modalReturnFocus=document.activeElement;lockBackgroundPage();modalPageLock=true}
 const saveLabel=options.saveText||'儲存',closeLabel=options.closeText||(options.hideSave?'關閉':'關閉表單'),closeAria=options.closeText?'關閉':closeLabel;
 $('#modalRoot').innerHTML=`<div class="modal-back"><div class="modal ${options.wide||body.length>2600?'wide':''}" role="dialog" aria-modal="true" tabindex="-1"><div class="modal-head"><h2>${title}</h2>${options.headerButton||''}<button class="modal-close" onclick="closeModal()" aria-label="${closeAria}">×</button></div>${body}<div class="modal-actions">${options.hideClose?'':`<button class="ghost" onclick="closeModal()">${closeLabel}</button>`}<button class="primary" id="saveModal" ${options.hideSave?'hidden':''}>${saveLabel}</button></div></div></div>`;
 linkFieldLabels($('#modalRoot'));modalDirty=false;
 $('#modalRoot').querySelectorAll('form').forEach(f=>{f.setAttribute('autocomplete','off');f.addEventListener('submit',e=>e.preventDefault());f.addEventListener('input',()=>modalDirty=true);f.addEventListener('change',()=>modalDirty=true)});
 $('#modalRoot').querySelectorAll('input,select,textarea').forEach(x=>x.setAttribute('autocomplete','off'));
 const saveButton=$('#saveModal');saveButton.onclick=async()=>{const btn=$('#saveModal');if(btn.disabled)return;const f=$('#modalRoot form');if(f&&!f.checkValidity()){f.reportValidity();return}const dialog=$('#modalRoot .modal');btn.disabled=true;modalSaving=true;try{const saved=await save?.();modalSaving=false;if(saved===false)return;if($('#modalRoot .modal')===dialog){closeModal(true);toast('已儲存')}}catch(e){modalSaving=false;toast(e.message)}finally{if(btn.isConnected)btn.disabled=false}};
 setupTables();setTimeout(()=>$('#modalRoot .modal input:not([type=hidden]),#modalRoot .modal select,#modalRoot .modal textarea')?.focus(),0)
}
function choiceDialog({title,lines,buttons,focus}){
 return new Promise(resolve=>{
  const back=document.createElement('div');back.className='modal-back expense-budget-confirm-back choice-dialog-back';
  back.innerHTML=`<section class="modal" role="alertdialog" aria-modal="true" aria-labelledby="choiceDialogTitle" tabindex="-1"><div class="modal-head"><h2 id="choiceDialogTitle">${esc(title)}</h2><button type="button" class="modal-close" aria-label="關閉" data-choice-close>×</button></div>${lines.map(line=>`<p>${esc(line)}</p>`).join('')}<div class="modal-confirm-actions">${buttons.map((button,index)=>`<button type="button" class="${button.className||'secondary'}" data-choice-index="${index}">${esc(button.label)}</button>`).join('')}</div></section>`;
  const previous=document.activeElement;
  const finish=value=>{document.removeEventListener('keydown',onKey,true);back.remove();previous?.focus?.();resolve(value)};
  const onKey=event=>{if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();finish(null)}else if(event.key==='Tab'){const controls=[...back.querySelectorAll('button')],first=controls[0],last=controls.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}}};
  back.querySelector('[data-choice-close]').onclick=()=>finish(null);
  back.querySelectorAll('[data-choice-index]').forEach(button=>button.onclick=()=>finish(buttons[Number(button.dataset.choiceIndex)].value));
  document.addEventListener('keydown',onKey,true);$('#modalRoot').append(back);
  const focusIndex=focus===undefined?-1:buttons.findIndex(button=>button.value===focus);
  back.querySelectorAll('[data-choice-index]')[focusIndex<0?buttons.length-1:focusIndex]?.focus();
 });
}
// #205: one budget code per source + attribute + subject, shared by every unit.
function budgetCombos(){
 const map=new Map();
 for(const x of budgets()){
  const key=JSON.stringify([x.source,x.category,x.subject]);
  let g=map.get(key);
  if(!g){g={key,source:x.source,category:x.category,subject:x.subject,code:'',units:new Set()};map.set(key,g)}
  g.units.add(x.owner);
  if(x.budget_code)g.code=x.budget_code;
 }
 const zh=(a,b)=>String(a).localeCompare(String(b),'zh-Hant',{numeric:true});
 return [...map.values()].sort((a,b)=>(!a.code-!b.code)||zh(a.code,b.code)||zh(a.source,b.source)||zh(a.category,b.category)||zh(a.subject,b.subject));
}
function budgetComboCode(source,category,subject){
 return budgetCombos().find(g=>g.source===source&&g.category===category&&g.subject===subject)?.code||'';
}
function budgetCodeConflict(code,source,category,subject){
 if(!code)return '';
 const other=budgetCombos().find(g=>g.code&&g.code.toLowerCase()===code.toLowerCase()&&!(g.source===source&&g.category===category&&g.subject===subject));
 return other?`「${code}」已用於 ${other.source}／${other.category}／${other.subject}，請改用其他編號。`:'';
}
// Resolves to the new code ('' clears it) or null when cancelled. onConfirm may throw to keep the dialog open with the message.
function budgetCodeDialog({source,category,subject,code='',units=0,onConfirm}){
 return new Promise(resolve=>{
  const back=document.createElement('div');
  back.className='modal-back choice-dialog-back budget-code-back';
  back.innerHTML=`<section class="modal budget-code-dialog" role="dialog" aria-modal="true" aria-labelledby="budgetCodeTitle" tabindex="-1">`
   +`<div class="modal-head"><h2 id="budgetCodeTitle">${code?'編輯預算編號':'設定預算編號'}</h2><button type="button" class="modal-close" aria-label="關閉" data-code-close>×</button></div>`
   +`<div class="field"><label>經費類別／經費屬性／預算科目</label><div class="code-readout">${esc(source)}／${esc(category)}／${esc(subject)}</div></div>`
   +`<div class="field"><label for="budgetCodeInput">預算編號（選填）</label><input id="budgetCodeInput" maxlength="50" autocomplete="off" value="${esc(code)}"></div>`
   +`<div class="note warn" role="alert" data-code-error hidden></div>`
   +(units?`<p class="hint">使用此科目的 ${units} 個單位都會顯示這個編號。</p>`:'')
   +`<div class="modal-confirm-actions"><button type="button" class="ghost" data-code-close>取消</button><button type="button" class="primary" data-code-ok>${onConfirm?'儲存':'確定'}</button></div></section>`;
  const input=back.querySelector('#budgetCodeInput');
  const error=back.querySelector('[data-code-error]');
  const ok=back.querySelector('[data-code-ok]');
  const previous=document.activeElement;
  const showError=message=>{error.textContent=message;error.hidden=!message};
  const check=()=>{
   const value=foldHalfwidth(input.value).trim();
   const message=value.length>50?'預算編號最多 50 字':budgetCodeConflict(value,source,category,subject);
   showError(message);
   return message?null:value;
  };
  const finish=value=>{document.removeEventListener('keydown',onKey,true);back.remove();previous?.focus?.();resolve(value)};
  const confirmCode=async()=>{
   const value=check();
   if(value===null){input.focus();return}
   ok.disabled=true;
   try{if(onConfirm)await onConfirm(value);finish(value)}
   catch(e){showError(e.message);input.focus()}
   finally{if(ok.isConnected)ok.disabled=false}
  };
  const onKey=event=>{
   if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();finish(null)}
   else if((event.ctrlKey&&event.key.toLowerCase()==='s')||(event.key==='Enter'&&event.target===input&&!event.isComposing&&event.keyCode!==229)){event.preventDefault();event.stopImmediatePropagation();confirmCode()}
   else if(event.key==='Tab'){
    const controls=[...back.querySelectorAll('input,button:not([disabled])')],first=controls[0],last=controls.at(-1);
    if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
   }
  };
  back.querySelectorAll('[data-code-close]').forEach(button=>button.onclick=()=>finish(null));
  ok.onclick=confirmCode;
  input.addEventListener('input',check);
  document.addEventListener('keydown',onKey,true);
  $('#modalRoot').append(back);
  input.focus();input.select();
 });
}
async function editBudgetCode(key){
 const g=budgetCombos().find(item=>item.key===decodeURIComponent(key));
 if(!g){toast('找不到這個科目，請重新整理');return}
 const saved=await budgetCodeDialog({source:g.source,category:g.category,subject:g.subject,code:g.code,units:g.units.size,onConfirm:async code=>{
  await api({op:'budget_code_save',data:{project_id:S.project,source:g.source,category:g.category,subject:g.subject,budget_code:code}});
 }});
 if(saved===null)return;
 await load();
 toast(saved?'預算編號已儲存':'已取消預算編號');
}
function closeModalCore(force=false){
 const finish=()=>{const wasOpen=!!$('#modalRoot .modal');$('#modalRoot').innerHTML='';modalDirty=false;if(wasOpen&&modalPageLock){modalPageLock=false;unlockBackgroundPage();modalReturnFocus?.focus?.();modalReturnFocus=null}return wasOpen};
 if(!force&&modalDirty&&!modalSaving)return choiceDialog({title:'放棄未儲存的變更？',lines:['表單有尚未儲存的內容，關閉後會遺失。'],buttons:[{label:'繼續編輯',value:'cancel',className:'ghost'},{label:'放棄變更',value:'discard',className:'danger'}],focus:'cancel'}).then(value=>value==='discard'?finish():false);
 return finish();
}
async function deleteProject(id){const project=S.data.projects.find(x=>x.id==id);if(!project)return;modal('永久刪除專案',`<div class="note warn"><b>此操作會永久刪除此專案及其所有資料，且無法復原。</b></div><label class="field full">請輸入專案編號「${esc(project.code)}」以確認<input id="deleteProjectCode" type="text" autocomplete="off" spellcheck="false" required></label>`,async()=>{if($('#deleteProjectCode').value.trim()!==String(project.code).trim())throw Error('輸入的專案編號不符，尚未刪除');await api({op:'project_delete',id});closeModal(true);S.project=null;await load();toast('專案及其資料已刪除')},{saveText:'永久刪除',closeText:'取消'})}



async function runDataExport(){let scope=$('#exportScope').value,format=$('#exportFormat').value,mode=$('#exportMode').value,orientation=$('#exportPdfOrientation')?.value||'landscape',reportType=$('#exportReportType').value,owners=scope==='overall'?[]:[...$('#exportOwners').querySelectorAll('input:checked')].map(x=>x.value);if(scope!=='overall'&&!owners.length){toast('請至少選擇一位單位');return}let q=new URLSearchParams({project_id:S.project,scope,format,mode,orientation,report_type:reportType});owners.forEach(o=>q.append('owner',o));let pdfWindow=format==='pdf'?window.open('about:blank','_blank'):null;if(format==='pdf'&&!pdfWindow){toast('瀏覽器封鎖了報表預覽，請允許此網站開啟視窗');return}try{let r=await fetch(`/api/export-data?${q}`);if(!r.ok){let e=await r.json();throw Error(e.error||'匯出失敗')}const blob=await r.blob();if(format==='pdf'){const url=URL.createObjectURL(blob);pdfWindow.location.replace(url);return}let a=document.createElement('a');a.href=URL.createObjectURL(blob);const suffix=reportType==='reconciliation'?'_對帳':'';a.download=`${proj().code}_${scope==='overall'?'專案總表':'經費報表'}${suffix}${mode==='separate'&&scope==='owners'?'.zip':format==='md'?'.md':'.xlsx'}`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}catch(e){pdfWindow?.close();toast(e.message)}}

$$('.nav').forEach(b=>b.addEventListener('click',()=>{S.importPreview=null;S.expenseImportPreview=null;S.transferImportPreview=null;S.transferImportReview=null;S.flowReport=null;S.search='';S.page=b.dataset.page;if(S.page==='home'){S.project=null;drawProjectPicker()}else if(!S.project)S.page='home';saveRoute();render()}));$('#projectPick').addEventListener('change',e=>{S.project=Number(e.target.value)||null;S.page=S.project?'overview':'home';render()});$('#editProject').onclick=()=>proj()&&projectModal(proj().id);$('#aboutButton').onclick=aboutModal;

function confirmRestoreIssues(issues){return new Promise(resolve=>{const list=issues.map(x=>`<li>${esc(x.project_name)}：${esc(x.level)}「${esc(x.name)}」超出 ${money(x.excess)} 元</li>`).join('');modal('備份帳務問題',`<ul class="note warn hint-list"><li>此備份有 ${issues.length} 項帳務上限問題</li><li>仍要還原會以這份資料取代目前資料</li></ul><ul class="restore-issues">${list}</ul><div class="modal-confirm-actions"><button type="button" class="ghost" id="restoreIssuesCancel">取消</button><button type="button" class="danger" id="restoreIssuesProceed">仍要還原</button></div>`,null,{hideSave:true,hideClose:true,wide:true});let settled=false;const observer=new MutationObserver(()=>{if(!$('#restoreIssuesCancel')&&!settled){settled=true;observer.disconnect();resolve(false)}});observer.observe($('#modalRoot'),{childList:true,subtree:true});const finish=choice=>{if(settled)return;settled=true;observer.disconnect();closeModal(true);resolve(choice)};$('#restoreIssuesCancel').onclick=()=>finish(false);$('#restoreIssuesProceed').onclick=()=>finish(true);$('#restoreIssuesCancel').focus()})}
function backupDisplayTime(value){const stamp=String(value||'');return stamp.length>=16?`${stamp.slice(5,7)}/${stamp.slice(8,10)} ${stamp.slice(11,16)}`:''}
function renderAutoBackupStatus(){const button=$('#autoBackupButton'),state=S.data?.auto_backup||{},stamp=String(state.last_time||'');if(!button)return;button.classList.toggle('backup-warning',!!state.last_error);const text=state.last_error?'備份失敗':stamp?`已備份 ${stamp.slice(0,10)===localToday()?`今天 ${stamp.slice(11,16)}`:backupDisplayTime(stamp)}`:'尚未備份';button.querySelector('.backup-status-text').textContent=text;button.title=state.last_error||'開啟資料與備份'}
async function requestRestore(path,payload){const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}),value=await response.json();if(!response.ok)throw Error(value.error||'還原失敗');return value}
async function openAutoBackups(){try{const response=await fetch('/api/auto-backups'),data=await response.json();if(!response.ok)throw Error(data.error||'無法載入自動備份');const rows=(data.backups||[]).map((item,index)=>`<tr><td>${esc(backupDisplayTime(item.time))}</td><td>${esc(item.reason)}</td><td><button type="button" class="secondary" data-auto-restore="${index}">還原</button></td></tr>`).join('');modal('資料與備份',`<p class="hint">資料儲存在此電腦：${esc(data.db_path||'')}</p><div class="backup-modal-actions"><a class="secondary" href="/api/backup" download="經費管理備份.db">下載資料庫備份</a><button type="button" class="danger" id="restoreFromFileButton">從檔案還原…</button></div><h3 class="backup-modal-heading">自動備份</h3><div class="table-wrap"><table class="table"><thead><tr><th scope="col">時間</th><th scope="col">原因</th><th scope="col">操作</th></tr></thead><tbody>${rows||'<tr><td colspan="3">尚無自動備份</td></tr>'}</tbody></table></div><p class="hint">備份位置：${esc(data.path)}</p>`,null,{hideSave:true,wide:true});$('#restoreFromFileButton').onclick=()=>$('#restoreFile').click();$('#modalRoot').querySelectorAll('[data-auto-restore]').forEach(button=>button.onclick=()=>restoreAutoBackup(data.backups[Number(button.dataset.autoRestore)].name))}catch(error){toast(error.message)}}
async function restoreAutoBackup(name){if(await choiceDialog({title:'以備份取代目前所有資料？',lines:['還原會以備份資料庫完整取代目前所有資料。','還原前會自動備份目前資料，可從「自動備份」清單找回。'],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:'還原',value:'restore',className:'danger'}],focus:'cancel'})!=='restore')return;try{const restore=confirm_ledger_issues=>requestRestore('/api/restore-auto',{name,confirm_ledger_issues});let result=await restore(false);if(result.confirmation_required){if(!await confirmRestoreIssues(result.issues))return;result=await restore(true)}closeModal(true);S.project=null;await load();toast('資料庫已還原')}catch(error){toast(error.message)}}
$('#autoBackupButton').onclick=openAutoBackups;
$('#restoreFile').addEventListener('change',async e=>{let f=e.target.files[0];e.target.value='';if(!f)return;if(await choiceDialog({title:'以備份取代目前所有資料？',lines:['還原會以備份資料庫完整取代目前所有資料。','還原前會自動備份目前資料，可從「自動備份」清單找回。'],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:'還原',value:'restore',className:'danger'}],focus:'cancel'})!=='restore')return;try{let b=new Uint8Array(await f.arrayBuffer()),s='';for(let i=0;i<b.length;i+=0x8000)s+=String.fromCharCode(...b.subarray(i,i+0x8000));const data=btoa(s),restore=async confirm_ledger_issues=>{const response=await fetch('/api/restore',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({data,confirm_ledger_issues})}),value=await response.json();if(!response.ok)throw Error(value.error||'還原失敗');return value};let result=await restore(false);if(result.confirmation_required){if(!await confirmRestoreIssues(result.issues))return;result=await restore(true)}closeModal(true);S.project=null;await load();toast('資料庫已還原')}catch(err){toast(err.message)}});
function showMoneyValidity(el){let hint=el.parentElement.querySelector('.money-validation');if(!hint){hint=document.createElement('small');hint.className='money-validation negative';hint.setAttribute('role','status');el.insertAdjacentElement('afterend',hint)}hint.textContent=el.validationMessage;hint.hidden=!el.validationMessage}
document.addEventListener('input',e=>{if(e.target.matches('[data-money]')){formatMoneyInput(e.target,false,e.inputType==='insertText'||e.inputType?.startsWith('delete'));showMoneyValidity(e.target);if(e.target.name==='payee_amount')updatePayeeSum();if(e.target.name==='amount'&&$('#expenseForm')){updatePayeeSum();updateExpenseLimit()}if(e.target.name==='amount'&&$('#transferForm'))showTransferLimit()}});
document.addEventListener('focusout',e=>{if(e.target.matches('[data-money]')){formatMoneyInput(e.target,true);showMoneyValidity(e.target)}});
document.addEventListener('keydown',e=>{if(S.importWizard?.submitting&&(e.key==='Escape'||(e.ctrlKey&&e.key.toLowerCase()==='s'))){e.preventDefault();return}if(e.ctrlKey&&e.key.toLowerCase()==='s'){e.preventDefault();if(S.importWizard){if(S.importWizard.step===2)confirmImportWizard();else toast('請先檢查並預覽匯入資料')}else if($('#saveModal')){if(!$('#saveModal').hidden)$('#saveModal').click()}else if(S.page==='import')openImportWizard(S.importKind||'budget');else if(S.page==='application')loadFlowChanges();else toast('目前沒有開啟的表單')}if(e.key==='Escape'&&$('#modalRoot .dependency-detail-backdrop')){e.preventDefault();closeDependencyDetails()}else if(e.key==='Escape'&&$('#modalRoot .modal'))closeModal()});

let savedTheme=localStorage.getItem('budgetTheme')||'light';if(!['light','dark'].includes(savedTheme))savedTheme='light';setTheme(savedTheme,false);
async function exportFlowChanges(){let r=S.flowReport,q=new URLSearchParams({kind:'flowchanges',project_id:S.project,date_from:r.date_from,date_to:r.date_to||r.date_from}),res=await fetch(`/api/export?${q}`);if(!res.ok){toast('流用科目資料匯出失敗');return}let a=document.createElement('a');a.href=URL.createObjectURL(await res.blob());a.download=`${proj().code}_經費流用變更.xlsx`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}
function updateFutureBatchDate(){const input=$('#batchForm [name=submitted_date]'),hint=$('#futureBatchDate');if(hint){hint.hidden=!input?.value||isoDate(input.value)<=localToday();hint.textContent='此登錄日期晚於今天，該日之前本批明細會列為待核銷'}}
function batchModal(id,returnToPanel=false){
 const b=id?(S.data.batches||[]).find(x=>x.id==id):{};
 modal(id?'編輯紙本核銷批次':'新增紙本核銷批次',`<form id="batchForm" class="formgrid">${hidden('id',b.id||'')}${hidden('project_id',S.project)}${field('登錄日期','submitted_date',b.submitted_date||'',false,'date')}<div id="futureBatchDate" class="note warn" role="status" hidden>此登錄日期晚於今天，該日之前本批明細會列為待核銷</div>${textarea('批次說明','description',b.description||'')}</form><ul class="hint hint-list"><li>此日期套用至本批次所有核銷項目</li><li>登錄日期或憑證日期未填，或登錄日期晚於今天：顯示「待核銷」</li></ul>`,async()=>{
  const d=formData('#batchForm');
  if(!id){closeModal(true);expenseModal(null,null,{submitted_date:d.submitted_date,description:d.description});return false}
  let result=await api({op:'batch_save',data:d});
  if(result.confirmation_required&&result.reason==='batch_subject_overspend'){
   const choice=await choiceDialog({title:'有科目會超支',lines:result.overdraws.map(x=>`${x.subject} 超出 ${money(x.excess)} 元`),buttons:[{label:'仍儲存',value:'save',className:'primary'},{label:'返回修改',value:'return',className:'ghost'}]});
   if(choice!=='save')return false;
   result=await api({op:'batch_save',data:d,overspend_confirmed:true});
  }
  closeModalCore(true);await load();if(returnToPanel)expenseBatchPanel(id);else toast('批次已更新');return false
 });
 if(returnToPanel&&id)$('#batchForm').dataset.returnBatchId=String(id);
 $('#batchForm [name=submitted_date]')?.addEventListener('input',updateFutureBatchDate);updateFutureBatchDate()
}
async function deleteBatches(ids){
 ids=[...new Set(ids.map(Number))];if(!ids.length){toast('請先勾選批次');return}
 const fromPanel=!!$('#modalRoot .modal')?.querySelector('.toolbar button[onclick^="batchModal("]');
 if(!await showBatchDeleteConfirmation(ids)){if(fromPanel&&ids.length===1)expenseBatchPanel(ids[0]);return}
 try{const expected_expense_ids=Object.fromEntries(ids.map(id=>[String(id),expenses().filter(x=>Number(x.batch_id)===id).map(x=>Number(x.id)).sort((a,b)=>a-b)]));await api({op:'batch_bulk_delete',project_id:S.project,ids,expected_expense_ids});await load();toast('批次及明細已刪除')}catch(e){if(e.message.includes('批次內容已變更'))await load();toast(e.message);if(fromPanel&&ids.length===1)expenseBatchPanel(ids[0])}
}
function showBatchDeleteConfirmation(ids){return new Promise(resolve=>{
 const selected=expenses().filter(x=>ids.includes(Number(x.batch_id))),counts={done:0,pending:0,voided:0};
 selected.forEach(x=>{if(x.voided)counts.voided++;else if(x.status==='pending')counts.pending++;else counts.done++});
 const total=selected.filter(x=>!x.voided).reduce((sum,x)=>sum+Number(x.amount||0),0);
 modal('確認刪除核銷批次',`<p>選取 ${ids.length} 個批次，共 ${selected.length} 筆明細（含作廢），未作廢合計 ${money(total)} 元。</p><p>已核銷 ${counts.done} 筆、待核銷 ${counts.pending} 筆、已作廢 ${counts.voided} 筆。</p><p>批次底下的所有明細（含作廢）會一起永久刪除；明細會寫入刪除紀錄，且無法復原。</p><div class="modal-confirm-actions"><button type="button" class="ghost" id="batchDeleteCancel">取消</button><button type="button" class="danger" id="batchDeleteAccept">確認刪除</button></div>`,null,{hideSave:true,hideClose:true});
 let settled=false;const observer=new MutationObserver(()=>{if(!$('#batchDeleteCancel')&&!settled){settled=true;observer.disconnect();resolve(false)}});
 observer.observe($('#modalRoot'),{childList:true,subtree:true});
 const finish=answer=>{if(settled)return;settled=true;observer.disconnect();closeModal(true);resolve(answer)};
 $('#batchDeleteCancel').onclick=()=>finish(false);$('#batchDeleteAccept').onclick=()=>finish(true);
 $('#batchDeleteCancel').focus()
})}
function expenseBatchPanel(id){
 const b=(S.data.batches||[]).find(x=>Number(x.id)===Number(id));if(!b)return toast('找不到此核銷批次');
 const rows=expenses().filter(x=>Number(x.batch_id)===Number(id));
 const active=rows.filter(x=>!x.voided),pending=active.filter(x=>x.status==='pending').length,total=active.reduce((n,x)=>n+Number(x.amount||0),0);
 const batchLabel=b.description||`登錄日期 ${showDate(b.submitted_date)}`;
 const body=`<div class="hint">${esc(batchLabel)}　登錄日期：${esc(showDate(b.submitted_date))}<br>未作廢合計 ${money(total)} 元 · 待核銷 ${pending} 筆</div><div class="toolbar"><button type="button" class="secondary" onclick="batchModal(${id},true)">編輯批次</button><button type="button" class="danger" onclick="deleteBatches([${id}])">刪除批次</button><button type="button" class="primary" onclick="closeModal(true);expenseModal(null,${id},null,true)">＋ 在此批次新增明細</button></div>${table(['憑證日期','單位','預算科目','金額','狀態','備註','操作'],rows.map(x=>`<tr><td>${esc(showDate(x.voucher_date))}</td><td>${esc(x.owner)}</td><td>${esc(x.subject)}</td><td class="num">${money(x.amount)}</td><td>${x.voided?'<span class="muted">作廢</span>':x.status==='pending'?'<span class="badge pending">待核銷</span>':'已核銷'}</td><td>${esc(x.note||'')}</td><td class="action-col"><button type="button" class="smallbtn" onclick="closeModal(true);expenseModal(${x.id},${id},null,true)">編輯</button></td></tr>`).join('')||'<tr><td colspan="7" class="empty">此批次尚無明細</td></tr>')}`;
 modal(`核銷批次：${batchLabel}`,body,null,{hideSave:true,wide:true})
}
async function loadFlowChanges(){let d=formData('#flowReportForm'),start=d.report_start,end=d.report_end;if(!start&&!end){toast('請填寫起日或迄日');return}start=start||end;end=end||start;if(end<start){toast('迄日不可早於起日');return}try{let r=await fetch(`/api/flow-report?project_id=${S.project}&date_from=${encodeURIComponent(start)}&date_to=${encodeURIComponent(end)}`),v=await r.json();if(!r.ok)throw Error(v.error||'流用明細查詢失敗');S.flowReport=v;render()}catch(e){toast(e.message)}}
function applyThemeBackground(data){if(data){document.body.classList.add('has-background');document.body.style.setProperty('--user-background',`url("${data}")`)}else{document.body.classList.remove('has-background');document.body.style.removeProperty('--user-background')}}
async function originalLoad(){await loadWithBackground();applyThemeBackground(S.data?.theme_background||'')}




// Confirmed single-table views and batch operations.
function bulkToolbar(page, actions){return `<div class="bulk-toolbar table-action-group">${actions}</div>`}
function syncTableHeaderCheckbox(box){const master=box?.querySelector('thead input[type="checkbox"]');if(!master)return;const visible=[...(box.querySelectorAll('tbody tr')||[])].filter(row=>!row.hidden).flatMap(row=>[...row.querySelectorAll('input[type="checkbox"]')]).filter(input=>!input.disabled);master.checked=visible.length>0&&visible.every(input=>input.checked);master.indeterminate=visible.some(input=>input.checked)&&!master.checked}
function updateBulkCount(page){const first=$(`.${page}-select`),box=first?.closest('.table-component');syncTableHeaderCheckbox(box);const n=$$(`.${page}-select:checked:not(:disabled)`).length,el=$(`#${page}SelectedCount`);if(el)el.textContent=`已選 ${n} 筆`;updateToolbarSelection(box)}
function toggleVisibleChecks(master,cls){const table=master.closest('.table-component')?.querySelector('table');table?.querySelectorAll(`.${cls}`).forEach(x=>{if(!x.disabled&&!x.closest('tr')?.hidden)x.checked=master.checked});syncTableHeaderCheckbox(table?.closest('.table-component'));updateBulkCount(cls.replace('-select',''))}
function selectedIds(cls){return $$('.'+cls+':checked:not(:disabled)').map(x=>Number(x.value))}
async function bulkDelete(page,op,label){let ids=selectedIds(page+'-select');if(!ids.length){toast('請先勾選資料');return}if(page==='budget')return openDependencyDelete('budget',ids,op,label);if(page==='expense'){if(!await showExpenseActionConfirmation('刪除',ids))return}else if(await choiceDialog({title:`永久刪除 ${ids.length} 筆${label}？`,lines:['刪除前會自動備份。'],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:`刪除 ${ids.length} 筆`,value:'delete',className:'danger'}],focus:'cancel'})!=='delete')return;try{let r=await api({op,project_id:S.project,ids});if(r.confirmation_required){const lines=['以下科目會不夠用：',...r.overdraws.map(x=>`• ${x.source}／${x.owner}／${x.category}／${x.subject}：扣掉已核銷後會不夠 ${money(x.deficit)} 元`)];if(await choiceDialog({title:'刪除後科目餘額會不夠用',lines,buttons:[{label:'返回',value:'return',className:'ghost'},{label:'仍要刪除',value:'delete',className:'danger'}],focus:'return'})!=='delete')return;r=await api({op,project_id:S.project,ids,confirm_overdraw:true})}await load();toast('已刪除所選資料')}catch(e){toast(e.message)}}
function showExpenseActionConfirmation(action,ids){return new Promise(resolve=>{
 const selected=expenses().filter(x=>ids.includes(Number(x.id))),counts={done:0,pending:0,voided:0};
 selected.forEach(x=>{if(x.voided)counts.voided++;else if(x.status==='pending')counts.pending++;else counts.done++});
 const total=selected.reduce((n,x)=>n+Number(x.amount||0),0);
 const restores=action==='復原'?selected.filter(x=>x.voided):[],room=new Map(budgets().map(x=>[Number(x.id),Number(x.company_balance||0)])),negative=[];
 for(const x of restores){const submitted=String(x.submitted_date||''),voucher=String(x.voucher_date||''),confirmed=/^\d{4}-\d{2}-\d{2}$/.test(submitted)&&/^\d{4}-\d{2}-\d{2}$/.test(voucher)&&submitted<=localToday();if(!confirmed)continue;const id=Number(x.budget_item_id),after=(room.get(id)||0)-Number(x.amount||0);room.set(id,after);if(after<0)negative.push({subject:x.subject,owner:x.owner,after})}
 const impact=negative.length?`<p class="negative">其中 ${negative.length} 筆復原後扣掉已核銷會不夠用：${negative.map(x=>`${esc(x.owner)}／${esc(x.subject)} 不夠 ${money(-x.after)} 元`).join('、')}</p>`:'';
 modal(`確認${action}核銷`,`<p>選取 ${selected.length} 筆，合計 ${money(total)} 元。</p><p>已核銷 ${counts.done} 筆、待核銷 ${counts.pending} 筆、已作廢 ${counts.voided} 筆。</p>${impact}${action==='刪除'?'<p>確認後會永久刪除原紀錄，系統將自動保留唯讀刪除紀錄。</p>':''}<div class="modal-confirm-actions"><button type="button" class="ghost" id="expenseActionCancel">取消</button><button type="button" class="${action==='刪除'?'danger':'primary'}" id="expenseActionAccept">確認${action}</button></div>`,null,{hideSave:true,hideClose:true});
 let settled=false;const observer=new MutationObserver(()=>{if(!document.getElementById('expenseActionCancel')&&!settled){settled=true;observer.disconnect();resolve(false)}});
 observer.observe($('#modalRoot'),{childList:true,subtree:true});
 const finish=answer=>{if(settled)return;settled=true;observer.disconnect();closeModal(true);resolve(answer)};
 $('#expenseActionCancel').onclick=()=>finish(false);$('#expenseActionAccept').onclick=()=>finish(true);
 setTimeout(()=>$('#expenseActionCancel')?.focus(),0)
})}
async function expenseDeleteLogModal(){try{const result=await api({op:'expense_delete_log',project_id:S.project}),rows=result.rows.map(x=>`<tr><td>${esc(localDateTime(x.deleted_at))}</td><td>${esc(x.batch_description||'—')}</td><td>${esc(showDate(x.submitted_date))}</td><td>${esc(showDate(x.voucher_date))}</td><td>${esc(x.source)}／${esc(x.owner)}／${esc(x.category)}／${esc(x.subject)}</td><td class="num">${money(x.amount)}</td><td>${esc(x.payees.map(p=>`${p.name} ${money(p.amount)}`).join('；'))}</td><td>${esc(x.note)}</td><td>${x.voided?'作廢':'有效'}</td></tr>`).join('');modal('核銷刪除紀錄',`<p>依刪除時間由新到舊排列；僅供查核，不計入統計與報表。</p>${table(['刪除時間','批次說明','登錄日期','憑證日期','經費類別／單位／屬性／科目','金額','付款對象分配','備註','刪除前狀態'],rows||'<tr><td colspan="9" class="empty">尚無刪除紀錄</td></tr>')}`,null,{hideSave:true,wide:true})}catch(e){toast(e.message)}}
function dependencySection(title,headers,rows){if(!rows?.length)return'';return `<section class="dependency-section"><h3>${esc(title)}（${rows.length} 筆）</h3><div class="dependency-table-scroll"><table class="table dependency-table"><thead><tr>${headers.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(cell=>`<td>${cell}</td>`).join('')}</tr>`).join('')}</tbody></table></div></section>`}
function dependencyDetailsHtml(d){const budgets=d.budgets||[],expenses=d.expenses||[],transfers=d.transfers||[],rules=d.estimate_rules||[],recipients=d.recipients||[];let html='';
 html+=dependencySection('預算明細',['經費類別','單位','經費屬性','預算科目','流用後預算','已核銷','待核銷','可用餘額'],budgets.map(x=>{
  const split=budgetExpenseSplit(x,expenses);
  return[esc(x.source),esc(x.owner),esc(x.category),esc(x.subject),money(x.budget),money(split.confirmed),money(split.pending),money(x.available_balance??x.balance)]
 }));
 html+=dependencySection('核銷紀錄',['登錄日期','憑證日期','單位','預算科目','金額','狀態','批次說明','備註'],expenses.map(x=>[esc(showDate(x.submitted_date)),esc(showDate(x.voucher_date)),esc(x.owner),esc(x.subject),money(x.amount),esc(x.status_label),esc(x.batch_description||'—'),esc(x.note||'—')]));
 html+=dependencySection('經費流用',['流用日期','經費類別','流出單位／科目','流入單位／科目','金額','狀態','備註'],transfers.map(x=>[esc(showDate(x.date)),esc(x.source||'—'),esc(`${x.from_owner||'—'}／${x.from_subject||'—'}`),esc(`${x.to_owner||'—'}／${x.to_subject||'—'}`),x.amount==null?'—':money(x.amount),esc(x.status_label),esc(x.note||'—')]));
 html+=dependencySection('保費估算科目',['預算科目'],rules.map(x=>[esc(x.subject)]));
 html+=dependencySection('收件人設定',['身分','姓名','Email','所屬單位'],recipients.map(x=>[esc(x.role==='manager'?'主管':'單位收件人'),esc(x.name),esc(x.email),esc(x.unit_name||'—')]));
 if(d.cap_blockers?.length)html+=`<section class="dependency-section"><h3>經費上限檢查</h3><ul>${d.cap_blockers.map(x=>`<li>刪除後，${esc(x.label)}可用額度將短少 ${money(x.deficit)} 元</li>`).join('')}</ul></section>`;
 return html||'<p class="hint">沒有其他相關資料。</p>'}
function closeDependencyDetails(){const layer=$('#modalRoot .dependency-detail-backdrop');if(!layer)return;layer.remove();$('#modalRoot .modal-back:not(.dependency-detail-backdrop) .modal')?.removeAttribute('aria-hidden');$('#dependencyViewButton')?.focus()}
function openDependencyDetails(d){const root=$('#modalRoot'),trigger=$('#dependencyViewButton');if(!root||!trigger)return;trigger.focus();$('#modalRoot .modal-back:not(.dependency-detail-backdrop) .modal')?.setAttribute('aria-hidden','true');root.insertAdjacentHTML('beforeend',`<div class="modal-back dependency-detail-backdrop"><section class="modal wide dependency-detail-dialog" role="dialog" aria-modal="true" aria-labelledby="dependencyDetailTitle" tabindex="-1"><header class="modal-head"><div><h2 id="dependencyDetailTitle">相關資料明細</h2><p class="hint">${d.selected.map(x=>esc(x.label)).join('、')}</p></div><button type="button" class="modal-close" aria-label="關閉明細" onclick="closeDependencyDetails()">×</button></header><div class="dependency-detail-content">${dependencyDetailsHtml(d)}</div><div class="modal-actions"><button type="button" class="ghost" onclick="closeDependencyDetails()">關閉</button></div></section></div>`);const layer=$('#modalRoot .dependency-detail-backdrop');layer.addEventListener('click',e=>{if(e.target===layer)closeDependencyDetails()});layer.querySelector('button')?.focus()}
async function openDependencyDelete(entity,ids,op,label){try{const impact=await api({op:'deletion_impact',project_id:S.project,entity,ids}),c=impact.counts||{},selected=impact.selected||[],blocked=!impact.deletable;
 const selectedHtml=selected.map(x=>`<li>${esc(x.label)}</li>`).join(''),counts=[['預算明細',c.budgets],['核銷紀錄',c.expenses],['已流用紀錄',c.executed_transfers],['規劃中流用',c.planned_transfers],['保費估算設定',c.estimate_rules],['收件人設定',c.recipients]].filter(([,n])=>n).map(([name,n])=>`<li>${name}：${n} 筆</li>`).join('');
 const protectedText=blocked?`<div class="note warn"><b>已有帳務紀錄或額度受影響，不能刪除。</b><ul class="hint-list"><li>核銷及已流用紀錄會保留，避免帳務紀錄失去對應</li><li>可開啟明細檢視引用資料</li></ul>${c.expenses?`<div>核銷紀錄：${c.expenses} 筆（包含作廢紀錄）</div>`:''}${c.executed_transfers?`<div>已流用紀錄：${c.executed_transfers} 筆</div>`:''}${c.locked_plans?`<div>已鎖定規劃流用：${c.locked_plans} 筆（需先解鎖並處理）</div>`:''}${impact.cap_blockers?.length?`<div>刪除後經費上限會不足：${impact.cap_blockers.map(x=>`${esc(x.label)}短少 ${money(x.deficit)} 元`).join('；')}</div>`:''}</div>`:`<div class="note"><b>目前沒有核銷或已流用紀錄，可以刪除。</b><p>確認後會一併刪除下列未執行／設定資料：</p>${counts?`<ul>${counts}</ul>`:'<p>沒有其他相關資料。</p>'}</div>`;
 const body=`<div class="dependency-impact"><p>即將刪除以下${esc(label)}：</p><ul class="dependency-selected-list">${selectedHtml}</ul>${protectedText}<button type="button" class="secondary" id="dependencyViewButton">檢視相關資料</button></div>`;
 const payload=op.endsWith('bulk_delete')?{op,project_id:S.project,ids}:{op,id:ids[0]};
 modal(blocked?'無法刪除':'刪除前確認',body,blocked?null:async()=>{await api(payload);closeModal(true);await load();toast(`已刪除${label}${counts?'及其相關資料':''}`)},{wide:true,hideSave:blocked,saveText:'確認刪除',closeText:blocked?'':'取消'});
 $('#dependencyViewButton')?.addEventListener('click',()=>openDependencyDetails(impact));
 }catch(e){toast(e.message)}}
const OVERVIEW_TABS=[['chart','每月執行率'],['attention','需注意'],['source','依經費類別'],['owner','依單位'],['pending','待核銷']];
function overviewTab(){try{const v=localStorage.getItem('overviewTab');return OVERVIEW_TABS.some(([k])=>k===v)?v:'chart'}catch{return 'chart'}}
function setOverviewTab(tab){try{localStorage.setItem('overviewTab',tab)}catch{}render()}
function overviewTabKey(event,index){const keys=['ArrowLeft','ArrowRight','Home','End'];if(!keys.includes(event.key))return;event.preventDefault();const tabs=[...document.querySelectorAll('.overview-tab')];const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;setOverviewTab(tabs[next].dataset.tab);requestAnimationFrame(()=>document.querySelector(`.overview-tab[data-tab="${tabs[next].dataset.tab}"]`)?.focus())}
function viewOverview(){
 const all=expenses().filter(x=>!x.voided),b=budgets(),project=proj(),tab=overviewTab(),total=Number(project.total_budget||0),allocated=b.reduce((sum,x)=>sum+Number(x.budget||0),0);
 const confirmed=all.filter(x=>x.status==='confirmed').reduce((sum,x)=>sum+Number(x.amount||0),0),pendingTotal=all.filter(x=>x.status==='pending').reduce((sum,x)=>sum+Number(x.amount||0),0);
 const forecast=confirmed+pendingTotal,realRate=spendRatio(confirmed,total),forecastRate=spendRatio(forecast,total),unplanned=total-forecast;
 const split=predicate=>{const rows=all.filter(predicate),confirmedAmount=rows.filter(x=>x.status==='confirmed').reduce((sum,x)=>sum+Number(x.amount||0),0),pendingAmount=rows.filter(x=>x.status==='pending').reduce((sum,x)=>sum+Number(x.amount||0),0);return {confirmed:confirmedAmount,pending:pendingAmount,forecast:confirmedAmount+pendingAmount}};
 const dated=all.map(x=>x.submitted_date||'').filter(x=>/^\d{4}-\d{2}-\d{2}$/.test(x)).sort(),startMonth=(project.start_date||dated[0]||`${new Date().getFullYear()}-01-01`).slice(0,7),endMonth=(project.end_date||dated[dated.length-1]||`${new Date().getFullYear()}-12-31`).slice(0,7);
 const startParts=startMonth.split('-').map(Number),endParts=endMonth.split('-').map(Number),validPeriod=startParts[0]&&startParts[1]>=1&&startParts[1]<=12&&endParts[0]&&endParts[1]>=1&&endParts[1]<=12&&(startParts[0]<endParts[0]||(startParts[0]===endParts[0]&&startParts[1]<=endParts[1]));
 const first=validPeriod?startParts[0]*12+startParts[1]-1:new Date().getFullYear()*12,last=validPeriod?endParts[0]*12+endParts[1]-1:first+11,months=Array.from({length:Math.max(1,last-first+1)},(_,i)=>({year:Math.floor((first+i)/12),month:(first+i)%12+1,key:`${Math.floor((first+i)/12)}-${String((first+i)%12+1).padStart(2,'0')}`}));
 const monthlyReal=new Map(months.map(x=>[x.key,0])),monthlyPending=new Map(months.map(x=>[x.key,0])),currentMonth=localToday().slice(0,7),pendingMonth=currentMonth<months[0].key?months[0].key:currentMonth>months[months.length-1].key?months[months.length-1].key:currentMonth;for(const x of all){const key=(x.submitted_date||'').slice(0,7),amount=Number(x.amount||0);if(x.status==='confirmed'){if(monthlyReal.has(key))monthlyReal.set(key,monthlyReal.get(key)+amount)}else monthlyPending.set(pendingMonth,monthlyPending.get(pendingMonth)+amount)}
 const shown=currentMonth<months[0].key?0:Math.max(0,months.findIndex(x=>x.key>currentMonth)===-1?months.length:months.findIndex(x=>x.key>currentMonth));
 let realRun=0,pendingRun=0;const points=months.slice(0,shown).map((month,i)=>{
  realRun+=monthlyReal.get(month.key)||0;pendingRun+=monthlyPending.get(month.key)||0;
  const x=months.length===1?390:62+i*660/(months.length-1),point=value=>({x,y:220-(total>0?Math.min(100,value/total*100):0)*1.75,p:total>0?value/total*100:0,v:value});
  return {month,real:point(realRun),forecast:point(realRun+pendingRun)}
 });
 const makePath=kind=>points.map((item,i)=>`${i?'L':'M'} ${item[kind].x} ${item[kind].y}`).join(''),grid=[0,25,50,75,100].map(value=>`<line x1="54" y1="${220-value*1.75}" x2="744" y2="${220-value*1.75}" class="chart-grid"/><text x="46" y="${224-value*1.75}" text-anchor="end" class="chart-label">${value}%</text>`).join('');
 const xOf=i=>months.length===1?390:62+i*660/(months.length-1),pct=p=>months.length>12?`${Math.round(p)}%`:fmtRatio(p/100),valueClass=months.length>12?'chart-point-value small':'chart-point-value';
 const monthLabels=months.map((month,i)=>{const showLabel=months.length<=12||i===0||i===months.length-1||month.month===1,label=months.length<=12?`${month.month}月`:`${String(month.year).slice(-2)}/${String(month.month).padStart(2,'0')}`;return showLabel?`<text x="${xOf(i)}" y="247" text-anchor="middle" class="chart-label ${i>=shown?'chart-future':''}">${label}</text>`:''}).join('');
 // 每個點上方標數字；兩線重疊只標一次，分開時預估標在上方、真實標在下方，避免疊字。
 const dots=points.map(({month,real,forecast})=>{const tip=(kind,pt)=>`<title>${month.year}年${month.month}月${kind}執行率 ${fmtRatio(pt.p/100)}（${money(pt.v)} 元）</title>`,apart=Math.abs(forecast.v-real.v)>0.005;return `<circle cx="${real.x}" cy="${real.y}" r="4" class="chart-dot">${tip('真實',real)}</circle>${apart?`<circle cx="${forecast.x}" cy="${forecast.y}" r="4" class="chart-dot forecast-dot">${tip('預估',forecast)}</circle><text x="${forecast.x}" y="${forecast.y-9}" text-anchor="middle" class="${valueClass} forecast">${pct(forecast.p)}</text><text x="${real.x}" y="${Math.min(real.y+17,236)}" text-anchor="middle" class="${valueClass}">${pct(real.p)}</text>`:`<text x="${real.x}" y="${real.y-9}" text-anchor="middle" class="${valueClass}">${pct(real.p)}</text>`}`}).join('');
 const futureBox=shown>0&&shown<months.length?(()=>{const left=(xOf(shown-1)+xOf(shown))/2;return `<rect x="${left}" y="39" width="${744-left}" height="181" class="chart-future-box"/><text x="${(left+744)/2}" y="135" text-anchor="middle" class="chart-label">尚未到的月份</text><line x1="${xOf(shown-1)}" y1="39" x2="${xOf(shown-1)}" y2="220" class="chart-today"/><text x="${xOf(shown-1)}" y="34" text-anchor="middle" class="chart-label">今天</text>`})():'';
 const bySource=new Map();for(const item of b){if(!bySource.has(item.source))bySource.set(item.source,[]);bySource.get(item.source).push(item)}
 const sourceRow=(source,category,items,isTotal)=>{
  const budget=items.reduce((sum,item)=>sum+Number(item.budget||0),0);
  const spend=split(x=>x.source===source&&(isTotal||(x.category||'未分類')===category)),available=budget-spend.forecast;
  const realRate=spendRatio(spend.confirmed,budget),forecastRate=spendRatio(spend.forecast,budget);
  return `<tr class="${isTotal?'source-total':''}"><td>${isTotal?`<b>${esc(source)}</b>`:''}</td><td>${isTotal?'<b>類別小計</b>':`　${esc(category)}`}</td><td class="num">${money(budget)}</td><td class="num">${money(spend.confirmed)}</td><td class="num">${money(spend.pending)}</td><td class="num ${available<0?'negative':''}">${money(available)}</td>${rateCell(realRate)}${rateCell(forecastRate)}</tr>`
 };
 const sourceRows=[...bySource].map(([source,items])=>{const categories=new Map();for(const item of items){const category=item.category||'未分類';if(!categories.has(category))categories.set(category,[]);categories.get(category).push(item)}return sourceRow(source,'',items,true)+[...categories].map(([category,group])=>sourceRow(source,category,group,false)).join('')}).join('');
 const sourceAvailable=allocated-forecast,sourceRealRate=spendRatio(confirmed,allocated),sourceForecastRate=spendRatio(forecast,allocated);
 const sourceTotalRow=`<tr class="overview-grand-total"><td><b>總合計</b></td><td>全經費類別</td><td class="num">${money(allocated)}</td><td class="num">${money(confirmed)}</td><td class="num">${money(pendingTotal)}</td><td class="num ${sourceAvailable<0?'negative':''}">${money(sourceAvailable)}</td>${rateCell(sourceRealRate)}${rateCell(sourceForecastRate)}</tr>`;
 const owners=[...new Set(b.map(x=>x.owner))],ownerRows=owners.map(owner=>{
  const items=b.filter(x=>x.owner===owner),budget=items.reduce((sum,item)=>sum+Number(item.budget||0),0);
  const spend=split(x=>x.owner===owner),available=budget-spend.forecast;
  const realRate=spendRatio(spend.confirmed,budget),forecastRate=spendRatio(spend.forecast,budget);
  return `<tr><td>${esc(owner)}</td><td class="num">${money(budget)}</td><td class="num">${money(spend.confirmed)}</td><td class="num">${money(spend.pending)}</td><td class="num ${available<0?'negative':''}">${money(available)}</td>${rateCell(realRate)}${rateCell(forecastRate)}<td class="action-col"><button class="smallbtn" onclick="ownerJump('${encodeURIComponent(owner)}')">查看</button></td></tr>`
 }).join('');
 const batchById=new Map((S.data.batches||[]).map(x=>[x.id,x])),pendingItems=all.filter(x=>x.status==='pending').sort((p,q)=>String(p.submitted_date||'').localeCompare(String(q.submitted_date||''))),pendingSum=pendingItems.reduce((n,x)=>n+Number(x.amount||0),0),dateCell=v=>`<td class="center">${v?esc(showDate(v)):'<span class="muted">未填</span>'}</td>`,pendingRows=pendingItems.map(x=>`<tr><td>${esc(x.owner)}</td><td>${esc(batchById.get(x.batch_id)?.description||'—')}</td><td class="num">${money(x.amount)}</td>${dateCell(x.submitted_date)}${dateCell(x.voucher_date)}<td class="action-col"><button class="smallbtn" onclick="expenseModal(${x.id},${x.batch_id||''})">編輯</button></td></tr>`).join('')+(pendingItems.length?`<tr class="overview-grand-total"><td><b>合計</b></td><td></td><td class="num"><b>${money(pendingSum)}</b></td><td></td><td></td><td></td></tr>`:'');
 const attention=b.filter(x=>x.available_balance<0||x.company_balance<0)
  .sort((p,q)=>[p.owner,p.source,p.category,p.subject].join('|').localeCompare([q.owner,q.source,q.category,q.subject].join('|'),'zh-Hant'));
 const missing=transfers().filter(t=>t.status==='planned'&&t.from_budget_item_id&&t.amount>0&&
  !(t.to_owner&&t.to_category&&t.to_subject&&transferBudget(t.source,t.to_owner,t.to_category,t.to_subject)));
 const attentionCount=attention.length+missing.length;
 const attentionRow=(x,message,button)=>`<tr><td>${esc(x.owner)}</td><td>${esc(x.source)}</td><td>${esc(x.category)}</td><td>${esc(x.subject)}</td>
  ${availableCell(x.available_balance)}${availableCell(x.company_balance)}<td>${message}</td><td class="action-col">${button}</td></tr>`;
 const attentionRows=attention.map(x=>{
  const messages=[];
  if(x.available_balance<0)messages.push(`還要流入 ${money(-x.available_balance)}`);
  if(x.company_balance<0)messages.push('對帳餘額是負數：補錢的流用是否忘了改成「已流用」？');
  return attentionRow(x,messages.join('<br>'),`<button class="smallbtn" onclick="budgetItemJump(${Number(x.id)})">查看</button>`);
 }).join('')+missing.map(t=>{
  const x=b.find(item=>item.id===t.from_budget_item_id);
  if(!x)return '';
  return attentionRow(x,`規劃流用還沒填流入科目（${money(t.amount)} 元）`,`<button class="smallbtn" onclick="transferModal(${Number(t.id)})">查看流用</button>`);
 }).join('');
 const sourceHeaders=['經費類別','經費屬性','流用後預算','已核銷','待核銷','可用餘額','真實執行率','預估執行率'],ownerHeaders=['單位','流用後預算','已核銷','待核銷','可用餘額','真實執行率','預估執行率','操作'],align={'需要處理':'left','經費類別':'left','經費屬性':'left','單位':'left','流用後預算':'right','已核銷':'right','待核銷':'right','可用餘額':'right','真實執行率':'center','預估執行率':'center','操作':'center','預算科目':'left','對帳餘額':'right','批次說明':'left','金額':'right','登錄日期':'center','憑證日期':'center'};
 const emptyBudget=cols=>`<tr><td colspan="${cols}" class="empty">${emptyNextStep('還沒有預算明細，總覽暫時沒有數字。',[{label:'前往專案經費',action:'goToBudget()'}])}</td></tr>`;
 const period=`${months[0].year}/${String(months[0].month).padStart(2,'0')}–${months[months.length-1].year}/${String(months[months.length-1].month).padStart(2,'0')}`;
 const panels={
  source:()=>`<div class="panel-title"><div><h2>依經費類別與經費屬性</h2></div></div>${table(sourceHeaders,sourceRows?sourceRows+sourceTotalRow:emptyBudget(sourceHeaders.length),{key:'overview:source:all',noPage:true,sort:false,align})}`,
  owner:()=>`<div class="panel-title"><div><h2>依單位</h2></div></div>${table(ownerHeaders,ownerRows||emptyBudget(ownerHeaders.length),{key:'overview:owner:all',noPage:true,align})}`,
  chart:()=>`<div class="panel-title"><div><h2>每月執行率</h2></div><span>${period}</span></div><div class="overview-chart-legend"><span><i class="legend-real"></i>真實執行率</span><span><i class="legend-forecast"></i>預估執行率</span></div><div class="chart-wrap overview-chart"><svg viewBox="0 0 780 265" role="img" aria-label="專案期間每月真實與預估執行率折線圖">${grid}${futureBox}${points.length?`<path d="${makePath('forecast')}" class="chart-line chart-forecast"/><path d="${makePath('real')}" class="chart-line"/>`:''}${dots}${monthLabels}</svg></div>`,
  attention:()=>`<div class="panel-title"><div><h2>需要注意的科目</h2></div></div>${table(['單位','經費類別','經費屬性','預算科目','可用餘額','對帳餘額','需要處理','操作'],attentionRows||'<tr><td colspan="8" class="empty">目前沒有需要注意的項目</td></tr>',{key:'overview:attention',noPage:true,align})}`,
  pending:()=>`<div class="panel-title"><div><h2>待核銷</h2></div></div>${table(['單位','批次說明','金額','登錄日期','憑證日期','操作'],pendingRows||'<tr><td colspan="6" class="empty">目前沒有待核銷紀錄</td></tr>',{key:'overview:pending',noPage:true,sort:false,align})}`
 };
 return `${pageHead('專案總覽',`${esc(project.name)} · 執行與預估狀況`)}<div class="cards"><div class="card"><div class="label">專案經費總額</div><div class="value">${money(total)}</div></div>
 <div class="card"><div class="label">真實執行</div><div class="value">${money(confirmed)}</div><div class="sub">真實執行率（占專案總額）${fmtRatio(realRate)}</div></div>
 <div class="card green"><div class="label">預估執行</div><div class="value">${money(forecast)}</div><div class="sub">預估執行率（占專案總額）${fmtRatio(forecastRate)} · 含待核銷 ${money(pendingTotal)} 元</div></div>
 <div class="card ${unplanned<0?'warn':''}"><div class="label">專案總額剩餘</div><div class="value">${money(unplanned)}</div><div class="sub">專案經費總額扣掉已核銷和待核銷 · 需要注意的科目 ${attentionCount} 筆</div></div></div>
 <div class="workspace-tabs overview-tabs" role="tablist" aria-label="專案總覽內容">${OVERVIEW_TABS.map(([value,label],index)=>`<button type="button" role="tab" class="workspace-tab overview-tab ${tab===value?'active':''}" data-tab="${value}" aria-selected="${tab===value}" aria-controls="overviewPanel" tabindex="${tab===value?0:-1}" onclick="setOverviewTab('${value}')" onkeydown="overviewTabKey(event,${index})">${label}${value==='pending'?`（${pendingItems.length}）`:value==='attention'?`（${attentionCount}）`:''}</button>`).join('')}</div>
 <div class="panel overview-panel" id="overviewPanel" role="tabpanel">${panels[tab]()}</div>`
}
function setBudgetMode(mode){S.budgetMode=mode;render()}
function budgetTabKey(event,index){const keys=['ArrowLeft','ArrowRight','Home','End'];if(!keys.includes(event.key))return;event.preventDefault();const tabs=[...document.querySelectorAll('.budget-mode-tab')],next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;setBudgetMode(tabs[next].dataset.mode);requestAnimationFrame(()=>document.querySelector(`.budget-mode-tab[data-mode="${tabs[next].dataset.mode}"]`)?.focus())}
function availableCell(value){
 return `<td class="num ${value<0?'negative':''}">${money(value)}</td>`
}
function flowCell(value,planned,sign=''){
 const note=planned?`<br><small class="muted">含規劃 ${money(planned)}</small>`:'';
 return `<td class="num">${sign}${money(value)}${note}</td>`
}
function toggleBudgetSummary(index){const key=(S.budgetSummaryKeys||[])[index];if(key==null)return;const set=S.budgetExpanded||(S.budgetExpanded=new Set());set.has(key)?set.delete(key):set.add(key);render()}
// #195 篩選選單：預設選項只寫欄位名稱；上層改變後，不在新清單內的下層值回到預設。
function filterSelect(id,label,values,value,onchange='render()'){return `<select id="${id}" aria-label="篩選${label}" onchange="${onchange}"><option value="">${label}</option>${values.map(v=>`<option ${value===v?'selected':''}>${esc(v)}</option>`).join('')}</select>`}
function distinctSorted(values){return [...new Set(values.filter(Boolean))].sort((a,b)=>String(a).localeCompare(String(b),'zh-Hant'))}
function emptyNextStep(message,buttons=[]){return `<div>${esc(message)}</div>${buttons.length?`<div class="empty-next-actions">${buttons.map(({label,action})=>`<button type="button" class="secondary" onclick="${action}">${esc(label)}</button>`).join('')}</div>`:''}`}
function goToBudget(){S.page='budget';saveRoute();render()}
function goToBudgetImport(){S.importKind='budget';S.page='import';saveRoute();render()}
function budgetSummaryMarkup(all,{owner='',src='',cat='',sub='',q=''}={}){
 const queryTerms=q.split(/\s+/).filter(Boolean),groups=new Map(),matches=(x)=>x.project_id==S.project&&(!owner||x.owner===owner)&&(!src||x.source===src)&&(!cat||x.category===cat)&&(!sub||x.subject===sub)&&queryTerms.every(term=>`${x.subject||''} ${x.category||''} ${x.source||''}`.toLocaleLowerCase().includes(term));
 const fields=['initial','incoming','outgoing','planned_inbound','reserved_out','budget','company_balance','confirmed','pending'];
 const emptyAmounts=()=>Object.fromEntries(fields.map(field=>[field,0]));
 const addAmounts=(sum,row)=>{
  for(const field of fields)sum[field]+=Number(row[field]||0);
  return sum
 };
 const itemAmounts=item=>({...item,...budgetExpenseSplit(item)});
 for(const item of all.filter(matches)){
  const key=JSON.stringify([item.source,item.category||'未分類',item.subject]);
  const g=groups.get(key)||{source:item.source,category:item.category||'未分類',subject:item.subject,items:[],...emptyAmounts()};
  g.items.push(item);
  addAmounts(g,itemAmounts(item));
  groups.set(key,g);
 }
 const data=[...groups.values()].sort((a,b)=>a.source.localeCompare(b.source,'zh-Hant')||a.category.localeCompare(b.category,'zh-Hant')||a.subject.localeCompare(b.subject,'zh-Hant'));
  const fullHeaders=owner?['經費類別','經費屬性','預算科目','流用後預算','流入','流出','已核銷','待核銷','可用餘額','對帳餘額','預估執行率']:['經費類別','經費屬性','預算科目','初始預算','流入','流出','流用後預算','已核銷','待核銷','可用餘額','對帳餘額','預估執行率'];
  const displayIndices=fullHeaders.map((h,i)=>fullBudgetColumns()||!['初始預算','流入','流出','對帳餘額'].includes(h)?i:-1).filter(i=>i>=0),headers=displayIndices.map(i=>fullHeaders[i]);
 const numberCells=g=>{
  const spent=g.confirmed+g.pending;
  const amounts={'初始預算':g.initial,'流用後預算':g.budget,'已核銷':g.confirmed,'待核銷':g.pending,'可用餘額':g.budget-spent,'對帳餘額':g.company_balance};
  return headers.slice(3).map(label=>{
   if(label==='流入')return flowCell(g.incoming,g.planned_inbound);
   if(label==='流出')return flowCell(g.outgoing,g.reserved_out);
   if(label==='預估執行率')return rateCell(spendRatio(spent,g.budget));
   return availableCell(amounts[label]);
  }).join('');
 };
  const keys=[],expanded=S.budgetExpanded||new Set();S.budgetSummaryKeys=keys;
  const childRow=item=>`<tr class="budget-summary-child" data-edit-id="${item.id}"><td></td><td></td><td><button type="button" class="budget-child-owner" data-action="edit-budget" data-id="${item.id}" aria-label="編輯 ${esc(item.owner)}／${esc(item.subject)} 預算">${esc(item.owner)}</button></td>${numberCells(itemAmounts(item))}</tr>`;
  const dataRow=g=>{
   const index=keys.push([S.project,g.source,g.category,g.subject].join('\u0000'))-1,open=expanded.has(keys[index]);
   return `<tr class="budget-summary-row ${g.budget<g.confirmed+g.pending?'negative':''} ${open?'expanded':''}" data-expand="${index}"><td>${esc(g.source)}</td><td>${esc(g.category)}</td><td><button type="button" class="budget-expand" aria-expanded="${open}" aria-label="${open?'收合':'展開'} ${esc(g.subject)} 各單位明細">${open?'▾':'▸'}</button>${esc(g.subject)}</td>${numberCells(g)}</tr>${open?[...g.items].sort((a,b)=>String(a.owner).localeCompare(String(b.owner),'zh-Hant')).map(childRow).join(''):''}`
  };
  // #195 屬性小計、類別小計：上方各列加總，執行率用加總後的數字重算。#197 小計列不再可點。
 const sumGroups=list=>list.reduce(addAmounts,emptyAmounts());
  const subtotalRow=(kind,label,source,category,list)=>`<tr class="budget-summary-subtotal ${kind}"><td>${esc(source)}</td><td>${esc(category)}</td><td>${label}</td>${numberCells(sumGroups(list))}</tr>`;
  const rows=data.map((g,i)=>{
   const next=data[i+1],endCategory=!next||next.source!==g.source||next.category!==g.category,endSource=!next||next.source!==g.source;
   let html=dataRow(g);
   if(endCategory)html+=subtotalRow('category-subtotal','屬性小計',g.source,g.category,data.filter(x=>x.source===g.source&&x.category===g.category));
   if(endSource)html+=subtotalRow('source-subtotal','類別小計',g.source,'',data.filter(x=>x.source===g.source));
   return html
  }).join('');
 const totalRow=sumGroups(data);
 const totalLabel=src||cat||sub||q?'篩選合計':owner?'單位合計':'專案合計';
  const emptyBudget=!all.length?`<tr><td colspan="${headers.length}" class="empty">${emptyNextStep('還沒有預算明細。可以匯入預算檔，或逐筆新增。',[{label:'匯入預算',action:'goToBudgetImport()'},{label:'＋ 新增預算',action:'budgetModal()'}])}</td></tr>`:'';
  const tools=all.length?`<div class="budget-summary-tools"><span class="hint">點科目列展開各單位，點單位列可編輯。</span></div>`:'';
  const html=`${tools}${table(headers,emptyBudget||rows+`<tr class="budget-summary-total"><td></td><td></td><td><b>${totalLabel}</b></td>${numberCells(totalRow)}</tr>`,{key:`budget:summary:${owner||'project'}:${fullBudgetColumns()?'full':'compact'}:${src||'all'}:${cat||'all'}:${sub||'all'}:${q||'all'}`,caption:owner?'單位經費總表':'專案經費總表',noPage:true,sort:false,align:{經費類別:'left',經費屬性:'left',預算科目:'left'}})}`;
 return html
}
// 單位列點任何地方都開啟該筆預算編輯（單位名稱按鈕供鍵盤使用，點它由 data-action 處理）。
document.addEventListener('click',e=>{const child=e.target.closest?.('tr.budget-summary-child[data-edit-id]');if(!child||e.target.closest('a,button,input,select,textarea,.term-trigger'))return;budgetModal(Number(child.dataset.editId))});
document.addEventListener('click',e=>{const row=e.target.closest?.('tr.budget-summary-row[data-expand]');if(!row||e.target.closest('a,input,select,textarea,.term-trigger'))return;const button=e.target.closest('button');if(button&&!button.classList.contains('budget-expand'))return;toggleBudgetSummary(Number(row.dataset.expand))});
function viewBudget(){
 const preset=S.budgetFilterPreset||{};S.budgetFilterPreset=null;const pick=id=>String(preset[id]??($('#'+id)?.value||''));
 const q=pick('budgetSearch').toLowerCase(),queryTerms=q.split(/\s+/).filter(Boolean),owner=pick('ownerFilter'),src=pick('sourceFilter'),status=S.budgetStatus||'normal',mode=S.budgetMode||(S.budgetMode='summary');
 const all=budgets(),categoryOptions=distinctSorted(all.filter(x=>!src||x.source===src).map(x=>x.category)),cat=categoryOptions.includes(pick('categoryFilter'))?pick('categoryFilter'):'',subjectOptions=distinctSorted(all.filter(x=>(!src||x.source===src)&&(!cat||x.category===cat)).map(x=>x.subject)),sub=subjectOptions.includes(pick('subjectFilter'))?pick('subjectFilter'):'';
 const list=all.filter(x=>(!owner||x.owner===owner)&&(!src||x.source===src)&&(!cat||x.category===cat)&&(!sub||x.subject===sub)&&queryTerms.every(term=>`${x.subject} ${x.owner} ${x.category} ${x.source}`.toLowerCase().includes(term))&&(status==='all'||(status==='over'?x.available_balance<0:x.available_balance>=0)));
 const counts={normal:all.filter(x=>x.available_balance>=0).length,over:all.filter(x=>x.available_balance<0).length,all:all.length};
 const ordered=[...list].sort((a,b)=>[a.owner,a.source,a.category,a.subject].join('|').localeCompare([b.owner,b.source,b.category,b.subject].join('|'),'zh-Hant'));
  const full=fullBudgetColumns(),detailHeaders=full?
   ['選取','預算編號','經費類別','單位','經費屬性','預算科目','初始預算','流入','流出','流用後預算','已核銷','待核銷','可用餘額','對帳餘額','操作']:
   ['選取','單位／類別／屬性','預算科目','流用後預算','已核銷','待核銷','可用餘額','操作'];
  const rows=ordered.map(x=>{
   const split=budgetExpenseSplit(x);
   const selection=`<td><input class="budget-select" type="checkbox" value="${x.id}" onclick="event.stopPropagation();updateBulkCount('budget')"></td>`;
   const group=full?`<td>${esc(x.budget_code||'')}</td><td>${esc(x.source)}</td><td>${esc(x.owner)}</td><td>${esc(x.category)}</td>`:`<td>${esc(x.owner)}／${esc(x.source)}／${esc(x.category)}</td>`;
   const extra=full?`${availableCell(x.initial)}${flowCell(x.incoming,x.planned_inbound,'+')}${flowCell(x.outgoing,x.reserved_out,'−')}`:'';
   return `<tr class="${x.available_balance<0?'budget-over-row':''}">${selection}${group}<td>${esc(x.subject)}</td>${extra}
    ${availableCell(x.budget)}${availableCell(split.confirmed)}${availableCell(split.pending)}
    ${availableCell(x.available_balance)}${full?availableCell(x.company_balance):''}
    <td class="action-col"><button type="button" class="smallbtn" data-action="edit-budget" data-id="${x.id}">編輯</button></td></tr>`
  }).join('');
 const modeTabs=`<nav class="workspace-tabs budget-mode-tabs" role="tablist" aria-label="專案經費檢視模式">${[['summary','專案經費總表'],['detail','預算明細']].map(([key,label],index)=>`<button type="button" role="tab" class="workspace-tab budget-mode-tab ${mode===key?'active':''}" data-mode="${key}" aria-selected="${mode===key}" tabindex="${mode===key?0:-1}" onclick="setBudgetMode('${key}')" onkeydown="budgetTabKey(event,${index})">${label}</button>`).join('')}</nav>`;
  const statusTabs=mode==='detail'?`<div class="toolbar status-tabs">${[['normal','正常'],['over','超支'],['all','總覽']].map(([k,t])=>`<button class="status-tab ${status===k?'active':''}" onclick="S.budgetStatus='${k}';render()">${k==='over'&&counts.over?`⚠️${t}`:t} ${tabCount(counts[k])}</button>`).join('')}</div>`:'';
 const tools=mode==='detail'?bulkToolbar('budget','<button class="danger" onclick="bulkDelete(\'budget\',\'budget_bulk_delete\',\'預算明細\')">刪除</button>'):'';
  const content=mode==='summary'?budgetSummaryMarkup(all,{owner,src,cat,sub,q}):`${tools}${table(detailHeaders,rows||`<tr><td colspan="${detailHeaders.length}" class="empty">${!all.length?emptyNextStep('還沒有預算明細。可以匯入預算檔，或逐筆新增。',[{label:'匯入預算',action:'goToBudgetImport()'},{label:'＋ 新增預算',action:'budgetModal()'}]):'沒有符合的預算資料'}</td></tr>`,{key:`budget:detail:${full?'full':'compact'}`,selectAll:'budget-select',align:{'單位／類別／屬性':'left'}})}`;
  return `${pageHead('專案經費','編列各單位預算；按「＋ 新增預算」加科目。',`${budgetColumnToggle()}<button class="primary" onclick="budgetModal()">＋ 新增預算</button>`)}<div class="panel budget-table-panel">${budgetAllocationSummaryMarkup()}${modeTabs}<div class="list-filter-row">${statusTabs}<div class="toolbar list-filters">${filterSelect('sourceFilter','經費類別',sources,src)}${filterSelect('categoryFilter','經費屬性',categoryOptions,cat)}${filterSelect('subjectFilter','預算科目',subjectOptions,sub)}${filterSelect('ownerFilter','單位',[...new Set(all.map(x=>x.owner))],owner)}<input class="search" id="budgetSearch" placeholder="搜尋" value="${esc(q)}"><button type="button" class="ghost" onclick="clearListFilters('budget')">清除</button></div></div>${content}</div>`
}
function viewExpenses(){
 const all=expenses(),batches=(S.data.batches||[]).filter(x=>x.project_id==S.project),bmap=new Map(batches.map(x=>[x.id,x])),q=$('#expSearch')?.value?.toLowerCase()||'',owner=$('#expOwner')?.value||'',status=S.expenseStatus||'pending';
 const expSources=distinctSorted(all.map(x=>x.source)),expSrcPick=$('#expSource')?.value||'',src=expSources.includes(expSrcPick)?expSrcPick:'',expCategories=distinctSorted(all.filter(x=>!src||x.source===src).map(x=>x.category)),expCatPick=$('#expCategory')?.value||'',cat=expCategories.includes(expCatPick)?expCatPick:'',expSubjects=distinctSorted(all.filter(x=>(!src||x.source===src)&&(!cat||x.category===cat)).map(x=>x.subject)),expSubPick=$('#expSubject')?.value||'',subject=expSubjects.includes(expSubPick)?expSubPick:'',matchesDims=x=>(!src||x.source===src)&&(!cat||x.category===cat)&&(!subject||x.subject===subject)&&(!owner||x.owner===owner);
 const effective=x=>bmap.get(x.batch_id)?.submitted_date||'',searchText=x=>`${bmap.get(x.batch_id)?.description||''} ${effective(x)} ${x.voucher_date||''} ${x.owner} ${x.subject} ${x.amount} ${x.note||''}`.toLowerCase();
 const list=all.filter(x=>matchesDims(x)&&(!q||searchText(x).includes(q))&&(status==='all'||status==='batch'||(status==='voided'?!!x.voided:status==='pending'?x.status==='pending':!x.voided&&x.status==='confirmed')));
 const rows=list.map(x=>`<tr class="expense-row ${x.status==='pending'?'pending-expense-row':''}"><td><input class="expense-select" type="checkbox" value="${x.id}" data-batch="${x.batch_id||''}" data-voided="${x.voided?1:0}" onclick="event.stopPropagation();updateBulkCount('expense')"></td><td>${esc(showDate(effective(x)))}</td><td>${esc(showDate(x.voucher_date))}</td><td>${esc(x.owner)}</td><td>${esc(x.subject)}</td><td class="num">${money(x.amount)}</td><td>${x.batch_id?`<button type="button" class="linkbtn" data-action="view-expense-batch" data-id="${x.batch_id}" title="${esc(`${bmap.get(x.batch_id)?.description||'登錄日期 '+showDate(effective(x))}`)}">${esc(bmap.get(x.batch_id)?.description||'登錄日期 '+showDate(effective(x)))}</button>`:'—'}</td><td>${esc(x.note||'')}</td><td class="action-col"><button type="button" class="smallbtn" data-action="edit-expense" data-id="${x.id}" data-batch="${x.batch_id||''}">編輯</button></td></tr>`).join('');
 const counts={all:all.length,done:all.filter(x=>!x.voided&&x.status==='confirmed').length,pending:all.filter(x=>x.status==='pending').length,voided:all.filter(x=>x.voided).length,batch:batches.length};
 const visibleBatches=batches.filter(b=>{const items=all.filter(x=>x.batch_id==b.id);return (!(src||cat||subject||owner)||items.some(matchesDims))&&(!q||`${b.id} ${b.description||''}`.toLowerCase().includes(q))});
 const batchRows=visibleBatches.map(b=>{const items=all.filter(x=>x.batch_id==b.id),active=items.filter(x=>!x.voided),voided=items.length-active.length,amount=active.reduce((sum,x)=>sum+Number(x.amount||0),0),pending=active.filter(x=>x.status==='pending').length,label=b.description||`登錄日期 ${showDate(b.submitted_date)}`;return `<tr><td><input class="batch-select" type="checkbox" value="${b.id}" onclick="event.stopPropagation();updateBulkCount('batch')"></td><td><button type="button" class="linkbtn" onclick="expenseBatchPanel(${b.id})" title="${esc(label)}">${esc(label)}</button></td><td>${b.submitted_date?esc(showDate(b.submitted_date)):'未填'}</td><td>${active.length}${voided?`（作廢 ${voided}）`:''}</td><td class="num">${money(amount)}</td><td class="${pending?'warning-text':''}">${pending}</td><td class="action-col"><button type="button" class="smallbtn" onclick="batchModal(${b.id})">編輯</button></td></tr>`}).join('');
 const tabs=[['pending','待核銷'],['done','已核銷'],['voided','作廢'],['all','總覽'],['batch','批次']];
 const noExpense=all.length?'':budgets().length?emptyNextStep('還沒有核銷紀錄。',[{label:'＋ 新增核銷批次',action:'batchModal()'}]):emptyNextStep('要先有預算明細，才能記錄核銷。',[{label:'前往專案經費',action:'goToBudget()'}]);
 const batchEmpty=noExpense||'尚無核銷批次',detailEmpty=noExpense||'尚無核銷紀錄';
 return `${pageHead('核銷紀錄','登錄每筆支出；按「＋ 新增核銷批次」開始。',`<button class="secondary" onclick="expenseDeleteLogModal()">刪除紀錄</button><button class="primary" onclick="batchModal()">＋ 新增核銷批次</button>`)}<div class="panel"><div class="list-filter-row"><div class="toolbar status-tabs">${tabs.map(([k,t])=>`<button class="status-tab ${status===k?'active':''}" onclick="S.expenseStatus='${k}';render()">${k==='pending'&&counts.pending?`⚠️${t}`:t} ${tabCount(counts[k])}</button>`).join('')}</div><div class="toolbar list-filters">${filterSelect('expSource','經費類別',expSources,src)}${filterSelect('expCategory','經費屬性',expCategories,cat)}${filterSelect('expSubject','預算科目',expSubjects,subject)}${filterSelect('expOwner','單位',[...new Set(all.map(x=>x.owner))],owner)}<input class="search" id="expSearch" placeholder="搜尋" value="${esc(q)}"><button type="button" class="ghost" onclick="clearListFilters('expenses')">清除</button></div></div>${status==='batch'?`${bulkToolbar('batch','<button class="danger" onclick="deleteBatches(selectedIds(\'batch-select\'))">刪除</button>')}${table(['選取','批次','登錄日期','明細筆數','合計金額','待核銷筆數','操作'],batchRows||`<tr><td colspan="7" class="empty">${batchEmpty}</td></tr>`,{key:'expenses:batches',selectAll:'batch-select',align:{批次:'left',登錄日期:'center',明細筆數:'center',合計金額:'right',待核銷筆數:'center'}})}`:`${bulkToolbar('expense','<button class="danger" onclick="bulkDelete(\'expense\',\'expense_bulk_delete\',\'核銷項目\')">刪除</button><button class="secondary" onclick="bulkExpenseVoid(true)">作廢</button><button class="secondary" onclick="bulkExpenseVoid(false)">復原</button>')}${table(['選取','登錄日期','憑證日期','單位','預算科目','金額','批次說明','備註','操作'],rows||`<tr><td colspan="9" class="empty">${detailEmpty}</td></tr>`,{selectAll:'expense-select'})}`}</div>`
}
async function bulkExpenseVoid(voided){const ids=selectedIds('expense-select');if(!ids.length){toast('請先勾選核銷項目');return}if(!await showExpenseActionConfirmation(voided?'作廢':'復原',ids))return;try{await api({op:'expense_bulk_void',project_id:S.project,ids,voided});await load();toast(voided?'已批量作廢':'已復原作廢資料')}catch(e){toast(e.message)}}
function transferFilters(){const key=`transferFilters:${S.project}`,defaults={source:'',from_owner:'',to_owner:'',q:'',status:'all'};let saved={};try{saved=JSON.parse(localStorage.getItem(key)||'{}')}catch{}const row=$('#transferFilterRow');if(row&&row.dataset.project===String(S.project))return {source:$('#transferFilterSource').value,from_owner:$('#transferFilterFrom').value,to_owner:$('#transferFilterTo').value,q:$('#transferSearch').value,status:S.transferStatus||saved.status||'all'};return {...defaults,...saved}}
function searchTransfers(){const filters={source:$('#transferFilterSource')?.value||'',from_owner:$('#transferFilterFrom')?.value||'',to_owner:$('#transferFilterTo')?.value||'',q:$('#transferSearch')?.value||'',status:S.transferStatus||'all'};localStorage.setItem(`transferFilters:${S.project}`,JSON.stringify(filters));let pages={};try{pages=JSON.parse(localStorage.getItem('budgetTablePages')||'{}')}catch{}pages[`${S.project}:transfers:locked`]=1;localStorage.setItem('budgetTablePages',JSON.stringify(pages));render()}
function setTransferStatus(status){S.transferStatus=status;localStorage.setItem(`transferFilters:${S.project}`,JSON.stringify({...transferFilters(),status}));render()}
async function bulkTransferLock(lock){const ids=selectedIds('transfer-select');if(!ids.length){toast('請先勾選流用紀錄');return}if(!lock){const count=(S.data.transfers||[]).filter(x=>ids.includes(Number(x.id))&&x.locked).length;if(!count){toast('所選紀錄沒有已鎖定項目');return}if(await choiceDialog({title:`解鎖 ${count} 筆流用紀錄？`,lines:['解鎖後可編輯或刪除。'],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:`解鎖 ${count} 筆`,value:'unlock',className:'primary'}],focus:'cancel'})!=='unlock')return}try{const r=await api({op:lock?'transfer_bulk_lock':'transfer_bulk_unlock',project_id:S.project,ids});await load();toast(`${lock?'已鎖定':'已解鎖'} ${r.count} 筆流用紀錄`)}catch(e){toast(e.message)}}
function transferBlockedHtml(groups){
 return groups.map(group=>{
  const items=(group.ids||[]).map(id=>transfers().find(t=>Number(t.id)===Number(id))).filter(Boolean);
  const lines=items.map(t=>'<li>'+esc(showDate(t.date))+'　'+esc(t.from_subject||'流出科目未填')+' → '+esc(t.to_owner||'流入單位未填')+'　'+money(t.amount)+' 元</li>').join('');
  const advice=group.advice||((group.reason||'').includes('已鎖定')?'請先解除鎖定，再重新勾選。':'請修正資料或取消勾選相關流用。');
  return '<section><p>'+esc(group.reason)+'</p>'+(items.length?'<p>受影響的流用（'+items.length+' 筆）：</p><ul>'+lines+'</ul>':'')+'<p>怎麼做：'+esc(advice)+'</p></section>'
 }).join('')
}
async function bulkTransferExecute(confirmMissing=false){
 const ids=selectedIds('transfer-select');if(!ids.length){toast('請先勾選流用紀錄');return}
 const selected=ids.map(id=>transfers().find(t=>Number(t.id)===Number(id)));
 if(selected.every(t=>t&&t.status==='executed')){toast('勾選的資料都已是已流用，不需轉換');return}
 try{
  const r=await api({op:'transfer_bulk_execute',project_id:S.project,ids,confirm_missing_budget_items:confirmMissing});
  if(r.blocked?.length){modal('無法轉為已流用',transferBlockedHtml(r.blocked),()=>{},{hideSave:true});return}
  if(r.confirmation_required){
   const list=r.missing_budget_items.map(x=>'<li>'+esc(x.to_owner)+'／'+esc(x.source)+'／'+esc(x.to_category)+'／'+esc(x.to_subject)+'</li>').join('');
   const shortfalls=(r.shortfalls||[]).map(x=>'<li>'+esc(x.owner)+'／'+esc(x.subject)+'　'+money(x.amount)+' 元</li>').join('');
   modal('確認轉為已流用','<p>'+r.count+' 筆將納入正式報表、經費流用變更及 Email。</p>'+(r.skipped_count?'<p>另 '+r.skipped_count+' 筆原本就是已流用，不會變動。</p>':'')+(list?'<p>以下流入單位尚無相符預算明細，將建立 0 元明細：</p><ul>'+list+'</ul>':'')+(shortfalls?'<p>以下科目之後會不夠：</p><ul>'+shortfalls+'</ul>':'')+'<div class="modal-confirm-actions"><button type="button" class="ghost" onclick="closeModal(true)">取消</button><button type="button" class="primary" onclick="closeModal();bulkTransferExecute(true)">確認並轉換</button></div>',()=>{},{hideSave:true,hideClose:true});return
  }
  await load();toast('已將 '+r.count+' 筆規劃流用轉為已流用'+(r.skipped_count?'；另 '+r.skipped_count+' 筆原本就是已流用，未變動':''))
 }catch(e){toast(e.message)}
}
async function bulkTransferPlan(confirmOverdraw=false){
 const ids=selectedIds('transfer-select');if(!ids.length){toast('請先勾選流用紀錄');return}
 const selected=ids.map(id=>transfers().find(t=>Number(t.id)===Number(id)));
 if(selected.every(t=>t&&t.status==='planned')){toast('勾選的資料都已是規劃中，不需轉換');return}
 try{
  const r=await api({op:'transfer_bulk_plan',project_id:S.project,ids,confirm_overdraw:confirmOverdraw});
  if(r.blocked?.length){modal('無法轉為規劃中',transferBlockedHtml(r.blocked),()=>{},{hideSave:true});return}
  if(r.confirmation_required){
   const lines=r.overdraws.map(x=>'<li>'+esc(x.owner)+'／'+esc(x.category)+'／'+esc(x.subject)+'：扣掉已核銷後 '+money(x.before_balance)+' → '+money(x.after_balance)+' 元</li>').join('');
   modal('確認轉為規劃中','<p>轉換後以下科目扣掉已核銷後會不夠用：</p><ul>'+lines+'</ul>'+(r.skipped_count?'<p>另 '+r.skipped_count+' 筆原本就是規劃中，不會變動。</p>':'')+'<p>確認後才會儲存轉換。</p><div class="modal-confirm-actions"><button type="button" class="ghost" onclick="closeModal(true)">取消</button><button type="button" class="danger" onclick="closeModal(true);bulkTransferPlan(true)">仍要轉換</button></div>',null,{hideSave:true,hideClose:true});return
  }
  await load();toast('已將 '+r.count+' 筆轉為規劃中'+(r.skipped_count?'；另 '+r.skipped_count+' 筆原本就是規劃中，未變動':''))
 }catch(e){toast(e.message)}
}
function viewTransfers(){
 const filters=transferFilters(),q=filters.q.trim().toLocaleLowerCase(),all=transfers();
 const owners=[...new Set([...all.map(x=>x.from_owner),...all.map(x=>x.to_owner),...optList('owner')].filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-Hant'));
 const status=filters.status||'all',counts={all:all.length,unlocked:all.filter(x=>!x.locked).length,locked:all.filter(x=>!!x.locked).length,planned:all.filter(x=>x.status==='planned').length};
 const matchesStatus=x=>status==='all'||(status==='planned'?x.status==='planned':status==='locked'?!!x.locked:!x.locked);
 const list=all.filter(x=>matchesStatus(x)&&(!filters.source||x.source===filters.source)&&(!filters.from_owner||x.from_owner===filters.from_owner)&&(!filters.to_owner||x.to_owner===filters.to_owner)&&(!q||[x.source,x.from_owner,x.from_subject,x.to_owner,x.to_subject,x.note].some(v=>String(v||'').toLocaleLowerCase().includes(q))));
 const rows=list.map(x=>{
  const planned=x.status==='planned',rowClass=(x.locked?'transfer-locked-row ':'')+(planned?'transfer-planned-row':'');
  return '<tr class="'+rowClass.trim()+'"><td class="select-col"><input class="transfer-select" type="checkbox" value="'+x.id+'" onclick="event.stopPropagation();updateBulkCount(\'transfer\')" aria-label="選取流用紀錄"></td><td class="lock-col" aria-label="'+(x.locked?'已鎖定':'未鎖定')+'">'+(x.locked?'<span title="已鎖定" aria-hidden="true">🔒</span>':'')+'</td><td>'+(planned?'<strong class="transfer-planned-label">規劃中</strong> ':'')+esc(showDate(x.date))+'</td><td>'+esc(x.source||'—')+'</td><td>'+esc(x.from_owner||'—')+'／'+esc(x.from_subject||'—')+'</td><td>'+esc(x.to_owner||'—')+'／'+esc(x.to_subject||'—')+'</td><td class="num">'+(x.amount==null?'—':money(x.amount))+'</td><td>'+esc(x.note||'')+'</td><td class="action-col">'+(x.locked?'':'<button type="button" class="smallbtn" data-action="edit-transfer" data-id="'+x.id+'">編輯</button>')+'</td></tr>';
 }).join('');
 const tabs=[['all','總覽'],['unlocked','未鎖定'],['locked','已鎖定'],['planned','規劃中']].map(([key,label])=>{
  const warning=key==='planned'&&counts.planned?'<span class="transfer-tab-warning" aria-label="有規劃中資料">⚠️ </span>':'';
  return '<button class="workspace-tab '+(status===key?'active':'')+'" role="tab" aria-selected="'+(status===key)+'" onclick="setTransferStatus(\''+key+'\')">'+warning+label+' '+tabCount(counts[key])+'</button>';
 }).join('');
 const sourceOptions=sources.map(x=>'<option value="'+esc(x)+'" '+(filters.source===x?'selected':'')+'>'+esc(x)+'</option>').join('');
 const ownerOptions=owners.map(x=>'<option value="'+esc(x)+'">'+esc(x)+'</option>').join('');
 return pageHead('經費流用','把預算挪到另一個科目或單位；按「＋ 新增流用」開始。','<button type="button" class="secondary" onclick="openBudgetPanel()">檢視預算明細</button><button class="primary" onclick="transferModal()">＋ 新增流用</button>')+
 '<div class="panel transfer-list-panel"><div class="transfer-toolbar-line"><div class="toolbar status-tabs transfer-status-tabs" role="tablist" aria-label="流用紀錄狀態">'+tabs+'</div>'+
 '<div class="list-filters transfer-filters" id="transferFilterRow" data-project="'+S.project+'"><select id="transferFilterSource" aria-label="篩選經費類別" onchange="searchTransfers()"><option value="">經費類別</option>'+sourceOptions+'</select>'+
 '<select id="transferFilterFrom" aria-label="篩選流出單位" onchange="searchTransfers()"><option value="">流出單位</option>'+owners.map(x=>'<option value="'+esc(x)+'" '+(filters.from_owner===x?'selected':'')+'>'+esc(x)+'</option>').join('')+'</select>'+
 '<select id="transferFilterTo" aria-label="篩選流入單位" onchange="searchTransfers()"><option value="">流入單位</option>'+owners.map(x=>'<option value="'+esc(x)+'" '+(filters.to_owner===x?'selected':'')+'>'+esc(x)+'</option>').join('')+'</select>'+
 '<input class="search" id="transferSearch" placeholder="搜尋" value="'+esc(filters.q)+'"><button type="button" class="ghost" onclick="clearTransferFilters()">清除</button></div></div>'+
 bulkToolbar('transfer','<button class="primary" onclick="bulkTransferExecute()">轉為已流用</button><button class="secondary" onclick="bulkTransferPlan()">轉為規劃中</button><button class="danger" onclick="bulkDelete(\'transfer\',\'transfer_bulk_delete\',\'經費流用紀錄\')">刪除</button><button class="secondary" onclick="bulkTransferLock(false)">解鎖</button>')+
 table(['選取','🔒','流用日期','經費類別','流出單位／預算科目','流入單位／預算科目','流用金額','備註','操作'],rows||`<tr><td colspan="9" class="empty">${all.length?'沒有符合的流用紀錄':budgets().length?emptyNextStep('還沒有流用紀錄。',[{label:'新增流用',action:'transferModal()'}]):emptyNextStep('要先有預算明細，才能記錄流用。',[{label:'前往專案經費',action:'goToBudget()'}])}</td></tr>`,{selectAll:'transfer-select',key:'transfers:locked'})+'</div>';
}
function clearTransferFilters(){for(const id of ['transferFilterSource','transferFilterFrom','transferFilterTo','transferSearch']){const el=$(`#${id}`);if(el)el.value=''}localStorage.removeItem(`transferFilters:${S.project}`);searchTransfers()}
function estimatePremium(base,basis){return Number((BigInt(Math.max(0,Math.trunc(base)))*BigInt(basis)+5000n)/10000n)}
function setEstimateFilter(key,value){S.estimateFilters={...(S.estimateFilters||{}),[key]:value};render()}
async function exportEstimate(){const q=new URLSearchParams({project_id:S.project}),filters=S.estimateFilters||{};for(const key of ['source','category','owner'])if(filters[key])q.set(key,filters[key]);try{const response=await fetch(`/api/estimate-export?${q}`);if(!response.ok){const error=await response.json();throw Error(error.error||'估算匯出失敗')}const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');link.href=url;link.download=`${proj().code}_補充保費估算.xlsx`;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(e){toast(e.message)}}
function showEstimateDetails(encodedSource,encodedCategory){
 const source=decodeURIComponent(encodedSource),category=decodeURIComponent(encodedCategory);
 const group=(S.estimateGroups||[]).find(x=>x.source===source&&x.category===category);
 if(!group){toast('找不到估算明細，請重新整理');return}
 const detailRows=[],owners=[...new Set(group.details.map(x=>x.owner))];
 for(const owner of owners){
  const parts=group.details.filter(x=>x.owner===owner);
  for(const item of parts)detailRows.push(`<tr><td>${esc(owner)}</td><td>${esc(item.subject)}</td><td class="num">${money(item.available)}</td><td class="num">${money(item.base)}</td><td class="num">${money(item.premium)}</td></tr>`);
  detailRows.push(`<tr class="source-total"><td>${esc(owner)} 小計</td><td></td><td></td><td class="num">${money(parts.reduce((sum,x)=>sum+x.base,0))}</td><td class="num">${money(parts.reduce((sum,x)=>sum+x.premium,0))}</td></tr>`);
 }
 const details=table(['單位','預算科目','可用餘額','估算母數','逐筆保費'],detailRows.join(''),{key:'estimate:details',noPage:true,sort:false,align:{單位:'left',預算科目:'left',可用餘額:'right',估算母數:'right',逐筆保費:'right'}});
 modal(`${esc(source)}／${esc(category)} 估算明細`,`${details}<ul class="hint hint-list"><li>估算母數合計 ${money(group.base)} 元</li><li>逐筆保費合計 ${money(group.premium)} 元</li></ul>`,null,{hideSave:true,wide:true});
 setupTables();
}
function viewEstimate(){
 const rules=S.data.rules.filter(x=>x.project_id==S.project),ruleKeys=new Set(rules.map(r=>JSON.stringify([r.source,r.category,r.subject]))),b=budgets(),rate=Number(S.data.settings?.default_estimate_rate??2.11),basis=Math.round(rate*100),filters=S.estimateFilters||{};
 const eligible=b.filter(x=>ruleKeys.has(JSON.stringify([x.source,x.category,x.subject])));
 const sourceOptions=[...new Set(eligible.map(x=>x.source))].sort(),categoryOptions=[...new Set(eligible.map(x=>x.category))].sort(),ownerOptions=[...new Set(eligible.map(x=>x.owner))].sort();
 const filtered=eligible.filter(x=>(!filters.source||x.source===filters.source)&&(!filters.category||x.category===filters.category)&&(!filters.owner||x.owner===filters.owner));
 const groups=new Map();
 for(const item of filtered){
  const key=JSON.stringify([item.source,item.category]),group=groups.get(key)||{source:item.source,category:item.category,details:[]},available=Number(item.available_balance||0),base=Math.max(0,available);
  group.details.push({owner:item.owner,subject:item.subject,available,base,premium:estimatePremium(base,basis)});groups.set(key,group);
 }
 const sorted=[...groups.values()].sort((a,b)=>a.source.localeCompare(b.source,'zh-Hant')||a.category.localeCompare(b.category,'zh-Hant')),categoryTotals=new Map();let totalBase=0,totalPremium=0;
 const rows=sorted.map(group=>{
  group.details.sort((a,b)=>a.owner.localeCompare(b.owner,'zh-Hant')||a.subject.localeCompare(b.subject,'zh-Hant'));
  const base=group.details.reduce((sum,x)=>sum+x.base,0),premium=group.details.reduce((sum,x)=>sum+x.premium,0),direct=estimatePremium(base,basis),subtotal=categoryTotals.get(group.source)||{base:0,premium:0};
  group.base=base;group.premium=premium;subtotal.base+=base;subtotal.premium+=premium;categoryTotals.set(group.source,subtotal);totalBase+=base;totalPremium+=premium;
  const diff=premium-direct;
  return `<tr><td>${esc(group.source)}</td><td>${esc(group.category)}</td><td>${esc([...new Set(group.details.map(x=>x.subject))].sort().join('、'))}</td><td class="num">${money(base)}</td><td class="num">${money(premium)}</td><td class="num">${money(direct)}</td><td class="num">${diff?`${diff>0?'+':''}${money(diff)}`:'0'}</td><td><button type="button" class="smallbtn" onclick="showEstimateDetails('${encodeURIComponent(group.source).replaceAll("'",'%27')}','${encodeURIComponent(group.category).replaceAll("'",'%27')}')">檢視</button></td></tr>`;
 }).join('');
 S.estimateGroups=sorted;
 let subtotalRows='';for(const [source,subtotal] of categoryTotals){const direct=estimatePremium(subtotal.base,basis);subtotalRows+=`<tr class="source-total"><td>${esc(source)}</td><td>類別小計</td><td></td><td class="num">${money(subtotal.base)}</td><td class="num">${money(subtotal.premium)}</td><td class="num">${money(direct)}</td><td class="num">${money(subtotal.premium-direct)}</td><td></td></tr>`}
 const totalDirect=estimatePremium(totalBase,basis),filterSelect=(key,label,values)=>`<label>${label}<select onchange="setEstimateFilter('${key}',this.value)"><option value="">${label}</option>${values.map(v=>`<option value="${esc(v)}" ${filters[key]===v?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`;
 const totalRow=`<tr class="source-total"><td>總合計</td><td></td><td></td><td class="num">${money(totalBase)}</td><td class="num">${money(totalPremium)}</td><td class="num">${money(totalDirect)}</td><td class="num">${money(totalPremium-totalDirect)}</td><td></td></tr>`;
 const align={經費類別:'left',經費屬性:'left',納入科目:'left',估算母數:'right',逐筆加總保費:'right',整組直接算:'right',差額:'right',明細:'center'};
 return `${pageHead('補充保費估算','估算各筆補充保費；按「估算科目」開始。',`<button class="secondary" onclick="defaultRateModal()">共用倍率：${rate.toFixed(2)}%</button><button class="secondary" onclick="exportEstimate()">匯出 Excel</button><button class="primary" onclick="ruleBatchModal()">估算科目（${rules.length}）</button>`)}<div class="panel"><div class="toolbar estimate-filters">${filterSelect('source','經費類別',sourceOptions)}${filterSelect('category','經費屬性',categoryOptions)}${filterSelect('owner','單位',ownerOptions)}</div>${table(['經費類別','經費屬性','納入科目','估算母數','逐筆加總保費','整組直接算','差額','明細'],(rows||'<tr><td colspan="8" class="empty">目前範圍沒有納入的科目</td></tr>')+subtotalRows+totalRow,{key:'estimate:groups',noPage:true,sort:false,align})}</div>`;
}

async function deleteSelectedOptions(kind){const ids=selectedIds('option-'+kind+'-select');if(!ids.length){toast('請先勾選選項');return}return openDependencyDelete('option',ids,'reference_bulk_delete','選項資料')}

// 2026-12-12 使用者決定移除自訂顏色：只保留淺色與深色；舊設定為 custom 時回到淺色。
function setTheme(theme,persist=true){if(!['light','dark'].includes(theme))theme='light';document.documentElement.dataset.theme=theme;localStorage.setItem('budgetTheme',theme);const names={light:'淺色',dark:'深色'};$('#themeToggle').textContent=names[theme];if(persist)api({op:'theme_choice_save',theme}).catch(e=>toast(e.message))}

$('#themeToggle').onclick=null;
$$('[data-theme-choice]').forEach(b=>b.addEventListener('click',()=>{setTheme(b.dataset.themeChoice);$('#themeMenu').open=false}));
function setTopMenuOpen(open){$('.top-actions').classList.toggle('open',open);$('#topMenuToggle').setAttribute('aria-expanded',String(open));$('#topMenuToggle').setAttribute('aria-label',open?'關閉頂端選單':'開啟頂端選單')}
$('#topMenuToggle').onclick=()=>setTopMenuOpen(!$('.top-actions').classList.contains('open'));
$$('.top-actions button').forEach(b=>b.addEventListener('click',e=>{if(b.id!=='themeToggle'&&b.id!=='uploadThemeBackground'&&b.id!=='clearThemeBackground')setTopMenuOpen(false)}));
const themeBgFile=document.createElement('input');themeBgFile.type='file';themeBgFile.accept='.jpg,.jpeg,.png,.webp';themeBgFile.hidden=true;document.body.appendChild(themeBgFile);
$('#uploadThemeBackground').onclick=()=>themeBgFile.click();

$('#clearThemeBackground').onclick=async()=>{try{await api({op:'theme_background_save',data:''});applyThemeBackground('');if(S.data)S.data.theme_background='';$('#themeMenu').open=false;toast('已移除主題背景')}catch(e){toast(e.message)}};
themeBgFile.onchange=async()=>{const file=themeBgFile.files?.[0];if(!file)return;try{if(!['image/jpeg','image/png','image/webp'].includes(file.type))throw Error('圖片格式不支援，請使用 JPG、PNG 或 WebP。');if(file.size>15*1024*1024)throw Error('圖片檔案需小於 15 MB。');if(!window.createImageBitmap)throw Error('此瀏覽器無法讀取圖片，請改用 JPG、PNG 或 WebP。');const bitmap=await createImageBitmap(file);if(!bitmap.width||!bitmap.height){bitmap.close();throw Error('圖片內容無法解碼，請另存為 JPG、PNG 或 WebP 後再試。')}const scale=Math.min(1,1800/Math.max(bitmap.width,bitmap.height)),canvas=document.createElement('canvas');canvas.width=Math.round(bitmap.width*scale);canvas.height=Math.round(bitmap.height*scale);const ctx=canvas.getContext('2d');if(!ctx){bitmap.close();throw Error('無法處理此圖片。')}ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();const blob=await new Promise((resolve,reject)=>canvas.toBlob(x=>x?resolve(x):reject(Error('圖片轉換失敗。')),'image/jpeg',.76));const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(Error('讀取轉換後圖片失敗。'));reader.readAsDataURL(blob)});await api({op:'theme_background_save',data});applyThemeBackground(data);if(S.data)S.data.theme_background=data;$('#themeMenu').open=false;toast('主題背景已儲存')}catch(e){toast(e.message||'圖片無法解碼，請改用 JPG、PNG 或 WebP。')}finally{themeBgFile.value=''}};

//主題選單點擊後消失
const themeMenu = document.querySelector('#themeMenu');document.addEventListener('click', event => {if (!themeMenu?.open) return;const clickedOption = event.target.closest?.('.theme-options button');if (!themeMenu.contains(event.target) || clickedOption) {themeMenu.open = false;}});

// 每次由啟動程式開啟時回到首頁；同一執行期間重新整理則保留目前頁面。
let routeInitialized=false;
async function load(){if(routeInitialized){await originalLoad();sources=S.data.options?.[String(S.project)]?.source||[];drawProjectPicker();render();return}let saved={};try{saved=JSON.parse(localStorage.getItem('budgetRoute')||'{}')}catch{}const startupToken=new URLSearchParams(location.search).get('startup'),navigation=performance.getEntriesByType('navigation')[0],wasReload=navigation?.type==='reload';await originalLoad();const previousServer=sessionStorage.getItem('budgetServerSession'),newExecution=previousServer!==S.data?.server_session,newStartup=Boolean(startupToken)||!wasReload;sessionStorage.setItem('budgetServerSession',S.data?.server_session||'');if(startupToken)history.replaceState(null,'',location.pathname);routeInitialized=true;S.importKind=['budget','expense','transfer'].includes(saved.importKind)?saved.importKind:'budget';if(newExecution||newStartup){S.page='home';S.project=null}else if(saved.page){S.page=saved.page;S.project=saved.page==='home'?null:(Number(saved.project)||null)}if(S.page==='import-expenses'){S.page='import';S.importKind='expense'}else if(S.page==='import-transfers'){S.page='import';S.importKind='transfer'}if(saved.budgetStatus)S.budgetStatus=saved.budgetStatus;if(saved.expenseStatus)S.expenseStatus=saved.expenseStatus;if(S.project&&!S.data.projects.some(p=>p.id==S.project)){S.project=null;S.page='home'}sources=S.data.options?.[String(S.project)]?.source||[];drawProjectPicker();render()}
function saveRoute(){storageSet('budgetRoute',JSON.stringify({page:S.page,project:S.project,importKind:S.importKind||'budget',budgetStatus:S.budgetStatus||'normal',expenseStatus:S.expenseStatus||'pending'}));}
$('#projectPick').addEventListener('change',saveRoute);

// Budget mark customization: image or a small curated Emoji picker.
function applyBrandmark(){const el=$('.brandmark'),mark=S.data?.brandmark||{type:'emoji',value:'經'};if(!el)return;el.innerHTML=mark.type==='image'?`<img src="${esc(mark.value)}" alt="自訂品牌標記">`:esc(mark.value||'經');el.setAttribute('role','button');el.setAttribute('tabindex','0');el.setAttribute('aria-label','自訂品牌標記');el.onclick=brandmarkModal;el.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();brandmarkModal()}};}

async function saveBrandmark(data){try{await api({op:'brandmark_save',data});S.data.brandmark=data;applyBrandmark();closeModal(true);toast('品牌標記已更新')}catch(e){toast(e.message)}}
function budgetAllocationSummaryMarkup(){const p=proj();if(!p)return '';const total=Number(p.total_budget||0),allocated=budgets().reduce((s,x)=>s+Number(x.initial||0),0),remaining=total-allocated;return `<div class="allocation-summary"><div><span>專案總額</span><b>${money(total)} 元</b></div><div><span>已編列</span><b>${money(allocated)} 元</b></div><div class="${remaining<0?'negative':'unallocated'}"><span>尚未編列</span><b>${money(remaining)} 元</b></div></div>`;}
function brandmarkModal(){const emojis=['💰','📊','📁','🏛️','🎓','🌱','📚','🧾','💼','⭐','❤️','🏠'];modal('自訂品牌標記',`<div class="brandmark-editor"><p>選擇 Emoji，或上傳圖片作為左上角品牌標記。</p><div class="brandmark-emoji-grid">${emojis.map(x=>`<button type="button" class="brandmark-emoji" onclick="saveBrandmark({type:'emoji',value:'${x}'})">${x}</button>`).join('')}</div><div class="field brandmark-upload-field"><label for="brandmarkFile">上傳圖片（選填）</label><input id="brandmarkFile" type="file" accept="image/png,image/jpeg,image/webp,image/gif"></div><button type="button" class="secondary brandmark-reset-button" onclick="saveBrandmark({type:'emoji',value:'經'})">還原預設標記</button><p class="hint">圖片會縮放後儲存在本機系統，備份資料庫即可攜帶到其他電腦。</p></div>`,async()=>{},{hideSave:true});$('#brandmarkFile').onchange=async e=>{const file=e.target.files?.[0];if(!file)return;if(file.size>5*1024*1024){toast('圖片需小於 5 MB');return}try{const bitmap=await createImageBitmap(file),canvas=document.createElement('canvas'),scale=Math.min(1,256/Math.max(bitmap.width,bitmap.height));canvas.width=Math.max(1,Math.round(bitmap.width*scale));canvas.height=Math.max(1,Math.round(bitmap.height*scale));canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();const blob=await new Promise((resolve,reject)=>canvas.toBlob(b=>b?resolve(b):reject(Error('圖片轉換失敗')),'image/png'));const data=await new Promise((resolve,reject)=>{const rd=new FileReader();rd.onload=()=>resolve(rd.result);rd.onerror=()=>reject(Error('讀取圖片失敗'));rd.readAsDataURL(blob)});await saveBrandmark({type:'image',value:data})}catch(err){toast(err.message||'圖片無法讀取')}}}


function validateBudgetImportRows(rows){const replace=S.importWizard?.mode==='replace',existing=new Set(budgets().map(x=>JSON.stringify([x.source,x.owner,x.subject,x.category]))),already=replace?0:budgets().reduce((s,x)=>s+Number(x.initial||0),0),incoming=rows.reduce((s,x)=>s+(replace||!existing.has(JSON.stringify([x.source,x.owner,x.subject,x.category]))?Number(x.initial||0):0),0),sum=already+incoming,cap=Number(proj()?.total_budget||0);return sum>cap?[`匯入後預算明細合計 ${money(sum)} 元，超過專案總額 ${money(cap)} 元`]:[]};
// 審查修正（2026-12-12）：額度一律以後端預覽（/api/preview-expenses）與匯入時的帳務檢查為準；前端只檢查欄位與付款分配，
// 不再自行重算額度（舊算法把待核銷也套用規劃流出限制、單位上限沒算跨單位規劃流入，會誤擋合法匯入）。
function validateExpenseImportRows(rows){
 const errors=[],items=budgets();
 for(const [i,r] of rows.entries()){
  const amount=Number(r.amount||0),label=r._file&&r._row_number?`${r._file} 第 ${r._row_number} 列`:`第 ${i+1} 列`;
  if(!sources.includes(r.source)||!r.owner||!r.subject||!r.category)errors.push(`${label}經費類別、單位、經費屬性或預算科目無效`);
  const item=items.find(x=>x.source===r.source&&x.owner===r.owner&&x.subject===r.subject&&x.category===r.category);
  if(!item&&!r.missing_budget_item)errors.push(`${label}：找不到經費類別「${r.source}」、單位「${r.owner}」、預算科目「${r.subject}」、經費屬性「${r.category}」完全相符的預算明細`);
  if(r.payees?.length&&r.payees.reduce((s,x)=>s+Number(x.amount||0),0)!==amount)errors.push(`${label}付款分配合計與核銷金額不符`);
 }
 return [...new Set(errors)]
};

function render(){closeTermHelp();tableToolbarAbort.abort();tableToolbarAbort=new AbortController();if(S.data){const views={home:viewHome,overview:viewOverview,budget:viewBudget,expenses:viewExpenses,transfers:viewTransfers,estimate:viewEstimate,application:viewApplication,import:viewImport,'import-expenses':viewImportExpenses,'import-transfers':viewImportTransfers,email:viewEmail,export:viewExport,options:viewOptions};tableToolbarAbort.abort();tableToolbarAbort=new AbortController();$('#content').innerHTML=S.page==='home'?viewHome():!proj()?noProject():(views[S.page]||viewOverview)();updateTableWorkspaceMode();linkFieldLabels($('#content'));$$('.nav').forEach(b=>{const active=b.dataset.page===S.page;b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')});$('#content').querySelectorAll('input,select,textarea').forEach(x=>x.setAttribute('autocomplete','off'));setupTables();attachTermHelp($('#content'));updateStickyOffsets();syncFloatingHeader()}applyThemeBackground(S.data?.theme_background||'');renderAutoBackupStatus();saveRoute();applyBrandmark();const isHome=S.page==='home';$('.project-select').hidden=isHome;$('#editProject').hidden=isHome||!proj();$$('.nav').forEach(b=>b.hidden=isHome&&b.dataset.page!=='home');$$('.sidebar .nav-label').forEach(label=>label.hidden=isHome);updateStickyOffsets();syncFloatingHeader()}
$('#content').addEventListener('click',e=>{const button=e.target.closest('[data-action]');if(!button)return;const id=Number(button.dataset.id);if(button.dataset.action==='edit-budget')budgetModal(id);else if(button.dataset.action==='edit-expense')expenseModal(id,Number(button.dataset.batch)||'');else if(button.dataset.action==='edit-transfer')transferModal(id);else if(button.dataset.action==='view-expense-batch')expenseBatchPanel(id);else if(button.dataset.action==='export-flow-changes')exportFlowChanges()})

function projectModal(id){const p=id?S.data.projects.find(x=>x.id==id):{};modal(id?'編輯專案':'新增專案',`<form id="projectForm" class="formgrid">${hidden('id',p.id||'')}${field('專案名稱','name',p.name||'',true)}${field('專案編號','code',p.code||'',true,'text','建議使用朝陽科大專案管理系統之專案編號')}${field('執行單位','unit',p.unit||'')}${field('執行起日','start_date',p.start_date||'',true,'date')}${field('執行迄日','end_date',p.end_date||'',true,'date')}${field('聯絡人','contact',p.contact||'')}${field('電話','phone',p.phone||'')}${field('Email','email',p.email||'')}${field('專案經費總額','total_budget',p.total_budget??0,true,'number')}${id?`<div class="field full"><button type="button" class="danger" onclick="deleteProject(${id})">刪除</button></div>`:''}</form>`,async()=>{await api({op:'project_save',data:formData('#projectForm')});closeModal();await load();toast('專案已儲存')})};

$('#projectPick').addEventListener('change',()=>queueMicrotask(()=>{S.flowReport=null;S.importPreview=null;S.expenseImportPreview=null;S.transferImportPreview=null;S.transferImportReview=null;render()}));

function setOptionWorkspaceTab(kind){
 const valid=['owner','source','category','subject','codes'];if(!valid.includes(kind))return;S.optionTab=kind;render();$('#option-tab-'+kind)?.focus({preventScroll:true})
}
function viewOptions(){
 const kinds=[['owner','單位','經費所屬負責單位或人員'],['source','經費類別','補助款、自籌款等經費來源'],['category','經費屬性','人事費、業務費、資本門等分類'],['subject','預算科目','']],active=S.optionTab||'owner',[kind,label,desc]=kinds.find(item=>item[0]===active)||kinds[0];
 let html=pageHead('選項資料','管理下拉選單選項；按「＋ 新增多筆選項」開始。',`<button class="primary" onclick="optionBatchModal()">＋ 新增多筆選項</button>`);
 html+='<section class="panel tab-workspace option-workspace"><nav class="workspace-tabs option-workspace-tabs" role="tablist" aria-label="選項資料類別">';
 const codeTab=active==='codes',combos=budgetCombos();
 html+=kinds.map(([tabKey,tabLabel])=>`<button type="button" class="workspace-tab option-tab" role="tab" aria-selected="${!codeTab&&tabKey===kind}" tabindex="${!codeTab&&tabKey===kind?0:-1}" id="option-tab-${tabKey}" aria-controls="option-active-panel" data-option-tab="${tabKey}" onclick="setOptionWorkspaceTab('${tabKey}')">${tabLabel} ${tabCount(optList(tabKey).length)}</button>`).join('');
 html+=`<button type="button" class="workspace-tab option-tab" role="tab" aria-selected="${codeTab}" tabindex="${codeTab?0:-1}" id="option-tab-codes" aria-controls="option-active-panel" data-option-tab="codes" onclick="setOptionWorkspaceTab('codes')">科目編號 ${tabCount(combos.length)}</button>`;
 html+='</nav>';
 if(codeTab){
  // #205: rows follow the budget items; no select or delete, only the shared code can be edited.
  const codeRows=combos.map(g=>`<tr><td>${g.code?esc(g.code):'<span class="muted">尚未設定</span>'}</td><td>${esc(g.source)}</td><td>${esc(g.category)}</td><td>${esc(g.subject)}</td><td class="num">${g.units.size}</td><td><button type="button" class="smallbtn" onclick="editBudgetCode('${encodeURIComponent(g.key).replace(/'/g,'%27')}')">編輯</button></td></tr>`).join('');
  const codeHeaders=['預算編號','經費類別','經費屬性','預算科目','使用單位數','操作'];
  html+=`<div class="workspace-panel-body option-tab-panel" id="option-active-panel" role="tabpanel" aria-labelledby="option-tab-codes"><p class="hint option-section-note">每個「經費類別＋經費屬性＋預算科目」一個編號，各單位共用。清單依預算明細自動產生。</p>${table(codeHeaders,codeRows||'<tr><td colspan="6" class="empty">尚無預算明細</td></tr>',{key:`options:codes:${codeHeaders.join('|')}`,align:{使用單位數:'center'}})}</div></section>`;
  return html;
 }
 const vals=optList(kind),rows=vals.map(v=>{const ref=(S.data.optionRows||[]).find(x=>x.project_id==S.project&&x.kind===kind&&x.value===v);return `<tr><td><input class="option-${kind}-select option-select" type="checkbox" value="${ref?.id||''}" ${ref?'':'disabled'} onchange="updateBulkCount('option-${kind}')" aria-label="選取 ${esc(v)}"></td><td>${esc(v)}</td><td>${ref?`<button type="button" class="smallbtn" onclick="event.stopPropagation();optionModal(${ref.id})">編輯</button>`:`<span class="muted">由既有資料帶入</span>`}</td></tr>`}).join('');
 const headers=['選取',label,'操作'];
 html+=`<div class="workspace-panel-body option-tab-panel" id="option-active-panel" role="tabpanel" aria-labelledby="option-tab-${kind}"><p class="hint option-section-note">${esc(desc||`${vals.length} 個選項`)}</p>${bulkToolbar('option-'+kind,`<button type="button" class="danger" onclick="deleteSelectedOptions('${kind}')">刪除</button>`)}${table(headers,rows||'<tr><td colspan="3" class="empty">尚無選項</td></tr>',{key:`options:${kind}:${headers.join('|')}`,selectAll:`option-${kind}-select`})}</div></section>`;
 return html
}
function optionBatchModal(){const kindNames={owner:'單位',subject:'預算科目',category:'經費屬性',source:'經費類別'};modal('新增選項資料',`<form id="optionBatchForm"><input type="hidden" name="project_id" value="${S.project}"><div class="field"><label>資料類型 <span class="field-mark required">必填</span></label>${choiceControl('kind','',Object.keys(kindNames),'資料類型',true,'choice_kind',kindNames)}</div><ul class="hint hint-list"><li>每筆選項名稱均為必填</li><li>一次新增的多筆需屬於同一類型</li></ul><div id="optionRows"><div class="option-row-wrap"><label>選項名稱 <span class="field-mark required">必填</span><input name="option_value" required></label></div></div><button type="button" class="secondary" onclick="addOptionRow()">＋ 新增一筆</button></form>`,async()=>{const f=formData('#optionBatchForm'),values=$$('#optionRows [name=option_value]').map(x=>x.value),result=await api({op:'reference_save_many',project_id:S.project,kind:f.kind,values});closeModal();await load();render();toast(`已新增 ${result.count} 筆選項`)})}
function optionModal(id,kind,value){if(!id&&!kind){oldOptionModal(id,kind,value);return}const item=id?(S.data.optionRows||[]).find(x=>x.id===id):null,k=item?.kind||kind||'owner',val=item?.value||(value?decodeURIComponent(value):''),names={owner:'單位',subject:'預算科目',category:'經費屬性',source:'經費類別'};modal(id?'編輯選項':'新增選項',`<form id="optionForm" class="formgrid"><input type="hidden" name="id" value="${id||''}"><input type="hidden" name="project_id" value="${S.project}"><input type="hidden" name="kind" value="${k}"><div class="field"><label>資料類型</label><div>${names[k]}</div></div><div class="field"><label>選項名稱 <span class="field-mark required">必填</span></label><input name="value" required value="${esc(val)}"></div></form><p class="hint">更名會同步更新已使用該選項的資料。</p>`,async()=>{await api({op:'reference_save',data:formData('#optionForm')});if(id){closeModal();await load();toast('選項已儲存');return}await load();const f=$('#optionForm');f.elements.value.value='';modalDirty=false;f.elements.value.focus();toast('已儲存，可繼續新增');return false})}



// Number dependent choices in the reimbursement form so the sequence is visible.



function emailUnits(){return (S.data.optionRows||[]).filter(x=>x.project_id==S.project&&x.kind==='owner')}
function emailScopeLabel(r){return r.unit_name||'尚未設定所屬單位'}

async function saveEmailSmtp(){try{const data=formData('#emailSmtpForm');await api({op:'email_smtp_save',data});$('#emailSmtpForm [name=password]').value='';await load();render();toast('寄件設定已安全儲存')}catch(e){toast(e.message)}}
async function testEmailSmtp(){const to=$('#emailTestTo').value.trim();if(!validClientEmail(to)){toast('請輸入有效的測試收件 Email');return}try{const data=formData('#emailSmtpForm');await api({op:'email_smtp_save',data});$('#emailSmtpForm [name=password]').value='';const r=await fetch('/api/email/smtp-test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({to})}),v=await r.json();if(!r.ok)throw Error(v.error||'測試信寄送失敗');await load();render();toast(`測試信已寄給 ${to}`)}catch(e){toast(e.message)}}
function validClientEmail(v){return /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(String(v||''))}

// Per-send recipient choice and email form fixes.
function emailRecipientModal(id){
 const r=id?(S.data.email_recipients||[]).find(x=>x.id==id):null,units=emailUnits(),role=r?.role||'',unitId=r?.unit_id?String(r.unit_id):'';
 const names={unit:'單位收件人',manager:'主管'};const unitLabels=Object.fromEntries(units.map(x=>[String(x.id),x.value]));
 let body='<form id="emailRecipientForm" class="formgrid">'+hidden('id',r?.id||'')+hidden('project_id',S.project);
 body+='<div class="field"><label>收件人類型 '+marker(true)+'</label>'+emailChoiceControl('role',role,['unit','manager'],'收件人類型',names,true,'emailRecipientRole')+'</div>';
 body+='<div class="field"><label>姓名／稱呼 '+marker(true)+'</label><input name="name" required value="'+esc(r?.name||'')+'"></div>';
 body+='<div class="field"><label>Email '+marker(true)+'</label><input name="email" type="email" required value="'+esc(r?.email||'')+'"></div>';
 body+='<div class="field"><label>所屬單位 '+marker(true)+'</label>'+emailChoiceControl('unit_id',unitId,units.map(x=>String(x.id)),'所屬單位',unitLabels,true,'emailRecipientUnit')+'</div></form>';
 body+='<ul class="hint hint-list"><li>「所屬單位」：標記收件人對應的單位</li><li>主管：寄送哪些單位的資料，在每次寄送時選擇</li></ul>';
 modal(r?'編輯 Email 收件人':'新增 Email 收件人',body,async()=>{
  const data=formData('#emailRecipientForm');
   await api({op:'email_recipient_save',data});if(id){closeModal();await load();toast('Email 收件人已儲存');return}await load();const f=$('#emailRecipientForm');for(const name of ['name','email'])f.elements[name].value='';modalDirty=false;f.elements.name.focus();toast('已儲存，可繼續新增');return false
 });
}
function maskEmailAddress(value){const [name,domain]=String(value||'').split('@');return domain?`${name.slice(0,1)}•••••@${domain}`:'••••••'}
function showEmailDetail(title,items){if(!modalPageLock){modalReturnFocus=document.activeElement;lockBackgroundPage();modalPageLock=true}const rows=items.map(([label,value])=>`<div><dt>${esc(label)}</dt><dd>${esc(value||'—')}</dd></div>`).join('');$('#modalRoot').innerHTML=`<div class="modal-back"><section class="modal email-detail-modal" role="dialog" aria-modal="true" aria-labelledby="emailDetailTitle"><div class="modal-head"><h2 id="emailDetailTitle">${esc(title)}</h2><button type="button" class="modal-close" onclick="closeModal(true)" aria-label="關閉明細">×</button></div><dl class="email-detail-list">${rows}</dl><div class="modal-actions"><button type="button" class="secondary" onclick="closeModal(true)">關閉</button></div></section></div>`;setTimeout(()=>$('#modalRoot .email-detail-modal button')?.focus(),0)}
function showEmailRecipient(id){const r=(S.data.email_recipients||[]).find(x=>x.id==id);if(!r)return;showEmailDetail('收件人明細',[['類型',r.role==='unit'?'單位收件人':'主管'],['姓名／稱呼',r.name],['Email',r.email],['所屬單位',emailScopeLabel(r)]])}
function showEmailLog(id){const x=(S.data.email_logs||[]).find(row=>row.id==id);if(!x)return;showEmailDetail('寄送明細',[['寄送時間',`${showDate(String(x.sent_at||'').slice(0,10))} ${String(x.sent_at||'').slice(11,16)}`],['收件人',x.recipient_name],['Email',x.recipient_email],['資料範圍',x.report_scope],['結果',x.status==='sent'?'成功':'失敗'],['錯誤訊息',x.error||'—']])}
function syncEmailRecipientSelectAll(box=$('.email-recipient-panel .table-component')){const master=box?.querySelector('thead input[type="checkbox"]'),visible=[...(box?.querySelectorAll('.emailRecipient-select')||[])].filter(x=>!x.closest('tr')?.hidden);if(!master)return;master.checked=visible.length>0&&visible.every(x=>x.checked);master.indeterminate=visible.some(x=>x.checked)&&!master.checked;updateToolbarSelection(box)}
function syncEmailLogSelectAll(box=$('.email-log-panel .table-component')){const master=box?.querySelector('thead input[type="checkbox"]'),visible=[...(box?.querySelectorAll('.emailLog-select')||[])].filter(x=>!x.closest('tr')?.hidden);if(!master)return;master.checked=visible.length>0&&visible.every(x=>x.checked);master.indeterminate=visible.some(x=>x.checked)&&!master.checked;updateToolbarSelection(box)}
function setEmailWorkspaceTab(tab){
 if(!['recipients','logs','settings'].includes(tab))return;S.emailTab=tab;render();$('#email-tab-'+tab)?.focus({preventScroll:true})
}
document.addEventListener('keydown',e=>{const tab=e.target.closest?.('[role="tab"]');if(!tab||!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;const list=tab.closest('[role="tablist"]'),tabs=list?[...list.querySelectorAll('[role="tab"]:not(:disabled)')]:[];if(!tabs.length)return;const index=tabs.indexOf(tab),next=e.key==='Home'?0:e.key==='End'?tabs.length-1:(index+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;e.preventDefault();tabs[next].focus();tabs[next].click()});
function viewEmail(){
 const cfg=S.data.email_config||{},recipients=(S.data.email_recipients||[]).filter(x=>x.project_id==S.project),logs=(S.data.email_logs||[]).filter(x=>x.project_id==S.project),tabs=[['recipients','收件人清單'],['logs','寄送紀錄'],['settings','寄件設定']],active=tabs.some(([key])=>key===S.emailTab)?S.emailTab:'recipients';
 const recipientRows=recipients.map(r=>'<tr><td><input class="emailRecipient-select" type="checkbox" value="'+r.id+'" onchange="syncEmailRecipientSelectAll()" aria-label="選取 '+esc(r.name)+'"></td><td>'+(r.role==='unit'?'單位收件人':'主管')+'</td><td>'+esc(r.name)+'</td><td class="email-private">'+'<button type="button" class="linkbtn" title="檢視完整 Email" aria-label="檢視完整 Email" onclick="showEmailRecipient('+r.id+')">'+esc(maskEmailAddress(r.email))+'</button>'+'</td><td>'+esc(emailScopeLabel(r))+'</td><td class="action-col"><button type="button" class="smallbtn" onclick="emailRecipientModal('+r.id+')">編輯</button></td></tr>').join('');
 const logRows=logs.map(x=>'<tr><td><input class="emailLog-select" type="checkbox" value="'+x.id+'" onchange="syncEmailLogSelectAll()" aria-label="選取寄送紀錄"></td><td>'+esc(showDate(String(x.sent_at||'').slice(0,10)))+' '+esc(String(x.sent_at||'').slice(11,16))+'</td><td>'+esc(x.recipient_name)+'</td><td class="email-private">'+esc(maskEmailAddress(x.recipient_email))+'</td><td>'+(x.status==='sent'?'<span class="email-status sent">成功</span>':'<span class="email-status failed">失敗</span>')+'</td><td class="action-col"><button type="button" class="smallbtn" onclick="showEmailLog('+x.id+')">檢視</button></td></tr>').join('');
  let html=pageHead('Email報表','寄送累計經費報告；按「寄送報表」開始。','<button type="button" class="primary" onclick="openEmailSendWizard()">寄送報表</button>');
  html+='<section class="panel tab-workspace email-workspace"><nav class="workspace-tabs" role="tablist" aria-label="Email 報告工作區">'+tabs.map(([key,label])=>`<button type="button" class="workspace-tab" role="tab" aria-selected="${active===key}" tabindex="${active===key?0:-1}" id="email-tab-${key}" aria-controls="email-active-panel" data-email-tab="${key}" onclick="setEmailWorkspaceTab('${key}')">${label}${key==='recipients'?` ${tabCount(recipients.length)}`:key==='logs'?` ${tabCount(logs.length)}`:''}</button>`).join('')+'</nav>';
  const activePanelClass=active==='recipients'?'email-recipient-panel':active==='logs'?'email-log-panel':'email-settings-panel';
  html+='<div class="workspace-panel-body '+activePanelClass+'" id="email-active-panel" role="tabpanel" aria-labelledby="email-tab-'+active+'">';
  if(active==='recipients'){
   html+='<div class="email-recipient-actions table-action-group"><button type="button" class="secondary" onclick="emailRecipientModal()">＋ 新增收件人</button><button type="button" class="danger" onclick="deleteSelectedEmailRecipients()">刪除</button></div>';
   html+=table(['選取','類型','姓名／稱呼','Email','所屬單位','操作'],recipientRows||'<tr><td colspan="6" class="empty">尚未設定收件人</td></tr>',{key:'email:recipients',selectAll:'emailRecipient-select',narrowHide:['類型'],narrowFit:82});
  }else if(active==='logs'){
   html+='<div class="email-log-actions table-action-group"><button type="button" class="danger" onclick="deleteSelectedEmailLogs()">刪除</button></div>';
   html+=table(['選取','寄送時間','收件人','Email','結果','操作'],logRows||'<tr><td colspan="6" class="empty">尚無寄送紀錄</td></tr>',{key:'email:logs:workspace-1',selectAll:'emailLog-select',narrowHide:['Email'],narrowFit:76});
  }else{
   html+='<ul class="hint email-section-note hint-list"><li>全系統共用 SMTP 設定</li><li>密碼由 Windows 安全憑證區保管，系統不保存</li></ul>';
   html+='<form id="emailSmtpForm" class="formgrid">'+field('SMTP 伺服器','host',cfg.host||'',true)+field('連接埠','port',cfg.port||587,true,'integer')+'<div class="field"><label>連線安全方式 '+marker(true)+'</label>'+choiceControl('security',cfg.security||'starttls',['starttls','ssl','none'],'連線安全方式',true,'emailSecurity',{starttls:'STARTTLS（常見連接埠 587）',ssl:'SSL/TLS（常見連接埠 465）',none:'不加密（僅限可信任內部郵件伺服器）'})+'</div>';
   html+=field('登入帳號','username',cfg.username||'')+field('寄件 Email','sender_email',cfg.sender_email||'',true,'email')+field('寄件者顯示名稱','sender_name',cfg.sender_name||'')+'<div class="field"><label>密碼／應用程式專用密碼 '+marker(false)+'</label><input name="password" type="password" autocomplete="new-password" placeholder="'+(cfg.credential_saved?'已保存；留白即可':'請輸入郵件服務提供的密碼或專用密碼')+'"><div class="hint">'+(cfg.credential_saved?'本機已保存寄件憑證。':'儲存設定時，密碼會存入 Windows 安全憑證區。')+'</div></div></form>';
   html+='<div class="toolbar"><button type="button" class="primary" onclick="saveEmailSmtp()">儲存寄件設定</button><label>測試信寄給 <input id="emailTestTo" type="email" value="'+esc(cfg.sender_email||'')+'" placeholder="輸入可收信的 Email"></label><button type="button" class="secondary" onclick="testEmailSmtp()">儲存並寄送測試信</button></div><ul class="note hint-list"><li>Gmail SMTP 設定方式：見系統操作手冊</li><li>調整信件版面：請聯絡維護人員</li></ul>';
  }
  html+='</div></section><div id="emailWorkflowRoot"></div>';return html
}
async function deleteSelectedEmailRecipients(){const ids=selectedIds('emailRecipient-select');if(!ids.length){toast('請先選取要刪除的收件人。');return}if(await choiceDialog({title:`永久刪除 ${ids.length} 位收件人？`,lines:['刪除前會自動備份。'],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:`刪除 ${ids.length} 位`,value:'delete',className:'danger'}],focus:'cancel'})!=='delete')return;try{const out=await api({op:'email_recipient_bulk_delete',project_id:S.project,ids});await load();render();toast(`已刪除 ${out.count} 位收件人`)}catch(e){toast(e.message)}}
async function deleteSelectedEmailLogs(){
 const ids=selectedIds('emailLog-select');if(!ids.length){toast('請先勾選寄送紀錄');return}
 if(await choiceDialog({title:`永久刪除 ${ids.length} 筆寄送紀錄？`,lines:['不會撤回已寄出的郵件。'],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:`刪除 ${ids.length} 筆`,value:'delete',className:'danger'}],focus:'cancel'})!=='delete')return;
 try{const out=await api({op:'email_logs_delete',project_id:S.project,ids});await load();render();toast('已刪除 '+out.count+' 筆寄送紀錄')}catch(e){toast(e.message)}
}
let emailFlowState=null,emailPreviewData=null,emailChild=null;
function openEmailSendWizard(){emailFlowReturnFocus=document.activeElement;emailFlowState={step:1,recipient_ids:[],manager_scopes:{},formats:['xlsx']};lockBackgroundPage();renderEmailSendWizard()}
function closeEmailSendWizard(){if(!emailFlowState||emailFlowState.sending)return;const refresh=emailFlowState.sendComplete;emailFlowState=null;emailPreviewData=null;emailChild=null;const root=$('#emailWorkflowRoot');if(root)root.innerHTML='';unlockBackgroundPage();emailFlowReturnFocus?.focus?.();emailFlowReturnFocus=null;if(refresh)load().then(render)}
function emailRecipientRows(){const recipients=(S.data.email_recipients||[]).filter(x=>x.project_id==S.project),budgetUnits=new Set(S.data.budgets.filter(x=>x.project_id==S.project).map(x=>x.owner));return recipients.filter(r=>r.role!=='unit'||budgetUnits.has(r.unit_name))}
function renderEmailSendWizard(){
 const root=$('#emailWorkflowRoot');if(!root||!emailFlowState)return;
 if(emailFlowState.sending||emailFlowState.sendComplete||emailFlowState.monitorError){renderEmailSendProgress();return}
 const all=emailRecipientRows(),projectUnits=emailUnits(),selected=new Set(emailFlowState.recipient_ids),selectable=all.filter(r=>r.unit_id),allSelected=selectable.length>0&&selectable.every(r=>selected.has(Number(r.id)));
 let content='';
 if(emailFlowState.step===1){
  const rows=all.map(r=>{const needsUnit=!r.unit_id;return `<label class="email-recipient-option"><input class="email-flow-recipient" type="checkbox" value="${r.id}" ${selected.has(r.id)?'checked':''} ${needsUnit?'disabled':''} onchange="updateEmailFlowSelection()"><span><b>${esc(r.name)}</b> · ${esc(r.email)}<small>${esc(needsUnit?'尚未設定所屬單位，請先編輯收件人':(r.role==='unit'?'單位收件人：':'主管所屬：')+emailScopeLabel(r))}</small></span></label>`}).join('');
  content='<p>選取本次要收到報告的收件人；未設定或未選取者不會收到郵件。</p><div class="email-select-all"><label><input id="emailFlowSelectAll" type="checkbox" '+(allSelected?'checked':'')+' '+(selectable.length?'':'disabled')+' onchange="toggleEmailFlowRecipients(this.checked)"> 全選收件人</label></div><div class="email-flow-list">'+(rows||'<div class="empty">目前沒有可選收件人，請先在收件人設定新增。</div>')+'</div><div class="email-flow-actions"><button type="button" class="secondary" onclick="closeEmailSendWizard()">取消</button><button type="button" class="primary" onclick="emailFlowNext()">下一步</button></div>';
 }else{
  const chosen=all.filter(r=>selected.has(r.id));
  const chosenRows=chosen.map(r=>`<li>${esc(r.name)} · ${esc(r.email)} <span>${esc(r.role==='unit'?'單位：'+(r.unit_name||''):emailScopeLabel(r))}</span></li>`).join('');
  const managerCards=chosen.filter(r=>r.role==='manager').map(r=>{const saved=emailFlowState.manager_scopes[String(r.id)]||{},mode=saved.mode||'',unitIds=new Set(saved.unit_ids||[]),unitChecks=projectUnits.map(u=>`<label><input type="checkbox" data-manager-unit-id="${u.id}" value="${u.id}" ${unitIds.has(Number(u.id))?'checked':''} onchange="captureManagerScopes()"> ${esc(u.value)}</label>`).join('');return `<section class="email-manager-scope" data-manager-scope-card="${r.id}"><h3>${esc(r.name)} <small>主管所屬單位：${esc(emailScopeLabel(r))}</small></h3><fieldset><legend>本次要收到的資料範圍 <span class="field-mark required">必選</span></legend><label><input type="radio" name="manager_scope_${r.id}" data-manager-scope-id="${r.id}" value="summary" ${mode==='summary'?'checked':''} onchange="updateManagerScopeFields(${r.id})"> 經費摘要</label><label><input type="radio" name="manager_scope_${r.id}" data-manager-scope-id="${r.id}" value="self" ${mode==='self'?'checked':''} onchange="updateManagerScopeFields(${r.id})"> 本單位</label><label><input type="radio" name="manager_scope_${r.id}" data-manager-scope-id="${r.id}" value="selected" ${mode==='selected'?'checked':''} onchange="updateManagerScopeFields(${r.id})"> 經費摘要＋指定單位</label><label><input type="radio" name="manager_scope_${r.id}" data-manager-scope-id="${r.id}" value="all" ${mode==='all'?'checked':''} onchange="updateManagerScopeFields(${r.id})"> 經費摘要＋全部單位</label></fieldset><div class="email-manager-unit-picker" ${mode==='selected'?'':'hidden'}><p>選擇本次要寄送的單位資料（可複選）</p><div class="checkbox-list">${unitChecks||'<span class="muted">本專案尚無單位選項</span>'}</div></div></section>`}).join('');
  const fm=emailFlowState.formats||['xlsx'];
  content='<p>每位主管都可個別選擇本次收到的資料範圍。</p><ul class="email-chosen-list">'+(chosenRows||'<li>尚未選取其他收件人</li>')+'</ul>'+(managerCards?'<div class="email-manager-scopes">'+managerCards+'</div>':'')+'<fieldset class="email-format-picker"><legend>報表附件格式 <span class="field-mark required">至少選一種，可複選</span></legend><label><input type="checkbox" value="xlsx" '+(fm.includes('xlsx')?'checked':'')+' onchange="updateEmailFormats()"> Excel</label><label><input type="checkbox" value="md" '+(fm.includes('md')?'checked':'')+' onchange="updateEmailFormats()"> Markdown</label><label><input type="checkbox" value="pdf" '+(fm.includes('pdf')?'checked':'')+' onchange="updateEmailFormats()"> PDF</label><ul class="hint hint-list"><li>欄位、工作表及報表範圍與「匯出資料」相同</li><li>勾選的格式全部附在每封信中</li></ul></fieldset><div class="email-flow-actions"><button type="button" class="secondary" onclick="emailFlowBack()">上一步</button><button type="button" class="secondary" onclick="openEmailPreviewList()">查看信件預覽</button><button type="button" class="ghost" onclick="closeEmailSendWizard()">取消寄送</button><button type="button" class="primary" onclick="sendEmailReports()">確認寄送</button></div>';
 }
 root.innerHTML='<div class="email-flow-backdrop"><section class="email-flow-dialog" role="dialog" aria-modal="true" aria-labelledby="emailFlowTitle"><header><div><span>'+(emailFlowState.step===1?'1/2':'2/2')+'</span><h2 id="emailFlowTitle">'+(emailFlowState.step===1?'選擇收件人':'確認本次寄送')+'</h2></div><button type="button" class="iconbtn" aria-label="關閉" onclick="closeEmailSendWizard()">×</button></header><div class="email-flow-content">'+content+'</div></section></div>';
 setTimeout(()=>activeOverlayDialog()?.querySelector('input:not(:disabled),button:not(:disabled)')?.focus(),0);
}
function renderEmailSendProgress(){
 const root=$('#emailWorkflowRoot'),s=emailFlowState;if(!root||!s)return;
 const p=s.progress||{},items=p.items||[],total=p.total||s.total||items.length||0,completed=p.completed||0,ratio=total?Math.min(100,completed/total*100):0;
 const done=s.sendComplete||p.status==='complete'||p.status==='failed';
 const failures=items.filter(x=>x.status==='failed');
 const failureRows=failures.map(x=>`<div class="mail-failure-row"><b>${esc(x.name)}</b><span>${esc(x.email||'')}</span><small>${esc(x.error||'寄送失敗，郵件伺服器未提供原因。')}</small></div>`).join('');
 const title=done?'寄送結果':s.monitorError?'暫時無法取得進度':!s.jobId?'準備寄送經費報告':'正在寄送經費報告';
 const note=s.monitorError?`目前無法連線查詢，但伺服器可能仍在寄送。請勿重新寄送。<br>${esc(s.monitorError)}`:done?(p.fatal_error?`寄送程序中斷：${esc(p.fatal_error)}`:`寄送完成：成功 ${p.sent||0} 封，失敗 ${p.failed||0} 封。`):!s.jobId?'正在準備報表與附件，請稍候。':'寄送進行中，完成前請保持此視窗開啟。';
 const closeButton=done?'<button type="button" class="primary" onclick="closeEmailSendWizard()">關閉</button>':s.monitorError?'<button type="button" class="primary" onclick="resumeEmailProgress()">重新連線查詢進度</button>':'';
 const existing=root.querySelector('.email-send-progress');
 if(existing){
  const header=existing.querySelector('header');
  const label=header?.querySelector('[data-progress-label]');if(label)label.textContent=done?'處理完成':`已執行 ${completed} / ${total} 封`;
  const heading=existing.querySelector('#emailSendProgressTitle');if(heading)heading.textContent=title;
  const plane=existing.querySelector('.mail-plane');if(plane){plane.classList.toggle('mail-plane-active',!done);plane.classList.toggle('mail-plane-done',done);plane.style.left=''}
  const bar=existing.querySelector('.mail-progress-bar');if(bar){bar.setAttribute('aria-valuemax',String(total||1));bar.setAttribute('aria-valuenow',String(completed));bar.firstElementChild.style.width=`${ratio}%`}
  const counts=existing.querySelector('.mail-progress-counts');if(counts)counts.innerHTML=done?`<b>已執行 ${completed} / ${total} 封</b><span>成功 ${p.sent||0} 封</span><span>失敗 ${p.failed||0} 封</span>`:`<b>已執行 ${completed} / ${total} 封</b>`;
  const failuresNode=existing.querySelector('.mail-failures');if(failuresNode){failuresNode.innerHTML=failureRows;failuresNode.hidden=!done||!failures.length}
  const noteNode=existing.querySelector('.mail-progress-note');if(noteNode){noteNode.innerHTML=note;noteNode.classList.toggle('warn',!!p.failed||!!s.monitorError)}
  const actions=existing.querySelector('.email-flow-actions');if(actions)actions.innerHTML=closeButton;
  if(done&&!header.querySelector('[aria-label="關閉"]'))header.insertAdjacentHTML('beforeend','<button type="button" class="iconbtn" aria-label="關閉" onclick="closeEmailSendWizard()">×</button>');
  if(!done)header.querySelector('[aria-label="關閉"]')?.remove();
  return;
 }
 root.innerHTML=`<div class="email-flow-backdrop"><section class="email-flow-dialog email-send-progress" role="dialog" aria-modal="true" aria-labelledby="emailSendProgressTitle"><header><div><span data-progress-label>${done?'處理完成':`已執行 ${completed} / ${total} 封`}</span><h2 id="emailSendProgressTitle">${title}</h2></div>${done?'<button type="button" class="iconbtn" aria-label="關閉" onclick="closeEmailSendWizard()">×</button>':''}</header><div class="email-flow-content"><div class="mail-progress-hero"><span class="mailbox-start" aria-hidden="true">📤</span><div class="mail-track"><span class="mail-plane ${done?'mail-plane-done':'mail-plane-active'}" aria-hidden="true">📧</span></div><span class="mailbox-end" aria-hidden="true">📥</span></div><div class="mail-progress-counts"><b>已執行 ${completed} / ${total} 封</b>${done?`<span>成功 ${p.sent||0} 封</span><span>失敗 ${p.failed||0} 封</span>`:''}</div><div class="mail-progress-bar" role="progressbar" aria-label="已執行封數" aria-valuemin="0" aria-valuemax="${total||1}" aria-valuenow="${completed}"><span style="width:${ratio}%"></span></div><div class="mail-failures" ${done&&failures.length?'':'hidden'}>${failureRows}</div><div class="note mail-progress-note ${p.failed?'warn':''}">${note}</div><div class="email-flow-actions">${closeButton}</div></div></section></div>`;
}
async function resumeEmailProgress(){if(!emailFlowState?.jobId)return;emailFlowState.monitorError='';emailFlowState.sending=true;renderEmailSendProgress();await monitorEmailJob()}
async function monitorEmailJob(){
 const s=emailFlowState;if(!s?.jobId)return;
 try{while(emailFlowState===s){const r=await fetch(`/api/email/progress?batch_id=${encodeURIComponent(s.jobId)}`,{cache:'no-store'}),p=await r.json();if(!r.ok)throw Error(p.error||'無法查詢寄送進度');s.progress=p;renderEmailSendProgress();if(p.status==='complete'||p.status==='failed'){s.sending=false;s.sendComplete=true;renderEmailSendProgress();return}await new Promise(resolve=>setTimeout(resolve,650))}}
 catch(e){if(emailFlowState===s){s.sending=false;s.monitorError=e.message;renderEmailSendProgress()}}
}
function updateEmailFlowSelection(){emailFlowState.recipient_ids=$$('.email-flow-recipient:checked:not(:disabled)').map(x=>Number(x.value));const master=$('#emailFlowSelectAll');if(master){const all=$$('.email-flow-recipient:not(:disabled)');master.checked=all.length>0&&all.every(x=>x.checked);master.indeterminate=all.some(x=>x.checked)&&!master.checked}}
function toggleEmailFlowRecipients(checked){$$('.email-flow-recipient:not(:disabled)').forEach(x=>x.checked=checked);updateEmailFlowSelection()}
function captureManagerScopes(){if(!emailFlowState)return;$$('[data-manager-scope-card]').forEach(card=>{const id=card.dataset.managerScopeCard,mode=card.querySelector('[data-manager-scope-id]:checked')?.value;if(!mode){delete emailFlowState.manager_scopes[id];return}const unit_ids=mode==='selected'?[...card.querySelectorAll('[data-manager-unit-id]:checked')].map(x=>Number(x.value)):[];emailFlowState.manager_scopes[id]={mode,unit_ids}})}
function updateEmailFormats(){emailFlowState.formats=$$('.email-format-picker input[type="checkbox"]:checked').map(x=>x.value)}
function updateManagerScopeFields(id){const card=$(`[data-manager-scope-card="${id}"]`);if(!card)return;const mode=card.querySelector('[data-manager-scope-id]:checked')?.value,picker=card.querySelector('.email-manager-unit-picker');if(picker)picker.hidden=mode!=='selected';captureManagerScopes()}
function emailFlowNext(){updateEmailFlowSelection();if(!emailFlowState.recipient_ids.length){toast('請至少選擇一位收件人');return}emailFlowState.step=2;renderEmailSendWizard()}
function emailFlowBack(){captureManagerScopes();emailFlowState.step=1;renderEmailSendWizard()}
async function getEmailPreview(){
 captureManagerScopes();
 if(!emailFlowState.recipient_ids.length)throw Error('請至少選擇一位收件人。');
 updateEmailFormats();if(!emailFlowState.formats.length)throw Error('請至少選擇一種報表附件格式。');
 const selected=new Set(emailFlowState.recipient_ids),managers=emailRecipientRows().filter(r=>r.role==='manager'&&selected.has(Number(r.id)));for(const r of managers){const choice=emailFlowState.manager_scopes[String(r.id)];if(!choice?.mode)throw Error(`請選擇主管「${r.name}」本次要收到的資料範圍。`);if(choice.mode==='selected'&&!choice.unit_ids?.length)throw Error(`請選擇要寄送給主管「${r.name}」的單位資料。`)}
 const r=await fetch('/api/email/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project_id:S.project,recipient_ids:emailFlowState.recipient_ids,manager_scopes:emailFlowState.manager_scopes,formats:emailFlowState.formats})}),v=await r.json();if(!r.ok)throw Error(v.error||'無法產生預覽');emailPreviewData=v;return v
}
async function openEmailPreviewList(){emailPreviewReturnFocus=document.activeElement;try{const v=await getEmailPreview();emailChild='list';renderEmailPreviewList(v);setTimeout(()=>activeOverlayDialog()?.querySelector('button:not(:disabled)')?.focus(),0)}catch(e){toast(e.message)}}
function renderEmailPreviewList(v){const root=$('#emailWorkflowRoot');if(!root)return;const rows=v.messages.map((m,i)=>`<button type="button" class="email-message-row" onclick="openEmailMessage(${i})"><b>${esc(m.recipient_name)}</b><span>${esc(m.email)}</span><small>${esc(m.subject)} · 附件：${(m.attachment_names||[]).map(esc).join('、')} · ${m.sheet_count} 張工作表：${(m.sheet_names||[]).map(esc).join('、')}</small></button>`).join(''),duplicateNote=v.duplicates?.length?'<div class="note warn">同一 Email 會收到多封信：'+v.duplicates.map(x=>esc(x.email)+'（'+x.recipients.map(esc).join('、')+'）').join('；')+'</div>':'';root.insertAdjacentHTML('beforeend','<div class="email-flow-backdrop email-preview-layer"><section class="email-flow-dialog email-message-list-dialog" role="dialog" aria-modal="true" aria-labelledby="emailPreviewListTitle"><header><div><h2 id="emailPreviewListTitle">信件預覽清單（'+v.messages.length+' 封）</h2></div><button type="button" class="iconbtn" aria-label="關閉" onclick="closeEmailPreviewLayer()">×</button></header><div class="email-flow-content"><p>選取一封信查看完整內容。</p>'+duplicateNote+'<div class="email-message-list">'+(rows||'<div class="empty">沒有可預覽的信件</div>')+'</div><div class="email-flow-actions"><button type="button" class="secondary" onclick="closeEmailPreviewLayer()">關閉</button></div></div></section></div>');emailChild='list'}
function openEmailMessage(i){const m=emailPreviewData?.messages?.[i],root=$('#emailWorkflowRoot');if(!m||!root)return;emailMessageReturnFocus=document.activeElement;root.insertAdjacentHTML('beforeend','<div class="email-flow-backdrop email-preview-layer email-message-layer"><section class="email-flow-dialog email-message-detail" role="dialog" aria-modal="true" aria-labelledby="emailMessageTitle"><header><div><h2 id="emailMessageTitle">'+esc(m.recipient_name)+'｜'+esc(m.subject)+'</h2><p>'+esc(m.email)+' · 附件：'+(m.attachment_names||[]).map(esc).join('、')+' · '+m.sheet_count+' 張工作表：'+(m.sheet_names||[]).map(esc).join('、')+'</p></div><button type="button" class="iconbtn" aria-label="關閉" onclick="closeEmailMessage()">×</button></header><iframe sandbox tabindex="-1" srcdoc="'+esc(m.html)+'" title="Email 內容預覽"></iframe><footer><button type="button" class="secondary" onclick="closeEmailMessage()">關閉</button></footer></section></div>');emailChild='message';setTimeout(()=>$('.email-message-layer button:not(:disabled)')?.focus(),0)}
function closeEmailMessage(){const el=$('.email-message-layer');el?.remove();emailChild='list';emailMessageReturnFocus?.focus?.();emailMessageReturnFocus=null}
function closeEmailPreviewLayer(){const el=$('.email-preview-layer');el?.remove();emailChild=null;emailPreviewReturnFocus?.focus?.();emailPreviewReturnFocus=null}
document.addEventListener('keydown',e=>{if(emailFlowState){if(e.key==='Escape'){e.preventDefault();if(emailFlowState.jobId&&!emailFlowState.sendComplete)return;if(emailFlowState.sending)return;if(emailChild==='message')closeEmailMessage();else if(emailChild==='list')closeEmailPreviewLayer();else closeEmailSendWizard()}if(e.key==='Tab')trapOverlayFocus(e);return}if($('#modalRoot .modal')&&e.key==='Tab')trapOverlayFocus(e)});
async function sendEmailReports(){
 if(emailFlowState?.sending||emailFlowState?.jobId)return;
 try{
  captureManagerScopes();updateEmailFormats();
  if(!emailFlowState.recipient_ids.length)throw Error('請至少選擇一位收件人。');
  if(!emailFlowState.formats.length)throw Error('請至少選擇一種報表附件格式。');
  const selected=new Set(emailFlowState.recipient_ids),chosen=emailRecipientRows().filter(r=>selected.has(Number(r.id))),managers=chosen.filter(r=>r.role==='manager');
  for(const r of managers){const scope=emailFlowState.manager_scopes[String(r.id)];if(!scope?.mode)throw Error(`請選擇主管「${r.name}」本次要收到的資料範圍。`);if(scope.mode==='selected'&&!scope.unit_ids?.length)throw Error(`請選擇要寄送給主管「${r.name}」的單位資料。`)}
  if(await choiceDialog({title:`寄送 ${chosen.length} 封 Email？`,lines:[`每封附上：${emailFlowState.formats.map(x=>({xlsx:'Excel',md:'Markdown',pdf:'PDF'}[x])).join('、')}`],buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:`寄送 ${chosen.length} 封`,value:'send',className:'primary'}],focus:'cancel'})!=='send')return;
  const s=emailFlowState;s.sending=true;s.total=chosen.length;s.progress={status:'preparing',total:chosen.length,completed:0,sent:0,failed:0,current_name:'正在準備報表與附件…',items:chosen.map(m=>({name:m.name,email:m.email,status:'waiting',error:''}))};renderEmailSendProgress();
  const r=await fetch('/api/email/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project_id:S.project,recipient_ids:s.recipient_ids,manager_scopes:s.manager_scopes,formats:s.formats})}),out=await r.json();
  if(!r.ok)throw Error(out.error||'無法開始寄送');s.jobId=out.batch_id;s.progress={...s.progress,status:'sending'};await monitorEmailJob();
 }catch(e){if(emailFlowState?.jobId){emailFlowState.sending=false;emailFlowState.monitorError=e.message;renderEmailSendProgress()}else if(emailFlowState){emailFlowState.sending=false;emailFlowState.progress=null;renderEmailSendWizard();toast(e.message)}}
}

// Consistent, modal-based import workflow shared by budget, reimbursement and transfer imports.
const importWizardConfig={
 budget:{page:'import',title:'匯入預算明細',heading:'匯入預算明細',template:'/api/template.csv',templateName:'預算匯入範本.csv',accept:'.xlsx,.xlsm,.csv',formats:'CSV、XLSX、XLSM',description:'每列代表一筆單位預算明細。',instructions:['必填欄位：經費類別、單位、經費屬性、預算科目、初始預算。預算編號選填；舊範本也可匯入。','預算編號跟著「經費類別＋經費屬性＋預算科目」，各單位共用：同一科目各列要填相同編號，且不可和其他科目重複。','既有預算明細的初始預算相同時，可更新非空白的預算編號；金額不同時請到表單修改。','初始預算須為整數元；100.0 可接受，100.5 會被拒絕。匯入後的預算明細合計不得超過專案經費總額。'],mode:'<label>匯入方式 <span class="field-mark required">必填</span><select id="importMode"><option value="append">新增資料或更新編號</option><option value="replace">取代本專案全部預算</option></select><ul class="hint hint-list"><li>同組合、同金額：可更新編號（同科目各單位一起更新）</li><li>編號空白：不清除既有編號</li><li>取代：刪除本專案全部預算；已有核銷或流用紀錄時不可取代</li></ul>'},
 expense:{page:'import-expenses',title:'匯入核銷紀錄',heading:'匯入核銷紀錄',template:'/api/expense-template.csv',templateName:'核銷匯入範本.csv',accept:'.xlsx,.xlsm,.csv',formats:'CSV、XLSX、XLSM',description:'每列代表一筆核銷明細。',instructions:['必填：經費類別、單位、預算科目、經費屬性、核銷金額；四項選項都必須已在本專案建立。','若找不到四項資料完全相符的預算明細，預覽會列出該列內容；確認匯入後，系統會建立初始預算 0 元明細，再儲存核銷紀錄。','選填：登錄日期、憑證日期、批次說明、付款對象、分配金額、備註；登錄日期或憑證日期留白，或登錄日期晚於今天時，資料標示為待核銷。付款對象與分配金額須一起留白；若有填寫，分配金額合計須等於核銷金額。核銷金額可為 0。'],mode:'<label>批次處理方式 <span class="field-mark required">必填</span><select id="expenseBatchMode"><option value="separate">每列獨立成批次（預設）</option><option value="merge">合併批次說明與登錄日期均相同的資料</option></select><div class="hint">只有批次說明與登錄日期都相同且非空白的列才會合併。</div>'},
 transfer:{page:'import-transfers',title:'匯入流用紀錄',heading:'匯入流用紀錄',template:'/api/transfer-template.csv',templateName:'流用匯入範本.csv',accept:'.csv,.xlsx,.xlsm',formats:'CSV、XLSX、XLSM',description:'每列代表一筆經費流用。',instructions:['必填：流用日期、經費類別、流出單位、流出預算科目、流出經費屬性、流入單位、流入預算科目、流入經費屬性、流用金額。','選填：備註。','流出與流入欄位須分別對應本專案預算明細；流入預算明細不存在時，系統會先提示將建立 0 元預算明細；只有確認後才會匯入。'],mode:''}
};
function setImportKind(kind){S.importKind=kind;saveRoute();render()}
document.addEventListener('keydown',e=>{const tab=e.target.closest?.('.import-tabs [role="tab"]');if(!tab||!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();const tabs=[...tab.parentElement.querySelectorAll('[role="tab"]')],index=tabs.indexOf(tab),next=e.key==='Home'?0:e.key==='End'?tabs.length-1:(index+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;setImportKind(['budget','expense','transfer'][next]);$('.import-tabs [aria-selected="true"]')?.focus()});
function budgetCurrentDownload(){return `<a class="secondary" href="/api/current-budget.csv?project_id=${encodeURIComponent(S.project)}" download="目前預算明細.csv">下載目前預算明細</a>`}
function viewImport(){const kind=S.importKind||'budget',c=importWizardConfig[kind];return `${pageHead('匯入資料','用範本一次匯入多筆；先選資料類型。')}<nav class="workspace-tabs import-tabs" role="tablist" aria-label="匯入資料類型">${[['budget','預算'],['expense','核銷'],['transfer','流用']].map(([key,label])=>`<button type="button" role="tab" class="workspace-tab ${kind===key?'active':''}" aria-selected="${kind===key}" tabindex="${kind===key?0:-1}" onclick="setImportKind('${key}')">${label}</button>`).join('')}</nav><div class="panel import-entry-panel" role="tabpanel"><div><h2>${esc(c.heading)}</h2><p>${esc(c.description)}</p></div><button type="button" class="primary" onclick="openImportWizard('${kind}')">開始匯入</button><a class="secondary" href="${c.template}" download="${esc(c.templateName)}">下載${{budget:'預算',expense:'核銷',transfer:'流用'}[kind]}範本 CSV</a>${kind==='budget'?budgetCurrentDownload():''}</div>`}
function viewImportExpenses(){S.importKind='expense';return viewImport()}
function viewImportTransfers(){S.importKind='transfer';return viewImport()}
function importFileKey(f){return `${f.name}|${f.size}|${f.lastModified}`}
function importFilesHtml(files){return files.length?`<div class="import-file-list" aria-label="已選檔案">${files.map((f,i)=>`<div class="import-file-row"><span class="import-file-icon">▤</span><span class="import-file-name" title="${esc(f.name)}">${esc(f.name)}<small>${(f.size/1024).toFixed(f.size<1024*1024?1:0)} ${f.size<1024*1024?'KB':'MB'}</small></span><button type="button" class="smallbtn" aria-label="移除 ${esc(f.name)}" onclick="removeImportFile(${i})">移除</button></div>`).join('')}</div>`:'<div class="import-file-empty">尚未選擇檔案</div>'}
function openImportWizard(kind){S.importWizard={kind,step:1,files:[],mode:kind==='budget'?'append':kind==='expense'?'separate':'',errors:[],review:null,duplicateFiles:[],submitting:false,submitError:''};if(!modalPageLock){modalReturnFocus=document.activeElement;lockBackgroundPage();modalPageLock=true}renderImportWizard()}
function closeImportWizard(){S.importWizard=null;S.importPreview=null;S.expenseImportPreview=null;S.expenseImportReview=null;S.transferImportPreview=null;S.transferImportReview=null;closeModalCore(true)}
function renderImportWizardPreviewHtml(w){
 const v=w.review||{},rows=v.rows||[],filenames=v.filenames||w.files?.map(f=>f.name)||[];
 const summary=`<div class="import-preview-summary"><span>${filenames.length?filenames.map(esc).join('、'):'未提供檔名'}</span><span>${rows.length} 筆資料</span></div>`;
 const warnings=(v.warnings||[]).length?`<div class="note warn" role="status"><b>預覽提醒：</b><ul>${v.warnings.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></div>`:'';
 const companyWarnings=(v.company_balance_warnings||[]),companyWarningHtml=companyWarnings.length?`<div class="note warn" role="status">其中 ${companyWarnings.length} 筆已核銷資料會讓科目扣掉已核銷後不夠用：${companyWarnings.map(x=>`${esc(x.owner)}／${esc(x.subject)} 不夠 ${money(-x.after)} 元`).join('；')}</div>`:'';
 const failure=w.submitError?`<div class="note warn" role="alert" tabindex="-1"><b>匯入未完成：${esc(w.submitError)}</b>${w.submitErrorAdvice?`<p>${esc(w.submitErrorAdvice)}</p>`:''}</div>`:'';
 const progress=w.submitting?`<div class="note" role="status" aria-live="polite">${w.submitWaiting?'匯入仍在處理中，請稍候；完成前請勿關閉此視窗。':'正在匯入資料，請稍候。'}</div>`:'';
 return `${summary}${warnings}${companyWarningHtml}${failure}${progress}${importWizardPreviewRows(w)}`
}
function renderImportWizard(){const w=S.importWizard;if(!w)return;const c=importWizardConfig[w.kind],files=w.files||[],isPreview=w.step===2;let body='';
 if(!isPreview){body=`<div class="import-wizard-body"><p class="import-instructions">${esc(c.description)}</p><ul class="import-instruction-list">${c.instructions.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><div class="import-dropzone" id="importDropzone" role="button" tabindex="0" aria-label="上傳檔案或拖曳檔案到這裡"><span class="import-drop-icon">＋</span><b>上傳檔案或拖曳檔案到這裡</b><small>支援 ${c.formats}；可一次選取多個檔案，也可再次上傳以補加檔案</small><input id="importFileInput" type="file" multiple accept="${c.accept}" hidden></div>${importFilesHtml(files)}${w.duplicateFiles?.length?`<div class="note warn">以下檔案已在清單中，未重複加入：${w.duplicateFiles.map(esc).join('、')}</div>`:''}<div class="import-mode">${c.mode?c.mode:''}</div></div><div class="import-wizard-actions"><a class="secondary" href="${c.template}" download="${esc(c.templateName)}">下載範本 CSV</a>${w.kind==='budget'?budgetCurrentDownload():''}<button type="button" class="ghost" onclick="closeImportWizard()">取消</button><button type="button" class="primary" onclick="runImportWizardPreview()" ${files.length?'':'disabled'}>檢查並預覽</button></div>`}
 else{body=`<div class="import-wizard-body import-preview-body">${renderImportWizardPreviewHtml(w)}</div><div class="import-wizard-actions"><button type="button" class="ghost" onclick="importWizardBack()" ${w.submitting?'disabled':''}>上一步</button><button type="button" class="ghost" onclick="closeImportWizard()" ${w.submitting?'disabled':''}>取消</button><button type="button" class="primary" onclick="confirmImportWizard()" ${importWizardCanConfirm(w)&&!w.submitting?'':'disabled'}>${w.submitting?'匯入中…':'確認匯入'}</button></div>`}
 $('#modalRoot').innerHTML=`<div class="modal-back import-wizard-back"><section class="modal wide import-wizard-modal" role="dialog" aria-modal="true" aria-labelledby="importWizardTitle" tabindex="-1"><header class="import-wizard-head"><div><span>${isPreview?'第 2 步／2':'第 1 步／2'}</span><h2 id="importWizardTitle">${esc(c.title)}${isPreview?'｜檢查預覽':'｜選擇檔案'}</h2></div><button type="button" class="modal-close" aria-label="關閉" onclick="closeImportWizard()" ${w.submitting?'disabled':''}>×</button></header>${body}</section></div>`;modalDirty=false;
 if(!isPreview){const zone=$('#importDropzone'),input=$('#importFileInput');zone?.addEventListener('click',e=>{if(e.target!==input)input.click()});zone?.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();input.click()}});input?.addEventListener('change',e=>addImportFiles([...e.target.files||[]]));['dragenter','dragover'].forEach(n=>zone?.addEventListener(n,e=>{e.preventDefault();zone.classList.add('drag-active')}));['dragleave','drop'].forEach(n=>zone?.addEventListener(n,e=>{e.preventDefault();zone.classList.remove('drag-active')}));zone?.addEventListener('drop',e=>addImportFiles([...e.dataTransfer.files||[]]));const mode=$('#importMode')||$('#expenseBatchMode');if(mode){mode.value=w.mode;mode.addEventListener('change',()=>{w.mode=mode.value})}}
}
function addImportFiles(newFiles){const w=S.importWizard;if(!w)return;w.duplicateFiles=[];for(const f of newFiles){if(!/\.(csv|xlsx|xlsm)$/i.test(f.name)){w.duplicateFiles.push(`${f.name}（格式不支援）`);continue}if(w.files.some(old=>importFileKey(old)===importFileKey(f))){w.duplicateFiles.push(f.name);continue}w.files.push(f)}renderImportWizard()}
function removeImportFile(index){if(!S.importWizard)return;S.importWizard.files.splice(index,1);renderImportWizard()}
function importWizardBack(){if(S.importWizard){S.importWizard.step=1;S.importWizard.errors=[];S.importWizard.submitError='';renderImportWizard()}}
async function importWizardFilePayload(){const files=[];for(const f of S.importWizard.files){const bytes=new Uint8Array(await f.arrayBuffer());let bin='';for(let i=0;i<bytes.length;i+=0x8000)bin+=String.fromCharCode(...bytes.subarray(i,i+0x8000));files.push({name:f.name,data:btoa(bin)})}return files}
async function runImportWizardPreview(){const w=S.importWizard;if(!w)return;if(!w.files.length){toast('請先選擇檔案');return}try{const files=await importWizardFilePayload(),endpoint={budget:'/api/preview',expense:'/api/preview-expenses',transfer:'/api/preview-transfers'}[w.kind],res=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({files,project_id:S.project,mode:w.mode})}),v=await res.json();if(!res.ok)throw Error(v.error||'預覽失敗');if(w.kind==='budget'){const errors=[...(v.errors||[]),...validateBudgetImportRows(v.rows||[])],seen=new Set();for(const [i,r] of (v.rows||[]).entries()){const key=JSON.stringify([r.source,r.owner,r.subject,r.category]);if(seen.has(key))errors.push(`${r._file&&r._row_number?`${r._file} 第 ${r._row_number} 列`:`第 ${i+1} 列`}：檔案內有重複預算明細（${r.source}/${r.owner}/${r.subject}/${r.category}）`);seen.add(key)}S.importPreview={...v,errors};w.errors=errors}
 else if(w.kind==='expense'){const errors=[...(v.errors||[]),...validateExpenseImportRows(v.rows||[])];S.expenseImportReview={rows:v.rows||[],filenames:v.filenames||[],errors};S.expenseImportPreview=errors.length?null:{rows:v.rows||[],filenames:v.filenames||[],duplicates:v.duplicates||[]};w.errors=errors}
 else{const errors=v.errors||[];S.transferImportReview=v;S.transferImportPreview=errors.length?null:{rows:v.rows||[],filenames:v.filenames||[]};w.errors=errors}
 w.review=v;w.step=2;renderImportWizard()}catch(e){w.errors=[e.message];w.review={rows:[],filenames:w.files.map(f=>f.name)};w.step=2;renderImportWizard()}}
function budgetImportPreviewRows(w){
 const v=w.review||{},rows=v.rows||[],errors=w.errors||[];
 if(errors.length)return `<div class="note warn"><b>尚未匯入，請先處理以下問題：</b><ul>${errors.map(e=>`<li>${esc(e)}</li>`).join('')}</ul></div>`;
 if(w.kind!=='budget')return '';
 const additions=v.new_options||{},names={source:'經費類別',owner:'單位',category:'經費屬性',subject:'預算科目'},any=Object.values(additions).some(x=>x?.length);
 const newOptions=any?`<div class="note"><b>確認匯入時會新增下列選項：</b>${Object.entries(names).filter(([k])=>additions[k]?.length).map(([k,n])=>`<div>${n}：${additions[k].map(esc).join('、')}</div>`).join('')}</div>`:'<div class="note">沒有新的經費類別、單位、經費屬性或預算科目需要新增。</div>';
 const preview=rows.slice(0,100).map(r=>`<tr><td>${esc(r.budget_code||'')}</td><td>${esc(r.source)}</td><td>${esc(r.owner)}</td><td>${esc(r.category)}</td><td>${esc(r.subject)}</td><td class="num">${money(r.initial)}</td></tr>`).join('')||'<tr><td colspan="6" class="empty">沒有資料</td></tr>';
 return `<div class="note">新增 ${v.added_count||0} 筆、不變 ${v.unchanged_count||0} 筆；編號：新設定 ${v.code_new_count||0} 個科目、變更 ${v.code_changed_count||0} 個科目</div>${newOptions}${table(['預算編號','經費類別','單位','經費屬性','預算科目','初始預算'],preview,{key:'import:budget-preview',align:{初始預算:'right'}})}${rows.length>100?`<p class="hint">預覽前 100 列；共 ${rows.length} 列。</p>`:''}`;
}
function importWizardCanConfirm(w){return !(w.errors||[]).length}
function confirmImportWizard(){const w=S.importWizard;if(!w||!importWizardCanConfirm(w))return;if(w.kind==='budget')return confirmWizardBudget();if(w.kind==='expense')return confirmWizardExpense();return confirmWizardTransfer()}
async function confirmWizardBudget(){const w=S.importWizard,p=S.importPreview;if(!p)return;const additions=p.new_options||{},names={source:'經費類別',owner:'單位',subject:'預算科目',category:'經費屬性'},groups=Object.entries(names).filter(([k])=>additions[k]?.length),count=groups.reduce((n,[k])=>n+additions[k].length,0);if(count){const lines=[...groups.map(([k,label])=>`${label}：${additions[k].join('、')}`),'確認後會一併新增至本專案的「選項資料」。'];if(await choiceDialog({title:'匯入資料含有新選項',lines,buttons:[{label:'取消',value:'cancel',className:'ghost'},{label:'新增選項並匯入',value:'import',className:'primary'}],focus:'import'})!=='import')return}try{const r=await api({op:'import_budget',project_id:S.project,mode:w.mode,rows:p.rows,filenames:p.filenames,confirm_new_options:true});closeImportWizard();await load();const total=Number(proj()?.total_budget||0),allocated=budgets().reduce((s,x)=>s+Number(x.initial||0),0),remaining=total-allocated;const go=await choiceDialog({title:'預算匯入完成',lines:[`匯入 ${r.count} 筆`,`已編列：${money(allocated)} 元`,`尚未編列：${money(remaining)} 元`],buttons:[{label:'留在這裡',value:'stay',className:'ghost'},{label:'前往預算明細',value:'budget',className:'primary'}],focus:'budget'});if(go==='budget'){S.page='budget';saveRoute();render()}}catch(e){toast(e.message)}}
async function confirmWizardExpense(){const w=S.importWizard,p=S.expenseImportPreview;if(!p||w.submitting)return;const dup=p.duplicates||[];if(dup.length&&await choiceDialog({title:`有 ${dup.length} 列疑似重複核銷`,lines:['請核對預覽中的既有紀錄或檔內列號；若確實是不同支出，仍可匯入。'],buttons:[{label:'返回檢查',value:'return',className:'ghost'},{label:'仍要匯入',value:'import',className:'primary'}],focus:'import'})!=='import')return;const missing=p.rows.filter(x=>x.missing_budget_item),unique=[...new Map(missing.map(x=>[JSON.stringify([x.source,x.owner,x.subject,x.category]),x])).values()];if(unique.length&&!await showExpenseImportBudgetCreateConfirmation(missing,unique))return;w.submitError='';w.submitErrorAdvice='';w.submitWaiting=false;w.submitting=true;renderImportWizard();const waitTimer=setTimeout(()=>{if(S.importWizard===w&&w.submitting){w.submitWaiting=true;renderImportWizard()}},5000);let r;try{r=await api({op:'import_expenses',project_id:S.project,batch_mode:w.mode,rows:p.rows,filenames:p.filenames,confirm_missing_budget_items:unique.length>0,confirm_duplicates:dup.length>0})}catch(e){clearTimeout(waitTimer);w.submitting=false;w.submitWaiting=false;w.submitError=e.message;w.submitErrorAdvice=e.httpStatus?'系統已拒絕這批資料，資料未寫入。請按「上一步」修正問題後重新檢查。':'尚未收到伺服器回覆。請先到「核銷紀錄」確認是否已有資料，再決定是否重試，避免重複匯入。';renderImportWizard();$('#modalRoot [role="alert"]')?.focus();return}clearTimeout(waitTimer);w.submitWaiting=false;closeImportWizard();await load();toast(`已匯入 ${r.count} 筆核銷明細，建立 ${r.batch_count} 個批次${r.created_budget_count?`，新增 ${r.created_budget_count} 筆 0 元預算明細`:''}`)}
async function confirmWizardTransfer(){const p=S.transferImportPreview;if(!p)return;const dup=S.transferImportReview?.duplicates||[];if(dup.length&&await choiceDialog({title:`有 ${dup.length} 列疑似重複流用`,lines:['請核對預覽中的既有紀錄或檔內列號；若確實是不同次流用，仍可匯入。'],buttons:[{label:'返回檢查',value:'return',className:'ghost'},{label:'仍要匯入',value:'import',className:'primary'}],focus:'import'})!=='import')return;const missing=missingTransferTargets(p.rows);if(missing.length&&!await showTransferBudgetCreateConfirmation(missing))return;try{const r=await api({op:'import_transfers',project_id:S.project,rows:p.rows,confirm_missing_budget_items:missing.length>0,confirm_duplicates:dup.length>0});closeImportWizard();await load();toast(`已匯入 ${r.count} 筆流用紀錄${r.created_budget_count?`，建立 ${r.created_budget_count} 筆 0 元預算明細`:''}`)}catch(e){toast(e.message)}}
function closeModal(force=false){if(S.importWizard){closeImportWizard();return}const expenseForm=$('#expenseForm'),batchForm=$('#batchForm'),batchToReturn=Number(expenseForm?.dataset.savedBatchId||expenseForm?.dataset.returnBatchId||batchForm?.dataset.savedBatchId||batchForm?.dataset.returnBatchId||0);const after=closed=>{if(closed&&batchToReturn&&(S.data.batches||[]).some(batch=>Number(batch.id)===batchToReturn)&&!$('#modalRoot .modal'))expenseBatchPanel(batchToReturn);return closed};const result=closeModalCore(force);return result instanceof Promise?result.then(after):after(result)}



// A budget row can share its source, unit, and subject with another row when
// its attribute differs. Keep the attribute as the final disambiguating choice.
function budgetModal(id){const b=id?budgets().find(x=>x.id==id):{};modal(id?'編輯預算':'新增預算',`<form id="budgetForm" class="formgrid">${hidden('id',b.id||'')}${hidden('project_id',S.project)}${hidden('budget_code','')}${selectField('經費類別','source',b.source||'',sources,true,true)}${selectField('單位','owner',b.owner||'',optList('owner'),true,true)}${selectField('經費屬性','category',b.category||'',optList('category'),true,true)}${selectField('預算科目','subject',b.subject||'',optList('subject'),true,true)}<div class="field budget-code-field"><label>預算編號</label><div class="code-readout" id="budgetCodeReadout"></div></div>${field('初始預算','initial',b.initial??'',true,'number')}</form><p class="hint">選項建錯，或要一次建立、修改多筆，請到<button type="button" class="inline-link" onclick="openBudgetOptions()">「選項資料」</button>頁處理。</p>`,async()=>{await api({op:'budget_save',data:formData('#budgetForm')});if(id){closeModal();await load();toast('預算已儲存');return}await load();const f=$('#budgetForm');setChoiceValue(f.elements.subject,'');f.elements.initial.value='';f.elements.budget_code.value='';refreshBudgetCodeField(f);modalDirty=false;f.elements.subject.focus();toast('已儲存，可繼續新增');return false});
 const f=$('#budgetForm');
 f.addEventListener('change',()=>refreshBudgetCodeField(f));
 f.addEventListener('input',()=>refreshBudgetCodeField(f));
 refreshBudgetCodeField(f);
}
// #205: the code is shown, not typed. A combination without a code gets「設定編號」; the value is saved with the budget item.
function refreshBudgetCodeField(f){
 const readout=f?.querySelector('#budgetCodeReadout');
 if(!readout)return;
 const source=f.elements.source.value,category=f.elements.category.value,subject=f.elements.subject.value,pending=f.elements.budget_code;
 const key=JSON.stringify([source,category,subject]);
 if(pending.value&&f.dataset.codeCombo!==key)pending.value='';
 const saved=source&&category&&subject?budgetComboCode(source,category,subject):'';
 if(saved)pending.value='';
 // Re-render only when the shown state changes: a blur/change fired by pressing the button must not replace the button mid-click.
 const state=JSON.stringify([key,saved,pending.value,!!(source&&category&&subject)]);
 if(readout.dataset.state===state)return;
 readout.dataset.state=state;
 if(!source||!category||!subject){readout.innerHTML='<span class="muted">選完類別、屬性、科目後顯示</span>';return}
 if(saved){readout.textContent=saved;return}
 readout.innerHTML=pending.value?`${esc(pending.value)}　<button type="button" class="smallbtn" data-code-set>修改</button>`:`<span class="muted">尚未設定</span>　<button type="button" class="smallbtn" data-code-set>設定編號</button>`;
 readout.querySelector('[data-code-set]').onclick=async()=>{
  const value=await budgetCodeDialog({source,category,subject,code:pending.value});
  if(value===null)return;
  pending.value=value;f.dataset.codeCombo=key;modalDirty=true;
  refreshBudgetCodeField(f);
  readout.querySelector('[data-code-set]')?.focus();
 };
}
async function openBudgetOptions(){if(!await closeModal())return;S.page='options';if(S.optionTab==='codes')S.optionTab='owner';saveRoute();render()}

function showTransferBudgetCreateConfirmation(items){return new Promise(resolve=>{const back=document.createElement('div');back.className='modal-back expense-budget-confirm-back';const list=items.map(x=>`<li>${esc(x.source)}／${esc(x.to_owner)}／${esc(x.to_category)}／${esc(x.to_subject)}</li>`).join('');back.innerHTML=`<section class="modal expense-budget-confirm" role="alertdialog" aria-modal="true" aria-labelledby="transferBudgetConfirmTitle" tabindex="-1"><div class="modal-head"><h2 id="transferBudgetConfirmTitle">建立流入預算明細？</h2></div><p>以下流入單位尚無相符的預算明細；確認後會以初始預算 <b>0 元</b> 建立${items.length>1?` ${items.length} 筆`:'一筆'}明細，再儲存流用資料：</p><div class="expense-budget-confirm-items"><ul>${list}</ul></div><div class="expense-budget-confirm-actions"><button type="button" class="ghost" data-confirm="cancel">返回</button><button type="button" class="primary" data-confirm="accept">確認建立並儲存</button></div></section>`;const finish=value=>{document.removeEventListener('keydown',onKey,true);back.remove();$('#saveModal')?.focus();resolve(value)};const onKey=e=>{if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();finish(false)}else if(e.key==='Tab'&&back.contains(e.target)){const controls=[...back.querySelectorAll('button:not(:disabled)')],first=controls[0],last=controls.at(-1);if(e.shiftKey&&e.target===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&e.target===last){e.preventDefault();first.focus()}}};back.querySelector('[data-confirm="cancel"]').addEventListener('click',()=>finish(false));back.querySelector('[data-confirm="accept"]').addEventListener('click',()=>finish(true));document.addEventListener('keydown',onKey,true);$('#modalRoot').append(back);back.querySelector('[data-confirm="cancel"]').focus()});if(!confirmed&&save){save.disabled=false;save.focus()}return confirmed}
function missingTransferTargets(rows){const existing=new Set(budgets().map(x=>JSON.stringify([x.source,x.owner,x.subject,x.category]))),items=new Map();for(const x of rows||[]){const key=JSON.stringify([x.source,x.to_owner,x.to_subject,x.to_category]);if(!existing.has(key))items.set(key,{source:x.source,to_owner:x.to_owner,to_subject:x.to_subject,to_category:x.to_category})}return [...items.values()]}
function transferModal(id){
 const old=id?transfers().find(x=>x.id==id):null,src=old?.source||'',status=old?.status||'';
 const statusField='<div class="field full transfer-status-field"><label>狀態 '+marker(true)+'</label>'+choiceControl('status',status,['planned','executed'],'狀態',true,'transferStatusChoice',{planned:'規劃中',executed:'已流用'})+'<div class="hint" id="transferStatusHint"></div></div>';
 const body='<form id="transferForm" class="formgrid transfer-form-grid">'+hidden('id',old?.id||'')+hidden('project_id',S.project)+statusField+
  '<div class="transfer-date">'+field('1. 流用日期','date',old?.date||'',false,'date')+'</div>'+
  '<div class="transfer-source">'+selectField('2. 經費類別','source',src,sources,false)+'</div>'+
  '<div class="transfer-from-owner">'+selectField('3. 流出單位','from_owner',old?.from_owner||'',transferOutOwners(src,old,true),false)+'</div>'+
  '<div class="transfer-from-category">'+selectField('4. 流出經費屬性','from_category',old?.from_category||'',transferOutAttributes(src,old?.from_owner||'',old,true),false)+'</div>'+
  '<div class="transfer-from-subject">'+selectField('5. 流出預算科目','from_subject',old?.from_subject||'',transferOutSubjects(src,old?.from_owner||'',old?.from_category||'',old,true),false)+'</div>'+
  '<div class="transfer-to-owner">'+selectField('6. 流入單位','to_owner',old?.to_owner||'',src?optList('owner'):[],false)+'</div>'+
  '<div class="transfer-to-category">'+selectField('7. 流入經費屬性','to_category',old?.to_category||old?.from_category||'',optList('category'),false)+'</div>'+
  '<div class="transfer-to-subject">'+selectField('8. 流入預算科目','to_subject',old?.to_subject||'',src?optList('subject'):[],false)+'</div>'+
  '<div class="transfer-amount">'+field('9. 流用金額','amount',old?.amount??'',false,'number')+'</div>'+
  '<div class="field full transfer-limit-field"><div class="note" id="transferLimit">選擇流出項目後顯示可流出金額。</div></div>'+textarea('備註','note',old?.note||'')+'</form>';
  modal(id?'編輯經費流用':'新增經費流用',body,async()=>{
   const data=formData('#transferForm');
   const missing=data.status==='executed'&&!transferBudget(data.source,data.to_owner,data.to_category,data.to_subject)
    ?[{source:data.source,to_owner:data.to_owner,to_subject:data.to_subject,to_category:data.to_category}]:[];
   if(missing.length&&!await showTransferBudgetCreateConfirmation(missing))return false;
   const payload={op:'transfer_save',data,confirm_missing_budget_item:missing.length>0};
   let result=await api(payload);
   if(result.confirmation_required){
    const lines=result.overdraws.map(x=>`• ${x.owner}／${x.category}／${x.subject}：對帳餘額 ${money(x.before_balance)} → ${money(x.after_balance)} 元`);
    const buttons=[{label:'返回修改',value:'return',className:'ghost'},{label:'仍要儲存',value:'save',className:'primary'}];
    if(await choiceDialog({title:'編輯後對帳餘額為負',lines,buttons,focus:'save'})!=='save')return false;
    result=await api({...payload,confirm_overdraw:true});
    if(result.confirmation_required)throw Error('儲存確認未完成，請重新整理後再試。');
   }
   if(id){
    closeModal();
    await load();
    toast('經費流用已儲存');
    return
   }
   await load();
   const f=$('#transferForm');
   for(const name of ['status','source','from_owner','from_category','from_subject','to_owner','to_category','to_subject'])setChoiceValue(f.elements[name],'');
   for(const name of ['date','amount','note'])f.elements[name].value='';
   refresh();
   modalDirty=false;
   f.elements.status.focus();
   toast('已儲存，可繼續新增');
   return false
  },{headerButton:'<button type="button" class="transfer-budget-head-button" onclick="openTransferBudgetPanel()">檢視預算明細 ↗</button>'});
 const f=$('#transferForm');
 const requiredNames=['date','source','from_owner','from_category','from_subject','to_owner','to_category','to_subject','amount'];
 const setRequired=(name,required)=>{
  const input=f.elements[name];
  if(input)input.required=required;
  const label=input?.closest('.field')?.querySelector('label');
  if(label){
   label.querySelector('.field-mark')?.remove();
   label.insertAdjacentHTML('beforeend',marker(required));
  }
 };
 const refresh=()=>{
  const d=formData('#transferForm',false),planned=d.status==='planned',executed=d.status==='executed';
  requiredNames.forEach(name=>setRequired(name,executed));
  const hint=$('#transferStatusHint');
  if(hint)hint.textContent=planned?'規劃中的欄位可先留白。填齊流出項目和金額就會扣款，流入項目有相符的預算明細才會加回。':'';
  transferLimitCache=null;
  setChoiceOptions(f.elements.from_owner,d.source?transferOutOwners(d.source,old):[],d.source?'沒有可流出的單位':'請先選擇經費類別');
  setChoiceOptions(f.elements.from_category,d.source&&d.from_owner?transferOutAttributes(d.source,d.from_owner,old):[],d.from_owner?'沒有可流出的經費屬性':'請先選擇流出單位');
  const outSubjects=d.source&&d.from_owner&&d.from_category?transferOutSubjects(d.source,d.from_owner,d.from_category,old):[],outLabels=Object.fromEntries(outSubjects.map(subject=>[subject,`${subject}　可用 ${money(transferOutAvailable(transferBudget(d.source,d.from_owner,d.from_category,subject),old))}`]));
  setChoiceOptions(f.elements.from_subject,outSubjects,d.from_category?'沒有可流出的科目':'請先選擇流出屬性',null,outLabels);
  const canChooseTarget=planned||!!(d.source&&d.from_owner&&d.from_category);
  setChoiceOptions(f.elements.to_owner,canChooseTarget?optList('owner'):[],'請先完成流出經費屬性，或選擇規劃中');
  const targetCategories=d.from_category?[d.from_category]:(planned?optList('category'):[]);
  setChoiceOptions(f.elements.to_category,targetCategories,'請先選擇流入經費屬性');
  if(d.from_category&&d.to_category!==d.from_category)setChoiceValue(f.elements.to_category,d.from_category);
  let targets=d.to_category?transferTargetSubjects(d.source,d.to_category,old):[];
  if(d.to_owner===d.from_owner&&d.to_category===d.from_category)targets=targets.filter(x=>x!==d.from_subject);
  const targetDetails=d.to_owner?targets.map(subject=>{
   const item=transferBudget(d.source,d.to_owner,d.to_category,subject);
   const available=Number(item?.available_balance||0);
   const label=available<0?`⚠️需補 ${money(-available)}`:`可用 ${money(available)}`;
   return {subject,available,missing:!item,label:`${subject}　${label}`};
  }).sort((a,b)=>Number(a.missing)-Number(b.missing)||a.available-b.available||a.subject.localeCompare(b.subject,'zh-Hant'))
   :targets.map(subject=>({subject,label:subject}));
  targets=targetDetails.map(x=>x.subject);const targetLabels=d.to_owner?Object.fromEntries(targetDetails.map(x=>[x.subject,x.label])):{};
  setChoiceOptions(f.elements.to_subject,targets,d.to_category?'本專案尚無此經費屬性下的科目，請先到「預算明細」建立配對':'請先選擇流入經費屬性',null,targetLabels);
  showTransferLimit();
 };
 ['status','source','from_owner','from_category','from_subject','to_owner','to_category','to_subject'].forEach(name=>f.elements[name].addEventListener('change',()=>{
  if(name==='source'){['from_owner','from_category','from_subject','to_owner','to_category','to_subject'].forEach(k=>f.elements[k].value='')}
  if(name==='from_owner'){['from_category','from_subject','to_owner','to_category','to_subject'].forEach(k=>f.elements[k].value='')}
  if(name==='from_category'){f.elements.from_subject.value='';f.elements.to_category.value='';if(f.elements.from_category.value)setChoiceValue(f.elements.to_category,f.elements.from_category.value)}
  if(name==='from_subject'){f.elements.to_owner.value='';f.elements.to_subject.value=''}
  if(name==='to_owner')f.elements.to_subject.value='';
  if(name==='to_category')f.elements.to_subject.value='';
  refresh();
 }));
 f.elements.amount.addEventListener('input',showTransferLimit);
 refresh();
}
function openTransferBudgetPanel(){const f=$('#transferForm');if(!f)return;openBudgetPanel({source:choiceValue(f.elements.source),category:choiceValue(f.elements.from_category),from_owner:choiceValue(f.elements.from_owner),to_owner:choiceValue(f.elements.to_owner)})}
// #193 上限由後端試算（transfer_limit），畫面只顯示結果；改金額時不重算。
let transferLimitCache=null,transferLimitSeq=0,transferLimitTimer=null;
function showTransferLimit(){
 const d=formData('#transferForm',false),el=$('#transferLimit');
 if(!el)return;
 const complete=!!(d.source&&d.from_owner&&d.from_category&&d.from_subject),planned=d.status==='planned';
 if(!complete){el.textContent=planned?'流出項目尚未填齊，目前不會流出金額。':'請填妥流出預算明細，才能查看可流出金額。';return}
 if(!transferBudget(d.source,d.from_owner,d.from_category,d.from_subject)){el.textContent='找不到完全相符的流出預算明細，無法流出。';return}
 if(!planned&&!(d.to_owner&&d.to_category&&d.to_subject)){el.textContent='選好流出與流入科目後，這裡會顯示最多可流出多少。';return}
 const key=JSON.stringify(['id','status','date','source','from_owner','from_category','from_subject','to_owner','to_category','to_subject'].map(k=>d[k]||''));
 if(transferLimitCache?.key===key){paintTransferLimit(transferLimitCache.value);return}
 const seq=++transferLimitSeq;el.textContent='計算可流出金額…';clearTimeout(transferLimitTimer);
 transferLimitTimer=setTimeout(async()=>{
  try{const value=await api({op:'transfer_limit',data:{...d,project_id:S.project}});if(seq!==transferLimitSeq)return;transferLimitCache={key,value};paintTransferLimit(value)}
  catch(e){if(seq===transferLimitSeq)el.textContent=e.message}
 },150);
}
function paintTransferLimit(v){
 const el=$('#transferLimit'),form=$('#transferForm');if(!el||!form)return;
 if(v.max==null){el.textContent=v.message||'無法計算可流出金額';return}
 const amount=numericMoney(form.elements.amount),why=v.reason?(v.reason.startsWith('＝')?' '+v.reason:'：'+v.reason):'';
 let head=v.min>1?`金額可填 ${money(v.min)}～${money(v.max)} 元`:`最多可流出 ${money(v.max)} 元`,lines=[];
 if(v.retained&&amount===v.retained)head='保留原流用金額';
 else if(amount>v.max)head=`不能流出：最多 ${money(v.max)} 元，請改小金額`;
 else if(amount&&amount<v.min)head=`不能修改：最少 ${money(v.min)} 元，請改大金額`;
 if(v.min>1){lines.push(`・最多 ${money(v.max)}${why}`);lines.push(`・最少 ${money(v.min)}：${v.min_reason}`)}
 else if(v.reason)lines.push(v.reason);
 const bad=amount!==v.retained&&(amount>v.max||(amount&&amount<v.min));
 el.innerHTML=`<b class="${bad?'negative':''}">${esc(head)}</b>`+lines.map(x=>`<br><span class="transfer-limit-reason">${esc(x)}</span>`).join('');
}

// Import previews show the row number in the source file (header = row 1), matching error and duplicate messages.
function importRowLabel(x,i,rows){const row=Number(x._row_number)||i+2,multiFile=new Set(rows.map(r=>r._file).filter(Boolean)).size>1;return multiFile&&x._file?`${esc(x._file)}：${row}`:String(row)}
function importWizardPreviewRows(w){
 const v=w.review||{},rows=v.rows||[];let html='';
 if(w.kind==='expense'&&!(w.errors||[]).length){
  const preview=rows.map((x,i)=>{const eligible=w.mode==='merge'&&x.batch_description&&x.submitted_date,batch=eligible?`合併：${x.batch_description}（${showDate(x.submitted_date)}）`:w.mode==='merge'?'獨立批次（合併條件空白）':'獨立批次';return `<tr><td>${importRowLabel(x,i,rows)}</td><td>${esc(batch)}</td><td>${esc(showDate(x.submitted_date))}</td><td>${esc(showDate(x.voucher_date))}</td><td>${x.voided?'作廢':previewPendingState(x)?'待核銷':'已核銷'}</td><td>${esc(x.source)}</td><td>${esc(x.owner)}</td><td>${esc(x.category)}</td><td>${esc(x.subject)}</td><td class="num">${money(x.amount)}</td><td>${esc((x.payees||[]).map(p=>`${p.name} ${money(p.amount)}`).join('；'))}</td><td>${esc(x.note)}</td></tr>`}).join('');
  html=`<label>批次處理方式 <select id="wizardExpenseBatchMode"><option value="separate" ${w.mode==='separate'?'selected':''}>每列獨立成批次</option><option value="merge" ${w.mode==='merge'?'selected':''}>合併批次說明與登錄日期均相同的資料</option></select></label>${table(['列次','預計批次','登錄日期','憑證日期','狀態','經費類別','單位','經費屬性','預算科目','核銷金額','付款對象','備註'],preview||'<tr><td colspan="12" class="empty">沒有資料</td></tr>')}`;
 }else if(w.kind==='transfer'&&!(w.errors||[]).length){
  const preview=rows.map((x,i)=>`<tr><td>${importRowLabel(x,i,rows)}</td><td>${esc(showDate(x.date))}</td><td>${esc(x.source)}</td><td>${esc(x.from_owner)}</td><td>${esc(x.from_category)}</td><td>${esc(x.from_subject)}</td><td>${esc(x.to_owner)}</td><td>${esc(x.to_category)}</td><td>${esc(x.to_subject)}${x.missing_budget_item?'<div class="badge pending">匯入前將詢問是否建立 0 元預算明細</div>':''}</td><td class="num">${money(x.amount)}</td><td>${esc(x.note||'')}</td></tr>`).join('');
  html=table(['列次','流用日期','經費類別','流出單位','流出經費屬性','流出預算科目','流入單位','流入經費屬性','流入預算科目','金額','備註'],preview||'<tr><td colspan="11" class="empty">沒有資料</td></tr>');
 }else return budgetImportPreviewRows(w);
 if(rows.some(x=>x.duplicate_matches?.length)){
  const wrapper=document.createElement('div');wrapper.innerHTML=html;
  wrapper.querySelectorAll('tbody tr').forEach((tr,i)=>{const matches=rows[i]?.duplicate_matches||[];if(!matches.length)return;const details=matches.map(x=>x.id?`既有資料（${showDate(x.date)}，${x.source}／${x.from_owner?`${x.from_owner}／${x.from_category}／${x.from_subject} → ${x.to_owner}／${x.to_category}／${x.to_subject}`:`${x.owner}／${x.category}／${x.subject}`}，${money(x.amount)} 元）`:`${x.file} 第 ${x.row} 列`).join('；');tr.lastElementChild?.insertAdjacentHTML('beforeend',`<div class="badge pending">疑似重複：${esc(details)}</div>`)});
  html=wrapper.innerHTML;
 }
 return html;
}
document.addEventListener('change',e=>{if(e.target?.id==='wizardExpenseBatchMode'&&S.importWizard){S.importWizard.mode=e.target.value;renderImportWizard()}});
function clearListFilters(kind){if(kind==='budget'){['sourceFilter','categoryFilter','subjectFilter','ownerFilter','budgetSearch'].forEach(id=>{const el=$('#'+id);if(el)el.value=''});S.budgetStatus='normal'}else if(kind==='expenses'){['expSource','expCategory','expSubject','expOwner','expSearch'].forEach(id=>{const el=$('#'+id);if(el)el.value=''});}else if(kind==='transfers'){clearTransferFilters();return}render()}
let listSearchTimer=0;
function scheduleLiveListSearch(input){if(!input||input.dataset.listSearchComposing==='true')return;clearTimeout(listSearchTimer);const id=input.id,start=input.selectionStart,end=input.selectionEnd;listSearchTimer=setTimeout(()=>{const current=$('#'+id);if(!current)return;if(id==='transferSearch')searchTransfers();else render();const restored=$('#'+id);if(!restored)return;restored.focus({preventScroll:true});if(Number.isInteger(start)&&Number.isInteger(end))restored.setSelectionRange(start,end)},220)}
const liveListSearchSelector='#budgetSearch,#expSearch,#transferSearch';
document.addEventListener('compositionstart',e=>{if(e.target?.matches?.(liveListSearchSelector))e.target.dataset.listSearchComposing='true'});
document.addEventListener('compositionend',e=>{if(!e.target?.matches?.(liveListSearchSelector))return;e.target.dataset.listSearchComposing='false';scheduleLiveListSearch(e.target)});
document.addEventListener('input',e=>{if(e.target?.matches?.(liveListSearchSelector))scheduleLiveListSearch(e.target)});

// 核銷可選本專案的完整選項；缺少預算明細時，先取得使用者確認再建立 0 元項目。
async function showExpenseBudgetCreateConfirmation(data){const save=$('#saveModal');if(save)save.disabled=true;const confirmed=await new Promise(resolve=>{const back=document.createElement('div');back.className='modal-back expense-budget-confirm-back';back.innerHTML=`<section class="modal expense-budget-confirm" role="alertdialog" aria-modal="true" aria-labelledby="expenseBudgetConfirmTitle" aria-describedby="expenseBudgetConfirmMessage" tabindex="-1"><div class="modal-head"><h2 id="expenseBudgetConfirmTitle">建立預算明細並儲存核銷？</h2></div><p id="expenseBudgetConfirmMessage">此核銷項目尚無相符的預算明細：<br><b>${esc(data.source)}／${esc(data.owner)}／${esc(data.category)}／${esc(data.subject)}</b></p><p>確認後，系統會建立初始預算為 <b>0 元</b> 的明細，並儲存這筆核銷紀錄。此筆金額仍受經費類別、單位及專案總額上限控管。</p><div class="expense-budget-confirm-actions"><button type="button" class="ghost" data-confirm="cancel">返回核銷表單</button><button type="button" class="primary" data-confirm="accept">確認建立並儲存</button></div></section>`;const related=budgets().filter(x=>x.source===data.source&&x.owner===data.owner&&x.category===data.category);back.querySelector('#expenseBudgetConfirmMessage')?.insertAdjacentHTML('afterend',`<p>此單位／類別／屬性已編列科目：${related.length?related.map(x=>esc(x.subject)).join('、'):'無'}</p>`);const finish=value=>{document.removeEventListener('keydown',onKey,true);back.remove();$('#saveModal')?.focus();resolve(value)};const onKey=e=>{if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();finish(false)}else if(e.key==='Tab'&&back.contains(e.target)){const controls=[...back.querySelectorAll('button:not(:disabled)')],first=controls[0],last=controls.at(-1);if(e.shiftKey&&e.target===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&e.target===last){e.preventDefault();first.focus()}}};back.querySelector('[data-confirm="cancel"]').addEventListener('click',()=>finish(false));back.querySelector('[data-confirm="accept"]').addEventListener('click',()=>finish(true));document.addEventListener('keydown',onKey,true);$('#modalRoot').append(back);back.querySelector('[data-confirm="cancel"]').focus()});if(!confirmed&&save){save.disabled=false;save.focus()}return confirmed}

function showExpenseImportBudgetCreateConfirmation(rows,items){return new Promise(resolve=>{const back=document.createElement('div');back.className='modal-back expense-budget-confirm-back';back.innerHTML=`<section class="modal expense-budget-confirm" role="alertdialog" aria-modal="true" aria-labelledby="expenseImportBudgetConfirmTitle" aria-describedby="expenseImportBudgetConfirmMessage" tabindex="-1"><div class="modal-head"><h2 id="expenseImportBudgetConfirmTitle">建立 0 元預算明細並匯入？</h2></div><p id="expenseImportBudgetConfirmMessage">預覽中有 <b>${rows.length}</b> 列找不到完全相符的預算明細，將建立 <b>${items.length}</b> 筆初始預算為 <b>0 元</b> 的明細，再匯入核銷紀錄。</p><div class="expense-budget-confirm-items"><ul>${items.map(x=>`<li>經費類別「${esc(x.source)}」／單位「${esc(x.owner)}」／預算科目「${esc(x.subject)}」／經費屬性「${esc(x.category)}」</li>`).join('')}</ul></div><p>新增的 0 元明細不會增加核銷上限；核銷仍須符合專案、經費類別及單位上限。詳細列次與內容可在上一個預覽畫面查看。</p><div class="expense-budget-confirm-actions"><button type="button" class="ghost" data-confirm="cancel">返回檢查預覽</button><button type="button" class="primary" data-confirm="accept">確認建立並匯入</button></div></section>`;const finish=value=>{document.removeEventListener('keydown',onKey,true);back.remove();$('#modalRoot .import-wizard-actions .primary')?.focus();resolve(value)};const onKey=e=>{if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();finish(false)}else if(e.key==='Tab'&&back.contains(e.target)){const controls=[...back.querySelectorAll('button:not(:disabled)')],first=controls[0],last=controls.at(-1);if(e.shiftKey&&e.target===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&e.target===last){e.preventDefault();first.focus()}}};back.querySelector('[data-confirm="cancel"]').addEventListener('click',()=>finish(false));back.querySelector('[data-confirm="accept"]').addEventListener('click',()=>finish(true));document.addEventListener('keydown',onKey,true);$('#modalRoot').append(back);back.querySelector('[data-confirm="accept"]').focus()})}
function expenseModal(id,batchId,newBatch=null,returnToBatch=false){
 let pendingNewBatch=newBatch;
 const e=id?expenses().find(x=>x.id==id):{},pays=id?(S.data.payees[e.id]||[]):[],bid=batchId||e.batch_id||'',batch=(S.data.batches||[]).find(x=>x.id==bid),categories=expenseCategories(e.source||'',e.owner||''),subjects=expenseSubjects(e.source||'',e.owner||'',e.category||'');
 const batchNote=pendingNewBatch?'':bid?`紙本批次 · 登錄日期：${batch?.submitted_date?esc(showDate(batch.submitted_date)):'尚未填寫（待核銷）'}`:'';
 modal(id?'編輯核銷項目':'新增核銷項目',`<form id="expenseForm" class="formgrid">${hidden('id',e.id||'')}${hidden('project_id',S.project)}${hidden('batch_id',bid)}${batchNote?`<div class="field full"><div class="note" id="expenseBatchNote">${batchNote}</div></div>`:''}${field('憑證日期','voucher_date',e.voucher_date||'',false,'date')}${selectField('1. 經費類別','source',e.source||'',sources,true)}${selectField('2. 單位','owner',e.owner||'',expenseOwners(e.source||''),true)}${selectField('3. 經費屬性','category',e.category||'',categories,true)}${selectField('4. 預算科目','subject',e.subject||'',subjects,true)}${field('核銷金額','amount',e.amount??'',true,'number')}<div class="field full"><div id="expenseLimit" class="note">選擇單位後顯示可核銷上限。</div></div><div class="field full"><label>付款對象 <span class="field-mark optional">選填</span></label><ul class="hint hint-list"><li>付款分配金額合計需等於核銷金額</li><li>付款對象名稱不可含「;」或「；」</li></ul><div class="payee-head"><span>付款對象</span><span>分配金額</span></div><div id="payeeRows">${pays.map(payeeRow).join('')}</div><button type="button" class="secondary" onclick="addPayee()">＋ 加一位付款對象</button><div class="hint" id="payeeSum"></div></div>${textarea('用途／備註','note',e.note||'')}</form>`,async()=>{});
 const f=$('#expenseForm');
 if(returnToBatch&&batchId)f.dataset.returnBatchId=String(batchId);
 if(pendingNewBatch)f.dataset.newBatchSubmittedDate=pendingNewBatch.submitted_date||'';
 f.elements.source.addEventListener('change',()=>{f.elements.owner.value='';f.elements.category.value='';f.elements.subject.value='';updateExpenseOwners();updateExpenseLimit()});
 f.elements.owner.addEventListener('change',()=>{f.elements.category.value='';f.elements.subject.value='';updateExpenseCategories();updateExpenseSubjects('');updateExpenseLimit()});
 f.elements.category.addEventListener('change',()=>{f.elements.subject.value='';updateExpenseSubjects('');updateExpenseLimit()});
 f.elements.subject.addEventListener('change',updateExpenseLimit);
 f.elements.amount.addEventListener('input',()=>{updatePayeeSum();updateExpenseLimit()});
 f.elements.voucher_date.addEventListener('input',updateExpenseLimit);
 setChoiceOptions(f.elements.owner,expenseOwners(e.source||''),'請先選擇經費類別');setChoiceOptions(f.elements.category,categories,'請先選擇單位');updateExpenseSubjects();updatePayeeSum();updateExpenseLimit();
 $('#saveModal').onclick=async()=>{
  const btn=$('#saveModal');if(btn.disabled)return;if(!f.checkValidity()){f.reportValidity();return}
  const d=formData('#expenseForm');d.payees=$$('#payeeRows .payee-row').map(r=>({name:r.querySelector('[name="payee_name"]').value,amount:r.querySelector('[name="payee_amount"]').value}));
  if(pendingNewBatch)d.new_batch=pendingNewBatch;
  const matched=budgets().some(x=>x.source===d.source&&x.owner===d.owner&&x.category===d.category&&x.subject===d.subject);
  if(!matched&&!await showExpenseBudgetCreateConfirmation(d))return;if(!matched)d.create_missing_budget=true;
  btn.disabled=true;modalSaving=true;
  try{
   let result=await api({op:'expense_save',data:d});
   if(result.confirmation_required&&result.reason==='subject_overspend'){
    const batchLine=result.new_batch?'改存待核銷會清空本批登錄日期。':`改存待核銷會清空本批登錄日期，本批 ${result.batch_item_count} 筆都會變成待核銷。`;
    const choice=await choiceDialog({title:`「${result.subject}」會超支 ${money(result.excess)} 元`,lines:['存成已核銷後會超支。',batchLine],buttons:[{label:'改存待核銷',value:'pending',className:'secondary'},{label:'仍存已核銷',value:'confirmed',className:'primary'},{label:'返回修改',value:'return',className:'ghost'}]});
    if(choice!=='pending'&&choice!=='confirmed'){modalSaving=false;return}
    result=await api({op:'expense_save',data:d,...(choice==='pending'?{clear_batch_date:true}:{overspend_confirmed:true})});
   }
   if(!id){
    const savedBatchId=Number(result.batch_id||d.batch_id);
    if(savedBatchId){f.elements.batch_id.value=String(savedBatchId);f.dataset.savedBatchId=String(savedBatchId);pendingNewBatch=null;delete f.dataset.newBatchSubmittedDate}
    f.elements.voucher_date.value='';
    for(const name of ['source','owner','category','subject'])setChoiceValue(f.elements[name],'');
    f.elements.amount.value='';f.elements.note.value='';
    $$('#payeeRows .payee-row').forEach(row=>row.remove());
    $$('#expenseForm input, #expenseForm textarea').forEach(input=>input.setCustomValidity(''));
    modalDirty=false;modalSaving=false;
    f.elements.voucher_date.focus({preventScroll:true});
    toast('已儲存，可繼續新增');
    await load();
    if(f.isConnected){
     const savedBatch=(S.data.batches||[]).find(x=>Number(x.id)===savedBatchId);
     if(savedBatchId&&$('#expenseBatchNote'))$('#expenseBatchNote').textContent=`紙本批次 · 登錄日期：${savedBatch?.submitted_date?showDate(savedBatch.submitted_date):'尚未填寫（待核銷）'}`;
     updateExpenseOwners();updateExpenseCategories();updateExpenseSubjects('');updatePayeeSum();updateExpenseLimit();
    }else if(savedBatchId&&$('#modalRoot h2')?.textContent===`核銷批次：${(S.data.batches||[]).find(x=>Number(x.id)===savedBatchId)?.description||'登錄日期'}`){
     expenseBatchPanel(savedBatchId);
    }
    return
   }
   modalSaving=false;closeModalCore(true);await load();if(returnToBatch)expenseBatchPanel(batchId);else toast('核銷項目已儲存')
  }
  catch(err){modalSaving=false;toast(err.message)}finally{if(btn.isConnected)btn.disabled=false}
 }
}
function activeOverlayDialog(){return $('#modalRoot .dependency-detail-dialog')||$('.email-message-layer .email-flow-dialog')||$('.email-preview-layer .email-flow-dialog')||$('.email-flow-backdrop .email-flow-dialog')||$('#modalRoot .expense-budget-confirm')||$('#modalRoot .modal')}

startApp();
