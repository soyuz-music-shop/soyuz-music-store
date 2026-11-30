'use strict';
const q=s=>document.querySelector(s);let csrf='',policy=null,busy=false,factorLogin=false,enrollmentTimer=null;
const status=s=>{q('#status').textContent=s;};
async function api(path,body){const headers={};if(body!==undefined){headers['Content-Type']='application/json';if(csrf)headers['X-CSRF-Token']=csrf;}const r=await fetch('/api/v1/admin/'+path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),credentials:'same-origin',cache:'no-store',redirect:'error'});const d=await r.json();if(!r.ok)throw Error(d.error||'unavailable');return d;}
function clearEnrollment(){if(enrollmentTimer!==null){clearTimeout(enrollmentTimer);enrollmentTimer=null;}q('#enrollment').hidden=true;q('#manual-secret').textContent='';q('#enroll-code').value='';q('#qr').width=0;q('#qr').height=0;}
function clearCodes(){q('#recovery-display').hidden=true;q('#recovery-codes').textContent='';}
function show(yes){q('#login').hidden=yes;q('#panel').hidden=!yes;if(!yes){clearEnrollment();clearCodes();q('#reauth-password').value='';q('#reauth-code').value='';}}
function setFactorLogin(yes){factorLogin=yes;q('#factor-login').hidden=!yes;q('#login-form').elements.code.required=yes;}
async function security(){const m=await api('mfa');q('#mfa-status').textContent=m.enabled?'2FA включена · резервных кодов: '+m.recovery_remaining:'2FA выключена';q('#mfa-begin').hidden=m.enabled;q('#mfa-disable').hidden=!m.enabled;q('#mfa-regenerate').hidden=!m.enabled;q('#reauth-code-label').hidden=!m.enabled;if(m.enabled||!m.pending)clearEnrollment();}
function credentials(){return {password:q('#reauth-password').value,code:q('#reauth-code-label').hidden?'':q('#reauth-code').value};}
function eraseCredentials(){q('#reauth-password').value='';q('#reauth-code').value='';}
function revealCodes(d){csrf=d.csrf;clearEnrollment();clearCodes();if(d.recovery_codes){q('#recovery-codes').textContent=d.recovery_codes.join('\n');q('#recovery-display').hidden=false;}}
function drawQR(matrix){const c=q('#qr'),scale=5;c.width=c.height=matrix.length*scale;const g=c.getContext('2d');g.fillStyle='#fff';g.fillRect(0,0,c.width,c.height);g.fillStyle='#000';matrix.forEach((row,y)=>row.forEach((v,x)=>{if(v)g.fillRect(x*scale,y*scale,scale,scale);}));}

async function refresh(){policy=await api('ip');q('#current').textContent='Ваш IP: '+policy.ip+' · ревизия '+policy.revision;q('#enabled').checked=policy.enabled;q('#entries').value=policy.entries.map(e=>e.network+(e.until?' '+e.until:'')).join('\n');q('#confirm').hidden=!policy.pending_id;q('#stage').disabled=!!policy.pending_id;await security();show(true);}
async function act(fn){if(busy)return;busy=true;try{await fn();}catch(e){status('Операция не выполнена: '+e.message);if(e.message==='fresh_auth_required'){status('Подтвердите личность в разделе Безопасность.');}if(e.message==='unauthenticated'){csrf='';show(false);}}finally{busy=false;}}
q('#login-form').addEventListener('submit',e=>{e.preventDefault();act(async()=>{const f=q('#login-form');const d=Object.fromEntries(new FormData(f));if(!factorLogin){d.mode='password';d.code='';}try{csrf=(await api('login',d)).csrf;}catch(e){if(e.message==='mfa_required'){setFactorLogin(true);status('Введите код TOTP или резервный код.');return;}throw e;}finally{f.elements.password.value='';f.elements.code.value='';}setFactorLogin(false);await refresh();status('Вход выполнен');});});
q('#login-form').elements.email.addEventListener('input',()=>setFactorLogin(false));
q('#reauth').onclick=()=>act(async()=>{try{await api('reauth',credentials());status('Личность подтверждена');}finally{eraseCredentials();}});
q('#mfa-begin').onclick=()=>act(async()=>{clearEnrollment();try{const d=await api('mfa/begin',credentials());drawQR(d.matrix);q('#manual-secret').textContent=d.secret;q('#enrollment').hidden=false;enrollmentTimer=setTimeout(()=>{clearEnrollment();status('Срок настройки 2FA истек');},d.expires_seconds*1000);status('Введите код из приложения');}finally{eraseCredentials();}});
q('#mfa-confirm').onclick=()=>act(async()=>{const d=await api('mfa/confirm',{code:q('#enroll-code').value});revealCodes(d);await refresh();status('2FA включена');});
q('#mfa-cancel').onclick=()=>act(async()=>{await api('mfa/cancel',{});clearEnrollment();status('Настройка отменена');});
q('#mfa-disable').onclick=()=>act(async()=>{if(!confirm('Отключить 2FA и аннулировать резервные коды?'))return;try{const d=await api('mfa/disable',credentials());revealCodes(d);await refresh();status('2FA выключена');}finally{eraseCredentials();}});
q('#mfa-regenerate').onclick=()=>act(async()=>{if(!confirm('Аннулировать старые резервные коды?'))return;try{const d=await api('mfa/regenerate',credentials());revealCodes(d);await refresh();status('Коды обновлены');}finally{eraseCredentials();}});
q('#recovery-close').onclick=clearCodes;
window.addEventListener('pagehide',()=>{clearEnrollment();clearCodes();eraseCredentials();});
q('#stage').onclick=()=>act(async()=>{if(!policy)return;const entries=q('#entries').value.split(/\r?\n/).filter(s=>s.trim()).map(s=>{const [network,until,...rest]=s.trim().split(/\s+/);if(rest.length)throw Error('invalid_policy');return {network,until:until||null};});await api('ip/stage',{revision:policy.revision,enabled:q('#enabled').checked,entries,disable_confirm:q('#disable').value});q('#disable').value='';status('Настройки временно применены. Подтвердите доступ в течение 120 секунд.');await refresh();});
q('#confirm').onclick=()=>act(async()=>{await api('ip/confirm',{pending_id:policy.pending_id});await refresh();status('Настройки подтверждены');});
q('#refresh').onclick=()=>act(refresh);q('#logout').onclick=()=>act(async()=>{await api('logout',{});csrf='';policy=null;show(false);status('Вы вышли');});
act(async()=>{try{csrf=(await api('session')).csrf;await refresh();}catch(e){show(false);if(e.message!=='unauthenticated')status('Доступ недоступен: '+e.message);}});
