"""Link previews: for signed-in people only, and only of addresses on the internet.

Odoo fetches a link's page from the server to draw its preview -- the chatter for every link in a
message, the editor for a link typed into it -- and follows any address it is given, redirects
included. Anybody signed in could have the server open an address only it reaches (itself, the
database host, the containers beside it) and read back the page's title. Every hop of the fetch, the address and each redirect, must now resolve to public
addresses only; anything else gets no preview, the same as a page that does not answer. And the
address the fetch actually connects to is checked again once connected: a name can answer a public
address to the check and a private one a moment later to the fetch (DNS rebinding).
"""
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from odoo import http
from odoo.http import request

from odoo.addons.html_editor.controllers.main import HTML_Editor
from odoo.addons.mail.models import mail_link_preview
from odoo.addons.mail.tools import link_preview

MAX_REDIRECTS = 5


def is_public_address(url):
    """Whether `url` is http(s) and its host resolves to public addresses only."""
    parts = urlsplit(url or '')
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return False
    try:
        port = parts.port or (443 if parts.scheme == 'https' else 80)
        found = socket.getaddrinfo(parts.hostname, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError, ValueError):
        return False
    addresses = {info[4][0] for info in found}
    return bool(addresses) and all(_is_public_ip(a) for a in addresses)


def _is_public_ip(address):
    try:
        return ipaddress.ip_address(address.split('%')[0]).is_global
    except ValueError:
        return False


class _PublicPeer:
    """The address the socket is connected to, checked once connected, where nothing resolves the
    name again: a name that answered a public address to the check and a private one to the fetch
    is refused here."""

    def _new_conn(self):
        sock = super()._new_conn()
        if not _is_public_ip(sock.getpeername()[0]):
            sock.close()
            raise requests.exceptions.InvalidURL("not a public address")
        return sock


class _PublicHTTPConnection(_PublicPeer, HTTPConnection):
    pass


class _PublicHTTPSConnection(_PublicPeer, HTTPSConnection):
    pass


class _PublicHTTPPool(HTTPConnectionPool):
    ConnectionCls = _PublicHTTPConnection


class _PublicHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _PublicHTTPSConnection


class PublicOnlyAdapter(HTTPAdapter):

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {'http': _PublicHTTPPool, 'https': _PublicHTTPSPool}


class PublicOnlySession:
    """The one call get_link_preview_from_url makes, with every hop checked before it is opened,
    and every connection once it is made. A refusal is a RequestException, which Odoo's fetcher
    already answers with no preview."""

    def __init__(self, session=None):
        self._session = session or requests.Session()
        # Never through a proxy: it would resolve the name itself, past both checks.
        self._session.trust_env = False
        adapter = PublicOnlyAdapter()
        self._session.mount('http://', adapter)
        self._session.mount('https://', adapter)

    def get(self, url, allow_redirects=True, **kwargs):
        for _hop in range(MAX_REDIRECTS + 1):
            if not is_public_address(url):
                raise requests.exceptions.InvalidURL("not a public address")
            response = self._session.get(url, allow_redirects=False, **kwargs)
            if not (allow_redirects and response.is_redirect):
                return response
            url = urljoin(url, response.headers['location'])
            response.close()
        raise requests.exceptions.TooManyRedirects()


_odoo_get_link_preview_from_url = link_preview.get_link_preview_from_url


def get_link_preview_from_url(url, request_session=None):
    return _odoo_get_link_preview_from_url(url, PublicOnlySession(request_session))


# The editor's route reads it from the module; the chatter imported the function itself.
link_preview.get_link_preview_from_url = get_link_preview_from_url
mail_link_preview.get_link_preview_from_url = get_link_preview_from_url


class LinkPreview(HTML_Editor):
    """Odoo opens this route to anybody: it fetches whatever address it is given, from inside
    the server, and reads it until the page's head ends. A visitor could make the server look
    at addresses only it can reach, or hold every worker on slow pages until the system stops
. Previews are for people writing in the chatter, who are
    logged in; the public job pages never ask for one."""

    @http.route()
    def link_preview_metadata(self, preview_url):
        if request.env.user._is_public():
            return False
        return super().link_preview_metadata(preview_url)
