"""Two interviews before anyone is hired.

HR interviews every applicant first. Only an applicant HR passes goes on, to the one person whose
word decides the job:

    ordinary jobs (cashier, aisles, butcher, security...) -> a second HR officer, after a
                                                               practical test in the branch
    supervisors and the night manager -> a second HR officer
    the branch manager -> the general manager

Which of the three a job goes to is the job's "interview level", seeded from its name and changed
by HR on the job's form. Passing HR creates a decision for that person: it is in their My Tasks and
their chat, and they accept or reject it there. Nobody can be hired -- the hired stage, or an
employee made from the application -- before both are passed.

WHY A DECISION RECORD AND NOT THE APPLICATION
---------------------------------------------
The decider reads the decision, not the application. The application holds the national ID, the
addresses, the family and the parent to call; the decision shows what judging the candidate needs
-- name, job, phone, education, experience, HR's interview -- read through it, the way the branch
evaluation copies only those.
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.ar_hr.models.retail_job_descriptions import job_level

_logger = logging.getLogger(__name__)

INTERVIEW_LEVELS = [
    ('hr_branch', "HR, then a second HR officer after a trial in the branch"),
    ('operations', "HR, then a second HR officer"),
    ('gm', "HR, then the general manager"),
]
# What the decider may write themselves; everything else moves through the buttons, under sudo.
DECIDER_FIELDS = {'note', 'evaluation_line_ids', 'trial_attendance_ids', 'trial_date_start',
                  'trial_date_end'}


def interview_level_for(name):
    """The level a job's name suggests: ar_hr's job_level, in this screen's own words."""
    return {'gm': 'gm', 'operations': 'operations'}.get(job_level(name), 'hr_branch')


