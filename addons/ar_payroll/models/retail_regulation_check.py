"""Recalculate, then check every payslip against the cycle and the regulation.

"Before deducting, recalculate and make sure of our cycle and the rules we agreed": the attendance
days of the period are rebuilt and the open payslips recomputed, then each payslip is checked one
rule at a time -- the financial month, the 240-minute permission balance and the 15-minute grace,
warning before deduction, the rule's price for an absence, the amounts matching the judged days,
the five-day penalty cap (Articles 140 and 143), the 10% advance limit (Article 113), income tax never taken
from the employee, and insurance only for an insured employee. Whatever does not hold is named
before anybody signs.
"""
from markupsafe import Markup

from odoo import _, fields, models

from odoo.addons.ar_attendance.models.retail_attendance_day import ABSENCE_DEDUCTION_DAYS

from .retail_payroll_law import PENALTY_MONTHLY_CAP_DAYS
from .hr_payslip import OPEN_STATES

TOLERANCE = 0.05
POLICY_PERMISSION_MINUTES = 240
POLICY_GRACE_MINUTES = 15


class HrPayslipRegulationCheck(models.Model):
    _inherit = 'hr.payslip'

    @staticmethod
    def _retail_absence_price(day):
        """The days an absence costs by the rules: a day and a half, except one HR accepted and
        one of somebody who stopped scanning that HR has not answered, which cost the day alone."""
        if day._retail_absence_excused() or (
                day.stopped_scanning and not day._retail_absence_unexcused()):
            return 1.0
        return ABSENCE_DEDUCTION_DAYS

    def _retail_regulation_checks(self):
        """[(label, ok, detail)] for this payslip."""
        self.ensure_one()
        slip = self.sudo()
        employee = slip.employee_id
        start, end = self.env.company._retail_financial_month(slip.date_from)
        by_code = {}
        for line in slip.line_ids:
            by_code[line.code] = by_code.get(line.code, 0.0) + line.total
        amount = lambda code: round(abs(by_code.get(code, 0.0)), 2)
        rate = slip.retail_daily_rate or 0.0
        days = slip._retail_attendance_days()
        policy = employee._retail_policy()
        checks = [(_("The financial month, 21st to 20th"),
                   (slip.date_from, slip.date_to) == (start, end),
                   "%s - %s" % (slip.date_from, slip.date_to))]

        balance = policy.permission_balance_minutes if policy else 0
        grace = policy.grace_minutes if policy else 0
        checks.append((_("Permission balance 240 minutes a month, grace 15 minutes"),
                       balance == POLICY_PERMISSION_MINUTES and grace == POLICY_GRACE_MINUTES,
                       _("balance %(balance)s, grace %(grace)s", balance=balance, grace=grace)))
        used = sum(days.mapped('permission_minutes_charged'))
        checks.append((_("Permission used within the balance"), used <= balance,
                       "%s / %s" % (used, balance)))

        manual = days.filtered(lambda d: d._retail_manual_deduction_days())
        late = (days - manual).filtered(
            lambda d: not d.missing_punch and d.state in ('warning', 'deduction'))
        late = late.sorted('date')
        checks.append((_("The first lateness of the month is a warning"),
                       not late or late[0].state == 'warning',
                       str(late[0].date) if late else ""))
        missing = days.filtered('missing_punch').sorted('date')
        checks.append((_("The first forgotten punch of the month is a warning"),
                       not missing or not missing[0].deduction_days,
                       str(missing[0].date) if missing else ""))
        absent = days.filtered(lambda d: d.state == 'absent')
        # A day and a half, two in a row included; one HR accepted, or one of somebody who stopped
        # scanning that HR has not decided, costs the day alone; one held on an unconfirmed roster
        # costs nothing.
        checks.append((_("Each absence is deducted at the rule's price for its day"),
                       all(abs(d.deduction_days - self._retail_absence_price(d)) < 0.001
                           for d in absent if d.deduction_days),
                       _("%(count)s day(s)", count=len(absent))))

        expected = {
            'ABS': sum(absent.mapped('deduction_days')) * rate,
            'LATE': sum(d.deduction_days for d in days - manual
                        if d.state != 'absent' and not d.missing_punch) * rate,
            'MANUAL': sum(d._retail_manual_deduction_days() for d in manual) * rate
                      + (slip.retail_manual_day_brought or 0.0)
                      - (slip.retail_manual_day_carried or 0.0),
            'MISSP': sum(d.deduction_days for d in days
                         if d.state != 'absent' and d.missing_punch) * rate,
            'MOTAMMEM': sum(slip._retail_motammem_days().mapped('motammem_minutes'))
            * slip._retail_motammem_minute_rate(rate),
        }
        wrong = ["%s %s / %s" % (code, "{:,.2f}".format(amount(code)), "{:,.2f}".format(value))
                 for code, value in expected.items()
                 if abs(amount(code) - round(value, 2)) > TOLERANCE]
        checks.append((_("Deductions match the judged attendance days"), not wrong,
                       ", ".join(wrong)))

        disciplinary = (slip.retail_disciplinary_amount or 0.0) - amount('CAP')
        checks.append((_("Penalties within five days' wage (Labour Law, Articles 140 and 143)"),
                       disciplinary <= PENALTY_MONTHLY_CAP_DAYS * rate + TOLERANCE,
                       "{:,.2f}".format(disciplinary)))
        wage = slip.contract_id.sudo().wage or 0.0
        # Instalment advances only: one taken back whole in its own month is that month's wage paid
        # early, not a loan, so it never fails this line. A confirmed payslip took what its
        # repayments record. Read from the advance's schedule as it stands today, a fully repaid
        # advance shows nothing and the payslip the General Manager signs passes whatever it took.
        if slip.state in OPEN_STATES:
            taken = slip._retail_advance_taken()
        else:
            taken = [(repayment.advance_id, repayment.amount) for repayment in
                     self.env['retail.advance.repayment'].sudo().search(
                         [('payslip_id', '=', slip.id)])]
        loan = round(sum(due for advance, due in taken if advance.installment_count > 1), 2)
        checks.append((_("Advance instalment within 10% of the wage (Article 113)"),
                       loan <= wage * 0.10 + TOLERANCE,
                       "{:,.2f}".format(loan)))

        deducted = sum(amount(code) for code in
                       ('ABS', 'LATE', 'MOTAMMEM', 'MANUAL', 'MISSP', 'PEN', 'ADJ_DED', 'ADV',
                        'SIEE', 'UNPAID', 'SICK')) \
            - amount('CAP')
        checks.append((_("Income tax is not taken from the employee"),
                       abs(round(by_code.get('GROSS', 0.0) - deducted, 2)
                           - round(by_code.get('NET', 0.0), 2)) <= TOLERANCE,
                       _("tax %(tax)s borne by the company", tax="{:,.2f}".format(amount('TAX')))))
        if slip.retail_insured:
            checks.append((_("Insured: the insurance shares are calculated"),
                           amount('SIER') > 0, "{:,.2f}".format(amount('SIEE'))))
        else:
            checks.append((_("Not insured: no insurance deducted"),
                           not amount('SIEE') and not amount('SIER'), ""))
        return checks


