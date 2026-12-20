"""Read-only public catalog, using only the Store database."""
from contextlib import contextmanager
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
import re
import json
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from app.db import engine
from app.catalog_formats import KEYS, LABELS, resolve
from collections import Counter
from app.catalog_labels import card_labels, facets, normalize
from app.stock_display import CONFIRMATION_SQL
from app.catalog_names import artist_key, display_name, filter_artist

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])
JOIN = """ FROM store.catalog_effective_v1 p
 JOIN store.storefront_shared_stock_v1 s USING(ean)
 JOIN store.catalog_prices r USING(ean) """
SORT = {
    "title": "lower(p.card->>'name'), p.ean",
    "new": "p.card->>'created_at' DESC NULLS LAST, p.ean",
    "price-asc": "r.amount_minor ASC NULLS LAST, p.ean",
    "price-desc": "r.amount_minor DESC NULLS LAST, p.ean",
}
Category = Literal["all", "vinyl", "cd", "tape", "movie", "book", "other"]
Edition = Literal["all", "import", "russian"]
Sort = Literal["title", "new", "price-asc", "price-desc"]

@contextmanager
def read_catalog():
    db = engine()
    try:
        with db.connect() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = 5000"))
            conn.execute(text("SET LOCAL lock_timeout = 500"))
            if conn.execute(text("SELECT revision FROM store.catalog_schema_revision")).scalars().all() != ["catalog_v1"]:
                raise HTTPException(503, "Catalog unavailable")
            yield conn
    except SQLAlchemyError:
        raise HTTPException(503, "Catalog unavailable") from None
    finally:
        db.dispose()

def public_text(value):
    return value if isinstance(value, str) else None

def image_url(value):
    from app.card_overrides import own_sha
    if own_sha(value): return value
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        u = urlsplit(value)
        if u.scheme == "https" and u.netloc == "ir.ozone.ru" and u.path.startswith("/"):
            return value
    except ValueError:
        pass
    return None

def recent_publication(value):
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}(?:$|T| )", value):
        return False
    try:
        published = date.fromisoformat(value[:10])
    except ValueError:
        return False
    today = datetime.now(timezone(timedelta(hours=3))).date()
    return 0 <= (today - published).days <= 7

def public_item(row, detail=False):
    c = row["card"]
    category, carrier, box_set = resolve(row['ean'],c)
    urls = list(dict.fromkeys(u for x in (c.get("images") or []) if (u := image_url(x))))
    primary = image_url(c.get("primary_image")) or (urls[0] if urls else None)
    if row["status"] != "MATCH":
        price = None
    else:
        price = row["amount_minor"]
    out = {
        "ean": row["ean"], "name": c["name"], "artist": public_text(c.get("artist")),
        "display": display_name(c["name"], public_text(c.get("artist"))),
        "media": public_text(c.get("media")), "category": category,
        "display_media": LABELS.get(carrier, carrier or public_text(c.get("media"))),
        "carrier_label": carrier, "box_set": box_set,
        "edition": public_text(c.get("edition")), "image": primary,
        "price_minor": price, "currency": "RUB",
        "price_status": "available" if price is not None else "unavailable",
        "is_new": recent_publication(c.get("created_at")),
        "in_stock_at_snapshot": row["quantity"] is not None and row["quantity"] > 0,
        "stock_as_of": row["source_updated_at"].isoformat() if row["source_updated_at"] is not None else None,
        "stock_confirmation_required": row["quantity"] is not None and row["quantity"] > 0 and bool(row.get("stock_confirmation_required", row["quantity"] == 1)),
        "sales_enabled": False, "can_purchase": False,
    }
    if detail:
        out["images"] = urls
        for key in ("description", "genre", "publisher", "country", "year",
                    "media_qty", "packaging", "vinyl_color", "catalog_number",
                    "weight_g", "width_mm", "height_mm", "length_mm"):
            value = c.get(key)
            out[key] = value if type(value) in (str, int, float) else None
    return out

COLS = "p.ean,p.card,s.quantity,s.source_updated_at,r.amount_minor,r.status," + CONFIRMATION_SQL + " AS stock_confirmation_required"

