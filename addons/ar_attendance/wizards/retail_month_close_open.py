import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools import format_date


def _short_branch(name):
    """«فرع 7 - الدقي» as «الدقي»: the button says the place."""
    return re.sub(r'^\s*فرع\s*\d*\s*-?\s*', '', name or '').strip() or name


class RetailMonthCloseOpen(models.TransientModel):
    """The way into a month close: a branch and a month, never a blank form.

    A close is one per branch and month, so what HR picks is which one to look at. The close is
    found, or made in draft when the month has none yet, by the same lookup the month arrows use.
    """
    _name = 'retail.attendance.month.close.open'
    _description = 'Open a Month Close'

    department_id = fields.Many2one(
        'hr.department', string="Branch",
        domain=lambda self: self.env['hr.department']._retail_branches_domain(),
        help="Leave empty for the close that covers the whole company.")
    # The month as a choice of two, its dates written out: the month just over is the one HR closes,
    # so it comes first, and a date picker let HR land in a month nobody meant.
    month_choice = fields.Selection(
        selection='_selection_month_choice', string="Month",
        help="The financial month, from the 21st to the 20th.")
    month_date = fields.Date(
        string="Any Day of the Month", required=True, store=True, readonly=False,
        compute='_compute_month_date', precompute=True,
        help="Any day of the month: the close covers the whole financial month it falls in, "
             "from the 21st to the 20th.")
    date_from = fields.Date(compute='_compute_period', string="From")
    date_to = fields.Date(compute='_compute_period', string="To")

    def _retail_month_anchors(self):
        """{choice: a day inside that financial month}: this one, and the one before it."""
        Company = self.env['res.company']
        current_from, _current_to = Company._retail_financial_month(Company._retail_today())
        return {'current': current_from, 'previous': current_from - timedelta(days=1)}

    @api.model
    def _selection_month_choice(self):
        labels = {'previous': _("Last month"), 'current': _("This month")}
        choices = []
        for key, anchor in sorted(self._retail_month_anchors().items(),
                                  key=lambda item: item[0] != 'previous'):
            date_from, date_to = self.env['res.company']._retail_financial_month(anchor)
            choices.append((key, _("%(month)s: %(start)s to %(end)s", month=labels[key],
                                   start=format_date(self.env, date_from, date_format='d MMMM y'),
                                   end=format_date(self.env, date_to, date_format='d MMMM y'))))
        return choices

    @api.model
    def retail_month_pick(self):
        """What the month picker draws:
        the two months as cards, each with where its close stands for every branch, and the
        branches as buttons. Read in sudo: who may then open the close is checked on opening."""
        Company, Close = self.env['res.company'], self.env['retail.attendance.month.close']
        today = Company._retail_today()
        departments = self.env['hr.department'].sudo().search(
            self.env['hr.department']._retail_branches_domain(), order='name')
        month_name = lambda day: format_date(self.env, day, date_format='MMMM')
        months = []
        for key, anchor in sorted(self._retail_month_anchors().items(),
                                  key=lambda item: item[0] != 'previous'):
            date_from, date_to = Company._retail_financial_month(anchor)
            closes = {close.department_id.id: close for close in Close.sudo().search([
                ('date_from', '<=', date_to), ('date_to', '>=', date_from)])}
            status = {}
            for department_id in [False] + departments.ids:
                close = closes.get(department_id)
                if close and close.state == 'closed':
                    text, tone = _("Closed"), 'ok'
                elif close and close.state == 'to_approve':
                    text, tone = _("Waiting for the General Manager"), 'info'
                elif date_to >= today:
                    text, tone = _("Still running · ends %(day)s", day=format_date(
                        self.env, date_to, date_format='d MMMM')), 'muted'
                else:
                    text, tone = _("Open · waiting to be closed"), 'warn'
                status[str(department_id or 0)] = {'text': text, 'tone': tone}
            months.append({
                'key': key,
                'kind': _("Last month · the one to close") if key == 'previous'
                else _("This month"),
                'name': "%s ← %s" % (month_name(date_from), month_name(date_to)),
                'range': _("From %(start)s to %(end)s",
                           start=format_date(self.env, date_from, date_format='d MMMM'),
                           end=format_date(self.env, date_to, date_format='d MMMM y')),
                'status': status,
            })
        return {
            'months': months,
            'branches': [{'id': 0, 'name': _("All branches")}] + [
                {'id': department.id, 'name': _short_branch(department.name)}
                for department in departments],
        }

    @api.depends('month_choice')
    def _compute_month_date(self):
        anchors = self._retail_month_anchors()
        for wizard in self:
            if wizard.month_choice:
                wizard.month_date = anchors[wizard.month_choice]
            elif not wizard.month_date:
                wizard.month_date = self.env['res.company']._retail_today()

    @api.depends('month_date')
    def _compute_period(self):
        for wizard in self:
            wizard.date_from, wizard.date_to = (
                self.env.company._retail_financial_month(wizard.month_date)
                if wizard.month_date else (False, False))

    def action_open(self):
        self.ensure_one()
        return self.env['retail.attendance.month.close']._retail_open_cycle(
            self.department_id, self.month_date)
