"""Public display only. Do not use for checkout authorization."""
CONFIRMATION_SQL = """COALESCE((s.quantity > 0 AND (
    s.quantity = 1 OR EXISTS (
        SELECT 1 FROM store.shadow_delta_display_v1 m
        JOIN store.shadow_bridge_control_v1 c ON c.id=1 AND c.enabled AND c.epoch=m.epoch
        WHERE m.id=1 AND floor(extract(epoch FROM statement_timestamp()))::bigint
          - coalesce(m.verified_at,m.activated_at) >= 3600
    )
)), false)"""