SEARCH_TEXT = """regexp_replace(translate(lower(concat_ws(' ', p.ean,
    p.card->>'name', p.card->>'artist', p.card->>'media', p.card->>'edition',
    p.card->>'genre', p.card->>'publisher', p.card->>'country', p.card->>'year',
    p.card->>'catalog_number', p.card->>'packaging', p.card->>'vinyl_color',
    p.card->>'media_qty', regexp_replace(coalesce(p.card->>'description',''), '<[^>]*>', ' ', 'g')
    )), 'ё', 'е'), '[^a-zа-я0-9]+', ' ', 'g')"""

def search_tokens(q):
    return list(dict.fromkeys(re.findall(r"[a-zа-я0-9]+", q.lower().replace("ё", "е"))))

def filters(q, category, in_stock, max_price_minor, edition="all"):
    parts, params = [], {}
    if q.strip():
        tokens = search_tokens(q)
        if not tokens:
            parts.append("p.ean = :exact_query")
            params["exact_query"] = q.strip()
        else:
            # AND across query tokens, independent of order; exact EAN is always accepted.
            parts.append("(CASE WHEN EXISTS (SELECT 1 FROM store.catalog_effective_v1 exact WHERE exact.ean = :exact_query) THEN p.ean = :exact_query ELSE " + SEARCH_TEXT + " LIKE ALL(CAST(:patterns AS text[])) END)")
            params.update(exact_query=q.strip(), patterns=["%" + token + "%" for token in tokens])
    if edition != "all":
        parts.append(":edition_name = ANY(regexp_split_to_array(lower(btrim(coalesce(p.card->>'edition',''))), '[[:space:]]*[;,|·][[:space:]]*'))")
        params["edition_name"] = {"import":"импортное", "russian":"российское"}[edition]
    if category != "all":
        parts.append("p.ean = ANY(CAST(:category_eans AS text[]))")
        params["category"] = category
    if in_stock:
        parts.append("s.quantity > 0")
    if max_price_minor is not None:
        parts.append("r.status = 'MATCH' AND r.amount_minor <= :max_price_minor")
        params["max_price_minor"] = max_price_minor
    return (" WHERE " + " AND ".join(parts) if parts else ""), params

def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"

@lru_cache(maxsize=8192)
def artist_identity(name, artist):
    value = filter_artist(display_name(name, artist))
    return value, artist_key(value)

def artist_rows_cached(conn):
    rows = conn.execute(text("SELECT p.ean, p.card->>'name' AS name, p.card->>'artist' AS artist" + JOIN + " ORDER BY p.ean")).mappings()
    for row in rows:
        name, key = artist_identity(row['name'], row['artist'])
        if name:
            yield row['ean'], name, key

def artist_rows(conn):
    """Preserve the two-field iterator used by notification services."""
    for ean, name, _key in artist_rows_cached(conn):
        yield ean, name

def label_rows(conn):
    sql = "SELECT p.ean, p.card->'publisher' AS publisher, p.card->'specs' AS specs" + JOIN + " ORDER BY p.ean"
    return conn.execute(text(sql)).mappings()

@router.get("/labels")
def labels(response: Response):
    no_cache(response)
    with read_catalog() as conn:
        items = facets(label_rows(conn))
        return {"items": items, "total": len(items)}

@router.get("/artists")
def artists(response: Response):
    no_cache(response)
    with read_catalog() as conn:
        result = {}
        for ean, name, key in artist_rows_cached(conn):
            item = result.setdefault(key, {"name": name, "count": 0})
            item["count"] += 1
        return {"items": sorted(result.values(), key=lambda item: artist_key(item["name"])), "total": len(result)}

# Keep the filter, totals and both public/admin cards on the same resolver.
# Project only format metadata, excluding descriptions and image galleries.
FORMAT_COLUMNS = ", ".join("p.card->'" + key + "' AS " + key for key in KEYS)

def format_rows(conn, join):
    for row in conn.execute(text("SELECT p.ean, " + FORMAT_COLUMNS + join)).mappings():
        category, _, box = resolve(row['ean'], row)
        yield row['ean'], category, box


def category_rows(conn, join):
    for ean, category, _ in format_rows(conn, join):
        yield ean, category


