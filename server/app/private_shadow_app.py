"""Private ASGI entrypoint; never import or mount from the public application.
Network isolation and exact bind address must be qualified before deployment.
"""
from fastapi import FastAPI
from app.shadow_api import create_router


def create_app(db, *, capture_restock=False):
    if type(capture_restock) is not bool:
        raise ValueError('invalid_restock_configuration')
    hook = None
    if capture_restock:
        from app.notification_bridge import capture_restock as hook
    app = FastAPI(title='Store private integration', docs_url=None,
                  redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.include_router(create_router(db, restock_capture=hook))
    return app


def factory():
    # Separate Uvicorn process only, bound to verified private interface.
    # No public app, no automatic stock or email activation.
    import os
    from app.db import engine
    value = os.environ.get('SOYUZ_NOTIFICATION_RESTOCK_CAPTURE', '0')
    if value not in ('0', '1'):
        raise ValueError('invalid_restock_configuration')
    return create_app(engine(), capture_restock=value == '1')
