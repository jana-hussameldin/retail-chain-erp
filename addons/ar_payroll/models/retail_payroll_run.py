"""The monthly payroll run: one screen that produces a branch's payslips, and names who it left out.

WHY THIS EXISTS
---------------
Everything else in this module works one payslip at a time, which is right for correcting one
person and wrong for paying 136. OCA ships hr.payslip.run for the batch, but two things make it
unusable here, and both are quiet rather than broken:

  * its date_start defaults to the first of the CALENDAR month, so a batch opened in good faith
    covers 1-31 and every payslip inside it is then snapped to 21-20 by hr_payslip, leaving a
    batch whose own header disagrees with every line in it; and
  * its wizard (hr.payslip.employees) requires every employee to be ticked by hand and refuses
    an empty selection -- so the batch is only as good as somebody's patience with a 136-row
    many2many.

So the gap was never "payroll does not work". It was that the only way to run a month was one
payslip at a time, and that is the difference between a system that works and a system that gets
used.

WHAT IT GUARANTEES
------------------
  * The period is a whole 21-20 cycle, from the same res.company helper as everything else.
  * Generating is idempotent: an employee who already has a payslip for the cycle is skipped,
    not duplicated, whether or not that payslip belongs to this run.
  * Nobody is dropped in silence. An employee who cannot be paid -- no wage, no contract start,
    no insurance decision -- is listed by name with the reason, on the run itself, because the
    reason is a data gap somebody has to go and fill.
"""
import logging
from datetime import timedelta

import babel.dates
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError, ValidationError

# Set by Confirm All, which refreshes Finance's request once when every payslip is done.
DEFER_EXPENSE_REFRESH = 'retail.defer_expense_refresh'

_logger = logging.getLogger(__name__)


