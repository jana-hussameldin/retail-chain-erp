"""Recruitment in numbers, for the dashboard and the analytics app.

Counts only, never a name or a record: the General Manager, operations and senior management
follow hiring here without hr.applicant being opened to them (docs/reference/10), and a branch
account gets nothing, since an applicant count is applicant data (house rule 10).
"""
import statistics
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models

CAIRO = 'Africa/Cairo'
FIGURE_READERS = ('hr_recruitment.group_hr_recruitment_user', 'ar_hr.group_ceo',
                  'ar_hr.group_executive_viewer', 'ar_hr.group_operations_manager')


class HrApplicantFigures(models.Model):
    _inherit = 'hr.applicant'

    @api.model
    def _retail_reads_recruitment_figures(self):
        user = self.env.user
        # The owner and the CCO watch everything, whichever HR groups they happen to hold.
        return user._is_system() or user._retail_is_watch_only() \
            or any(user.has_group(group) for group in FIGURE_READERS)

    @api.model
    def _retail_recruitment_figures(self, date_from, date_to, department_ids=None):
        """The recruitment figures for the days date_from..date_to (both included, Cairo days).

        :param department_ids: branches to count; None for all. Applicants are counted by the
            branch they applied to, openings by the branch that asked for them.
        :returns: {} for a user who may not read them, otherwise::

            {'open_jobs', 'open_places', 'waiting_for_management', # now, from staffing requests
             'received', # applied in the period
             'by_stage': {'hr_interview', 'second_interview', 'accepted', 'hired', 'refused'},
                                                                     # where those stand now
             'hired', # hired in the period
             'time_to_hire_days': {'median', 'average'}, # applied -> hired, None if
                                                                     # nobody was hired
             'by_branch' / 'by_job' / 'by_source': [{'id', 'name', 'count'}], # received
             'by_day': [{'date', 'count'}]} # received, per Cairo day
        """
        if not self._retail_reads_recruitment_figures():
            return {}
        tz_name = self.env.user.tz or CAIRO
        since, until = self._retail_utc_bounds(date_from, date_to, tz_name)
        Applicant = self.sudo().with_context(active_test=False, tz=tz_name)
        scope = [('company_id', 'in', self.env.companies.ids + [False])]
        if department_ids is not None:
            scope.append(('department_id', 'in', list(department_ids)))
        received = scope + [('create_date', '>=', since), ('create_date', '<', until)]
        open_ones = received + [('active', '=', True), ('date_closed', '=', False)]

        def count(domain):
            return Applicant.search_count(domain)

        hired = Applicant.search(scope + [('active', '=', True), ('date_closed', '>=', since),
                                          ('date_closed', '<', until)])
        days = [(applicant.date_closed - applicant.create_date).total_seconds() / 86400
                for applicant in hired]

        def grouped(field):
            return [{'id': record.id, 'name': record.display_name, 'count': total}
                    for record, total in Applicant._read_group(received, [field], ['__count'])
                    if record]

        return {
            **self._retail_opening_figures(department_ids),
            'received': count(received),
            'by_stage': {
                'hr_interview': count(open_ones + [('retail_interview_stage', '=', 'hr')]),
                'second_interview': count(
                    open_ones + [('retail_interview_stage', '=', 'decider')]),
                'accepted': count(open_ones + [('retail_interview_stage', '=', 'accepted')]),
                'hired': count(received + [('active', '=', True), ('date_closed', '!=', False)]),
                'refused': count(received + [('application_status', '=', 'refused')]),
            },
            'hired': len(hired),
            'time_to_hire_days': {
                'median': round(statistics.median(days), 1) if days else None,
                'average': round(sum(days) / len(days), 1) if days else None,
            },
            'by_branch': grouped('department_id'),
            'by_job': grouped('job_id'),
            'by_source': grouped('source_id'),
            'by_day': [{'date': fields.Date.to_string(day), 'count': total}
                       for day, total in Applicant._read_group(
                           received, ['create_date:day'], ['__count'])],
        }

    @api.model
    def _retail_opening_figures(self, department_ids=None):
        domain = [('state', '=', 'approved')]
        waiting = [('gm_state', '=', 'pending')]
        if department_ids is not None:
            domain.append(('department_id', 'in', list(department_ids)))
            waiting.append(('department_id', 'in', list(department_ids)))
        Request = self.env['retail.staffing.request'].sudo()
        openings = Request.search(domain)
        return {
            'open_jobs': len(openings.job_id),
            'open_places': sum(max(o.quantity - o.hired_count, 0) for o in openings),
            'waiting_for_management': Request.search_count(waiting),
        }

    @api.model
    def _retail_utc_bounds(self, date_from, date_to, tz_name):
        # The period's days are Cairo days and create_date is UTC: a CV sent at 01:30 Cairo
        # belongs to that day, not the one before.
        tz = pytz.timezone(tz_name)

        def utc(day):
            local = tz.localize(datetime.combine(fields.Date.to_date(day), time.min))
            return local.astimezone(pytz.utc).replace(tzinfo=None)

        return utc(date_from), utc(fields.Date.to_date(date_to) + timedelta(days=1))
