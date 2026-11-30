"""Owner card editor. Caller owns REPEATABLE READ transaction and security gate."""
from app.card_overrides import require
from app import card_edit_service as service

def execute(c,actor,p):
    op=p.get('op'); ean=p.get('ean')
    require(isinstance(ean,str) and 1<=len(ean)<=240 and '\x00' not in ean,'invalid_ean')
    keys={'inspect':{'op','ean'},'save':{'op','ean','fields','hidden','revision','token'},'publish':{'op','ean','token'},'restore':{'op','ean','old_revision','revision','token'}}
    require(isinstance(op,str) and op in keys and set(p)==keys[op],'invalid_request')
    if op=='inspect': return service.inspect_card(c,ean)
    token=p['token']; require(token is None or isinstance(token,str) and len(token)==36,'invalid_token')
    if op=='save': return service.save(c,ean,actor,p['fields'],p['hidden'],p['revision'],token)
    if op=='publish': return service.publish_saved(c,ean,actor,token)
    return service.restore(c,ean,actor,p['old_revision'],p['revision'],token)
