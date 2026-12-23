#!/usr/bin/env python3
"""Retail Chain market-price agent: competitor shelf prices into retail_sales, every night.

    python agent.py collect every enabled site, then every sheet dropped in the inbox
    python agent.py collect --dry-run which site would be read and why not, robots.txt of those
                                        that would, every sheet in the inbox checked; writes nothing
    python agent.py import FILE... one sheet or more, named by hand (left where they are)
    python agent.py --probe SITE before enabling a site: its robots.txt and sitemap, and three
                                        product pages as read, or why not; writes nothing

A site is read only when config.ini enables it, records either who confirmed its terms of use allow
it or the permission its owner gave, gives its address, and its adapter is built (sites/__init__.py).
A site that blocks us is left alone for the rest of the day. Every refusal is recorded on the run
with the reason, which the Smart Sales page shows.

HOW IT BEHAVES ON A SITE
It says who it is on every request,
uses no proxy and gets round no site's defences. Pages come over HTTP, or through Scrapling's
browser for a site whose prices are drawn by JavaScript (render = browser). Once a night, robots.txt
obeyed, the delay and the daily page budget from config.ini. A block -- 403, a challenge page, or a
429 / 503 that does not name a short wait -- stops the site for the day. It is recorded with the
reason and is not worked round.

Odoo matches the prices to our items and compares them
(docs/reference/28-retail-smart-sales.md); this agent only collects.
"""
from __future__ import annotations

import argparse
import configparser
import contextlib
import logging
import logging.handlers
import os
import re
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fetch  # noqa: E402
from sites import SITES, SitemapSite  # noqa: E402
from sites import file_import  # noqa: E402
from sites.sitemap import CrawlState  # noqa: E402

DEFAULT_CONFIG = HERE / 'config.ini'
LOG_DIR = HERE / 'logs'
LOCK_FILE = HERE / 'agent.lock'
SHEETS = ('.csv', '.xlsx', '.xlsm')

# As pos_sync_agent: another run holds the lock, so the scheduled task tries again later.
BUSY = 75

# The agent's one name. The contact from config.ini goes in it: a site that wants us to stop knows
# whom to tell.
USER_AGENT = 'PriceCheck/1.0 (+{contact})'
KINDS = ('chain', 'delivery_app')
# A probe reads robots.txt, a few sitemaps and this many product pages, never more than PROBE_PAGES.
PROBE_PRODUCTS = 3
PROBE_PAGES = 8

_log = logging.getLogger('retail.market')


# --------------------------------------------------------------------------- configuration

