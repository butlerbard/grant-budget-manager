// 名詞表同時供主畫面與「檢視預算明細」視窗使用。
const termHelp={
 '已核銷':'登錄日期已到、兩個日期都填齊且未作廢的支出，會計入已使用金額。',
 '待核銷':'日期未填齊或登錄日期還沒到的支出，尚未完成核銷，但會先占用額度。',
 '作廢':'保留這筆紀錄供查核，金額不計入支出，也不占用額度。',
 '規劃中':'先記下準備移動的預算，尚未正式生效；填齊流出資料時會先保留流出額度。',
 '已流用':'預算已正式從流出科目移到流入科目，會計入報表。',
 '已鎖定':'這筆流用暫時不能編輯或刪除；先解鎖才能修改。',
 '流用後預算':'初始預算加上已流用的流入，再扣掉已流用的流出。',
 '可用餘額':'流用後預算扣除已核銷、待核銷和規劃流出後，這個科目還可使用的金額。實際上限以表單提示為準。',
 '公司帳上限':'以已正式入帳的金額計算的科目上限；待核銷尚未入帳，不會先扣掉。',
 '真實執行率':'已核銷金額 ÷ 專案經費總額；顯示已完成核銷的使用比例。',
 '預估執行率':'已核銷與待核銷金額合計 ÷ 專案經費總額；顯示把待核銷算進去後的使用比例。'
};
let termHelpBox=null;
function closeTermHelp(){termHelpBox?.remove();termHelpBox=null;document.querySelectorAll('.term-trigger[aria-expanded="true"]').forEach(x=>x.setAttribute('aria-expanded','false'))}
function toggleTermHelp(trigger,term){
 if(termHelpBox&&trigger.getAttribute('aria-expanded')==='true'){closeTermHelp();return}
 closeTermHelp();
 const box=document.createElement('div');box.className='term-help-box';box.setAttribute('role','note');box.textContent=termHelp[term];
 document.body.append(box);
 const rect=trigger.getBoundingClientRect();
 box.style.left=`${Math.max(12,Math.min(rect.left,innerWidth-box.offsetWidth-12))}px`;
 box.style.top=`${Math.max(12,Math.min(rect.bottom+6,innerHeight-box.offsetHeight-12))}px`;
 trigger.setAttribute('aria-expanded','true');termHelpBox=box;
}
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
 if(trigger){event.preventDefault();event.stopPropagation();toggleTermHelp(trigger,trigger.dataset.term)}
 else if(termHelpBox&&!event.target.closest('.term-help-box'))closeTermHelp();
},true);
document.addEventListener('keydown',event=>{
 const trigger=event.target.closest?.('.term-trigger');
 if(trigger&&(event.key==='Enter'||event.key===' ')){event.preventDefault();event.stopImmediatePropagation();toggleTermHelp(trigger,trigger.dataset.term)}
 else if(event.key==='Escape'&&termHelpBox){event.preventDefault();event.stopImmediatePropagation();closeTermHelp()}
},true);
