"""Reading a competitor's pages: what robots.txt allows, one page at a time, saying who we are, and
no more pages a day than config.ini allows.

Pages come over plain HTTP or, for a site whose prices are drawn by JavaScript (`render = browser`
in config.ini), through Scrapling's browser (Browser below). On the owner lifted the
limits he had set (pages a day, the delay). One thing has not changed: nothing here
gets round a site's defences. The agent sends one honest User-Agent, uses no proxy, and solves no
captcha or Cloudflare challenge. A block is taken as the answer.

robots.txt is read before every run, never remembered from the last: a site that closes a path
today is not read on it tonight. A missing one (404, 410) means everything is allowed, as the
standard says. One that cannot be read (no answer, a server error) stops the site for the run.
A site that answers 403, or sends a challenge page (a captcha, «checking your browser») in place of
the page, is blocking us: Blocked, and the agent leaves it alone for the rest of the day. A 429 or
503 that names a short Retry-After is waited out once. A second one, or one with no such wait, is a block.

Only the site's own host is ever read (with or without www.), redirects included: each redirect is
checked against the host and robots.txt before it is followed. No answer is read past MAX_BYTES.
"""
from __future__ import annotations

import email.utils
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser



def use_system_certificates():
    """Checks HTTPS certificates the way Windows and the browsers do, when truststore is installed.

    Python's own store has no way to fetch a missing intermediate certificate, which browsers do:
    Metro's and Kheir Zaman's sites failed CERTIFICATE_VERIFY_FAILED from the branch machine while
    they opened in Chrome. truststore asks the system to verify instead -- every
    certificate is still checked. Without it, Python's own store, as before. True when it is used."""
    try:
        import truststore
    except ImportError:
        return False
    truststore.inject_into_ssl()
    return True


use_system_certificates()

TIMEOUT = 30
STOP_STATUSES = (403, 429, 503)
# Words of the challenge pages anti-bot services send with a 200, read in the first bytes of a page
# only to know we were turned away, never to answer the challenge. Not a bare «captcha»: a normal
# page carries one on its login form.
CHALLENGE_MARKS = (b'cf-challenge', b'challenge-platform', b'checking your browser', b'attention required!',
                   b'are you a robot', b'verify you are human', b'px-captcha', b'_incapsula_resource')
# The sitemap protocol's own ceiling for one file, and far above any product page.
MAX_BYTES = 50 * 1024 * 1024
# A 429 or 503 asking us to come back within this many seconds is waited out, once.
RETRY_AFTER_MAX = 120
# robots.txt answers that mean there is none, so nothing is disallowed (RFC 9309, 2.3.1.3).
NO_ROBOTS = (404, 410)


class Refused(Exception):
    """The site may not be read now: robots.txt unreadable or against the page, or the budget spent."""


class Blocked(Refused):
    """The site turned us away (403, 429, 503, a challenge page): not read again today."""


