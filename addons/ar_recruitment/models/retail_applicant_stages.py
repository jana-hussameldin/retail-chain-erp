"""Five stages, each one the step the applicant is actually at.

Odoo ships six: New, Qualification, First Interview, Second Interview, Contract Proposal, Contract
Signed. Ours are two interviews and a decision, so "First Interview" was a column nobody used and
the others named steps the company does not take. The stages are now

    New -> HR interview -> Second interview -> Accepted -> Hired

and the application moves itself: HR setting the interview's hour puts it in "HR interview",
passing it sends it to "Second interview", the decider's acceptance to "Accepted", and the
employee made from it to "Hired". HR can still drag a card; the moves only ever go forward.

The stage records are Odoo's own (hr_recruitment's noupdate data), so they are renamed in place
by a function on every upgrade, each only while it still carries the name it was seeded with:
a stage HR renamed is theirs.
"""
from odoo import api, models

# (xmlid, the names it may still carry, the new name, the Arabic it may carry, the new Arabic)
STAGE_NAMES = [
    ('hr_recruitment.stage_job1', ("Qualification",), "HR Interview",
     ("التأهيل",), "مقابلة الموارد البشرية"),
    ('hr_recruitment.stage_job3', ("Second Interview",), "Second Interview",
     ("المقابلة الثانية", "المقابلة التانية"), 'المقابلة الثانية'),
    ('hr_recruitment.stage_job4', ("Contract Proposal",), "Accepted",
     ("مقترح العقد",), "مقبول"),
    ('hr_recruitment.stage_job5', ("Contract Signed",), "Hired",
     ("تم توقيع العقد", "اتعيّن"), 'عُيّن'),
]
RETIRED_STAGE = 'hr_recruitment.stage_job2'
HR_INTERVIEW_STAGE = 'hr_recruitment.stage_job1'
HIRED_STAGE = 'hr_recruitment.stage_job5'


class HrRecruitmentStageShape(models.Model):
    _inherit = 'hr.recruitment.stage'

    @api.model
    def _retail_shape_stages(self):
        arabic = self.env['res.lang'].search([('code', '=like', 'ar%')]).mapped('code')
        for xmlid, seeded, name, seeded_ar, name_ar in STAGE_NAMES:
            stage = self.env.ref(xmlid, raise_if_not_found=False)
            if not stage:
                continue
            stage = stage.sudo()
            english = stage.with_context(lang='en_US').name
            if english in seeded:
                stage.with_context(lang='en_US').name = name
                english = name
            for code in arabic:
                if stage.with_context(lang=code).name in seeded_ar + seeded + (english,):
                    stage.update_field_translations('name', {code: name_ar})
        retired = self.env.ref(RETIRED_STAGE, raise_if_not_found=False)
        hr_interview = self.env.ref(HR_INTERVIEW_STAGE, raise_if_not_found=False)
        if retired and hr_interview:
            Applicant = self.env['hr.applicant'].sudo().with_context(active_test=False)
            Applicant.search([('stage_id', '=', retired.id)]).write(
                {'stage_id': hr_interview.id})
            retired.sudo().unlink()


class HrApplicantStageMoves(models.Model):
    _inherit = 'hr.applicant'

    @api.model_create_multi
    def create(self, vals_list):
        applicants = super().create(vals_list)
        applicants.filtered('retail_interview_at')._retail_move_to(HR_INTERVIEW_STAGE)
        return applicants

    def write(self, vals):
        result = super().write(vals)
        if vals.get('retail_interview_at'):
            self._retail_move_to(HR_INTERVIEW_STAGE)
        return result

    def create_employee_from_applicant(self):
        action = super().create_employee_from_applicant()
        self._retail_move_to(HIRED_STAGE)
        return action
