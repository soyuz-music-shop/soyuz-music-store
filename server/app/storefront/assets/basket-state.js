// M356 candidate. No checkout, no stock writes, no cached account basket.
export const STORAGE_KEY='soyuz-basket-v1';
const CHECKOUT_KEY='soyuz-checkout-pending-v1:';
const LOCK='soyuz-basket-v1';
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const ACCOUNT=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TOKEN=/^[A-Za-z0-9_-]{43}$/;
const statuses=new Set(['unknown_product','stock_unknown','out_of_stock','insufficient_snapshot_stock','price_unavailable','available_at_snapshot']);
const clone=x=>JSON.parse(JSON.stringify(x));
function fail(code,status=0){return Object.assign(new Error(code),{code,status});}
function require(ok,code='invalid_storage'){if(!ok)throw fail(code);}
function ean(e){return typeof e==='string'&&[...e].length>=1&&[...e].length<=240&&!e.includes('\0')&&!/[\uD800-\uDFFF]/u.test(e);}
function qty(n,zero=false){return Number.isInteger(n)&&n>=(zero?0:1)&&n<=99;}
function distinct(rows){return new Set(rows.map(x=>x.ean)).size===rows.length;}
function keys(x,expected){return x&&typeof x==='object'&&!Array.isArray(x)&&Object.keys(x).sort().join(',')===expected;}
function rows(a,cart){return Array.isArray(a)&&a.length<=300&&a.every(x=>keys(x,cart?'ean,quantity,rev':'ean,rev')&&ean(x.ean)&&UUID.test(x.rev)&&(!cart||qty(x.quantity)))&&distinct(a);}
function skipped(a){return Array.isArray(a)&&a.length<=600&&a.every(x=>keys(x,'ean,kind,reason')&&ean(x.ean)&&['cart','favorite'].includes(x.kind)&&['unknown_product','cart_limit','favorite_limit'].includes(x.reason));}
function initial(){return {version:1,cart:[],favorites:[],pending:null};}
function read(storage){
  const raw=storage.getItem(STORAGE_KEY);if(raw===null)return initial();
  let s;try{s=JSON.parse(raw);}catch(_){throw fail('invalid_storage');}
  require(keys(s,'cart,favorites,pending,version')&&s.version===1&&rows(s.cart,true)&&rows(s.favorites,false));
  const p=s.pending;
  require(p===null||(keys(p,'account,blocked,cart,favorites,id')&&ACCOUNT.test(p.account)&&UUID.test(p.id)&&typeof p.blocked==='boolean'&&rows(p.cart,true)&&rows(p.favorites,false)));
  return s;
}
function guestView(s){return {mode:'guest',cart:s.cart.map(({ean,quantity})=>({ean,quantity})),favorites:s.favorites.map(({ean})=>({ean})),pending:!!s.pending,sales_enabled:false};}
function serverView(j){
  require(j&&j.ok===true&&typeof j.sales_enabled==='boolean'&&j.stock_mode==='shared','invalid_response');
  for(const [list,cart] of [[j.cart,true],[j.favorites,false]])require(Array.isArray(list)&&list.length<=300&&list.every(x=>x&&ean(x.ean)&&statuses.has(x.status)&&(x.name===null||typeof x.name==='string')&&(x.amount_minor===null||(Number.isSafeInteger(x.amount_minor)&&x.amount_minor>=0))&&(!cart||(qty(x.quantity)&&(x.line_total_minor===null||(Number.isSafeInteger(x.line_total_minor)&&x.line_total_minor>=0)))))&&distinct(list),'invalid_response');
  require(Number.isSafeInteger(j.cart_total_minor)&&j.cart_total_minor>=0&&j.cart_quantity===j.cart.reduce((n,x)=>n+x.quantity,0),'invalid_response');
  return {mode:'account',cart:clone(j.cart),favorites:clone(j.favorites),cart_quantity:j.cart_quantity,cart_total_minor:j.cart_total_minor,sales_enabled:j.sales_enabled,stock_mode:'shared'};
}
// All browser tabs using this module serialize operations on the same origin.
// A missing lock/storage implementation is an explicit error, never a silent fallback.
export function createBasket({storage,lock,fetcher,csrf,uuid,onState=()=>{}}){
  let current={mode:'unknown'}, generation=0, context=null;
  const emit=s=>{if(s.mode==='account'&&context?.id)s={...s,checkoutPending:!!readCheckout(context.id)};current=s;onState(clone(s));return clone(s);};
  function invalidate(){generation++;context=null;emit({mode:'unknown'});}
  function fresh(g){require(g===generation,'stale_operation');}
  function save(s){storage.setItem(STORAGE_KEY,JSON.stringify(s));}
  function newId(){const id=uuid();require(UUID.test(id),'uuid_unavailable');return id;}
  async function request(path,data,token){
    const headers={Accept:'application/json'};if(data!==undefined){headers['Content-Type']='application/json';headers['X-CSRF-Token']=token;}
    let r;try{r=await fetcher(path,{method:data===undefined?'GET':'POST',credentials:'same-origin',cache:'no-store',redirect:'error',headers,body:data===undefined?undefined:JSON.stringify(data)});}catch(_){throw fail('network');}
    let j;try{j=await r.json();}catch(_){throw fail('invalid_response',r.status);}
    if(!r.ok||j?.ok!==true)throw fail(typeof j?.error==='string'?j.error:'invalid_response',r.status);
    return j;
  }
  async function identity(g){
    const token=csrf();let j;
    try{j=await request('/api/v1/account/me');}catch(e){fresh(g);require(csrf()===token,'session_changed');if(e.status===401&&e.code==='unauthenticated')return null;throw e;}
    fresh(g);require(csrf()===token,'session_changed');require(typeof token==='string'&&TOKEN.test(token)&&typeof j.account?.id==='string'&&ACCOUNT.test(j.account.id),'invalid_session');return {id:j.account.id,token};
  }
  async function confirm(a,g){fresh(g);require(csrf()===a.token,'session_changed');const b=await identity(g);require(b&&a.id===b.id&&a.token===b.token,'session_changed');}
  async function run(fn){
    const g=generation;
    try{require(typeof lock==='function','lock_unavailable');return await lock(LOCK,async()=>{fresh(g);emit({mode:'unknown'});return fn(g);});}
    catch(e){if(g===generation){context=null;emit({mode:'error',error:e.code||'storage_or_lock_error',status:e.status||0});}throw e;}
  }
  async function accountBasket(a,g,s,allowMerge){
    let j,report=[];let p=s.pending;
    if(p&&p.account!==a.id){j=await request('/api/v1/basket');await confirm(a,g);return emit({...serverView(j),mergeBlocked:'different_account'});}
    if(p?.blocked){j=await request('/api/v1/basket');await confirm(a,g);return emit({...serverView(j),mergeBlocked:'conflict'});}
    if(allowMerge&&!p&&(s.cart.length||s.favorites.length)){
      p={account:a.id,id:newId(),blocked:false,cart:clone(s.cart),favorites:clone(s.favorites)};s.pending=p;save(s);
    }
    if(allowMerge&&p){
      await confirm(a,g);
      try{j=await request('/api/v1/basket/merge',{merge_id:p.id,cart:p.cart.map(({ean,quantity})=>({ean,quantity})),favorites:p.favorites.map(({ean})=>ean)},a.token);}
      catch(e){if(e.status===409){s.pending={...p,blocked:true};save(s);}throw e;}
      serverView(j);require(typeof j.replayed==='boolean'&&skipped(j.skipped),'invalid_response');await confirm(a,g);
      // Acknowledge only exact local revisions from the frozen request, even on replay.
      const latest=read(storage);require(latest.pending?.id===p.id&&latest.pending.account===a.id,'storage_changed');
      for(const field of ['cart','favorites']){const rev=new Map(p[field].map(x=>[x.ean,x.rev]));latest[field]=latest[field].filter(x=>rev.get(x.ean)!==x.rev);}
      latest.pending=null;save(latest);report=j.skipped;
    }else{j=await request('/api/v1/basket');await confirm(a,g);}
    return emit({...serverView(j),skipped:clone(report)});
  }
  function checkoutLines(cart){require(Array.isArray(cart)&&cart.length>=1&&cart.length<=100,'checkout_cart_invalid');return cart.map(x=>{require(/^[0-9A-Za-z_-]{1,80}$/.test(x.ean)&&qty(x.quantity)&&Number.isSafeInteger(x.amount_minor)&&x.amount_minor>0&&x.amount_minor<=1000000000&&x.status==='available_at_snapshot','checkout_cart_invalid');return {ean:x.ean,quantity:x.quantity,unit_price_minor:x.amount_minor};}).sort((a,b)=>a.ean<b.ean?-1:a.ean>b.ean?1:0);}
  function readCheckout(id){const raw=storage.getItem(CHECKOUT_KEY+id);if(raw===null)return null;let p;try{p=JSON.parse(raw);}catch(_){throw fail('checkout_pending_invalid');}require(keys(p,'checkout_key,lines')&&UUID.test(p.checkout_key)&&Array.isArray(p.lines)&&p.lines.length>=1&&p.lines.length<=100&&distinct(p.lines)&&p.lines.every(x=>keys(x,'ean,quantity,unit_price_minor')&&typeof x.ean==='string'&&/^[0-9A-Za-z_-]{1,80}$/.test(x.ean)&&qty(x.quantity)&&Number.isSafeInteger(x.unit_price_minor)&&x.unit_price_minor>0&&x.unit_price_minor<=1000000000),'checkout_pending_invalid');return p;}
  function checkout(){const expected=context,view=current;return run(async g=>{const a=await identity(g);require(a&&expected&&context===expected&&a.id===expected.id&&a.token===expected.token,'session_changed');const s=read(storage);require(!s.pending&&!s.cart.length&&!s.favorites.length,'merge_refresh_required');let p=readCheckout(a.id);await confirm(a,g);if(!p){require(view.mode==='account'&&view.sales_enabled===true&&!view.mergeBlocked,'checkout_disabled');const lines=checkoutLines(view.cart);p={checkout_key:newId(),lines};storage.setItem(CHECKOUT_KEY+a.id,JSON.stringify(p));}let j;try{j=await request('/api/v1/basket/checkout',p,a.token);}catch(e){await confirm(a,g);if(e.status===409&&['checkout_disabled','cart_or_price_conflict','product_unavailable','price_unavailable','stale_stock','stock_withdrawn','insufficient_stock','invalid_cart_size'].includes(e.code)){storage.removeItem(CHECKOUT_KEY+a.id);await accountBasket(a,g,read(storage),false);}throw e;}require(ACCOUNT.test(j.order_id)&&typeof j.state==='string'&&typeof j.replayed==='boolean'&&j.currency==='RUB','invalid_response');await confirm(a,g);storage.removeItem(CHECKOUT_KEY+a.id);return j;});}
  function refresh(){return run(async g=>{const a=await identity(g),s=read(storage);fresh(g);context=a||{id:null,token:csrf()};return a?accountBasket(a,g,s,true):emit(guestView(s));});}
  function mutate(kind,e,value){
    require(ean(e)&&(kind==='cart'?qty(value,true):typeof value==='boolean'),'invalid_input');
    const expected=context;
    return run(async g=>{
      const a=await identity(g),s=read(storage);fresh(g);
      require(expected&&context===expected&&expected.id===(a?.id??null)&&expected.token===(a?.token??csrf()),'session_changed');
      if(!a){
        const field=kind==='cart'?'cart':'favorites',list=s[field],idx=list.findIndex(x=>x.ean===e);
        if(!value){if(idx>=0)list.splice(idx,1);}else{require(idx>=0||list.length<300,'guest_limit');const item={ean:e,rev:newId(),...(kind==='cart'?{quantity:value}:{})};if(idx<0)list.push(item);else list[idx]=item;}
        save(s);return emit(guestView(s));
      }
      // Complete pending merge first; do not mutate through unresolved same-account merge.
      require(!s.pending&&!s.cart.length&&!s.favorites.length,'merge_refresh_required');
      await confirm(a,g);
      let j;
      try{j=await request('/api/v1/basket/'+kind,kind==='cart'?{ean:e,quantity:value}:{ean:e,enabled:value},a.token);}
      catch(err){
        if(![404,409].includes(err.status))throw err;
        const latest=await request('/api/v1/basket');await confirm(a,g);
        return emit({...serverView(latest),mutationRejected:err.code});
      }
      await confirm(a,g);return emit(serverView(j));
    });
  }
  return {refresh,checkout,setCart:(e,n)=>mutate('cart',e,n),setFavorite:(e,v)=>mutate('favorite',e,v),invalidate,getState:()=>clone(current)};
}
export function browserBasket(onState){
  return createBasket({storage:window.localStorage,lock:navigator.locks?.request.bind(navigator.locks),fetcher:window.fetch.bind(window),csrf:()=>document.cookie.split(';').map(x=>x.trim()).find(x=>x.startsWith('__Host-soyuz-csrf='))?.slice('__Host-soyuz-csrf='.length)||null,uuid:()=>crypto.randomUUID(),onState});
}