class _SameSite(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to a page the fetcher itself would read: urlopen's own handler goes
    wherever the answer points, so a site (or anybody in front of it) could send the agent to any host.
    One that is not followed is the redirect's own HTTPError, as for any other page that cannot be read."""

    def __init__(self, fetcher):
        self.fetcher = fetcher

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.fetcher.may_follow(newurl):
            raise urllib.error.HTTPError(req.full_url, code, f'redirect to {newurl} not followed', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def host_of(url):
    """The host a page is on, the same with or without www.: a robots.txt or a sitemap often names
    the shop without www. while its pages are reached with it."""
    host = urllib.parse.urlsplit(url).netloc.lower()
    return host[4:] if host.startswith('www.') else host


def retry_after(headers, now=time.time):
    """The seconds a Retry-After header asks for (a number or a date), None when it gives none."""
    value = (headers.get('Retry-After') if headers is not None else None) or ''
    value = value.strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0, int(when.timestamp() - now()))


def choose_steps(text):
    """[(action, selector, value)] from config.ini's `choose`: the clicks a person makes to pick the
    branch whose prices the site shows (El Fergany: governorate, city, branch, save), separated by
    «|». `select <css> = <option shown>` picks an option of a <select>; `click <css>` clicks.
    ValueError on a step that is neither."""
    steps = []
    for part in filter(None, (p.strip() for p in (text or '').split('|'))):
        action, _, rest = part.partition(' ')
        if action == 'select' and '=' in rest:
            selector, _, value = rest.partition('=')
            steps.append(('select', selector.strip(), value.strip()))
        elif action == 'click' and rest.strip():
            steps.append(('click', rest.strip(), None))
        else:
            raise ValueError(f'{part!r} is neither «select <css> = <option>» nor «click <css>»')
    return steps


class Browser:
    """Scrapling's browser, one for the site's whole run, opened on the first page it renders.

    Scrapling 0.5's only browser is its StealthySession (patchright). Everything in it that would
    hide us is turned off: our own User-Agent instead of a made-up one, no Google referer, no
    Cloudflare solving, no canvas noise, no proxy, one attempt. It only runs the page's JavaScript,
    which a site that draws its prices in the browser needs; the page as drawn is what is read."""

    # Milliseconds after each step of `choose`, for the site to load the next list.
    STEP_WAIT = 1500

    def __init__(self, user_agent, choose=None, wait=0, full=False):
        self.user_agent = user_agent
        # Images, fonts and stylesheets are left out to go faster, unless the site does not draw
        # without them (config.ini render_resources = full): Kheir Zaman's home page came back empty,
        # and whole with them.
        self._full = full
        self._session = None
        # The branch is picked on the first page; the session keeps it for the pages after.
        self._steps = choose_steps(choose)
        # Seconds to let the page draw once the network is quiet (config.ini render_wait): Kheir Zaman
        # draws its categories and prices late, and was read empty without it.
        self._wait = int(float(wait or 0) * 1000)

    @classmethod
    def _choose(cls, page, steps):
        for action, selector, value in steps:
            if action == 'select':
                page.select_option(selector, label=value)
            else:
                # The button's own click, as pressing Enter on it would: on El Fergany's home page the
                # app banner lies over the branch dialog's save button and takes a pointer click.
                page.locator(selector).first.evaluate('button => button.click()')
            page.wait_for_timeout(cls.STEP_WAIT)

    def __call__(self, url):
        """(status, body bytes, final url) of the page once its scripts have run."""
        if self._session is None:
            try:
                from scrapling.fetchers import StealthySession
            except ImportError as exc:
                raise Refused(f'render = browser needs Scrapling: pip install "scrapling[fetchers]", then '
                              f'scrapling install ({exc})') from None
            self._session = StealthySession(headless=True, useragent=self.user_agent, google_search=False,
                                            solve_cloudflare=False, hide_canvas=False,
                                            disable_resources=not self._full,
                                            network_idle=True, timeout=TIMEOUT * 1000, retries=1)
            self._session.start()
        steps, self._steps = self._steps, []
        more = {'wait': self._wait} if self._wait else {}
        if steps:
            page = self._session.fetch(url, page_action=lambda drawn: self._choose(drawn, steps), **more)
        else:
            page = self._session.fetch(url, **more)
        body = page.body if isinstance(page.body, bytes) else str(page.body).encode('utf-8')
        return page.status, body, getattr(page, 'url', None) or url

    def close(self):
        if self._session is not None:
            self._session.close()
            self._session = None


def challenge(body):
    head = body[:20000].lower()
    return next((mark.decode() for mark in CHALLENGE_MARKS if mark in head), None)


class Fetcher:
    """One site for one run. `opener`, `browser` and `sleep` are the network, the browser and the
    clock, replaced in tests."""

    def __init__(self, base_url, user_agent, delay, budget, opener=None, sleep=time.sleep, clock=time.monotonic,
                 browser=None, choose=None, render_wait=0, render_all=False, render_full=False):
        self.base_url = base_url.rstrip('/') + '/'
        self.host = host_of(self.base_url)
        self.user_agent = user_agent
        self.delay = float(delay)
        self.budget = int(budget)
        self.pages = 0
        self._open = opener or urllib.request.build_opener(_SameSite(self)).open
        self._sleep, self._clock = sleep, clock
        self._last = None
        self._robots = None
        # Opened by the first page asked for with render=True: robots.txt and sitemaps never need it.
        self._browser = browser
        self._choose = choose
        self._render_wait = render_wait
        self._render_full = render_full
        # Every request through the browser, robots.txt and sitemaps too (config.ini render = all):
        # Carrefour answers anything that is not a browser with an empty page, our name or not, and
        # reads the same name fine from the browser.
        self.render_all = render_all
        self.robots_missing = False

    def close(self):
        if self._browser is not None and hasattr(self._browser, 'close'):
            self._browser.close()

    def _get(self, url):
        request = urllib.request.Request(url, headers={'User-Agent': self.user_agent})
        with self._open(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise Refused(f'{url} is larger than {MAX_BYTES // (1024 * 1024)} MB: not read')
        return body

    def _rendered(self, url):
        if self._browser is None:
            self._browser = Browser(self.user_agent, self._choose, self._render_wait, self._render_full)
        status, body, final = self._browser(url)
        if final and final.rstrip('/') != url.rstrip('/') and not self.may_follow(final):
            raise urllib.error.HTTPError(url, 302, f'redirect to {final} not followed', {}, None)
        if status and status >= 400:
            raise urllib.error.HTTPError(url, status, 'status', {}, None)
        if len(body) > MAX_BYTES:
            raise Refused(f'{url} is larger than {MAX_BYTES // (1024 * 1024)} MB: not read')
        return body

    def read_robots(self):
        """Reads robots.txt; Refused when it cannot be read. A crawl-delay it asks for that is longer
        than ours is the one kept."""
        url = urllib.parse.urljoin(self.base_url, '/robots.txt')
        try:
            body = self._rendered(url) if self.render_all else self._get(url)
        except urllib.error.HTTPError as exc:
            if exc.code not in NO_ROBOTS:
                raise Refused(f'robots.txt could not be read ({exc}): nothing is read on a guess') from None
            body, self.robots_missing = b'', True
        except (urllib.error.URLError, OSError) as exc:
            raise Refused(f'robots.txt could not be read ({exc}): nothing is read on a guess') from None
        self._robots = urllib.robotparser.RobotFileParser(url)
        self._robots.parse(body.decode('utf-8', 'replace').splitlines())
        asked = self._robots.crawl_delay(self.user_agent)
        if asked and float(asked) > self.delay:
            self.delay = float(asked)

    def sitemaps(self):
        """The sitemaps robots.txt names (`Sitemap:` lines), read with it."""
        if self._robots is None:
            self.read_robots()
        return list(self._robots.site_maps() or [])

    def allowed(self, url):
        if self._robots is None:
            self.read_robots()
        return host_of(url) == self.host and self._robots.can_fetch(self.user_agent, url)

    def may_follow(self, url):
        """Whether a redirect to `url` is followed: the site's own host, and a page robots.txt allows
        once it has been read (robots.txt's own redirect comes before there is one to ask)."""
        if host_of(url) != self.host:
            return False
        return self._robots is None or self._robots.can_fetch(self.user_agent, url)

    def _wait(self):
        if self._last is not None:
            wait = self.delay - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)

    def fetch(self, url, render=False):
        """The page's bytes; with `render`, as the browser draws it once its scripts have run. Call
        allowed first: a page robots.txt refuses is never fetched."""
        if not self.allowed(url):
            raise Refused(f'robots.txt does not allow {url}')
        if self.pages >= self.budget:
            raise Refused(f'the daily budget of {self.budget} pages is spent')
        self._wait()
        self.pages += 1
        waited = False
        while True:
            try:
                body = self._rendered(url) if render or self.render_all else self._get(url)
                break
            except urllib.error.HTTPError as exc:
                if exc.code not in STOP_STATUSES:
                    raise
                later = retry_after(exc.headers) if exc.code != 403 else None
                if waited or later is None or later > RETRY_AFTER_MAX:
                    raise Blocked(f'{url} answered {exc.code}: the site turned us away') from None
                waited = True
                self._sleep(max(later, self.delay))
            finally:
                self._last = self._clock()
        mark = challenge(body)
        if mark:
            raise Blocked(f'{url} sent a challenge page («{mark}») instead of the page: the site turned us away')
        return body
