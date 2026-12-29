"""Same-origin routes wired into Store's existing account and admin applications."""

import hashlib
import hmac
import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from app import account_service as auth, basket_http as basket, shadow_protocol as bridge
from app.auth_security import SESSION_COOKIE
from . import admin
from .acquiring import ORIGIN, Problem, check, unique
from .shadow import ShadowError
from .service import run, settings, configured, view


def enabled(c):
    svc = configured()
    if not svc:
        return False
    cfg = settings(c)
    return cfg["enabled"] and cfg["mode"] == svc.mode


def protect(c, oid):
    if run(c, "SELECT 1 FROM store.pay_attempts WHERE shadow_id=:id", id=oid).scalar():
        raise basket.Reject(409, "payment_managed")


def reject(error):
    reason = str(error)
    status = {
        "unauthenticated": 401,
        "forbidden": 403,
        "invalid_request": 400,
        "not_found": 404,
        "too_many_requests": 429,
        "unavailable": 503,
        "disabled": 503,
        "not_ready": 409,
    }.get(reason, 409)
    return basket.response({"ok": False, "error": reason}, status)


def install(app, db, rate_key):
    router = APIRouter(prefix="/api/v1/pay")

    def work(req, op, data=None, oid=None):
        svc = configured()
        with db.begin() as c:
            if op == "notify":
                check(svc, "disabled")
                return svc.notify(c, data)
            raw = req.cookies.get(SESSION_COOKIE)
            session = auth.session(c, raw)
            check(session, "unauthenticated")
            aid = session["id"]
            key = hmac.new(rate_key, ("pay199:" + str(aid)).encode(), hashlib.sha256).hexdigest()
            n = run(
                c,
                """INSERT INTO store.customer_auth_rate_limits(bucket_digest,attempts,window_until)
                  VALUES (:d,1,now()+interval '60 seconds') ON CONFLICT(bucket_digest) DO UPDATE SET
                  attempts=CASE WHEN customer_auth_rate_limits.window_until<=now() THEN 1
                      ELSE least(customer_auth_rate_limits.attempts+1,1000000) END,
                  window_until=CASE WHEN customer_auth_rate_limits.window_until<=now()
                      THEN now()+interval '60 seconds' ELSE customer_auth_rate_limits.window_until END
                  RETURNING attempts""",
                d=key,
            ).scalar_one()
        check(n <= 60, "too_many_requests")
        with db.begin() as c:
            if op == "read":
                current = auth.session(c, raw)
                check(current and current["id"] == aid, "unauthenticated")
                result = view(c, aid, oid)
                if not enabled(c):
                    for row in result.get("orders", [result]):
                        row.pop("payment_url", None)
                        row["can_retry"] = False
                return result
            actor = auth.locked_session(c, raw, req.headers.get("x-csrf-token"))
            check(actor and actor["id"] == aid, "forbidden")
            check(svc, "disabled")
            if op == "quote":
                return svc.quote(c, aid, data["lines"])
            if op == "order":
                return svc.place(c, aid, data["quote_id"])
            return svc.retry(c, aid, oid)

    async def dispatch(req, op, oid=None):
        try:
            data = None
            if op == "notify":
                check(
                    req.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json",
                    "invalid_request",
                )
                buf = bytearray()
                async for part in req.stream():
                    check(len(buf) + len(part) <= 131072, "invalid_request")
                    buf.extend(part)
                data = json.loads(buf, object_pairs_hook=unique, parse_constant=basket.reject_constant)
            elif op != "read":
                data = await basket.payload(
                    req, ORIGIN, {"quote": ["lines"], "order": ["quote_id"], "retry": []}[op]
                )
            return basket.response(await run_in_threadpool(work, req, op, data, oid))
        except basket.Reject as ex:
            return basket.response({"ok": False, "error": ex.reason}, ex.status)
        except (Problem, ShadowError, bridge.Reject) as ex:
            return reject(ex)
        except (KeyError, ValueError, TypeError, RecursionError, OverflowError):
            return reject(Problem("invalid_request"))
        except SQLAlchemyError:
            return reject(Problem("unavailable"))

    @router.post("/quote")
    async def quote(req: Request):
        return await dispatch(req, "quote")

    @router.post("/orders")
    async def place(req: Request):
        return await dispatch(req, "order")

    @router.get("/orders")
    async def listing(req: Request):
        return await dispatch(req, "read")

    @router.get("/orders/{oid}")
    async def get(req: Request, oid: str):
        return await dispatch(req, "read", oid)

    @router.post("/orders/{oid}/retry")
    async def retry(req: Request, oid: str):
        return await dispatch(req, "retry", oid)

    @router.post("/notify")
    async def notify(req: Request):
        return await dispatch(req, "notify")

    app.include_router(router)


def install_admin(app, db, session, secure_session, payload, response, require, audit):
    from app.db import engine

    store = engine()

    def work(r, body=None):
        try:
            with db() as c:
                actor = session(r, c) if body is None else secure_session(r, c, True)
                require(actor["role"] == "owner")
                with store.begin() as conn:
                    if body is None:
                        return response(admin.dashboard(conn, configured()))
                    admin.command(conn, configured(), body)
                    audit(c, actor["account_id"], "pay_" + body["action"])
                    return response({"ok": True})
        except Problem as ex:
            return reject(ex)
        except (KeyError, ValueError, TypeError, OverflowError):
            return reject(Problem("invalid_request"))
        except SQLAlchemyError:
            return reject(Problem("unavailable"))

    @app.get("/api/v1/admin/pay")
    def pay_admin(r: Request):
        return work(r)

    @app.post("/api/v1/admin/pay")
    async def mutate(r: Request):
        return await run_in_threadpool(work, r, await payload(r))

    @app.get("/admin/pay.js")
    def script():
        return FileResponse(Path(__file__).with_name("admin.js"), media_type="application/javascript")

    @app.get("/admin/pay.css")
    def styles():
        return FileResponse(Path(__file__).with_name("admin.css"), media_type="text/css")
