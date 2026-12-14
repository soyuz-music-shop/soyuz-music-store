"""DELTA checkout/mail freshness. Never substitutes for Shadow admission.
R5 SQL must be installed before this overlay; no writes in this helper.
"""
from sqlalchemy import text

# Proposed safety lease: 180 s normal reconciliation plus 120 s margin.
# Separate from the 3600 s public display threshold.
VERIFICATION_MAX_AGE = 300

def display_mode(c):
    return c.execute(text('SELECT epoch, activated_at, verified_at FROM store.shadow_delta_display_v1 WHERE id=1')).mappings().one_or_none()

def stock_fresh(c, s, received_at, clock, legacy_seconds=30):
    if not s or not s['enabled'] or type(received_at) is not int or not 0 <= received_at <= clock:
        return False
    mode = display_mode(c)
    if mode is None:
        return clock-received_at <= legacy_seconds
    if mode['epoch'] != s['epoch']:
        return False
    at = mode['verified_at']
    return type(at) is int and type(mode['activated_at']) is int and mode['activated_at'] <= at and 0 <= clock-at <= VERIFICATION_MAX_AGE
