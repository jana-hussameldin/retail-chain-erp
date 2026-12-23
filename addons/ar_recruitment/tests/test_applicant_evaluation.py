"""The candidate evaluation: the butchers' template leaves out
the trial dates and attendance; suitable with a total that is not negative moves the application to
Qualification; not suitable refuses it."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestApplicantEvaluation(TransactionCase):

    def setUp(self):
        super().setUp()
        root = self.env.ref('ar_hr.branches_department')
        self.branch = self.env['hr.department'].create({'name': "Evaluation Branch",
                                                        'parent_id': root.id})
        self.cashier = self.env['hr.job'].create({'name': "Evaluation Cashier"})
        self.butcher = self.env['hr.job'].create({'name': "جزار تقييم"})
        self.env.ref('ar_recruitment.evaluation_template_butcher').job_ids = [
            (4, self.butcher.id)]
        self.Evaluation = self.env['retail.applicant.evaluation']

    def _applicant(self, job):
        return self.env['hr.applicant'].create({
            'partner_name': "Candidate %s" % job.name, 'job_id': job.id,
            'department_id': self.branch.id})

    def _evaluate(self, applicant, verdict, score):
        evaluation = self.Evaluation._retail_new_for(applicant, self.branch)
        evaluation.line_ids.write({'score': score})
        values = {'verdict': verdict, 'feedback': "Seen on the floor"}
        if evaluation.show_period:
            values.update({'date_start': '2026-09-01', 'date_end': '2026-09-03'})
        evaluation.write(values)
        evaluation.action_submit()
        return evaluation

    def test_the_trial_start_dates_its_attendance_rows(self):
        """Review, the rows stayed blank under a filled-in trial."""
        evaluation = self.Evaluation._retail_new_for(self._applicant(self.cashier),
                                                         self.branch)
        evaluation.write({'date_start': '2026-09-01', 'date_end': '2026-09-03'})
        self.assertEqual([str(row.date) for row in evaluation.attendance_ids],
                         ['2026-09-01', '2026-09-02', '2026-09-03'])

    def test_the_butchers_template_has_no_attendance_and_no_dates(self):
        evaluation = self.Evaluation._retail_new_for(self._applicant(self.butcher),
                                                         self.branch)
        self.assertFalse(evaluation.show_attendance)
        self.assertFalse(evaluation.show_period)
        self.assertFalse(evaluation.attendance_ids)
        self.assertEqual(len(evaluation.line_ids), 5)

    def test_the_general_template_is_the_whole_paper_form(self):
        evaluation = self.Evaluation._retail_new_for(self._applicant(self.cashier),
                                                         self.branch)
        self.assertTrue(evaluation.show_attendance and evaluation.show_period)
        self.assertEqual(len(evaluation.attendance_ids), 3)

    def test_suitable_moves_the_application_to_qualification(self):
        applicant = self._applicant(self.cashier)
        evaluation = self._evaluate(applicant, 'suitable', '1')
        self.assertEqual(evaluation.total_score, 5)
        self.assertEqual(applicant.stage_id, self.env.ref('hr_recruitment.stage_job1'))

    def test_not_suitable_refuses_the_application(self):
        applicant = self._applicant(self.cashier)
        self._evaluate(applicant, 'not_suitable', '-1')
        self.assertFalse(applicant.active)
        self.assertEqual(applicant.application_status, 'refused')

    def test_suitable_with_a_negative_total_is_left_for_hr(self):
        applicant = self._applicant(self.cashier)
        stage = applicant.stage_id
        self._evaluate(applicant, 'suitable', '-2')
        self.assertEqual(applicant.stage_id, stage)
        self.assertTrue(applicant.active)

    def test_every_criterion_is_scored_before_submitting(self):
        evaluation = self.Evaluation._retail_new_for(self._applicant(self.butcher),
                                                         self.branch)
        evaluation.verdict = 'suitable'
        with self.assertRaises(UserError):
            evaluation.action_submit()


@tagged('post_install', '-at_install')
class TestApplicationIntoEmployee(TransactionCase):

    def test_the_application_fills_the_employee_file(self):
        applicant = self.env['hr.applicant'].create({
            'partner_name': "Hired From The Website", 'id_card_number': '29801011234567',
            'birth_date': '1998-01-01', 'birth_place': 'Giza', 'marital_status': 'widowed',
            'children_count': 2, 'insurance_number': '12345', 'current_address': '5 Nile St',
            'current_governorate': 'Giza', 'specialization': 'Accounting',
            'parent_name': 'Parent Name', 'parent_mobile': '01000000000'})
        values = applicant._get_employee_create_vals()
        self.assertEqual(values['identification_id'], '29801011234567')
        self.assertEqual(values['marital'], 'widower')
        self.assertEqual(values['children'], 2)
        self.assertEqual(values['private_city'], 'Giza')
        self.assertEqual(values['emergency_phone'], '01000000000')
        self.assertNotIn('image_1920', values, "an empty field is not carried")
        self.assertEqual(values['retail_insurance_status'], 'uninsured',
                         "nobody is insured unless HR chooses it at hiring")
