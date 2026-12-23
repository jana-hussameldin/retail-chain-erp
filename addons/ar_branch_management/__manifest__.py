{
    'name': 'Retail Chain - Branch Companies',
    'version': '19.0.1.10.0',
    'category': 'Human Resources',
    'summary': 'Each branch is its own company, and a user sees the branches they are allowed',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    # THE BRANCH REGISTRY IS hr.department, AND THERE IS NO SECOND ONE. An earlier draft of this
    # module introduced an ar.branch model holding its own name, code, address and phone. That would
    # have been the third place a branch is described, and the two already in use are load-bearing:
    # seventeen models carry department_id, every attendance record rule filters on it, the branch
    # policies, rosters, work locations, biometric devices and the L-32 letters all hang off it. Two
    # registries can disagree, and the one that is wrong is the one somebody reads. hr.department
    # already carries company_id, so the link this design needs exists; what was missing was the
    # companies themselves and the rules that use them.
    'depends': [
        'ar_hr',
        # Declared because the record rules below name this module's models by xmlid. It was
        # missing at first and nothing complained, because ar_attendance happened to be
        # installed -- a dependency that is only true by accident of what is on the database.
        'ar_attendance',
    ],
    'data': [
        'security/ir.model.access.csv',
        'security/branch_company_rules.xml',
        'views/hr_department_views.xml',
        'views/res_users_views.xml',
        'views/hr_employee_views.xml',
        'data/branch_company_setup.xml',
        'data/retail_working_calendar_data.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ar_branch_management/static/src/branch_name_opens_alone.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
