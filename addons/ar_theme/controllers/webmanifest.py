"""Installed on a phone, the system is "Retail", not "Odoo".

Odoo already serves a web app manifest, so Chrome on Android and Safari on the iPhone can add it
to the home screen and open it full screen like an app. This gives that app the company's name,
icon and colours, and two shortcuts on a long press of the icon: My Branch and the dashboard.
"""
from odoo.addons.web.controllers.webmanifest import WebManifest

APP_NAME = "Retail"

# Bump whenever a file in ar_theme/static/img/icon-* changes. Odoo serves static files with
# max-age=604800, so a browser keeps an icon for a week under the same URL: after the redraw of PR
# #43, Chrome installed the desktop app with the old icon even once nginx's cache was empty. A new
# query is a new URL, for the browser and for nginx's cache; Odoo serves the file by its path alone
# and ignores the query.
ICON_VERSION = '2026-10-20.1'


class RetailWebManifest(WebManifest):

    def _icon_path(self):
        # Odoo's icon wherever it has no better one: the page the installed app shows with no
        # connection, and an app installed on its own that ships no icon.
        return 'ar_theme/static/img/icon-192.png'

    def _get_webmanifest(self):
        manifest = super()._get_webmanifest()
        manifest.update({
            'name': APP_NAME,
            'short_name': APP_NAME,
            'lang': 'ar',
            'dir': 'rtl',
            'background_color': '#131210',
            'theme_color': '#7cb342',
            'icons': [
                # What Windows and the desktop browsers show, uncropped: the logo filling the
                # whole icon, its ring edge to edge on a transparent ground. A phone crops the
                # maskable pair below itself; a desktop takes these as they are.
                {'src': f'/ar_theme/static/img/icon-192.png?v={ICON_VERSION}', 'sizes': '192x192',
                 'type': 'image/png', 'purpose': 'any'},
                {'src': f'/ar_theme/static/img/icon-512.png?v={ICON_VERSION}', 'sizes': '512x512',
                 'type': 'image/png', 'purpose': 'any'},
                # Android crops its icons to a circle or a rounded square: these keep the logo
                # inside the safe zone so no letter is cut off.
                {'src': f'/ar_theme/static/img/icon-maskable-192.png?v={ICON_VERSION}',
                 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
                {'src': f'/ar_theme/static/img/icon-maskable-512.png?v={ICON_VERSION}',
                 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
            ],
            'shortcuts': [
                {'name': "\u0641\u0631\u0639\u064a",  # فرعي
                 'url': '/odoo/action-retail_dashboard.action_branch_home'},
                {'name': "\u0644\u0648\u062d\u0629 \u0627\u0644\u0645\u062a\u0627\u0628\u0639\u0629",  # لوحة المتابعة
                 'url': '/odoo/action-retail_dashboard.action_retail_dashboard'},
            ],
        })
        return manifest
