"""Writing competitor prices to retail_sales (schema.sql).

The connection is pos_sync_agent's own (sink.py): pg8000, every address tried, the database created on
first use. The two agents sit side by side on the branch machine and reach PostgreSQL one proven
way, through the same tunnel when the database is on the server.
"""
from __future__ import annotations

import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'pos_sync_agent'))

import sink  # noqa: E402 (pos_sync_agent/sink.py)

SCHEMA = Path(__file__).resolve().parent / 'schema.sql'
connect, transaction = sink.connect, sink.transaction


def apply_schema(cnx):
    # As pos_sync_agent does it: pg8000 runs one statement per execute, and some comments hold a ';'.
    text = re.sub(r'--[^\n]*', '', SCHEMA.read_text(encoding='utf-8'))
    with transaction(cnx) as cur:
        for statement in text.split(';'):
            if statement.strip():
                cur.execute(statement)


def save_competitors(cnx, competitors):
    """[(competitor_id, name, kind, site read, terms_confirmed_on, permission, area)] as config.ini
    says them now."""
    now = datetime.now(timezone.utc)
    with transaction(cnx) as cur:
        for code, name, kind, enabled, confirmed, permission, area in competitors:
            cur.execute("""
                INSERT INTO market_competitor (competitor_id, name, kind, site_enabled, terms_confirmed_on, permission,
                                               area, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (competitor_id) DO UPDATE SET name = EXCLUDED.name, kind = EXCLUDED.kind,
                    site_enabled = EXCLUDED.site_enabled, terms_confirmed_on = EXCLUDED.terms_confirmed_on,
                    permission = EXCLUDED.permission, area = EXCLUDED.area, updated_at = EXCLUDED.updated_at""",
                        (code, name, kind, enabled, confirmed, permission, area or None, now))


def start_run(cnx):
    with transaction(cnx) as cur:
        cur.execute("INSERT INTO market_run DEFAULT VALUES RETURNING run_id")
        return cur.fetchone()[0]


def finish_run(cnx, run_id, status):
    cnx.rollback()
    with transaction(cnx) as cur:
        cur.execute("UPDATE market_run SET finished_at = now(), status = %s WHERE run_id = %s", (status, run_id))


