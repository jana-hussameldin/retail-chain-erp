"""The Job Positions screen HR opens every morning.

Forty-odd jobs stood one per row, each with three zeros, a red activity clock and the same two
buttons, so the one job with a new application looked like the other forty. The screen now opens
on four figures that each open their rows, groups the jobs by where they stand -- hiring, on the
website, off it -- and shows on a card only what is not zero.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models

CAIRO = ZoneInfo('Africa/Cairo')
UTC = ZoneInfo('UTC')
LISTINGS = [('hiring', "Hiring"), ('published', "On the website"), ('closed', "Off the website")]
# The four steps a card counts, by the stage each one is (retail_applicant_stages.py).
FUNNEL = [
    ('retail_count_new', 'hr_recruitment.stage_job0'),
    ('retail_count_hr', 'hr_recruitment.stage_job1'),
    ('retail_count_second', 'hr_recruitment.stage_job3'),
    ('retail_count_accepted', 'hr_recruitment.stage_job4'),
]
# A new application nobody answered for this long is the one HR should see first.
WAITING_DAYS = 3
INTERVIEWERS = 'hr_recruitment.group_hr_recruitment_interviewer'
# How many of the latest applicants a card shows by their initial.
RECENT_FACES = 4
# The average time to hire is read over the hires of the last three months.
HIRE_DAYS_WINDOW = 90


def _utc(day, at=time.min):
    return datetime.combine(day, at, tzinfo=CAIRO).astimezone(UTC).replace(tzinfo=None)


class HrJobBoard(models.Model):
    _inherit = 'hr.job'

    retail_listing = fields.Selection(
        LISTINGS, string="Where it stands", compute='_compute_retail_listing', store=True,
        group_expand='_expand_retail_listing')
    retail_branch_label = fields.Char(string="Branches",
                                          compute='_compute_retail_branch_label')
    # How far each job has got: the applicants at each step, so the card shows where they pile up,
    # and the new ones left waiting.
    retail_count_new = fields.Integer(
        string="New", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_count_hr = fields.Integer(
        string="HR interview", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_count_second = fields.Integer(
        string="Second interview", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_count_accepted = fields.Integer(
        string="Accepted", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_count_waiting = fields.Integer(
        string="Waiting", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_hired = fields.Integer(
        string="Hired", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_wanted = fields.Integer(
        string="Wanted", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_hired_percent = fields.Integer(
        string="Hired (%)", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_hired_label = fields.Char(
        string="Hire progress", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_waiting_label = fields.Char(
        string="Waiting", compute='_compute_retail_funnel', groups=INTERVIEWERS)
    retail_recent_initials = fields.Char(
        string="Latest applicants", compute='_compute_retail_funnel', groups=INTERVIEWERS,
        help="The first letter of the latest applicants' names, newest first, separated by |.")
    retail_recent_more = fields.Integer(
        string="More applicants", compute='_compute_retail_funnel', groups=INTERVIEWERS)

    @api.depends('is_published', 'no_of_recruitment')
    def _compute_retail_listing(self):
        for job in self:
            if not job.is_published:
                job.retail_listing = 'closed'
            else:
                job.retail_listing = 'hiring' if job.no_of_recruitment else 'published'

    @api.model
    def _expand_retail_listing(self, values, domain):
        return [key for key, _label in LISTINGS]

    def _compute_retail_funnel(self):
        stages = {name: self.env.ref(xmlid, raise_if_not_found=False) for name, xmlid in FUNNEL}
        Applicant = self.env['hr.applicant']
        domain = [('job_id', 'in', self.ids)]
        counts = dict(((job.id, stage.id), count) for job, stage, count in Applicant._read_group(
            domain, ['job_id', 'stage_id'], ['__count']))
        waiting_since = fields.Datetime.now() - timedelta(days=WAITING_DAYS)
        new_stage = stages['retail_count_new']
        waiting = dict((job.id, count) for job, count in Applicant._read_group(
            domain + [('stage_id', '=', new_stage.id if new_stage else False),
                      ('create_date', '<', waiting_since)], ['job_id'], ['__count']))
        for job in self:
            for name, stage in stages.items():
                job[name] = counts.get((job.id, stage.id), 0) if stage else 0
            job.retail_count_waiting = waiting.get(job.id, 0)
            latest = Applicant.search([('job_id', '=', job.id)],
                                      order='create_date desc', limit=RECENT_FACES)
            job.retail_recent_initials = "|".join(
                (name or '?').strip()[:1] for name in latest.mapped('partner_name'))
            applied = sum(count for (job_id, _stage), count in counts.items() if job_id == job.id)
            job.retail_recent_more = max(applied - len(latest), 0)
            job.retail_waiting_label = _("%(count)s waiting more than %(days)s days",
                                             count=job.retail_count_waiting, days=WAITING_DAYS)
            # The branches' open requests say how many they asked for and how many came of it.
            # A job HR put up by hand has no request: Odoo takes one off its target with every
            # hire, so hired + still to hire is what it set out to fill.
            openings = job.sudo().retail_opening_ids
            if openings:
                hired = sum(openings.mapped('hired_count'))
                wanted = sum(openings.mapped('quantity'))
            else:
                hired = job.no_of_hired_employee
                wanted = hired + job.no_of_recruitment
            job.retail_hired = hired
            job.retail_wanted = wanted
            job.retail_hired_percent = min(round(100 * hired / wanted), 100) if wanted else 0
            job.retail_hired_label = _("%(hired)s of %(wanted)s hired",
                                           hired=hired, wanted=wanted)

    def _compute_retail_branch_label(self):
        for job in self:
            branches = job._retail_chosen_branches() if job.id else job.browse()
            job.retail_branch_label = " · ".join(branches.mapped('name')) or _("Every branch")

    @api.model
    def _retail_reads_jobs_board(self):
        return self.env.user.has_group('hr_recruitment.group_hr_recruitment_user')

    @api.model
    def _retail_jobs_board_domains(self):
        today = fields.Datetime.now().replace(tzinfo=UTC).astimezone(CAIRO).date()
        return {
            'to_hire': ('hr.job', [('is_published', '=', True), ('no_of_recruitment', '>', 0)]),
            'new_week': ('hr.applicant', [('create_date', '>=', _utc(today - timedelta(days=6)))]),
            'interviews_today': ('hr.applicant', [
                ('retail_interview_at', '>=', _utc(today)),
                ('retail_interview_at', '<', _utc(today + timedelta(days=1)))]),
            # The financial month, 21st to 20th, as every other "this month" here: from the first
            # of the calendar month, the card and the dashboard named two different months.
            'hired_month': ('hr.applicant', [
                ('date_closed', '>=', _utc(self.env.company._retail_financial_month(today)[0]))]),
            'hire_days': ('hr.applicant', [
                ('date_closed', '>=', _utc(today - timedelta(days=HIRE_DAYS_WINDOW)))]),
        }

    @api.model
    def retail_jobs_board(self):
        """[{key, label, value}] for the figures above the jobs; [] for anyone but HR."""
        if not self._retail_reads_jobs_board():
            return []
        domains = self._retail_jobs_board_domains()
        to_hire = sum(self.search(domains['to_hire'][1]).mapped('no_of_recruitment'))
        Applicant = self.env['hr.applicant']
        labels = {
            'to_hire': _("To hire"),
            'new_week': _("Applied this week"),
            'interviews_today': _("Interviews today"),
            'hired_month': _("Hired this month"),
            'hire_days': _("Days from applying to hired"),
        }
        values = {key: Applicant.search_count(domain) for key, (model, domain) in domains.items()
                  if model == 'hr.applicant'}
        values['to_hire'] = to_hire
        hired = Applicant.search(domains['hire_days'][1])
        values['hire_days'] = round(sum(
            (applicant.date_closed - applicant.create_date).days for applicant in hired
        ) / len(hired)) if hired else "—"
        return [{'key': key, 'label': labels[key], 'value': values[key]} for key in domains]

    @api.model
    def retail_jobs_site_url(self):
        """The jobs website's address, for the copy button above the cards."""
        return self.get_base_url().rstrip('/') + '/jobs'

    @api.model
    def retail_jobs_tabs(self):
        """[{key, label, count}] for the tabs above the cards, in LISTINGS order."""
        counts = dict(self._read_group([], ['retail_listing'], ['__count']))
        labels = {'hiring': _("Hiring"), 'published': _("On the website"),
                  'closed': _("Off the website")}
        return [{'key': key, 'label': labels[key], 'count': counts.get(key, 0)}
                for key, _label in LISTINGS]

    @api.model
    def action_retail_jobs_board_open(self, key):
        if not self._retail_reads_jobs_board():
            return False
        model, domain = self._retail_jobs_board_domains()[key]
        names = {
            'to_hire': _("Jobs hiring"),
            'new_week': _("Applied this week"),
            'interviews_today': _("Interviews today"),
            'hired_month': _("Hired this month"),
            'hire_days': _("Hired in the last three months"),
        }
        return {
            'type': 'ir.actions.act_window',
            'name': names[key],
            'res_model': model,
            'view_mode': 'kanban,list,form' if model == 'hr.job' else 'list,kanban,form',
            'views': [(False, 'list'), (False, 'kanban'), (False, 'form')]
            if model == 'hr.applicant' else [(False, 'kanban'), (False, 'list'), (False, 'form')],
            'domain': domain,
            'context': {'create': False},
        }