def load_config(path: Path):
    if not path.exists():
        raise SystemExit(f"No config at {path}.\nCopy config.example.ini to config.ini and fill it in.")
    parser = configparser.ConfigParser()
    # utf-8-sig: Notepad writes a byte-order mark, which configparser reports as no section headers.
    parser.read(path, encoding='utf-8-sig')
    if 'target' not in parser or not parser['target'].get('dsn', '').strip():
        raise SystemExit(f"{path}: [target] dsn is required.")
    collect = parser['collect'] if 'collect' in parser else {}
    inbox = Path(collect.get('inbox', 'inbox').strip() or 'inbox')
    sites = []
    for section in parser.sections():
        if not section.startswith('site:'):
            continue
        s = parser[section]
        confirmed_on = s.get('terms_confirmed_on', '').strip()
        sites.append({
            'code': section.split(':', 1)[1].strip(),
            'name': s.get('name', '').strip() or section,
            'aliases': [a.strip() for a in s.get('aliases', '').split(',') if a.strip()],
            'enabled': s.getboolean('enabled', fallback=False),
            'base_url': s.get('base_url', '').strip(),
            'terms_confirmed_by': s.get('terms_confirmed_by', '').strip(),
            'terms_confirmed_on': date.fromisoformat(confirmed_on) if confirmed_on else None,
            'permission': s.get('permission', '').strip(),
            'kind': s.get('kind', 'chain').strip() or 'chain',
            # Blank: the adapter's own (sites/<code>.py). Set from what the first --probe showed.
            'product_pattern': s.get('product_pattern', '').strip(),
            'language_path': s.get('language_path', '').strip(),
            # A shop with no sitemap: its category pages, read for their links (sites/sitemap.py).
            'listing_pattern': s.get('listing_pattern', '').strip(),
            # browser: pages drawn by JavaScript, read through Scrapling's browser (fetch.Browser);
            # all: robots.txt and sitemaps through it too. render_wait: seconds to let a page draw.
            'render': s.get('render', '').strip().lower(),
            'render_wait': float(s.get('render_wait', '0').strip() or 0),
            # full: the browser loads images, fonts and stylesheets too, for a site that draws nothing
            # without them (Kheir Zaman).
            'render_resources': s.get('render_resources', '').strip().lower(),
            # Where the name and price are on a page with no schema.org data (sites/css.py); with
            # card_css, every product card of a category page is priced there, no product page read.
            'name_css': s.get('name_css', '').strip(),
            'price_css': s.get('price_css', '').strip(),
            'was_css': s.get('was_css', '').strip(),
            'barcode_css': s.get('barcode_css', '').strip(),
            'card_css': s.get('card_css', '').strip(),
            # Only these categories of product pages, or never these (sites/sitemap.py category_of):
            # a shop's slugs, apart by commas, spaces or lines.
            'categories': s.get('categories', '').strip(),
            'skip_categories': s.get('skip_categories', '').strip(),
            # The branch or delivery area the site is read for, shown beside its prices, and the
            # steps that pick it in the browser (fetch.choose_steps).
            'area': s.get('area', '').strip(),
            'choose': s.get('choose', '').strip(),
        })
        try:
            fetch.choose_steps(sites[-1]['choose'])
        except ValueError as exc:
            raise SystemExit(f"{path}: [{section}] choose: {exc}") from None
        if sites[-1]['render_resources'] not in ('', 'light', 'full'):
            raise SystemExit(f"{path}: [{section}] render_resources must be light or full.")
        if sites[-1]['render'] not in ('', 'http', 'browser', 'all'):
            raise SystemExit(f"{path}: [{section}] render must be http, browser or all.")
        if sites[-1]['kind'] not in KINDS:
            raise SystemExit(f"{path}: [{section}] kind must be one of {', '.join(KINDS)}.")
        for key in ('product_pattern', 'listing_pattern'):
            try:
                re.compile(sites[-1][key])
            except re.error as exc:
                raise SystemExit(f"{path}: [{section}] {key} is not a regular expression: {exc}") from None
    contact = collect.get('contact', '').strip()
    return {
        'dsn': parser['target']['dsn'].strip(),
        'contact': contact,
        'user_agent': USER_AGENT.format(contact=contact),
        'delay': float(collect.get('delay_seconds', '2')),
        'daily_pages': int(collect.get('daily_pages', '1000')),
        'inbox': inbox if inbox.is_absolute() else HERE / inbox,
        'sites': sites,
    }


def spellings(sites):
    """Every way a sheet may name a competitor, lowercased, to its code."""
    return {spelling.lower(): s['code'] for s in sites for spelling in (s['code'], s['name'], *s['aliases'])}


# --------------------------------------------------------------------------- the gate

def gate(site, contact):
    """(status, why) when the site must not be read tonight, or None when it may. In this order, so
    the reason given is the first thing a person has to do. Whether it blocked us earlier today is
    the run's to check (store.blocked_today): that needs the database."""
    adapter = SITES.get(site['code'])
    if adapter is None:
        return 'unknown', f"no adapter called {site['code']!r} in sites/"
    # Before `enabled`: a site whose terms forbid collection is refused even when someone enables it.
    if adapter.forbidden_by_terms and not site['permission']:
        return 'forbidden_by_terms', 'its terms of use forbid automated collection; only a permission from its ' \
                                     'owner, recorded in permission, lifts that'
    if not site['enabled']:
        return 'disabled', 'enabled = false in config.ini'
    if not site['permission'] and not (site['terms_confirmed_by'] and site['terms_confirmed_on']):
        return 'terms_unconfirmed', 'enabled, but neither are its terms of use confirmed to allow it nor is a ' \
                                    'permission from its owner recorded'
    if not contact:
        return 'no_contact', '[collect] contact is empty: the agent says who it is and how to reach us'
    if not site['base_url']:
        return 'no_address', 'base_url is empty'
    if not adapter.built:
        return 'not_built', 'its adapter is a stub: see the steps in sites/__init__.py'
    return None


# --------------------------------------------------------------------------- one site

def _fetcher(site, settings, budget, opener=None, sleep=None):
    """One site's fetcher as its section of config.ini sets it."""
    return fetch.Fetcher(site['base_url'], settings['user_agent'], settings['delay'], budget,
                         **({'opener': opener} if opener else {}), **({'sleep': sleep} if sleep else {}),
                         choose=site.get('choose'), render_wait=site.get('render_wait', 0),
                         render_all=site.get('render') == 'all',
                         render_full=site.get('render_resources') == 'full')