class RetailPayrollRun(models.Model):
    _inherit = 'hr.payslip.run'

    # OCA makes these readonly and defaults them to the calendar month. Both have to change: the
    # cycle is the 21st to the 20th, and the person running payroll picks which cycle.
    date_start = fields.Date(
        readonly=False, default=lambda self: self.env.company._retail_financial_month()[0])
    date_end = fields.Date(
        readonly=False, default=lambda self: self.env.company._retail_financial_month()[1])
    name = fields.Char(readonly=False, required=False)
    # The run spans every branch company and its payslips each sit in their employee's own; the
    # group's root company is the one it belongs to, rather than whichever branch happened to be
    # active in the switcher when it was opened.
    company_id = fields.Many2one(default=lambda self: self.env.company.root_id)

    # One structure, fixed by the owner: every payslip is put on it whatever the run says
    # (hr.payslip._retail_fill_contract), so the run shows it and does not offer a choice.
    struct_id = fields.Many2one(
        default=lambda self: self.env.ref('ar_payroll.structure_retail',
                                          raise_if_not_found=False),
        help="The one salary structure every Retail Chain payslip is computed on.")
    # The branches themselves and head office, as every other branch picker here: a section of a
    # branch is paid with its branch, which the run takes whole (_retail_employees).
    retail_department_ids = fields.Many2many(
        'hr.department', string="Branches",
        domain=lambda self: self.env['hr.department']._retail_branches_domain(),
        help="Leave empty to cover every branch and head office.")
    retail_skipped_html = fields.Html(
        string="Left Out", readonly=True, sanitize=False, copy=False,
        help="Who this run could not produce a payslip for, and why.")
    retail_payslip_count = fields.Integer(
        string="Payslips", compute='_compute_retail_totals')
    retail_confirmed_count = fields.Integer(
        string="Confirmed", compute='_compute_retail_totals')
    retail_cancelled_count = fields.Integer(
        string="Cancelled", compute='_compute_retail_totals')
    retail_net_total = fields.Monetary(
        string="Net Total", compute='_compute_retail_totals',
        currency_field='retail_currency_id')
    retail_currency_id = fields.Many2one(
        'res.currency', compute='_compute_retail_totals')

    @api.depends('slip_ids.state', 'slip_ids.line_ids.total')
    def _compute_retail_totals(self):
        """The net total is the NET lines of the confirmed payslips: what was paid, read from
        where it was paid, not a figure recomputed from records the confirmation has moved.

        A cancelled payslip is not one to confirm, so it is counted apart."""
        for run in self:
            confirmed = run.slip_ids.filtered(lambda s: s.state == 'done')
            cancelled = run.slip_ids.filtered(lambda s: s.state == 'cancel')
            run.retail_payslip_count = len(run.slip_ids) - len(cancelled)
            run.retail_confirmed_count = len(confirmed)
            run.retail_cancelled_count = len(cancelled)
            run.retail_net_total = round(
                sum(slip._retail_report_figures()['net'] for slip in confirmed), 2)
            run.retail_currency_id = run.company_id.currency_id

    # ------------------------------------------------------------------ the cycle, never a slice

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._retail_snap(vals)
            if not vals.get('name'):
                vals['name'] = self._retail_default_name(vals)
        return super().create(vals_list)

    @api.onchange('date_start', 'retail_department_ids')
    def _onchange_retail_same_month(self):
        """Say so when the month already has a run for these branches. A warning, not a
        refusal: runs of branches that do not meet are legitimate, and a payslip already made for
        the cycle is never made twice. No branch chosen means every branch."""
        if not self.date_start:
            return None
        company = self.company_id or self.env.company
        start = company._retail_financial_month(self.date_start)[0]
        others = self.sudo().search([
            ('id', '!=', self._origin.id or 0), ('date_start', '=', start),
            ('company_id', '=', company.id), ('credit_note', '=', self.credit_note)])
        mine = self.retail_department_ids.sudo()._retail_subtree()
        clash = others.filtered(lambda other: not mine or not other.retail_department_ids
                                or mine & other.retail_department_ids._retail_subtree())
        if not clash:
            return None
        return {'warning': {
            'title': _("This month already has a run"),
            'message': _("%(runs)s already pays this month. Open it rather than making a second "
                         "run of the same month.", runs="، ".join(clash.mapped('name')))}}

    def write(self, vals):
        if 'date_start' in vals or 'date_end' in vals:
            snapped = dict(vals)
            self._retail_snap(snapped, fallback=self[:1])
            vals = snapped
        return super().write(vals)

    @api.model
    def _retail_snap(self, vals, fallback=None):
        """Force the period to the whole financial month the chosen date falls in.

        Same rule as hr_payslip._retail_snap_to_cycle, and for the same reason: payroll is a whole month. A run whose header said 1-31 while every payslip
        inside it covered 21-20 was the specific way OCA's default went wrong.
        """
        anchor = (fields.Date.to_date(vals.get('date_start'))
                  or fields.Date.to_date(vals.get('date_end'))
                  or (fallback and fallback.date_start))
        if not anchor:
            return
        company = self.env['res.company'].browse(
            vals.get('company_id')) or (fallback and fallback.company_id) or self.env.company
        start, end = company._retail_financial_month(anchor)
        vals['date_start'], vals['date_end'] = start, end

    @api.model
    def _retail_default_name(self, vals):
        """"Payroll October 2026" in the reader's own language, for 21 September to 20 October.

        Named for the month the cycle ends in, the month that is paid. It was named for the month it started in,
        so October's payroll read «September» on every run.

        strftime would give English month names to an Arabic reader; babel is what the payslip's
        own date formatting already uses here.
        """
        end = fields.Date.to_date(vals.get('date_end')) or fields.Date.to_date(
            vals.get('date_start'))
        if not end:
            return _("Payroll")
        locale = (self.env.lang or self.env.user.lang or 'en_US').split('@')[0]
        return _("Payroll %(month)s",
                 month=babel.dates.format_date(end, format="MMMM y", locale=locale))

    # ------------------------------------------------------------------ generating the month

    def action_retail_generate(self):
        """Create a draft payslip for every employee of the chosen branches who can be paid."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("This run is closed. Reopen it before generating payslips."))

        # Every company the user may work in, not only those ticked in the company switcher:
        # branch employees live in branch companies, and an unticked one was neither paid nor
        # listed as left out.
        self = self.with_context(allowed_company_ids=self.env.user.company_ids.ids)
        employees = self._retail_employees()
        if not employees:
            return self._retail_notice(_(
                "No active employee was found in the chosen branches, so there is nobody to "
                "pay. Check the branch selection."), 'warning')

        already = self._retail_already_paid(employees)
        skipped, payable = [], self.env['hr.employee']
        for employee in employees:
            if employee in already:
                skipped.append((employee, _("already has a payslip for this cycle")))
                continue
            # Somebody who leaves inside the cycle is paid through the End-of-Service Settlement,
            # which makes the final month's payslip itself: the run makes none and names him. His
            # attendance and his branch's close stay.
            if self._retail_leaves_in_cycle(employee):
                skipped.append((employee, _("paid in the end-of-service settlement")))
                continue
            reason = employee._retail_unpayable_reason()
            if reason:
                skipped.append((employee, reason))
            else:
                payable |= employee

        # The run pays the branches that are ready and names the rest, rather than refusing the
        # whole month over one branch -- with nine branches and more coming, one still open would
        # otherwise stop payroll for everybody. What protects is unchanged: a branch not yet settled
        # gets no payslip at all, because one is never recomputed once confirmed. Its people are
        # listed with what is still open, the same way anybody else left out already is, and the
        # next run picks them up once it is decided.
        not_ready = self._retail_not_ready(payable)
        if not_ready:
            held = payable.filtered(lambda e: self._retail_branch_of(e) in not_ready)
            for employee in held:
                skipped.append((employee, self._retail_not_ready_text(
                    not_ready[self._retail_branch_of(employee)])))
            payable -= held

        # One payslip at a time, each in its own savepoint: one employee whose sheet the rules
        # trip over stopped the whole month on an error screen, and nobody was paid.
        created = self.env['hr.payslip']
        for employee in payable:
            try:
                with self.env.cr.savepoint():
                    payslip = self.env['hr.payslip'].create({
                        'employee_id': employee.id,
                        'date_from': self.date_start,
                        'date_to': self.date_end,
                        'payslip_run_id': self.id,
                        'company_id': employee.company_id.id or self.company_id.id,
                    })
                    payslip._compute_name()
                    payslip.compute_sheet()
                created |= payslip
            except (UserError, ValidationError) as error:
                skipped.append((employee, str(error.args[0]).split("\n")[0]))
            except Exception:  # noqa: BLE001 -- one sheet must not stop the month
                _logger.exception("retail payroll run %s: payslip of employee %s failed",
                                  self.id, employee.id)
                skipped.append((employee, _("the payslip could not be computed; the details "
                                            "are in the server log")))
        self._retail_sync_branches()

        self.retail_skipped_html = self._retail_skipped_html(skipped, len(created))
        return True

    def _retail_employees(self):
        """Everybody of the chosen branches (every branch when none is chosen) who worked in the
        cycle: the active, and those who left inside it, whose final payslip is this one.

        Searched with sudo over the companies the user is allowed, the access to the run itself
        being the permission: a plain search saw only the companies ticked in the switcher, and
        the archived leaver was dropped by the active filter -- both in silence.
        """
        self.ensure_one()
        # Senior management is not paid through this run.
        domain = [('company_id', 'in', self.env.user.company_ids.ids),
                  ('retail_is_executive', '=', False),
                  '|', ('active', '=', True),
                  '|', ('departure_date', '>=', self.date_start),
                  ('contract_date_end', '>=', self.date_start)]
        if self.retail_department_ids:
            under = self.retail_department_ids.sudo()._retail_subtree()
            domain.append(('department_id', 'in', under.ids))
        employees = self.env['hr.employee'].sudo().with_context(active_test=False).search(domain)
        # The day they left: the departure date, or the contract's end when no departure was
        # recorded. The earlier of the two dropped, without a word, somebody whose contract end was
        # stale and who left inside the cycle. Active is not enough on its own: somebody settled
        # straight from the End-of-Service Settlement keeps his file active with the departure
        # written on it, and every later run made him a payslip of nothing but his insurance share.
        # A recorded departure before the cycle is final; a contract end alone, on somebody still
        # active, may be a fixed term nobody renewed in the system, and stays paid as before. Hired
        # again since the departure, he is employed again.
        def left_before(employee):
            left = employee.departure_date
            if not left or left >= self.date_start:
                return False
            start = employee._retail_employment_window()[0]
            return not (start and start > left)

        # Hired after the cycle: four payslips of nothing for people who start on the 23rd or later,
        # refused at confirm, one of them below zero on a charge.
        def starts_after(employee):
            start = employee._retail_employment_window()[0]
            return bool(start and start > self.date_end)

        return employees.filtered(
            lambda e: not starts_after(e) and (
                not left_before(e) if e.active
                else (e.departure_date or e.contract_date_end) >= self.date_start)
        ).with_env(self.env)

    def _retail_leaves_in_cycle(self, employee):
        """Whether `employee` leaves inside this run's cycle or after it: the departure date, or
        the contract's end for somebody archived with none, on a day of it or later.

        Somebody whose departure is already written down when the month is generated is not paid
        in the month's payroll at all, even when he left after the cycle."""
        self.ensure_one()
        employee = employee.sudo()
        left = employee.departure_date or (not employee.active and employee.contract_date_end)
        return bool(left) and self.date_start <= left

    def _retail_branch_of(self, employee):
        """The branch an employee is paid with: their branch, head office for anybody under it,
        or their own department when it belongs to neither."""
        department = employee.sudo().department_id
        branch = department._retail_branch() if department else department
        head_office = self.env.ref('hr.dep_administration', raise_if_not_found=False)
        if not branch and head_office and department in head_office.sudo()._retail_subtree():
            branch = head_office
        return branch or department

    def _retail_branch_name(self, employee):
        return self._retail_branch_of(employee).name or _("No department")

    # What can hold a branch back, as codes: the branch rows decide on the code, the panel
    # of who was left out says its label. Matching on the translated label tied the rows to the
    # wording of one sentence in one language.
    NOT_READY_ATTENDANCE = 'attendance'
    NOT_READY_CHARGES = 'charges'
    NOT_READY_VIOLATIONS = 'violations'

    def _retail_not_ready_label(self, code):
        return {
            self.NOT_READY_ATTENDANCE: _("attendance not closed"),
            self.NOT_READY_CHARGES: _("deductions or advances waiting for approval"),
            self.NOT_READY_VIOLATIONS: _("violations waiting for approval"),
        }[code]

    def _retail_not_ready_text(self, codes):
        return ", ".join(sorted(self._retail_not_ready_label(code) for code in codes))

    def _retail_not_ready(self, employees):
        """{branch: {codes of what is still open}} for the branches of these employees: a branch's payslips are made once its month is settled -- the attendance
        closed, and no deduction, advance or violation still waiting for a decision. A payslip
        is never recomputed once confirmed, so whatever was still open would be left out of it
        or charged the wrong way."""
        self.ensure_one()
        closed = self.env['retail.attendance.month.close']._retail_closed_through(
            employees, self.date_start, self.date_end)
        result = {}
        for employee in employees:
            if employee.id not in closed:
                result.setdefault(self._retail_branch_of(employee), set()).add(
                    self.NOT_READY_ATTENDANCE)
        charges = self.env['retail.salary.charge'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', '=', 'to_approve'),
            ('date', '<=', self.date_end)])
        for charge in charges:
            result.setdefault(self._retail_branch_of(charge.employee_id), set()).add(
                self.NOT_READY_CHARGES)
        violations = self.env['retail.violation'].sudo().search([
            ('employee_id', 'in', employees.ids), ('date', '<=', self.date_end),
            '|', ('state', '=', 'to_approve'), ('gm_state', '=', 'pending')])
        for violation in violations:
            result.setdefault(self._retail_branch_of(violation.employee_id), set()).add(
                self.NOT_READY_VIOLATIONS)
        return result

    def _retail_already_paid(self, employees):
        """The employees who already have a non-cancelled payslip for this cycle.

        One query for the whole batch, not one per employee: generating a month for 136 people
        is exactly where a per-employee search stops being free.
        """
        self.ensure_one()
        existing = self.env['hr.payslip'].sudo().search([
            ('employee_id', 'in', employees.ids),
            ('date_from', '=', self.date_start),
            ('state', '!=', 'cancel'),
            ('credit_note', '!=', True),
        ])
        return self.env['hr.employee'].browse(existing.mapped('employee_id').ids)

    def _retail_skipped_html(self, skipped, created_count, step='generate'):
        """The panel naming who was left out, as escaped markup.

        Markup/escape rather than plain % formatting: the field is sanitize=False, and an
        employee name is free text somebody typed. A name holding an ampersand or an angle
        bracket would otherwise break the table it is rendered into.

        `step` says which button wrote it: Confirm All used to report after sending the whole month to the General Manager.
        """
        made = Markup("<p><strong>%s</strong> %s</p>")
        if step == 'confirm':
            done = _("%(count)s payslip(s) confirmed.", count=created_count)
            none_left = _("None was refused.")
            left = _("%(count)s payslip(s) could not be confirmed:", count=len(skipped))
        elif step == 'send':
            done = _("%(count)s payslip(s) sent for approval.", count=created_count)
            none_left = _("None was refused.")
            left = _("%(count)s payslip(s) could not be sent:", count=len(skipped))
        else:
            done = _("%(count)s payslip(s) created.", count=created_count)
            none_left = _("Nobody was left out.")
            left = _("%(count)s employee(s) were left out, and each one needs a data gap "
                     "filled before they can be paid:", count=len(skipped))
        if not skipped:
            return made % (done, none_left)
        rows = Markup("").join(
            Markup("<tr><td>%s</td><td>%s</td><td>%s</td></tr>") % (
                employee.name or '', employee.department_id.name or '', reason)
            for employee, reason in skipped)
        return made % (done, left) + Markup(
            "<table class='table table-sm'><thead><tr>"
            "<th>%s</th><th>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>"
        ) % (_("Employee"), _("Branch"), _("Why"), rows)

    # ------------------------------------------------------------------ confirming the month

    def action_retail_confirm_all(self):
        """Confirm every draft payslip in the run, and say which ones refused and why.

        Deliberately not all-or-nothing: one employee missing an insurance decision must not stop
        the other 135 being paid. The refusals are collected and shown.
        """
        self.ensure_one()
        open_slips = self.slip_ids.filtered(lambda s: s.state in ('draft', 'verify'))
        if not open_slips:
            return self._retail_notice(_("Every payslip in this run is already confirmed."))

        confirmed, refused = 0, []
        # Finance's request is refreshed once for the run, not once a payslip: refreshed after each,
        # 157 payslips ran past the server's time limit and none was confirmed. Kept on the cursor,
        # which a client cannot set as it can a context key.
        data = self.env.cr.cache
        data[DEFER_EXPENSE_REFRESH] = True
        try:
            for payslip in open_slips:
                # Each on its own prefetch: iterated out of the whole run, every field the confirm
                # invalidates was read again and recomputed for all 152 payslips, once per payslip
                # -- 7.2 s each instead of 0.27, 15 minutes for November.
                payslip = payslip.with_prefetch()
                try:
                    with self.env.cr.savepoint():
                        payslip.action_payslip_done()
                    confirmed += 1
                except (UserError, RedirectWarning) as error:
                    # Odoo's Savepoint rolls the database back and deliberately leaves the ORM
                    # cache alone, so anything the refused attempt recomputed on the way in is
                    # still sitting in memory against a row that no longer holds it. The state
                    # itself does not move (compute_sheet already put it at 'verify' when the run
                    # generated it, and that is outside this savepoint), but the figures it
                    # recomputed do, and the counters below read them.
                    payslip.invalidate_recordset()
                    # The whole reason, not its first line: that was only "This payslip cannot be
                    # confirmed:".
                    refused.append((payslip.employee_id, " ".join(error.args[0].split())))
        finally:
            data.pop(DEFER_EXPENSE_REFRESH, None)
        open_slips._retail_refresh_expense_requests()

        self.retail_skipped_html = self._retail_skipped_html(
            refused, confirmed, step='confirm')
        return True

    def _retail_notice(self, message, kind='info'):
        """A notice in passing for a button that found nothing to do. Nothing was wrong enough to stop anybody, so it is not a dialog that has
        to be closed. Not used for a run that is already closed: the buttons are hidden then,
        and refusing a closed run is what keeps a confirmed month from being generated again."""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'message': message, 'type': kind, 'sticky': False},
        }

    def action_retail_view_payslips(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Payslips"),
            'res_model': 'hr.payslip',
            'view_mode': 'list,form',
            'domain': [('payslip_run_id', '=', self.id)],
            'context': {'default_payslip_run_id': self.id},
        }

    # ------------------------------------------------------------------ cycle navigation

    def action_retail_previous_cycle(self):
        return self._retail_neighbour_cycle(-1)

    def action_retail_next_cycle(self):
        return self._retail_neighbour_cycle(1)

    def _retail_neighbour_cycle(self, step):
        """Open the run for the neighbouring financial month, creating it in draft if none exists.

        Same behaviour as the payslip's own navigation, so every payroll screen moves between
        months the same way.
        """
        self.ensure_one()
        company = self.company_id or self.env.company
        # One day either side of this window falls inside the neighbouring cycle, whatever the
        # month lengths are -- so the helper decides the boundaries, not arithmetic here.
        anchor = (self.date_end + timedelta(days=1)) if step > 0 else (
            self.date_start - timedelta(days=1))
        start, end = company._retail_financial_month(anchor)

        # A run still open before one closed empty.
        runs = self.search([('date_start', '=', start), ('company_id', '=', company.id)])
        run = runs.filtered(lambda r: r.state != 'close')[:1] or runs[:1]
        if not run:
            run = self.create({'date_start': start, 'date_end': end, 'company_id': company.id})
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'hr.payslip.run',
            'res_id': run.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }
