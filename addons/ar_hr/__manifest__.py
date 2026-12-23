{
    'name': 'Retail Chain - HR',
    'version': '19.0.1.44.0',
    'category': 'Human Resources/Employees',
    'summary': 'Employee master data and security for Retail Chain',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    'depends': [
        'hr',
        'mail',
        # Installed with the web client anyway; named so res_users.py can switch its tour off.
        'web_tour',
        # Owner: the password policy. Its length is set on the live server (docs/operations-log.md),
        # not here, so test users keep their short passwords.
        'auth_password_policy',
        # Installed everywhere already. Named so hr_employee_resume.py loads after it: its
        # resume lines leaked contract dates, and an override loaded first is never reached.
        'hr_skills',
    ],
    'data': [
        'security/retail_security.xml',
        'security/ir.model.access.csv',
        'views/retail_role_views.xml',
        'views/retail_employees_menus.xml',
        'security/hr_record_rules.xml',
        'security/retail_wizard_rules.xml',
        # Ahead of the branch data on purpose: that file creates employees, and the sequence has
        # to exist by then for them to be given a code on creation rather than by the backfill.
        'data/retail_employee_code_data.xml',
        'data/retail_grade_data.xml',
        'data/ir_cron_data.xml',
        'data/retail_branch_data.xml',
        'data/retail_menu_renames.xml',
        'data/retail_onboarding_tour.xml',
        'data/retail_admin_groups.xml',
        'data/retail_contract_type_data.xml',
        'data/retail_owner_data.xml',
        'data/res_currency_data.xml',
        'views/retail_grade_views.xml',
        'views/hr_employee_views.xml',
        'views/retail_employee_transfer_views.xml',
        'views/retail_assigned_task_views.xml',
        'views/retail_gm_refusal_views.xml',
        'views/hr_department_views.xml',
        'views/retail_report_layout.xml',
        'views/retail_employment_policy_views.xml',
        'data/retail_departure_reason_data.xml',
        'data/retail_job_description_data.xml',
        'data/retail_national_id_data.xml',
        'views/retail_departure_views.xml',
        'views/retail_employee_return_views.xml',
        'views/retail_report_letterhead.xml',
        'views/retail_login_attempt_views.xml',
        'views/res_users_views.xml',
    ],
    'assets': {
        # Before Odoo's own variables, so the backend, the website and the reports all take it.
        'web._assets_primary_variables': [
            ('before', 'web/static/src/scss/primary_variables.scss',
             'ar_hr/static/src/ui/palette_variables.scss'),
        ],
        'web.assets_frontend': [
            'ar_hr/static/src/ui/fonts.scss',
        ],
        'web.report_assets_common': [
            'ar_hr/static/src/ui/fonts.scss',
        ],
        'web.assets_web_dark': [
            ('before', 'web/static/src/scss/primary_variables.scss',
             'ar_hr/static/src/ui/palette_dark_variables.scss'),
        ],
        'web.assets_backend': [
            'ar_hr/static/src/ui/fonts.scss',
            'ar_hr/static/src/ui/rc_ui.scss',
            'ar_hr/static/src/ui/skeleton.scss',
            'ar_hr/static/src/ui/latin_digits.js',
            'ar_hr/static/src/task_badge.js',
            'ar_hr/static/src/month_nav.scss',
            'ar_hr/static/src/people_cards.scss',
            'ar_hr/static/src/search/rc_search.js',
            'ar_hr/static/src/search/rc_search.xml',
            'ar_hr/static/src/search/rc_search.scss',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