def read_site(site, settings, budget, today, opener=None, sleep=None, state=None):
    """(offers, pages read, status, message) of one site's pages; robots.txt first.

    A site that blocks us (403, 429, 503, a challenge page) is 'blocked', with the reason, and is
    not read again that day. That, robots.txt or the budget stopping the run keeps the prices read
    before. Any other failure keeps none: a parser that broke on a changed page may have read
    nonsense before it failed -- except on a sitemap site, whose pages are each priced on their
    own from standard data, so one odd page is skipped with its reason and the rest kept.

    `state` is a sitemap site's pages and sitemaps (store.load_crawl), changed in place."""
    adapter = SITES[site['code']](site)
    fetcher = _fetcher(site, settings, budget, opener, sleep)
    try:
        fetcher.read_robots()
    except fetch.Refused as exc:
        return [], 0, 'robots_unreadable', str(exc)
    if isinstance(adapter, SitemapSite):
        try:
            offers, status, message = adapter.collect(fetcher, state if state is not None else CrawlState(), today)
        finally:
            fetcher.close()
        return offers, fetcher.pages, status, message
    queue, seen, offers, skipped = list(adapter.start_urls(site['base_url'])), set(), {}, 0
    status, message = 'ok', None
    try:
        while queue:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            if not fetcher.allowed(url):
                skipped += 1
                continue
            found, more = adapter.parse(url, fetcher.fetch(url), today)
            for offer in found:
                offers[offer.product_key] = offer
            queue += [u for u in more if u not in seen]
    except fetch.Blocked as exc:
        status, message = 'blocked', str(exc)
    except fetch.Refused as exc:
        status, message = 'stopped', str(exc)
    except Exception as exc:  # noqa: BLE001 -- one site failing must not stop the others
        return [], fetcher.pages, 'failed', f"{type(exc).__name__}: {exc}"
    if skipped:
        message = '; '.join(filter(None, [message, f'{skipped} page(s) robots.txt does not allow, skipped']))
    if any(o.competitor_id != site['code'] for o in offers.values()):
        return [], fetcher.pages, 'failed', 'the adapter returned offers of another competitor'
    return list(offers.values()), fetcher.pages, status, message


# --------------------------------------------------------------------------- the run

def _sheets(inbox: Path):
    if not inbox.is_dir():
        return []
    return sorted(p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in SHEETS)


def _set_aside(path: Path, folder: str, errors=None):
    target = path.parent / folder
    target.mkdir(exist_ok=True)
    moved = target / f"{datetime.now():%Y%m%d-%H%M%S}_{path.name}"
    shutil.move(str(path), moved)
    if errors:
        moved.with_name(moved.name + '.errors.txt').write_text('\n'.join(errors) + '\n', encoding='utf-8')
    return moved


def dry_run(settings, files, read_sites=True, opener=None):
    """Says what a run would do, from config.ini, robots.txt and the sheets; writes nothing."""
    failed = 0
    for site in settings['sites'] if read_sites else ():
        refused = gate(site, settings['contact'])
        if refused:
            _log.info("  %-10s %-18s %s", site['code'], *refused)
            continue
        fetcher = _fetcher(site, settings, 0, opener)
        try:
            fetcher.read_robots()
        except fetch.Refused as exc:
            failed += 1
            _log.info("  %-10s %-18s %s", site['code'], 'robots_unreadable', exc)
            continue
        adapter = SITES[site['code']](site)
        starts = adapter.roots(fetcher) if isinstance(adapter, SitemapSite) else adapter.start_urls(site['base_url'])
        allowed = [u for u in starts if fetcher.allowed(u)]
        _log.info("  %-10s %-18s %s of %s start page(s) allowed by robots.txt, %.0f s between pages",
                  site['code'], 'would_read', len(allowed), len(starts), fetcher.delay)
    known = spellings(settings['sites'])
    for path in files:
        offers, errors = file_import.read(path, known, date.today())
        failed += bool(errors)
        for error in errors:
            _log.error("    %s", error)
        _log.info("  %-28s %s", path.name, f"{len(offers)} price(s), fine" if not errors else "would be rejected")
    _log.info("=== dry run end: nothing written ===")
    return 1 if failed else 0