def catalog_page(conn, where, params, sort, limit, offset, include_hidden=False, *, box_set=False, counts=None):
    args = {**params, "limit": limit, "offset": offset}
    join = JOIN
    cols = COLS
    relation = "store.catalog_effective_v1"
    search_relation = "store.catalog_effective_search_v1"
    if include_hidden:
        relation = "store.catalog_effective_all_v1"
        search_relation = "store.catalog_effective_search_all_v1"
        join = JOIN.replace("store.catalog_effective_v1",relation)
        cols += ",p.hidden,p.revision"
        where = where.replace("store.catalog_effective_v1",relation)
    if box_set or counts is not None:
        category = args.pop("category", "all")
        selected, boxes = [], []
        for ean, kind, is_box in format_rows(conn, join):
            if category != "all" and category != kind:
                continue
            selected.append(ean)
            if is_box:
                boxes.append(ean)
        if category != "all":
            args["category_eans"] = selected
        args["box_eans"] = boxes
        if box_set:
            where += (" AND " if where else " WHERE ") + "p.ean = ANY(CAST(:box_eans AS text[]))"
    elif "category" in args:
        category = args.pop("category")
        args["category_eans"] = [ean for ean, k in category_rows(conn,join) if k == category]
    aggregate = "count(*) AS total"
    if counts is not None:
        aggregate += ", count(*) FILTER (WHERE ean = ANY(CAST(:box_eans AS text[]))) AS box_count"
    if "patterns" in params:
        clause = "(CASE WHEN EXISTS (SELECT 1 FROM " + relation + " exact WHERE exact.ean = :exact_query) THEN p.ean = :exact_query ELSE " + SEARCH_TEXT + " LIKE ALL(CAST(:patterns AS text[])) END)"
        if where.count(clause) != 1:
            raise HTTPException(503, "Catalog unavailable")
        exact = conn.execute(text("SELECT EXISTS(SELECT 1 FROM " + relation + " WHERE ean=:exact_query)"), {"exact_query": args["exact_query"]}).scalar_one()
        patterns = args.pop("patterns")
        if exact:
            where = where.replace(clause, "p.ean = :exact_query", 1)
        else:
            if conn.execute(text("SELECT revision,ddl_digest FROM store.catalog_search_schema_revision")).all() != [("search_v1", "338d73345e70a7cd2fe789b1940661e504eaf0310bfc9fd47e79d476f6e97616")]:
                raise HTTPException(503, "Catalog unavailable")
            args.pop("exact_query")
            predicates = []
            for i, pattern in enumerate(patterns):
                key = "search_pat_" + str(i)
                args[key] = pattern
                predicates.append("x.search_text LIKE :" + key)
            where = where.replace(clause, "(" + " AND ".join(predicates) + ")", 1)
            order = SORT[sort]
            outer = order.replace("p.", "page.").replace("r.", "page.")
            sql = ("WITH matched AS MATERIALIZED (SELECT p.ean" + join +
                   " JOIN " + search_relation + " x ON x.ean=p.ean " + where + "), "
                   "page AS MATERIALIZED (SELECT " + cols + join +
                   " JOIN matched m ON m.ean=p.ean ORDER BY " + order + " LIMIT :limit OFFSET :offset) "
                   "SELECT totals.total AS search_total, " +
                   ("totals.box_count, " if counts is not None else "") +
                   "page.* FROM (SELECT " + aggregate + " FROM matched) totals "
                   "LEFT JOIN page ON TRUE ORDER BY " + outer)
            rows = [dict(row) for row in conn.execute(text(sql), args).mappings().all()]
            if not rows:
                raise HTTPException(503, "Catalog unavailable")
            if counts is not None:
                counts["box_set_count"] = rows[0]["box_count"]
                for row in rows:
                    row.pop("box_count")
            total = rows[0]["search_total"]
            if any(row.pop("search_total") != total for row in rows):
                raise HTTPException(503, "Catalog unavailable")
            if rows[0]["ean"] is None:
                if len(rows) != 1 or any(v is not None for v in rows[0].values()):
                    raise HTTPException(503, "Catalog unavailable")
                rows = []
            return total, rows
    if counts is not None:
        totals = conn.execute(text("SELECT " + aggregate + join + where), args).mappings().one()
        total = totals["total"]
        counts["box_set_count"] = totals["box_count"]
    else:
        total = conn.execute(text("SELECT count(*)" + join + where), args).scalar_one()
    rows = conn.execute(text("SELECT " + cols + join + where + " ORDER BY " +
                        SORT[sort] + " LIMIT :limit OFFSET :offset"), args).mappings().all()
    return total, rows


