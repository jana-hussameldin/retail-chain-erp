from odoo.http import request
from odoo.tools import file_open

from odoo.addons.mail.controllers import webmanifest


class WebManifest(webmanifest.WebManifest):
    """Puts the number of waiting tasks on the installed app's icon: see
    static/src/service_worker_badge.js. Internal users only, like mail's own part."""

    def _get_service_worker_content(self):
        body = super()._get_service_worker_content()
        if request.env.user._is_internal():
            with file_open('ar_hr/static/src/service_worker_badge.js') as f:
                body += f.read()
        return body