def _today_so_far(settings, code, today):
    """(why the site blocked us earlier today or None, pages already read from it today), from
    retail_sales; (None, 0) when the database cannot be asked -- a probe needs none."""
    try:
        import store
        with contextlib.closing(store.connect(settings['dsn'])) as pg:
            return store.blocked_today(pg, code, today), store.pages_today(pg, code, today)
    except Exception as exc:  # noqa: BLE001
        _log.info("  (could not ask retail_sales what %s did today: %s)", code, exc)
        return None, 0


def probe(settings, code, opener=None, sleep=None):
    """The owner's check before enabling a site: robots.txt, its sitemap, and PROBE_PRODUCTS
    product pages as read, or why not. The same rules as a run -- the gate (everything but
    `enabled`), robots.txt, the delay, a block stopping it, what is left of the day's pages --
    within PROBE_PAGES pages; nothing is written, so a run later that day does not count these.
    Returns the exit code: 0 when at least one page gave a price."""
    site = next((s for s in settings['sites'] if s['code'] == code), None)
    if site is None:
        _log.error("no [site:%s] in config.ini (there are: %s)", code, ', '.join(s['code'] for s in settings['sites']))
        return 2
    # `enabled` is what turns the nightly run on; the probe is how one decides to. Everything
    # else -- terms or permission, Carrefour's terms, the contact, the address -- still holds.
    refused = gate({**site, 'enabled': True}, settings['contact'])
    if refused:
        _log.info("%s: not probed, %s: %s", code, *refused)
        return 1
    adapter = SITES[code](site)
    if not isinstance(adapter, SitemapSite):
        _log.info("%s: its adapter does not read a sitemap; nothing to probe", code)
        return 1
    today = date.today()
    blocked, spent = _today_so_far(settings, code, today)
    if blocked is not None:
        _log.info("%s: not probed, it blocked us earlier today: %s", code, blocked)
        return 1
    budget = min(PROBE_PAGES, settings['daily_pages'] - spent)
    if budget <= 0:
        _log.info("%s: not probed, the %s pages of the day are read already", code, settings['daily_pages'])
        return 1
    fetcher = _fetcher(site, settings, budget, opener, sleep)
    _log.info("=== probe %s (%s) as %s; nothing is written ===", code, site['base_url'], settings['user_agent'])
    try:
        fetcher.read_robots()
        lines, priced = adapter.probe(fetcher, today, products=PROBE_PRODUCTS)
    except fetch.Blocked as exc:
        _log.info("%s: BLOCKED, %s -- left alone for the rest of the day", code, exc)
        return 1
    except (fetch.Refused, OSError) as exc:
        _log.info("%s: stopped, %s", code, exc)
        return 1
    finally:
        fetcher.close()
    for line in lines:
        _log.info("  %s", line)
    _log.info("=== probe %s end: %s page(s) read, %s of them priced ===", code, fetcher.pages, priced)
    return 0 if priced else 1


def run(settings, files=None, read_sites=True, opener=None, sleep=None):
    """Every site that passes the gate, then the sheets: `files` named by hand (`import`, which
    reads no site), else the inbox's, which are moved to imported\\ or rejected\\ once read.
    Returns the exit code."""
    # Here, not at the top: a dry run needs neither pg8000 nor the database.
    import store
    from_inbox = files is None
    files = _sheets(settings['inbox']) if from_inbox else [Path(f) for f in files]
    today = date.today()
    with contextlib.closing(store.connect(settings['dsn'])) as pg:
        store.apply_schema(pg)
        store.save_competitors(pg, [(s['code'], s['name'], s['kind'], gate(s, settings['contact']) is None,
                                     s['terms_confirmed_on'], s['permission'] or None, s.get('area'))
                                    for s in settings['sites']])
        run_id = store.start_run(pg)
        try:
            failed = _read_sites(store, pg, run_id, settings, today, opener, sleep) if read_sites else 0
            failed += _read_sheets(store, pg, run_id, settings, files, from_inbox, today)
            store.finish_run(pg, run_id, 'failed' if failed else 'ok')
        except Exception as exc:
            _log.error("%s: %s", type(exc).__name__, exc)
            store.finish_run(pg, run_id, 'failed')
            return 1
    _log.info("=== run %s end: %s source(s) failed ===", run_id, failed)
    return 1 if failed else 0


