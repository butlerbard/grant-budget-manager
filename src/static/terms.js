// 名詞表同時供主畫面與「檢視預算明細」視窗使用。
const termHelp={
 '待核銷':'日期還沒填齊，或登錄日期還沒到的支出。還沒完成核銷，但會先占用額度。',
 '帳面餘額':'預算扣掉已核銷和待核銷，也就是實際花費後還剩多少；還沒執行的規劃流用不算在內。',
 '專案總額剩餘':'專案經費總額扣掉已核銷和待核銷，還剩多少；包含還沒編進預算明細的金額。',
 '可用餘額':'這一列（科目、單位或合計）還能花多少：預算扣掉已核銷、待核銷和規劃中的流出；已有規劃流用補足的超支不再算負數。實際上限以表單提示為準。',
 '估算母數':'每筆預算明細的可用餘額，負數以 0 計。',
 '差額':'逐筆加總保費（各明細四捨五入後加總）減整組直接算（母數合計乘倍率後四捨五入），來自四捨五入；兩種金額供自行判斷。',
 '規劃中':'還在等核准的流用，錢還沒移動；流出的金額會先保留，不能拿去花。',
 '真實執行率':'已核銷 ÷ 這一列的流用後預算。名稱標「占專案總額」時（首頁、總覽卡片、折線圖），改除以專案經費總額，代表整個專案的進度。預算為 0 卻有支出時顯示「超支」。',
 '預估執行率':'已核銷加待核銷 ÷ 這一列的流用後預算；超過 100% 表示帳面已超支，可用餘額旁有 ⚠️ 代表已有規劃流用補足。名稱標「占專案總額」時（首頁、總覽卡片、折線圖），改除以專案經費總額。預算為 0 卻有支出時顯示「超支」。'
};
let termHelpBox=null,termHelpTrigger=null,termHelpPinned=false,termHoverTimer=null,termHideTimer=null;
function closeTermHelp(){clearTimeout(termHoverTimer);clearTimeout(termHideTimer);termHelpBox?.remove();termHelpBox=null;termHelpTrigger=null;termHelpPinned=false;document.querySelectorAll('.term-trigger[aria-expanded="true"]').forEach(x=>x.setAttribute('aria-expanded','false'))}
// 滑鼠停 0.3 秒或鍵盤移到名詞上就顯示，移開就收；點一下固定顯示（觸控螢幕也能用），再點或按 Esc 關閉。
function showTermHelp(trigger,pinned){
 if(termHelpBox&&termHelpTrigger===trigger){termHelpPinned=termHelpPinned||pinned;return}
 closeTermHelp();
 const box=document.createElement('div');box.className='term-help-box';box.setAttribute('role','note');box.textContent=trigger.dataset.help||termHelp[trigger.dataset.term]||'';
 document.body.append(box);
 const rect=trigger.getBoundingClientRect();
 box.style.left=`${Math.max(12,Math.min(rect.left,innerWidth-box.offsetWidth-12))}px`;
 box.style.top=`${Math.max(12,Math.min(rect.bottom+6,innerHeight-box.offsetHeight-12))}px`;
 trigger.setAttribute('aria-expanded','true');termHelpBox=box;termHelpTrigger=trigger;termHelpPinned=pinned;
}
function toggleTermHelp(trigger){clearTimeout(termHoverTimer);if(termHelpBox&&termHelpTrigger===trigger&&termHelpPinned){closeTermHelp();return}showTermHelp(trigger,true)}
function scheduleTermHide(){clearTimeout(termHideTimer);termHideTimer=setTimeout(()=>{if(termHelpBox&&!termHelpPinned)closeTermHelp()},200)}
function makeTermTrigger(term,icon=false){
 const trigger=document.createElement(icon?'button':'span');
 trigger.className=`term-trigger${icon?' term-help-icon':''}`;
 if(icon){trigger.type='button';trigger.textContent='?'}
 else{trigger.setAttribute('role','button');trigger.setAttribute('tabindex','0');trigger.textContent=term}
 trigger.setAttribute('aria-label',`${term}，點開說明`);
 trigger.setAttribute('aria-expanded','false');trigger.dataset.term=term;
 return trigger;
}
function attachTermHelp(root){
 const seen=new Set(),terms=Object.keys(termHelp);
 root.querySelectorAll('thead th,[role="tab"],.status-tab,.card .label,.card .sub,.panel-title h2,.hint').forEach(container=>{
  const walker=document.createTreeWalker(container,NodeFilter.SHOW_TEXT),nodes=[];
  while(walker.nextNode())nodes.push(walker.currentNode);
  nodes.forEach(node=>{
   if(!node.nodeValue.trim()||node.parentElement.closest('.term-trigger'))return;
   const interactive=node.parentElement.closest('button,a,[role="tab"],.sort-button');
   if(interactive){
    for(const term of terms){if(!seen.has(term)&&node.nodeValue.includes(term)){interactive.after(makeTermTrigger(term,true));seen.add(term)}}
    return;
   }
   let remaining=node.nodeValue,changed=false;const fragment=document.createDocumentFragment();
   while(remaining){
    const found=terms.map(term=>({term,index:seen.has(term)?-1:remaining.indexOf(term)})).filter(x=>x.index>=0).sort((a,b)=>a.index-b.index||b.term.length-a.term.length)[0];
    if(!found)break;
    fragment.append(document.createTextNode(remaining.slice(0,found.index)));
    fragment.append(makeTermTrigger(found.term));seen.add(found.term);changed=true;
    remaining=remaining.slice(found.index+found.term.length);
   }
   if(changed){fragment.append(document.createTextNode(remaining));node.replaceWith(fragment)}
  });
 });
}
document.addEventListener('click',event=>{
 const trigger=event.target.closest?.('.term-trigger');
 if(trigger){event.preventDefault();event.stopPropagation();toggleTermHelp(trigger)}
 else if(termHelpBox&&!event.target.closest('.term-help-box'))closeTermHelp();
},true);
document.addEventListener('keydown',event=>{
 const trigger=event.target.closest?.('.term-trigger');
 if(trigger&&(event.key==='Enter'||event.key===' ')){event.preventDefault();event.stopImmediatePropagation();toggleTermHelp(trigger)}
 else if(event.key==='Escape'&&termHelpBox){event.preventDefault();event.stopImmediatePropagation();closeTermHelp()}
},true);
document.addEventListener('mouseover',event=>{
 const trigger=event.target.closest?.('.term-trigger');
 if(trigger){clearTimeout(termHideTimer);if(termHelpTrigger===trigger||termHelpPinned)return;clearTimeout(termHoverTimer);termHoverTimer=setTimeout(()=>showTermHelp(trigger,false),300)}
 else if(event.target.closest?.('.term-help-box'))clearTimeout(termHideTimer);
});
document.addEventListener('mouseout',event=>{
 const from=event.target.closest?.('.term-trigger,.term-help-box');if(!from)return;
 if(event.relatedTarget&&from.contains(event.relatedTarget))return;
 clearTimeout(termHoverTimer);scheduleTermHide();
});
document.addEventListener('focusin',event=>{const trigger=event.target.closest?.('.term-trigger');if(trigger&&trigger.matches(':focus-visible')&&!termHelpPinned)showTermHelp(trigger,false)});
document.addEventListener('focusout',event=>{if(event.target.closest?.('.term-trigger'))scheduleTermHide()});
