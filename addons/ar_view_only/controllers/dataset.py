"""Buttons are refused before they run.

models/base.py already refuses the write a button would make, but a button can do something
outside the database first (send an email, call a device, start a sync). So a view-only user may
call only methods that read: the ones Odoo marks read-only, the ones models/showing.py knows, the
user's own settings, and anything on a wizard.
"""
from odoo import _, http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.web.controllers.dataset import DataSet

from ..models.showing import OWN_MODELS, method_shows


def _refuse_unless_reading(model, method):
    if request.env['base']._ar_view_only_uid():
        Model = request.env[model]
        if Model._transient or method_shows(method) or model.startswith(OWN_MODELS):
            return
        function = getattr(type(Model), method, None)
        if function is not None and getattr(function, '_readonly', False):
            return
        raise AccessError(_("View only: you can see this, but not add, change or delete it."))


class ViewOnlyDataSet(DataSet):

    @http.route()
    def call_kw(self, model, method, args, kwargs, path=None):
        _refuse_unless_reading(model, method)
        return super().call_kw(model, method, args, kwargs, path=path)

    @http.route()
    def call_button(self, model, method, args, kwargs, path=None):
        _refuse_unless_reading(model, method)
        return super().call_button(model, method, args, kwargs, path=path)