class RetailSalaryChargeReportCheck(models.TransientModel):
    _inherit = 'retail.salary.charge.report'

    check_html = fields.Html(readonly=True, sanitize=False, string="Check against the regulation")

    def _retail_period_payslips(self, states):
        return self.env['hr.payslip'].sudo().search(self._payslip_domain(states))

    def _retail_may_recompute(self):
        """Rebuilding days and recomputing payslips changes them: payroll's to do. Readers of pay
        (finance, senior management, the watch-only owner) get the check alone."""
        user = self.env.user
        return self.env.su or (user.has_group('ar_payroll.group_payroll_officer')
                               and not user._retail_is_watch_only())

    def action_recalculate_and_check(self):
        """Rebuild the period's attendance days, recompute the payslips still open, then check
        every payslip of the period against the regulation."""
        self.ensure_one()
        if not self._may_read_pay():
            return self._reopen()
        everyone = self._retail_period_payslips(('draft', 'verify', 'done'))
        if self._retail_may_recompute() and everyone:
            # A payslip waiting for the General Manager keeps the net he was shown.
            open_slips = self._retail_period_payslips(('draft', 'verify')).filtered(
                lambda slip: slip.retail_gm_state != 'pending')
            # Closed months are left alone by the rebuild itself.
            self.env['retail.attendance.day'].sudo()._cron_build_days(
                employee_ids=everyone.employee_id.ids, date_from=self.date_from,
                date_to=self.date_to)
            if open_slips:
                open_slips.compute_sheet()
        rows = []
        failures = 0
        for slip in everyone.sorted(lambda s: s.employee_id.name or ''):
            bad = [(label, detail) for label, ok, detail in slip._retail_regulation_checks()
                   if not ok]
            failures += bool(bad)
            rows.append(Markup('<tr><td>%s</td><td>%s</td></tr>') % (
                slip.employee_id.name,
                Markup('<span class="text-success">%s</span>') % _("All checks pass")
                if not bad else Markup('<br/>').join(
                    Markup('<span class="text-danger">%s</span> <span class="text-muted">%s</span>')
                    % (label, detail) for label, detail in bad)))
        summary = _("%(count)s payslip(s) recalculated and checked: %(ok)s pass, %(bad)s to look at.",
                    count=len(everyone), ok=len(everyone) - failures, bad=failures) if everyone \
            else _("No payslip in this period yet.")
        self.check_html = Markup(
            '<p class="fw-bold">%s</p><table class="table table-sm"><tbody>%s</tbody></table>') % (
            summary, Markup('').join(rows))
        return self._reopen()