class HrJobInterviewLevel(models.Model):
    _inherit = 'hr.job'

    # No default: one would fill every existing job with it the moment the column is added, and
    # the seed below would then have nothing left to match by name.
    retail_interview_level = fields.Selection(
        INTERVIEW_LEVELS, string="Second interview",
        help="Who decides an applicant HR has passed: another HR officer, after a practical test in "
             "the branch for an ordinary job, or the general manager.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('retail_interview_level'):
                vals['retail_interview_level'] = interview_level_for(vals.get('name'))
        return super().create(vals_list)

    @api.model
    def _retail_seed_interview_levels(self):
        """Each job's level from its name, only where none is set: HR's choice is never undone."""
        jobs = self.sudo().with_context(active_test=False).search(
            [('retail_interview_level', '=', False)])
        for job in jobs:
            job.retail_interview_level = interview_level_for(job.name)
        return len(jobs)


class HrApplicantInterviews(models.Model):
    _name = 'hr.applicant'
    _inherit = ['hr.applicant', 'retail.guarded.state']
    # Hiring checks the stage, so only the HR pass and the decider's buttons below write it.
    _retail_guarded_fields = ('retail_interview_stage', 'retail_hr_interview_by',
                                  'retail_hr_interview_on')

    # Not copied: a duplicated application starts again at the HR interview.
    retail_interview_stage = fields.Selection(
        [('hr', "HR interview"), ('decider', "Second interview"), ('accepted', "Accepted"),
         ('rejected', "Rejected")],
        string="Interviews", default='hr', required=True, readonly=True, tracking=True,
        index=True, copy=False)
    retail_hr_interview_notes = fields.Text(string="HR interview")
    retail_hr_interview_by = fields.Many2one('res.users', string="Interviewed by (HR)",
                                                 readonly=True, copy=False)
    retail_hr_interview_on = fields.Datetime(string="HR interview passed on", readonly=True,
                                                 copy=False)
    retail_decision_ids = fields.One2many('retail.applicant.decision', 'applicant_id',
                                              string="Second interview decisions")

    def _retail_decider(self):
        """(level, branch, user) for the second interview."""
        self.ensure_one()
        job = self.job_id.sudo()
        level = job.retail_interview_level or interview_level_for(job.name)
        # The trial is at the branch that asked for the person, then the one applied to, then the
        # job's.
        branch = (self.staffing_request_id.department_id or self.department_id
                  or job.department_id).sudo() if level == 'hr_branch' else self.env['hr.department']
        if level == 'gm':
            users = self.env['res.users']._retail_general_managers()
        else:
            # Another HR officer than the one who passed the HR interview: a branch has no login,
            # and the operations manager has left.
            users = self.env['retail.task.board']._retail_hr_deciders() - self.env.user
        # The owner and the CCO may hold the operations role to watch it; they decide nothing.
        users = users.filtered(lambda u: not u._retail_is_watch_only())
        return level, branch, users.sorted('id')[:1]

    def action_retail_pass_hr_dialog(self):
        """The header button: the notes in a window, then the pass."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Passed the HR interview"),
            'res_model': 'retail.hr.interview.pass', 'view_mode': 'form', 'target': 'new',
            'context': {'default_applicant_id': self.id,
                        'default_notes': self.retail_hr_interview_notes or False},
        }

    def action_retail_pass_hr(self):
        """HR passed the applicant: the second interview goes to the person who decides."""
        if not self.env.user.has_group('hr_recruitment.group_hr_recruitment_user'):
            raise UserError(_("Only HR records the HR interview."))
        for applicant in self:
            if applicant.retail_interview_stage != 'hr' or not applicant.active:
                raise UserError(_("%(name)s is not waiting for the HR interview.",
                                  name=applicant.partner_name or applicant.display_name))
            if not (applicant.retail_hr_interview_notes or '').strip():
                raise UserError(_("Write how the HR interview went before passing it on: the "
                                  "person who decides reads it."))
            level, branch, decider = applicant._retail_decider()
            if not decider:
                if level == 'gm':
                    raise UserError(_("Nobody can decide on %(name)s: no one holds the CEO role.",
                                      name=applicant.partner_name))
                raise UserError(_("Nobody can decide on %(name)s: no other HR officer can take "
                                  "the second interview.", name=applicant.partner_name))
            applicant.sudo().write({
                'retail_interview_stage': 'decider',
                'retail_hr_interview_by': self.env.uid,
                'retail_hr_interview_on': fields.Datetime.now(),
            })
            applicant._retail_move_to('hr_recruitment.stage_job3')
            decision = self.env['retail.applicant.decision'].sudo().create({
                'applicant_id': applicant.id, 'level': level, 'department_id': branch.id,
                'decider_id': decider.id,
                'candidate_name': applicant.partner_name or applicant.display_name,
                'job_name': applicant.job_id.name or '',
                'candidate_phone': applicant.partner_phone or applicant.mobile_1 or '',
            })
            if level == 'hr_branch':
                if not branch:
                    raise UserError(_("Set the branch on the application first: the trial is "
                                      "there."))
                # The trial is judged in the decision itself: one step, not an evaluation and then a
                # decision.
                decision.evaluation_id = self.env['retail.applicant.evaluation'].sudo() \
                    ._retail_new_for(applicant, branch, decision=decision)
            applicant.message_post(body=_("Passed the HR interview. Sent to %(who)s to decide.",
                                          who=decider.name))
            decision._retail_notify_decider()
        return True

    def _retail_move_to(self, xmlid):
        """Forward in the pipeline only: an applicant HR has already moved further stays there."""
        stage = self.env.ref(xmlid, raise_if_not_found=False)
        for applicant in self.sudo():
            if stage and applicant.stage_id.sequence < stage.sequence:
                applicant.stage_id = stage

    # ------------------------------------------------------------------ nobody hired before both

    def _retail_check_hireable(self):
        for applicant in self:
            if applicant.retail_interview_stage != 'accepted':
                raise UserError(_(
                    "%(name)s cannot be hired yet: the HR interview and the second interview "
                    "must both be passed first.",
                    name=applicant.partner_name or applicant.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        Stage = self.env['hr.recruitment.stage']
        for vals in vals_list:
            if vals.get('stage_id') and Stage.browse(vals['stage_id']).hired_stage:
                raise UserError(_("An application cannot start out hired: it goes through the "
                                  "HR interview and the second interview first."))
        return super().create(vals_list)

    def write(self, vals):
        hiring = self.browse()
        if vals.get('stage_id') and self.env['hr.recruitment.stage'].browse(
                vals['stage_id']).hired_stage:
            hiring |= self.filtered(lambda a: not a.stage_id.hired_stage)
        if vals.get('date_closed'):
            hiring |= self.filtered(lambda a: not a.date_closed)
        hiring._retail_check_hireable()
        closing = restoring = self.browse()
        if 'active' in vals and not vals['active']:
            closing = self.filtered('active')
        elif vals.get('active'):
            restoring = self.filtered(lambda a: not a.active
                                      and a.retail_interview_stage == 'rejected')
        result = super().write(vals)
        closing._retail_close_waiting_decisions()
        # Restored after the second interview refused them: back to the HR interview, as an
        # application HR refused itself, so HR can pass it on again.
        if restoring:
            restoring.sudo().write({'retail_interview_stage': 'hr'})
        return result

    def _retail_close_waiting_decisions(self):
        """HR refused or archived the application: the decision waiting on it is closed too
. It stayed in the decider's My Tasks, kept reminding them, and their
        «Accept» still made the refused applicant hireable the moment anybody restored it. The
        application goes back to the HR interview, so a restored one is passed by HR again --
        left at the second interview it had no button that could move it."""
        waiting = self.sudo().retail_decision_ids.filtered(lambda d: d.state == 'waiting')
        if not waiting:
            return
        now = fields.Datetime.now()
        for decision in waiting:
            decision.write({
                'state': 'rejected', 'decided_by': self.env.uid, 'decided_on': now,
                'note': decision.note or _("Application refused or withdrawn by HR."),
            })
        waiting.evaluation_id.filtered(lambda e: e.state == 'draft').write({
            'state': 'done', 'verdict': 'not_suitable', 'evaluated_by': self.env.uid,
            'evaluated_on': now, 'result': _("Application refused by HR."),
        })
        waiting.applicant_id.filtered(
            lambda a: a.retail_interview_stage == 'decider'
        ).write({'retail_interview_stage': 'hr'})

    def create_employee_from_applicant(self):
        self._retail_check_hireable()
        return super().create_employee_from_applicant()


class RetailApplicantDecision(models.Model):
    _name = 'retail.applicant.decision'
    _description = "Second Interview Decision"
    _inherit = ['mail.thread']
    _order = 'state_sequence, id desc'
    _rec_name = 'candidate_name'

    applicant_id = fields.Many2one('hr.applicant', required=True, ondelete='cascade', index=True,
                                   readonly=True)
    level = fields.Selection(INTERVIEW_LEVELS, string="Second interview", required=True,
                             readonly=True)
    department_id = fields.Many2one('hr.department', string="Branch", readonly=True, index=True)
    decider_id = fields.Many2one('res.users', string="Decides", required=True, readonly=True,
                                 index=True)
    state = fields.Selection(
        [('waiting', "Waiting for the decision"), ('accepted', "Accepted"),
         ('rejected', "Rejected")],
        default='waiting', required=True, readonly=True, tracking=True, index=True)
    state_sequence = fields.Integer(compute='_compute_state_sequence', store=True)
    note = fields.Text(string="Notes", tracking=True,
                       help="The practical test, the interview, and why -- needed to reject.")
    decided_by = fields.Many2one('res.users', readonly=True)
    decided_on = fields.Datetime(readonly=True)

    # The branch's trial, scored here. Related, so the scores live where they always have, on the
    # evaluation.
    evaluation_id = fields.Many2one('retail.applicant.evaluation', readonly=True)
    evaluation_line_ids = fields.One2many(related='evaluation_id.line_ids', readonly=False,
                                          string="Evaluation")
    trial_attendance_ids = fields.One2many(related='evaluation_id.attendance_ids',
                                           readonly=False, string="Attendance during the trial")
    trial_date_start = fields.Date(related='evaluation_id.date_start', readonly=False,
                                   string="Trial starts")
    trial_date_end = fields.Date(related='evaluation_id.date_end', readonly=False,
                                 string="Trial ends")
    trial_show_period = fields.Boolean(related='evaluation_id.show_period')
    trial_show_attendance = fields.Boolean(related='evaluation_id.show_attendance')
    trial_total_score = fields.Integer(related='evaluation_id.total_score', string="Total")

    # Copied when HR passes the applicant, like the branch evaluation's: what the decider reads.
    candidate_name = fields.Char(string="Candidate", readonly=True)
    job_name = fields.Char(string="Job", readonly=True)
    candidate_phone = fields.Char(string="Phone", readonly=True)

    # Read through the decision, never the application itself (see the module docstring).
    photo = fields.Binary(compute='_compute_candidate')
    age = fields.Integer(compute='_compute_candidate')
    qualification = fields.Char(compute='_compute_candidate', string="Qualification")
    school_university = fields.Char(compute='_compute_candidate', string="School / University")
    graduation_year = fields.Char(compute='_compute_candidate', string="Graduation year")
    available_from = fields.Date(compute='_compute_candidate', string="Available from")
    experience = fields.Text(compute='_compute_candidate', string="Previous work")
    hr_interview_notes = fields.Text(compute='_compute_candidate', string="HR interview")
    hr_interview_by = fields.Char(compute='_compute_candidate', string="Interviewed by (HR)")
    branch_evaluation = fields.Text(compute='_compute_candidate', string="Branch evaluation")

    @api.depends('state')
    def _compute_state_sequence(self):
        for decision in self:
            decision.state_sequence = 0 if decision.state == 'waiting' else 1

    def _compute_candidate(self):
        # Cairo's day, not the server's: from midnight to three the server is still on yesterday.
        today = fields.Date.context_today(self)
        for decision in self:
            applicant = decision.applicant_id.sudo()
            born = applicant.birth_date
            decision.photo = applicant.photo
            decision.age = (today.year - born.year
                            - ((today.month, today.day) < (born.month, born.day))) if born else 0
            decision.qualification = ' - '.join(filter(None, [applicant.qualification,
                                                              applicant.specialization]))
            decision.school_university = applicant.school_university
            decision.graduation_year = applicant.graduation_year
            decision.available_from = applicant.availability_start_date
            decision.experience = '\n'.join(
                ' - '.join(filter(None, [line.job_title, line.company_name,
                                         '%s → %s' % (line.date_from or '', line.date_to or '')
                                         if line.date_from or line.date_to else '']))
                for line in applicant.experience_ids)
            decision.hr_interview_notes = applicant.retail_hr_interview_notes
            decision.hr_interview_by = applicant.retail_hr_interview_by.name or ''
            decision.branch_evaluation = '\n'.join(
                '%s: %s' % (evaluation.department_id.name, evaluation.result or '')
                for evaluation in applicant.evaluation_ids.filtered(
                    lambda e: e.state == 'done' and e.decision_id != decision))

    # ------------------------------------------------------------------ who may decide

    def write(self, vals):
        # The record rule lets the decider read and write their own; what they may change is the
        # notes. Everything else moves through the buttons, under sudo.
        if not self.env.su and set(vals) - DECIDER_FIELDS:
            raise UserError(_("Only the notes and the trial's evaluation of a decision can be "
                              "changed by hand."))
        return super().write(vals)

    def _retail_check_decider(self):
        for decision in self:
            if decision.state != 'waiting':
                raise UserError(_("This applicant has already been decided on."))
            # Closed with the application; one closed before then still waits.
            if not decision.applicant_id.sudo().active:
                raise UserError(_("%(name)s was refused or withdrawn: there is nothing to decide.",
                                  name=decision.candidate_name))
            # Not HR in general: HR's word was the first interview.
            if decision.decider_id != self.env.user:
                raise UserError(_("Only %(who)s decides on this applicant.",
                                  who=decision.decider_id.name))

    def _retail_close_evaluation(self, verdict):
        """The trial's evaluation submitted with the decision: scored in full on acceptance."""
        for decision in self:
            evaluation = decision.evaluation_id.sudo()
            if not evaluation or evaluation.state != 'draft':
                continue
            if verdict == 'suitable':
                if evaluation.line_ids.filtered(lambda line: not line.score):
                    raise UserError(_("Score every criterion of the trial before accepting."))
                if evaluation.show_period and not (evaluation.date_start and evaluation.date_end):
                    raise UserError(_("Enter the trial's start and end dates before accepting."))
            evaluation.write({
                'state': 'done', 'verdict': verdict, 'evaluated_by': self.env.uid,
                'evaluated_on': fields.Datetime.now(), 'feedback': decision.note,
                'result': _("Accepted in the second interview.") if verdict == 'suitable'
                else _("Rejected in the second interview."),
            })

    def action_accept(self):
        self._retail_check_decider()
        self._retail_close_evaluation('suitable')
        for decision in self.sudo():
            decision.write({'state': 'accepted', 'decided_by': self.env.uid,
                            'decided_on': fields.Datetime.now()})
            applicant = decision.applicant_id
            applicant.retail_interview_stage = 'accepted'
            applicant._retail_move_to('hr_recruitment.stage_job4')
            applicant.message_post(body=_("Accepted in the second interview by %(who)s. %(note)s",
                                          who=self.env.user.name, note=decision.note or ''))
        return True

    def action_reject(self):
        self._retail_check_decider()
        for decision in self:
            if not (decision.note or '').strip():
                raise UserError(_("Write why the applicant is rejected: HR reads it."))
        self._retail_close_evaluation('not_suitable')
        reason = self.env.ref('hr_recruitment.refuse_reason_1', raise_if_not_found=False)
        for decision in self.sudo():
            decision.write({'state': 'rejected', 'decided_by': self.env.uid,
                            'decided_on': fields.Datetime.now()})
            decision.applicant_id.write({
                'retail_interview_stage': 'rejected',
                'refuse_reason_id': reason.id if reason else False,
                'refuse_date': fields.Datetime.now(), 'active': False})
            decision.applicant_id.message_post(body=_(
                "Rejected in the second interview by %(who)s: %(note)s",
                who=self.env.user.name, note=decision.note))
        return True

    def _retail_notify_decider(self):
        Board = self.env['retail.task.board']
        for decision in self:
            user = decision.decider_id
            env = Board.with_user(user).with_context(lang=user.lang or 'ar_001').env
            # In a savepoint: a database error swallowed below would otherwise leave the
            # transaction aborted, and HR's step would fail on the next query anyway.
            try:
                with self.env.cr.savepoint():
                    Board._retail_chat(user, env._(
                        "A candidate is waiting for your decision: %(name)s, for %(job)s. HR has "
                        "interviewed and passed them.", name=decision.candidate_name,
                        job=decision.job_name), push={
                            'title': env._("Retail Chain · A candidate is waiting for your decision"),
                            'body': env._("%(name)s, for %(job)s.", name=decision.candidate_name,
                                          job=decision.job_name),
                            'action': 'ar_recruitment.action_applicant_decision',
                        })
                    # Told just now: the reminder must not announce the same decision again.
                    Board.sudo()._retail_task_told(user, 'applicants_to_decide')
            except Exception:  # noqa: BLE001 -- a chat that fails must not undo HR's step
                # In the log, though: a manager never told of a candidate waiting on him was
                # invisible.
                _logger.exception("Recruitment: telling %s of a candidate waiting failed.",
                                  user.login)


class RetailHrInterviewPass(models.TransientModel):
    """«Passed the HR interview» opens on how it went, to write there and then.

    The button refused with and sent HR off to the Interviews tab; the
    note is the one thing the person who decides reads, so it is asked for where it is needed."""
    _name = 'retail.hr.interview.pass'
    _description = "Pass the HR interview"

    applicant_id = fields.Many2one('hr.applicant', required=True, ondelete='cascade')
    notes = fields.Text(string="How the interview went", required=True,
                        help="The person who decides reads this before the second interview.")

    def action_pass(self):
        self.ensure_one()
        self.applicant_id.retail_hr_interview_notes = self.notes
        self.applicant_id.action_retail_pass_hr()
        return {'type': 'ir.actions.act_window_close'}
