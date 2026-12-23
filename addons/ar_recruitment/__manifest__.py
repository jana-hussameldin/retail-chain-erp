{
    'name': 'Retail Chain - Recruitment',
    'version': '19.0.1.18.0',
    'category': 'Human Resources/Recruitment',
    'summary': 'Retail Chain recruitment: hiring pipeline, the offer letter, and the applicant employment form',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    # hr_recruitment is Odoo's own and is installed untouched, the same arrangement as
    # hr_holidays and OCA payroll. Everything specific to Retail Chain belongs here, on top of
    # it, so an Odoo upgrade can never carry our decisions away with it.
    'depends': [
        'ar_hr',
        'ar_theme',
        'hr_recruitment',
        # Installs itself beside hr_skills (ar_hr) and hr_recruitment; named for the access line
        # that lets senior management read an applicant's skills.
        'hr_recruitment_skills',
        'website_hr_recruitment',
    ],
    'data': [
        'security/retail_recruitment_security.xml',
        'security/ir.model.access.csv',
        'views/hr_applicant_views.xml',
        'views/website_jobs_apply_templates.xml',
        'views/website_jobs_site.xml',
        'views/website_jobs_seo.xml',
        'views/website_jobs_menu.xml',
        'data/retail_weekday_data.xml',
        'views/hr_job_views.xml',
        'security/retail_evaluation_security.xml',
        'data/retail_evaluation_template_data.xml',
        'views/retail_applicant_evaluation_views.xml',
        'views/retail_staffing_request_views.xml',
        'views/retail_probation_review_views.xml',
        'views/retail_interview_routing_views.xml',
        'views/retail_interview_followup_views.xml',
        'views/retail_applicant_review_views.xml',
        'security/retail_interview_routing_security.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ar_recruitment/static/src/recruitment_helper_view.xml',
            'ar_recruitment/static/src/copy_link/copy_link.js',
            'ar_recruitment/static/src/copy_link/copy_link.xml',
            'ar_recruitment/static/src/copy_link/copy_link.scss',
            'ar_recruitment/static/src/jobs_board/jobs_board.js',
            'ar_recruitment/static/src/jobs_board/jobs_board.xml',
            'ar_recruitment/static/src/jobs_board/jobs_board.scss',
            'ar_recruitment/static/src/applicants/applicants_kanban.scss',
            'ar_recruitment/static/src/applicants/applicant_form.scss',
            'ar_recruitment/static/src/interview_slots/interview_slots.js',
            'ar_recruitment/static/src/interview_slots/interview_slots.xml',
            'ar_recruitment/static/src/interview_slots/interview_slots.scss',
        ],
        'web.assets_frontend': [
            'ar_recruitment/static/src/scss/jobs_apply.scss',
            'ar_recruitment/static/src/js/jobs_apply.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
