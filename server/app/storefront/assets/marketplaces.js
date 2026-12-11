'use strict';
(() => {
  const nav=document.querySelector('#marketplace-links');if(!nav)return;
  const label=document.createElement('strong');label.textContent='Мы на маркетплейсах';nav.append(label);
  fetch('/api/v1/editorial',{cache:'no-store',credentials:'same-origin'}).then(r=>{if(!r.ok)throw Error('feed');return r.json();}).then(data=>{
    for(const market of Array.isArray(data.marketplaces)?data.marketplaces:[]){
      if(!market||typeof market.name!=='string'||typeof market.url!=='string')continue;
      try{const u=new URL(market.url);if(u.protocol!=='https:'||!['ozon.ru','www.ozon.ru','wildberries.ru','www.wildberries.ru','market.yandex.ru','avito.ru','www.avito.ru'].includes(u.hostname))continue;
        const a=document.createElement('a');a.textContent=market.name;a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';nav.append(a);
      }catch(_){/* Invalid destinations are not shown. */}
    }
  }).catch(()=>{label.textContent='Магазины временно недоступны';});
})();
