"""Odoo's link preview fetched any address for anybody, logged in or not. A visitor now gets nothing back and the server fetches nothing; and nobody, signed in
or not, has the server open an address only it can reach."""
import io
import json
import socket
from unittest.mock import patch

import requests

from odoo.tests import HttpCase, tagged

from odoo.addons.ar_hr.controllers.link_preview import PublicOnlySession, is_public_address
from odoo.addons.mail.tools import link_preview

ROUTE = '/html_editor/link_preview_external'
FETCH = 'odoo.addons.mail.tools.link_preview.get_link_preview_from_url'


@tagged('post_install', '-at_install')
class TestLinkPreviewClosed(HttpCase):

    def _ask(self):
        response = self.url_open(ROUTE, data=json.dumps({
            'jsonrpc': '2.0', 'method': 'call', 'params': {'preview_url': 'http://127.0.0.1:1/'},
        }), headers={'Content-Type': 'application/json'})
        return response.json()

    def test_a_visitor_gets_nothing_and_nothing_is_fetched(self):
        with patch(FETCH, return_value={'og_title': 'inside'}) as fetch:
            self.assertFalse(self._ask().get('result'))
        fetch.assert_not_called()

    def test_a_logged_in_user_still_gets_previews(self):
        self.authenticate('admin', 'admin')
        with patch(FETCH, return_value={'og_title': 'inside'}) as fetch:
            self.assertEqual(self._ask()['result']['og_title'], 'inside')
        fetch.assert_called_once()


PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]
_getaddrinfo = socket.getaddrinfo


def _resolve(host, *args, **kwargs):
    """example.com is on the internet; every other name resolves as it really does."""
    return PUBLIC if host == 'example.com' else _getaddrinfo(host, *args, **kwargs)


def _redirect(to):
    response = requests.Response()
    response.status_code = 302
    response.headers['location'] = to
    response.raw = io.BytesIO(b'')
    return response


@tagged('post_install', '-at_install')
class TestLinkPreviewPublicOnly(HttpCase):
    """Signed in or not, the server opens no address only it can reach: not the address given, not one a redirect leads to."""

    def test_only_public_addresses_are_opened(self):
        for url in ('http://127.0.0.1:8069/web/login', 'http://localhost/', 'http://10.0.0.5/',
                    'http://192.168.1.1/', 'http://169.254.169.254/latest/meta-data/',
                    'http://[::1]/', 'http://[::ffff:127.0.0.1]/', 'ftp://example.com/',
                    'javascript:alert(1)', ''):
            with self.subTest(url=url):
                self.assertFalse(is_public_address(url))
        with patch('socket.getaddrinfo', side_effect=_resolve):
            self.assertTrue(is_public_address('https://example.com/'))

    def test_a_redirect_to_an_inside_address_is_not_followed(self):
        session = requests.Session()
        with patch('socket.getaddrinfo', side_effect=_resolve), \
                patch.object(session, 'get', return_value=_redirect('http://127.0.0.1:8069/')) as get:
            self.assertFalse(link_preview.get_link_preview_from_url('https://example.com/', session))
        get.assert_called_once()

    def test_a_name_that_answers_inside_once_checked_is_not_opened(self):
        # DNS rebinding: the name answered a public address to the check, and the server's own to
        # the fetch. The connection itself is checked, where nothing resolves the name again.
        inside = socket.socket()
        inside.bind(('127.0.0.1', 0))
        inside.listen(1)
        self.addCleanup(inside.close)
        url = 'http://127.0.0.1:%d/' % inside.getsockname()[1]
        with patch('odoo.addons.ar_hr.controllers.link_preview.is_public_address', return_value=True), \
                self.assertRaises(requests.exceptions.RequestException):
            PublicOnlySession().get(url, timeout=5)

    def test_the_chatter_opens_no_inside_address(self):
        with patch('requests.sessions.Session.get') as get, patch('requests.get') as plain_get:
            preview = self.env['mail.link.preview']._search_or_create_from_url(
                'http://127.0.0.1:8069/web/login')
        self.assertFalse(preview)
        get.assert_not_called()
        plain_get.assert_not_called()

    def test_signed_in_the_editor_opens_no_inside_address(self):
        self.authenticate('admin', 'admin')
        with patch('requests.sessions.Session.get') as get:
            response = self.url_open(ROUTE, data=json.dumps({
                'jsonrpc': '2.0', 'method': 'call',
                'params': {'preview_url': 'http://127.0.0.1:8069/web/login'},
            }), headers={'Content-Type': 'application/json'})
        self.assertFalse(response.json().get('result'))
        get.assert_not_called()
