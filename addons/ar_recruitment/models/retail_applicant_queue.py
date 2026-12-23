from odoo import api, fields, models
from odoo.fields import Domain


class HrApplicantReviewQueue(models.Model):
    """The two piles of applications HR answers from My Tasks: the new ones, and the candidates
    who passed a branch's trial. One definition, for the two task cards that count them and for
    the screen's status cards that list them."""
    _inherit = 'hr.applicant'

    retail_review_queue = fields.Selection(
        [('new', "New application"), ('passed', "Passed the trial")], string="Waiting on HR",
        compute='_compute_retail_review_queue', search='_search_retail_review_queue')

    @api.model
    def _retail_review_queue_domains(self):
        """{pile: domain}. A pile whose stage this database no longer has holds nobody."""
        new = self.env.ref('hr_recruitment.stage_job0', raise_if_not_found=False)
        qualification = self.env.ref('hr_recruitment.stage_job1', raise_if_not_found=False)
        return {
            'new': [('stage_id', '=', new.id)] if new else Domain.FALSE,
            # Passed the branch's trial and sitting in Qualification: the next word is HR's.
            'passed': [('stage_id', '=', qualification.id), ('evaluation_ids.state', '=', 'done'),
                       ('evaluation_ids.verdict', '=', 'suitable')]
            if qualification else Domain.FALSE,
        }

    def _compute_retail_review_queue(self):
        domains = self._retail_review_queue_domains()
        piles = {pile: self.filtered_domain(domain) for pile, domain in domains.items()}
        for applicant in self:
            applicant.retail_review_queue = next(
                (pile for pile, found in piles.items() if applicant in found), False)

    def _search_retail_review_queue(self, operator, value):
        if operator not in ('=', 'in'):
            return NotImplemented
        wanted = [value] if operator == '=' else list(value)
        domains = self._retail_review_queue_domains()
        return Domain.OR([Domain(domains[pile]) for pile in wanted if pile in domains] or
                         [Domain.FALSE])