@router.get("")
def catalog(response: Response, q: str = Query("", max_length=160),
            category: Category = "all", in_stock: bool = False,
            edition: Edition = "all",
            artist: str = Query("", max_length=240), artist_exact: bool = False,
            max_price_minor: int | None = Query(None, ge=0, le=10000000000),
            sort: Sort = "new", limit: int = Query(48, ge=1, le=100),
            offset: int = Query(0, ge=0, le=50000),
            label: str = Query("", max_length=3000),
            box_set: bool = False, with_box_count: bool = False):
    no_cache(response)
    where, params = filters(q, category, in_stock, max_price_minor, edition)
    with read_catalog() as conn:
        label_key = normalize(label).lower()
        if label_key:
            params["label_eans"] = [row["ean"] for row in label_rows(conn)
                                    if label_key in card_labels(row["specs"], row["publisher"])]
            where += (" AND " if where else " WHERE ") + "p.ean = ANY(CAST(:label_eans AS text[]))"
        selected = artist_key(artist)
        if selected:
            matches = [ean for ean, name, key in artist_rows_cached(conn)
                       if (key == selected if artist_exact else selected in key)]
            where += (" AND " if where else " WHERE ") + "p.ean = ANY(CAST(:artist_eans AS text[]))"
            params["artist_eans"] = matches
        counts = {} if with_box_count else None
        total, rows = catalog_page(conn, where, params, sort, limit, offset,
                                   box_set=box_set, counts=counts)
        return {**(counts or {}), "items": [public_item(r) for r in rows], "total": total,
                "limit": limit, "offset": offset, "sales_enabled": False,
                "data_mode": "shared", "next_offset": offset + len(rows) if offset + len(rows) < total else None}

@router.get("/summary")
def summary(response: Response):
    no_cache(response)
    with read_catalog() as conn:
        totals = dict(conn.execute(text("""SELECT count(*) AS total,
            count(*) FILTER (WHERE s.quantity > 0) AS in_stock,
            count(*) FILTER (WHERE s.quantity IS NULL) AS stock_unknown,
            count(*) FILTER (WHERE s.quantity = 0) AS out_of_stock,
            count(*) FILTER (WHERE r.status = 'MATCH') AS priced,
            count(*) FILTER (WHERE r.status <> 'MATCH') AS unpriced,
            count(*) FILTER (WHERE s.quantity > 0 AND r.status = 'MATCH') AS priced_in_stock,
            count(*) FILTER (WHERE s.quantity > 0 AND r.status <> 'MATCH') AS unpriced_in_stock,
            max(r.amount_minor) FILTER (WHERE r.status = 'MATCH') AS max_price_minor,
            min(s.source_updated_at) AS oldest_stock_as_of,
            max(s.source_updated_at) AS newest_stock_as_of""" + JOIN)).mappings().one())
        categories = dict(Counter(k for _, k in category_rows(conn,JOIN)))
        imported = conn.execute(text("SELECT max(imported_at) FROM store.catalog_imports")).scalar_one()
        return {**totals, "categories": categories, "imported_at": imported,
                "data_mode": "shared", "sales_enabled": False}


FEATURED_CONFIG = Path(__file__).resolve().parent / "storefront" / "featured.json"

@router.get("/featured")
def featured(response: Response):
    no_cache(response)
    from app.content_public import published
    with read_catalog() as conn:
        data=published(conn)
    return data['carousel']

@router.get("/content")
def content(response:Response):
    from app.content_public import published
    no_cache(response)
    with read_catalog() as conn:return published(conn)

@router.get("/content-media/{sha}")
def content_media(sha:str):
    from app.content_public import media
    with read_catalog() as conn:return media(conn,sha)

@router.get("/item")
def item(response: Response, ean: str = Query(..., min_length=1, max_length=240)):
    no_cache(response)
    with read_catalog() as conn:
        row = conn.execute(text("SELECT " + COLS + JOIN + " WHERE p.ean = :ean"),
                           {"ean": ean}).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Product not found")
        return public_item(row, detail=True)
