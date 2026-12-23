"""The quiet recorder. A hook on every model writes what a person did, for a real person working
through the web only -- a module upgrade or a cron writes nothing here -- and never for the owner
himself.

What is kept:
  - a change to a tracked model (create / edit / delete): the record's name, and for an edit the
    fields changed and what they now say;
  - opening one record of a business model (a look; a record opened again within a few minutes
    is the same look);
  - a file attached to a record.
Buttons, screens opened and signing out are recorded at the web layer (controllers/main.py).

Reads of lists are never recorded: they are the bulk of the traffic and say little.
"""
from datetime import timedelta

import odoo
from odoo import SUPERUSER_ID, api, fields, models
from odoo.http import request

PARAM = 'retail_activity.tracked_models'
DEFAULT_TRACKED = ','.join([
    'hr.payslip', 'hr.payslip.run',
    'hr.attendance', 'retail.attendance.month.close',
    'hr.employee', 'hr.contract',
    'hr.leave', 'hr.leave.allocation',
    'retail.expense.approval',
    'hr.applicant',
])
# Never recorded, whatever happens to them: our own rows, the churn of logging and presence,
# and technical models nobody opens on purpose.
NEVER = ('retail.activity.', 'bus.', 'ir.', 'mail.', 'res.users.log', 'res.device', 'base.',
         'web_', 'web.', 'digest.', 'res.config', 'res.users.settings', 'discuss.', 'spreadsheet.',
         'html_editor', 'onboarding.', 'iap.', 'auth_', 'report.', 'res.lang', 'res.country',
         'res.currency', 'uom.', 'resource.', 'calendar.')
# A field whose value must never be written into a log.
SECRET = ('password', 'token', 'secret', 'api_key', 'pin', 'signature')
# The same record opened again within this many minutes is the same look.
VIEW_GAP = 10


def watched(env):
    """Whether this request's person is someone the owner follows."""
    if odoo.modules.module.current_test and not env.context.get('retail_activity_force'):
        # Other modules' browser tests run with a live request; stay out of their fixtures.
        return False
    if not request and not env.context.get('retail_activity_force'):
        return False
    uid = env.uid
    if not uid or uid == SUPERUSER_ID or env.user._is_public():
        return False
    return not env.user.has_group('retail_activity.group_activity_owner')


def write_event(env, vals, own_cursor=False, dedupe_minutes=0):
    """Write one event and keep its session alive. A look happens inside a read-only request in
    Odoo 19, so own_cursor writes it in a transaction of its own; a change is written in the
    caller's transaction, so it goes when the change it describes goes."""
    def _write(env):
        Event = env['retail.activity.event'].sudo()
        if dedupe_minutes:
            since = fields.Datetime.now() - timedelta(minutes=dedupe_minutes)
            if Event.search_count([('user_id', '=', vals['user_id']), ('kind', '=', vals['kind']),
                                   ('model_name', '=', vals.get('model_name')),
                                   ('res_id', '=', vals.get('res_id') or 0),
                                   ('detail', '=', vals.get('detail') or False),
                                   ('create_date', '>=', since)], limit=1):
                return
        session = env['retail.activity.session'].sudo()._retail_open_or_touch(vals['user_id'])
        model = env['ir.model']._get(vals['model_name']) if vals.get('model_name') else env['ir.model']
        Event.create(dict(vals, session_id=session.id, model_id=model.id,
                          model_label=model.name or vals.get('model_name')))

    try:
        if own_cursor and not odoo.modules.module.current_test:
            with env.registry.cursor() as cr:
                # A log line never waits on another transaction: a row it needs that is locked
                # fails it in two seconds instead of hanging the request it rides on.
                cr.execute("SET LOCAL lock_timeout = '2s'")
                _write(api.Environment(cr, SUPERUSER_ID, {}))
        else:
            with env.cr.savepoint():
                _write(env)
    except Exception:  # noqa: BLE001
        # A log must never cost anybody their work.
        pass


def names(records, limit=3):
    shown = [r.display_name or '' for r in records[:limit]]
    more = len(records) - limit
    return "، ".join(shown) + (" +%d" % more if more > 0 else "")


