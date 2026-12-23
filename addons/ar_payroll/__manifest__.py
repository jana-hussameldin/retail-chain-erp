{
    'name': 'Retail Chain - Payroll',
    'version': '19.0.1.71.0',
    'category': 'Human Resources/Payroll',
    'summary': 'Salary structure, and the advances and deductions the branch accountant records',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    # `payroll` is OCA's, not ours, and is not vendored in this repository -- it has to be present
    # on the addons path before this module can be installed. It was evaluated first and carries
    # two things worth knowing about, both recorded in PROGRESS.md: it ships NO salary rules at
    # all (every rule below is ours), and its action_payslip_done has no validation, so an empty
    # payslip confirms and takes a sequence number. hr_payslip.py here closes that.
    # ar_attendance is a real dependency and was already one in practice: the payslip
    # reads retail_overtime_state off hr.attendance, and now reads the approved deduction days
    # as well. Declaring it turns a runtime assumption into an install-time one -- without it the
    # payslip compute raises on a database where the attendance module happens to be absent, and
    # the failure surfaces as a broken payslip rather than as a missing module.
    'depends': [
        'ar_hr',
        'ar_attendance',
        # The TRANSPORT rule reads approved travel and transfer requests, and the payslip marks
        # them paid, so the travel model has to exist before this module loads.
        'ar_travel',
        # Payroll raises approval requests INTO the expense module, never the other way round.
        # The direction matters: reversing it would put payroll on that module's dependency line
        # and hand anybody with access there a route into payroll, which is the coupling the
        # separation exists to prevent.
        'ar_expense_approval',
        # Leave reaches pay (unpaid leave, sick pay tiers, unused leave paid in cash), so the
        # leave types and the leave-year arithmetic have to be loaded first.
        'ar_leave',
        'payroll',
    ],
    'data': [
        'security/retail_payroll_security.xml',
        'security/ir.model.access.csv',
        'security/retail_switcher_rules.xml',
        'security/retail_violation_security.xml',
        'security/retail_wizard_rules.xml',
        'data/retail_salary_structure.xml',
        'data/retail_final_settlement_data.xml',
        'data/retail_payroll_correction_data.xml',
        'views/hr_version_views.xml',
        'views/retail_salary_structure_lock.xml',
        'views/hr_payslip_views.xml',
        'views/retail_payslip_hold_views.xml',
        'views/retail_waiver_views.xml',
        'views/retail_waivable_views.xml',
        'views/retail_unrostered_views.xml',
        'views/retail_payslip_detail_views.xml',
        'views/retail_travel_payslip_views.xml',
        'views/retail_payroll_run_views.xml',
        'views/retail_manual_changes_views.xml',
        'views/retail_payroll_cockpit_views.xml',
        'views/retail_payable_views.xml',
        'views/retail_payslip_paid_views.xml',
        'views/retail_payroll_summary_views.xml',
        'views/retail_salary_charge_report_views.xml',
        'report/retail_salary_charge_report.xml',
        'views/retail_deductions_menus.xml',
        'views/retail_salary_charge_views.xml',
        'views/retail_violation_views.xml',
        'views/retail_attendance_close_views.xml',
        'views/retail_month_close_fix_views.xml',
        'views/payroll_contribution_relabel.xml',
        'views/payroll_payslip_prints.xml',
        'views/payroll_salary_rule_help_ar.xml',
        'views/payroll_settings_ar.xml',
        'views/retail_sick_refund_views.xml',
        'views/retail_insurance_settings_views.xml',
        'views/retail_holiday_cash_views.xml',
        'views/retail_final_settlement_views.xml',
        'views/retail_payroll_correction_views.xml',
        'security/retail_directive_security.xml',
        'views/retail_directive_views.xml',
        'views/retail_payroll_readiness_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ar_payroll/static/src/payroll_cockpit.scss',
            'ar_payroll/static/src/settlement/settlement_form.scss',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