def record(cnx, run_id, competitor_id, source, status, file_name=None, pages=0, read=0, new=0, message=None):
    cnx.rollback()
    with transaction(cnx) as cur:
        cur.execute("""
            INSERT INTO market_run_source (run_id, competitor_id, source, file_name, status, pages, prices_read,
                                           prices_new, message)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (run_id, competitor_id, source, file_name, status, pages, read, new, message))


def _day(today: date):
    """The day as this machine's clock has it, as two instants: started_at::date would cut it by the
    database's timezone instead, and the hours between the two midnights would fall on the wrong day."""
    start = datetime.combine(today, time.min).astimezone()
    return start, datetime.combine(today + timedelta(days=1), time.min).astimezone()


def pages_today(cnx, competitor_id, today: date):
    """Pages already read from a site today, by every run: the budget is a day's, not a run's."""
    cur = cnx.cursor()
    cur.execute("""
        SELECT coalesce(sum(s.pages), 0) FROM market_run_source s JOIN market_run r USING (run_id)
        WHERE s.competitor_id = %s AND s.source = 'site' AND r.started_at >= %s AND r.started_at < %s""",
        (competitor_id, *_day(today)))
    found = cur.fetchone()[0]
    cnx.commit()
    return int(found)


def blocked_today(cnx, competitor_id, today: date):
    """Why the site blocked us earlier today, or None: a block holds for the rest of the day."""
    cur = cnx.cursor()
    cur.execute("""
        SELECT s.message FROM market_run_source s JOIN market_run r USING (run_id)
        WHERE s.competitor_id = %s AND s.source = 'site' AND s.status = 'blocked'
          AND r.started_at >= %s AND r.started_at < %s
        ORDER BY s.run_id LIMIT 1""", (competitor_id, *_day(today)))
    found = cur.fetchone()
    cnx.commit()
    return (found[0] or '') if found else None


def load_crawl(cnx, competitor_id):
    """What the agent knows of a site's product pages and sitemaps (sites/sitemap.CrawlState).

    A page is linked when the product it gave carries a barcode that is one of our item codes, the
    same test the comparison screen links by (BARCODE_SQL in Smart Sales' core/market.py). A link
    the administrator approved by name lives in Odoo, out of the agent's sight: such a page is
    refreshed as the rotation comes round to it."""
    from sites.sitemap import CrawlState, Page, SitemapFile
    cur = cnx.cursor()
    cur.execute("SELECT to_regclass('item_code') IS NOT NULL")
    has_items = cur.fetchone()[0]
    linked = "ic.barcode IS NOT NULL" if has_items else "false"
    ours = """LEFT JOIN (SELECT DISTINCT lpad(code, 14, '0') AS barcode FROM item_code
                         WHERE code ~ '^[0-9]{8,14}$') ic ON ic.barcode = d.barcode""" if has_items else ""
    cur.execute(f"""
        SELECT p.url, p.product_key, p.listed_on, p.last_fetched, p.last_result, p.message, p.availability,
               p.fetch_seq, {linked}
        FROM market_page p
        LEFT JOIN market_product d ON d.competitor_id = p.competitor_id AND d.product_key = p.product_key
        {ours}
        WHERE p.competitor_id = %s""", (competitor_id,))  # nosec B608 # constant SQL fragments; values are params
    pages = [Page(*row[:8], linked=bool(row[8])) for row in cur.fetchall()]
    cur.execute("SELECT url, last_read, last_result, is_root FROM market_sitemap WHERE competitor_id = %s",
                (competitor_id,))
    sitemaps = [SitemapFile(*row) for row in cur.fetchall()]
    cnx.commit()
    return CrawlState(pages, sitemaps)


def _upsert(cur, sql, conflict, rows, width, chunk=500):
    # Many rows a statement: the first walk of a sitemap lists thousands of pages, and one round
    # trip each through the tunnel would take longer than the night's reading.
    for start in range(0, len(rows), chunk):
        part = rows[start:start + chunk]
        values = ', '.join(['(' + ', '.join(['%s'] * width) + ')'] * len(part))
        cur.execute(f"{sql} VALUES {values} {conflict}", [v for row in part for v in row])


def save_crawl(cnx, competitor_id, state):
    """Writes the pages and sitemaps the run changed."""
    pages = [state.pages[u] for u in sorted(state.changed)]
    sitemaps = [state.sitemaps[u] for u in sorted(state.changed_sitemaps)]
    with transaction(cnx) as cur:
        _upsert(cur, """INSERT INTO market_page (competitor_id, url, product_key, listed_on, last_fetched, last_result,
                                                 message, availability, fetch_seq)""",
                """ON CONFLICT (competitor_id, url) DO UPDATE SET
                       product_key = coalesce(EXCLUDED.product_key, market_page.product_key),
                       listed_on = EXCLUDED.listed_on, last_fetched = EXCLUDED.last_fetched,
                       last_result = EXCLUDED.last_result, message = EXCLUDED.message,
                       availability = EXCLUDED.availability, fetch_seq = EXCLUDED.fetch_seq""",
                [(competitor_id, p.url, p.product_key, p.listed_on, p.last_fetched, p.last_result,
                  None if p.message is None else str(p.message)[:1000], p.availability, p.seq) for p in pages], 9)
        _upsert(cur, "INSERT INTO market_sitemap (competitor_id, url, is_root, last_read, last_result)",
                """ON CONFLICT (competitor_id, url) DO UPDATE SET is_root = EXCLUDED.is_root,
                       last_read = EXCLUDED.last_read, last_result = EXCLUDED.last_result""",
                [(competitor_id, s.url, s.root, s.last_read, s.last_result) for s in sitemaps], 5)


def save_offers(cnx, offers, run_id, source=None):
    """Writes the products and their prices in one transaction; returns {competitor: prices new}.
    `source` is the kind of every price ('site' or 'app'); a sheet's offers carry their own.

    A product already known takes its newest name, size and barcode (a barcode once read is not
    dropped by a later row without one). A price already stored for that product and day is kept:
    importing a sheet twice changes nothing, and a history is never rewritten.
    """
    new = {}
    with transaction(cnx) as cur:
        for o in offers:
            cur.execute("""
                INSERT INTO market_product (competitor_id, product_key, name, size_text, barcode, url, first_seen,
                                            last_seen)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (competitor_id, product_key) DO UPDATE SET
                    name = EXCLUDED.name, size_text = coalesce(EXCLUDED.size_text, market_product.size_text),
                    barcode = coalesce(EXCLUDED.barcode, market_product.barcode),
                    url = coalesce(EXCLUDED.url, market_product.url),
                    first_seen = least(market_product.first_seen, EXCLUDED.first_seen),
                    last_seen = greatest(market_product.last_seen, EXCLUDED.last_seen)""",
                        (o.competitor_id, o.product_key, o.name, o.size_text, o.barcode, o.url, o.observed_on,
                         o.observed_on))
            cur.execute("""
                INSERT INTO market_price (competitor_id, product_key, observed_on, price, source, run_id, regular_price)
                VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING 1""",
                        (o.competitor_id, o.product_key, o.observed_on, o.price, source or o.source, run_id,
                         o.regular_price if o.regular_price and o.regular_price > o.price else None))
            new[o.competitor_id] = new.get(o.competitor_id, 0) + len(cur.fetchall())
    return new