class RetailActivityLog(models.AbstractModel):
    """Mixed into BaseModel so the hook reaches every model without listing them."""
    _inherit = 'base'

    @api.model
    def _retail_activity_tracked(self):
        param = self.env['ir.config_parameter'].sudo().get_param(PARAM, DEFAULT_TRACKED)
        return {name.strip() for name in param.split(',') if name.strip()}

    @api.model
    def _retail_activity_business(self):
        """A model a person works on, as against plumbing."""
        return not (self._name.startswith(NEVER) or self._transient or self._abstract)

    def _retail_activity_should_log(self):
        return self._retail_activity_business() and watched(self.env) \
            and self._name in self._retail_activity_tracked()

    def _retail_activity_describe(self, vals):
        """«القسم: المعادي، الوظيفة: كاشير» -- the fields changed and what they now say, in the
        reader's language, never a secret."""
        wanted = [name for name in vals if name in self._fields and not name.startswith('__')
                  and not any(word in name for word in SECRET)
                  and self._fields[name].type not in ('binary', 'properties')
                  and name not in ('write_date', 'write_uid', 'message_main_attachment_id')]
        if not wanted:
            return ''
        described = self.fields_get(wanted, ['string', 'type', 'selection'])
        parts = []
        for name in wanted[:6]:
            info, value = described.get(name, {}), vals[name]
            label = info.get('string') or name
            kind = info.get('type')
            if kind == 'many2one':
                shown = self.env[self._fields[name].comodel_name].sudo().browse(value).display_name \
                    if value else "—"
            elif kind == 'selection':
                shown = dict(info.get('selection') or []).get(value, value) or "—"
            elif kind == 'boolean':
                shown = 'نعم' if value else 'لا'
            elif kind in ('one2many', 'many2many'):
                shown = None
            elif value in (False, None, ''):
                shown = "—"
            else:
                shown = str(value)
                shown = shown if len(shown) <= 40 else shown[:39] + "…"
            parts.append("%s: %s" % (label, shown) if shown is not None else label)
        more = len(wanted) - 6
        return "، ".join(parts) + (" +%d" % more if more > 0 else "")

    def _retail_activity_record(self, kind, count, res_name='', detail=''):
        """One event for the whole call -- one edit of fifty rows is one line, not fifty."""
        write_event(self.env, {
            'user_id': self.env.uid,
            'kind': kind,
            'is_change': True,
            'model_name': self._name,
            'res_id': self.id if len(self) == 1 else 0,
            'res_name': res_name[:200],
            'res_count': count,
            'detail': (detail or '')[:500],
            'summary': "%s %s (%d)" % (kind, self._name, count),
        })

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if records and records._retail_activity_should_log():
            records._retail_activity_record('create', len(records), names(records))
        return records

    def write(self, vals):
        # Named before the write: an edit that renames a record is told by the name it had.
        logged = bool(self) and self._retail_activity_should_log()
        label = names(self) if logged else ''
        result = super().write(vals)
        if logged:
            self._retail_activity_record('write', len(self), label,
                                             self._retail_activity_describe(vals))
        return result

    def unlink(self):
        # Decided and named before the rows go: afterwards there is nothing left to ask.
        logged = bool(self) and self._retail_activity_should_log()
        count, label, model = len(self), names(self) if logged else '', self._name
        result = super().unlink()
        if logged:
            write_event(self.env, {
                'user_id': self.env.uid, 'kind': 'unlink', 'is_change': True,
                'model_name': model, 'res_name': label[:200], 'res_count': count,
                'summary': "unlink %s (%d)" % (model, count),
            })
        return result

    def web_read(self, specification):
        result = super().web_read(specification)
        # One record opened in a form: a look. Lists come through web_search_read and are left out.
        if len(self) == 1 and self._retail_activity_business() and watched(self.env):
            write_event(self.env, {
                'user_id': self.env.uid, 'kind': 'view', 'is_change': False,
                'model_name': self._name, 'res_id': self.id,
                'res_name': (self.sudo().display_name or '')[:200],
                'summary': "view %s" % self._name,
            }, own_cursor=True, dedupe_minutes=VIEW_GAP)
        return result


class IrAttachment(models.Model):
    """A file put on a record: «رفعوا عليه»."""
    _inherit = 'ir.attachment'

    @api.model_create_multi
    def create(self, vals_list):
        attachments = super().create(vals_list)
        if not watched(self.env):
            return attachments
        for attachment in attachments.filtered(lambda a: a.res_model and a.res_id):
            target = self.env[attachment.res_model].sudo().browse(attachment.res_id).exists() \
                if attachment.res_model in self.env else None
            if target is None or not target._retail_activity_business():
                continue
            write_event(self.env, {
                'user_id': self.env.uid, 'kind': 'upload', 'is_change': True,
                'model_name': attachment.res_model, 'res_id': attachment.res_id,
                'res_name': (target.display_name or '')[:200],
                'detail': (attachment.name or '')[:500],
                'summary': "upload %s" % attachment.res_model,
            })
        return attachments
