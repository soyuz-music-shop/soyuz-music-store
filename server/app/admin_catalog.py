"""Owner workspace. Caller must enforce IP gate and authenticated owner session.
Uses existing Store catalog READ ONLY transaction; no access to Shadow or admin DB grants.
"""
from fastapi import HTTPException, Response
from app import catalog as cat

CATEGORIES = {'all','vinyl','cd','tape','movie','book','other'}
STATES = {'all','in_stock','out_of_stock','stock_unknown','unpriced','priced','hidden','visible'}
SORTS = {'title','new','price-asc','price-desc'}

def integer(value, low, high):
    if not isinstance(value,str) or not value.isascii() or not value.isdecimal() or len(value)>6:
        raise HTTPException(400,'invalid_query')
    n=int(value)
    if not low<=n<=high: raise HTTPException(400,'invalid_query')
    return n

def params(pairs):
    out={}
    for key,value in pairs:
        if key in out: raise HTTPException(400,'invalid_query')
        out[key]=value
    return out

def item(row, detail=False):
    v=cat.public_item(row,detail=detail)
    v['quantity']=None if row['quantity'] is None else int(row['quantity'])
    if 'hidden' in row: v.update(hidden=row['hidden'],revision=row['revision'])
    return v

def workspace(pairs):
    p=params(pairs); view=p.pop('view',None)
    if view in ('reports','price_issues'):
        from app import admin_reports as reports
        if view=='reports':
            if p: raise HTTPException(400,'invalid_query')
            with cat.read_catalog() as c:
                try: return reports.snapshot(c)
                except ValueError: raise HTTPException(503,'unavailable') from None
        if not set(p)<= {'q','status','limit','offset'}: raise HTTPException(400,'invalid_query')
        try: args=reports.filter_args(p.get('q',''),p.get('status','all'),integer(p.get('limit','50'),1,100),integer(p.get('offset','0'),0,100000))
        except ValueError: raise HTTPException(400,'invalid_query') from None
        with cat.read_catalog() as c:
            return reports.price_issues(c,**args)
    if view=='overview' and not p:
        return cat.summary(Response())
    if view=='catalog':
        if not set(p)<= {'q','category','state','sort','limit','offset'}: raise HTTPException(400,'invalid_query')
        q=p.get('q',''); category=p.get('category','all'); state=p.get('state','all');sort=p.get('sort','title')
        if len(q)>160 or category not in CATEGORIES or state not in STATES or sort not in SORTS: raise HTTPException(400,'invalid_query')
        limit=integer(p.get('limit','48'),1,100);offset=integer(p.get('offset','0'),0,50000)
        where,args=cat.filters(q,category,state=='in_stock',None)
        extra={'out_of_stock':'s.quantity = 0','stock_unknown':'s.quantity IS NULL','unpriced':"r.status <> 'MATCH'",'priced':"r.status = 'MATCH'",'hidden':'p.hidden','visible':'NOT p.hidden'}.get(state)
        if extra: where+=(' AND ' if where else ' WHERE ')+extra
        with cat.read_catalog() as c:
            total,rows=cat.catalog_page(c,where,args,sort,limit,offset,include_hidden=True)
            return {'items':[item(r) for r in rows],'total':total,'offset':offset,'limit':limit,'next_offset':offset+len(rows) if rows and offset+len(rows)<total else None,'sales_enabled':False,'data_mode':'shared'}
    if view=='item' and set(p)=={'ean'} and 1<=len(p['ean'])<=240:
        with cat.read_catalog() as c:
            row=c.execute(cat.text('SELECT '+cat.COLS+',p.hidden,p.revision'+cat.JOIN.replace('store.catalog_effective_v1','store.catalog_effective_all_v1')+' WHERE p.ean = :ean'),{'ean':p['ean']}).mappings().one_or_none()
            if row is None: raise HTTPException(404,'not_found')
            return item(row,True)
    raise HTTPException(400,'invalid_query')
