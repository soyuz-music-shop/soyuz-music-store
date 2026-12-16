'use strict';
(() => {
 const button=document.querySelector('#account-button'),label=document.querySelector('#account-label'),panel=document.querySelector('#profile-panel'),status=document.querySelector('#profile-status');
 if(!button||!label||!panel||!status)return;
 let mode='unknown',generation=0,busy=false,pending=null;
 const nameDisplay=document.querySelector('#profile-name-display');
 const csrf=()=>document.cookie.split(';').map(s=>s.trim()).find(s=>s.startsWith('__Host-soyuz-csrf='))?.slice('__Host-soyuz-csrf='.length)||null;
 const valid=t=>typeof t==='string'&&/^[A-Za-z0-9_-]{43}$/.test(t);
 const announce=t=>{status.textContent=t;status.hidden=!t;};
 function close(focus=false){panel.hidden=true;button.setAttribute('aria-expanded','false');announce('');if(focus)button.focus();}
 function render(next,name='',first,last){mode=next;nameDisplay.textContent=next==='account'&&typeof name==='string'&&name.trim()?name.trim():'Профиль';label.textContent=next==='account'?'Профиль':'Войти';const named=next==='account'&&[first,last].every(v=>typeof v==='string'&&v.trim());
 label.classList.toggle('has-name',named);
 button.title='';
 if(named){
   label.replaceChildren();
   for(const value of [first,last]){
     const line=document.createElement('span'), chars=Array.from(value);
     line.textContent=chars.length>20?chars.slice(0,19).join('')+'…':value;
     label.append(line);
   }
   button.title=nameDisplay.textContent=first+' '+last;
 }
 button.setAttribute('aria-label',button.title||label.textContent);if(next==='account'){button.setAttribute('aria-controls',panel.id);button.setAttribute('aria-expanded',String(!panel.hidden));}else{close();button.removeAttribute('aria-controls');button.removeAttribute('aria-expanded');}}
 async function request(path,data,t){const headers={Accept:'application/json'};if(data!==undefined){headers['Content-Type']='application/json';headers['X-CSRF-Token']=t;}const r=await fetch('/api/v1/account/'+path,{method:data===undefined?'GET':'POST',credentials:'same-origin',cache:'no-store',redirect:'error',headers,body:data===undefined?undefined:JSON.stringify(data)});const j=await r.json();return {r,j};}
 function refresh(){if(busy)return Promise.resolve(mode);if(pending)return pending;const g=++generation,t=csrf();const work=(async()=>{try{const {r,j}=await request('me');if(g!==generation||t!==csrf())return 'unknown';if(r.ok&&j.ok===true&&typeof j.account?.id==='string'&&valid(t))render('account',j.account.name,j.account.first_name,j.account.last_name);else if(r.status===401&&j.error==='unauthenticated')render('guest');else render('unknown');}catch(_){if(g===generation)render('unknown');}return mode;})();pending=work;void work.finally(()=>{if(pending===work)pending=null;});return work;}
 function changed(){generation++;pending=null;render('unknown');void refresh();}
 button.addEventListener('click',async()=>{if(busy)return;if(!panel.hidden){close();return;}const next=await refresh();if(next!=='account'){location.assign('/account.html');return;}panel.hidden=false;button.setAttribute('aria-expanded','true');});
 panel.addEventListener('click',async e=>{const action=e.target.closest('[data-profile-action]');if(!action||busy)return;const key=action.dataset.profileAction;if(key==='orders'){close();location.assign('/account.html?section=orders');return;}if(key==='favorites'){const fav=document.querySelector('#favorites-button');if(!fav||fav.disabled){announce('Избранное обновляется. Попробуйте еще раз.');return;}close();if(fav.getAttribute('aria-pressed')==='true')document.querySelector('#catalog').scrollIntoView();else fav.click();return;}if(key==='waitlist'||key==='subscriptions'){close();window.dispatchEvent(new CustomEvent('soyuz-profile-preferences',{detail:key}));return;}if(key==='notifications'){close();document.querySelector('#notification-button').click();return;}if(key!=='logout')return;busy=true;action.disabled=true;const t=csrf();generation++;pending=null;try{if(!valid(t))throw Error();const {r,j}=await request('logout',{},t);if(!r.ok||j.ok!==true)throw Error();render('guest');try{localStorage.setItem('soyuz-account-change-v1',crypto.randomUUID());}catch(_){}window.dispatchEvent(new Event('soyuz-account-change'));button.focus();}catch(_){announce('Не удалось выйти. Попробуйте еще раз.');}finally{busy=false;action.disabled=false;void refresh();}});
 document.addEventListener('pointerdown',e=>{if(!panel.hidden&&!panel.contains(e.target)&&!button.contains(e.target))close();});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!panel.hidden){e.preventDefault();close(true);}});
 window.addEventListener('soyuz-account-change',changed);window.addEventListener('storage',e=>{if(e.key==='soyuz-account-change-v1')changed();});window.addEventListener('pageshow',e=>{if(e.persisted)changed();});window.addEventListener('focus',()=>void refresh());document.addEventListener('visibilitychange',()=>{if(!document.hidden)void refresh();});
 void refresh();
})();