def _read_sites(store, pg, run_id, settings, today, opener, sleep):
    failed = 0
    for site in settings['sites']:
        refused = gate(site, settings['contact'])
        if refused:
            store.record(pg, run_id, site['code'], 'site', refused[0], message=refused[1])
            _log.info("%-10s %s: %s", site['code'], *refused)
            continue
        blocked = store.blocked_today(pg, site['code'], today)
        if blocked is not None:
            # Not retried, not worked round: the site said no today.
            store.record(pg, run_id, site['code'], 'site', 'blocked', message=f"earlier today: {blocked}")
            _log.info("%-10s blocked earlier today, left alone: %s", site['code'], blocked)
            continue
        budget = settings['daily_pages'] - store.pages_today(pg, site['code'], today)
        if budget <= 0:
            store.record(pg, run_id, site['code'], 'site', 'budget_spent',
                         message=f"{settings['daily_pages']} pages already read today")
            continue
        state = store.load_crawl(pg, site['code']) if issubclass(SITES[site['code']], SitemapSite) else None
        offers, pages, status, message = read_site(site, settings, budget, today, opener, sleep, state)
        source = 'app' if site['kind'] == 'delivery_app' else 'site'
        new = store.save_offers(pg, offers, run_id, source).get(site['code'], 0)
        if state is not None:
            store.save_crawl(pg, site['code'], state)
        failed += status in ('failed', 'robots_unreadable')
        store.record(pg, run_id, site['code'], 'site', status, pages=pages, read=len(offers), new=new,
                     message=message)
        _log.info("%-10s %s: %s page(s), %s price(s), %s new%s", site['code'], status, pages, len(offers), new,
                  f" -- {message}" if message else '')
    return failed


def _read_sheets(store, pg, run_id, settings, files, from_inbox, today):
    failed = 0
    known = spellings(settings['sites'])
    for path in files:
        offers, errors = file_import.read(path, known, today)
        if errors:
            failed += 1
            for error in errors:
                _log.error("  %s", error)
            store.record(pg, run_id, None, 'file', 'rejected', file_name=path.name, message='; '.join(errors[:5]))
            if from_inbox:
                _set_aside(path, 'rejected', errors)
            continue
        new = store.save_offers(pg, offers, run_id)
        for competitor in sorted({o.competitor_id for o in offers}):
            store.record(pg, run_id, competitor, 'file', 'imported', file_name=path.name,
                         read=sum(o.competitor_id == competitor for o in offers), new=new.get(competitor, 0))
        if from_inbox:
            _set_aside(path, 'imported')
        _log.info("%s: %s price(s), %s new", path.name, len(offers), sum(new.values()))
    return failed


# --------------------------------------------------------------------------- entry point

@contextlib.contextmanager
def single_instance(path=LOCK_FILE):
    """As pos_sync_agent: an OS lock on an open handle, released by the OS even after a crash."""
    handle = open(path, 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}".encode())
        handle.flush()
        try:
            yield True
        finally:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                with contextlib.suppress(OSError):
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


def setup_logging(verbose=False):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter('%(asctime)s  %(levelname)-7s  %(message)s', '%Y-%m-%d %H:%M:%S')
    rotating = logging.handlers.RotatingFileHandler(
        LOG_DIR / 'agent.log', maxBytes=2_000_000, backupCount=10, encoding='utf-8')
    rotating.setFormatter(fmt)
    _log.addHandler(rotating)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    _log.addHandler(console)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Competitor shelf prices into retail_sales.")
    parser.add_argument('command', nargs='?', choices=('collect', 'import'))
    parser.add_argument('files', nargs='*', type=Path, help="import: the sheets to read")
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    parser.add_argument('--dry-run', action='store_true', help="say what would be read; write nothing")
    parser.add_argument('--probe', metavar='SITE',
                        help="read SITE's robots.txt, sitemap and three product pages; say what they give; "
                             "write nothing")
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args(argv)
    if bool(args.command) == bool(args.probe):
        parser.error("give either collect, import FILE... or --probe SITE")
    if args.command == 'import' and not args.files:
        parser.error("import needs at least one file")

    setup_logging(args.verbose)
    settings = load_config(args.config)
    files = args.files if args.command == 'import' else None
    with single_instance() as acquired:
        if not acquired:
            _log.info("another run is already in progress; leaving it to finish")
            return BUSY
        if args.probe:
            return probe(settings, args.probe)
        if args.dry_run:
            return dry_run(settings, files if files is not None else _sheets(settings['inbox']),
                           read_sites=files is None)
        return run(settings, files, read_sites=files is None)


if __name__ == '__main__':
    sys.exit(main())
