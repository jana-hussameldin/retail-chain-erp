"""Which colour scheme the web client is rendered in.

Odoo 19 Community carries the whole mechanism -- the web client template loads
`web.assets_web_dark` instead of `web.assets_web` when this returns "dark", and half a dozen
widgets read the matching cookie -- but the method itself is hard-coded:

    def color_scheme(self):
        return "light"

Enterprise overrides it. This is that override, reading the person's own setting.

The cookie is written too, and not instead: the assets bundle is chosen here, on the server, but
JavaScript that has to know the scheme (the graph view's palette, the colour picker, the code
editor) reads `color_scheme` from the cookie. Setting one without the other gives a dark screen
drawing light-mode charts.
"""
from odoo import models
from odoo.http import request

# The Arabic of a term that reads wrong on a screen of ours, per module that owns it. Every list
# that opens a row from a button gets web's "View" (list_renderer.xml), and web's Arabic for that
# msgid is "أداة العرض" -- the name of the technical model ir.ui.view, which shares the same
# English. 328 rows of "absences to classify" each said it.
_RETAIL_WEB_TERMS = {
    'web': {
        'View': "فتح",
    },
    # The apps grid's, which OCA left without Arabic.
    'web_responsive': {
        'Home Menu': "قائمة التطبيقات",
        'Nothing to show': "لا توجد نتائج",
    },
}


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def color_scheme(self):
        scheme = self.env['res.users.settings']._retail_color_scheme()
        if request:
            cookie = request.cookies.get('color_scheme')
            if cookie != scheme:
                # max_age rather than a session cookie: the choice survives closing the browser,
                # the same way it survives on the user's settings.
                request.future_response.set_cookie('color_scheme', scheme, max_age=365 * 24 * 3600)
        return scheme

    def _get_translations_for_webclient(self, modules, lang):
        translations, lang_params = super()._get_translations_for_webclient(modules, lang)
        if not (lang or self.env.context.get('lang') or '').startswith('ar'):
            return translations, lang_params
        for module, terms in _RETAIL_WEB_TERMS.items():
            if module not in translations:
                continue
            # A copy: what super returns is Odoo's shared, read-only cache. A term without Arabic is
            # not in it at all, so ours are added as well as swapped in.
            messages = {message['id']: message['string']
                        for message in translations[module]['messages']} | terms
            translations = dict(translations)
            translations[module] = {'messages': tuple(
                {'id': term, 'string': string} for term, string in messages.items())}
        return translations, lang_params

    def session_info(self):
        """A page opened between the announcement of an update and its start shows the notice
        too (retail_update_notice.py); the pages already open got it over the bus."""
        info = super().session_info()
        if self.env.user._is_internal():
            info['retail_update_soon'] = self.env['retail.update.notice']._pending()
        return info
