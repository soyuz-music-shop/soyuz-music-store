import time
import os
import subprocess
from sqlalchemy import text
from app.db import engine

def main():
    db = engine()
    next_news_scan = 0.0
    next_editorial_scan = 0.0
    while True:
        try:
            with db.begin() as conn:
                conn.execute(text("INSERT INTO store.worker_heartbeat (id, seen_at) VALUES (1, now()) ON CONFLICT (id) DO UPDATE SET seen_at = excluded.seen_at"))
        except Exception:
            print('M296_WORKER_DB_UNAVAILABLE', flush=True)
        # Explicit opt-in; no email sender and no impact on heartbeat transaction.
        if os.environ.get('SOYUZ_NOTIFICATION_FANOUT') == '1':
            for name in ('fanout_order_page', 'fanout_restock_page'):
                try:
                    from app import notification_bridge
                    with db.begin() as conn:
                        getattr(notification_bridge, name)(conn)
                except Exception:
                    print('M423A_NOTIFICATION_FANOUT_HOLD', flush=True)
        # Separate opt-in: catalog writer/complete snapshot must be qualified first.
        if os.environ.get('SOYUZ_NOTIFICATION_FANOUT') == '1' and os.environ.get('SOYUZ_NOTIFICATION_NEWS') == '1':
            tasks = ['fanout_news_page']
            if time.monotonic() >= next_news_scan:
                tasks.insert(0, 'observe_catalog')
                next_news_scan = time.monotonic() + 60
            for name in tasks:
                try:
                    from app import notification_news
                    with db.begin() as conn:
                        getattr(notification_news, name)(conn)
                except Exception:
                    print('M423A_NOTIFICATION_NEWS_HOLD', flush=True)
        # Optional VK editorial import. Feed lives on shared persistent own-media;
        # failures never affect the order/catalog worker heartbeat.
        if os.environ.get('SOYUZ_EDITORIAL_SYNC') == '1' and time.monotonic() >= next_editorial_scan:
            next_editorial_scan = time.monotonic() + 300
            try:
                result = subprocess.run([os.environ.get('PYTHON', 'python'), '/app/scripts/vk_editorial_sync.py'],
                                        timeout=100, check=False, capture_output=True, env=os.environ.copy())
                print('EDITORIAL_SYNC_PASS' if result.returncode == 0 else 'EDITORIAL_SYNC_HOLD', flush=True)
            except Exception:
                print('EDITORIAL_SYNC_HOLD', flush=True)
        time.sleep(10)

if __name__ == '__main__':
    main()
