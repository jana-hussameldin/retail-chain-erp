"""What a person does that only the web layer sees: the heartbeat that keeps a session alive,
a button pressed (approve, refuse, confirm...), a screen opened, and signing out. Each is
written in a transaction of its own (activity_log.write_event): these requests may run read-only,
and the line must not depend on what the button's own transaction does afterwards."""
from odoo import http
from odoo.http import request
from odoo.addons.web.controllers.action import Action
from odoo.addons.web.controllers.dataset import DataSet
from odoo.addons.web.controllers.session import Session

from ..models.activity_log import names, watched, write_event

# A screen opened again within this many minutes is the same visit.
OPEN_GAP = 10


class RetailActivityController(http.Controller):

    @http.route('/retail_activity/ping', type='jsonrpc', auth='user')
    def ping(self):
        if watched(request.env):
            request.env['retail.activity.session'].sudo()._retail_open_or_touch(
                request.env.uid,
                device=(request.httprequest.user_agent and request.httprequest.user_agent.string
                        or '')[:256],
                ip=request.httprequest.remote_addr)
        return True


class RetailActivityDataSet(DataSet):

    @http.route()
    def call_button(self, model, method, args, kwargs, path=None):
        result = super().call_button(model, method, args, kwargs, path=path)
        try:
            env = request.env
            Model = env[model]
            if watched(env) and Model._retail_activity_business() and args and args[0]:
                ids = args[0] if isinstance(args[0], list) else [args[0]]
                records = Model.sudo().browse(ids).exists()
                write_event(env, {
                    'user_id': env.uid, 'kind': 'action', 'is_change': True,
                    'model_name': model, 'res_id': ids[0] if len(ids) == 1 else 0,
                    'res_name': names(records)[:200], 'res_count': len(ids),
                    'detail': method[:500], 'summary': "action %s.%s" % (model, method),
                }, own_cursor=True)
        except Exception:  # noqa: BLE001
            pass
        return result


class RetailActivityAction(Action):

    @http.route()
    def load(self, action_id, context=None):
        result = super().load(action_id, context=context)
        try:
            env = request.env
            if watched(env) and isinstance(result, dict) and result.get('name'):
                model = result.get('res_model') or ''
                if model and model in env and not env[model]._retail_activity_business():
                    return result
                write_event(env, {
                    'user_id': env.uid, 'kind': 'open', 'is_change': False,
                    'model_name': model or False, 'detail': str(result['name'])[:500],
                    'summary': "open %s" % result['name'],
                }, own_cursor=True, dedupe_minutes=OPEN_GAP)
        except Exception:  # noqa: BLE001
            pass
        return result


class RetailActivitySession(Session):

    @http.route()
    def logout(self, redirect='/odoo'):
        try:
            uid = request.session.uid
            if uid:
                env = request.env(user=uid)
                if watched(env):
                    write_event(env, {'user_id': uid, 'kind': 'logout', 'is_change': False,
                                      'summary': "logout"}, own_cursor=True)
                    with env.registry.cursor() as cr:
                        from odoo import api, SUPERUSER_ID
                        sessions = api.Environment(cr, SUPERUSER_ID, {})[
                            'retail.activity.session'].search(
                            [('user_id', '=', uid), ('date_end', '=', False)])
                        sessions._retail_close()
        except Exception:  # noqa: BLE001
            pass
        return super().logout(redirect=redirect)
