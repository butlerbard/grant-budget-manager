(function(){
  // 目錄高亮目前章節
  var links=[].slice.call(document.querySelectorAll('.toc a')),map={};
  links.forEach(function(a){map[a.getAttribute('href').slice(1)]=a});
  var headings=[].slice.call(document.querySelectorAll('main section[id],main h3[id]'));
  if(headings.length){
    var active=function(){
      var current=headings[0];
      headings.forEach(function(heading){if(heading.getBoundingClientRect().top<=window.innerHeight*.28)current=heading});
      links.forEach(function(a){a.removeAttribute('aria-current')});
      if(map[current.id])map[current.id].setAttribute('aria-current','true');
    };
    window.addEventListener('scroll',active,{passive:true});
    window.addEventListener('resize',active);
    active();
  }
  // 複製按鈕
  document.querySelectorAll('[data-copy]').forEach(function(b){
    b.addEventListener('click',function(){
      var done=function(t){var old=b.textContent;b.textContent=t;setTimeout(function(){b.textContent=old},1400)};
      var fallback=function(){
        var input=document.createElement('textarea');
        input.value=b.dataset.copy;
        input.setAttribute('readonly','');
        input.style.position='fixed';
        input.style.opacity='0';
        document.body.appendChild(input);
        input.select();
        var copied=false;
        try{copied=document.execCommand('copy')}catch(e){}
        input.remove();
        done(copied?'已複製':'請手動複製');
      };
      if(navigator.clipboard&&navigator.clipboard.writeText){
        navigator.clipboard.writeText(b.dataset.copy).then(function(){done('已複製')},fallback);
      }else fallback();
    });
  });
})();
