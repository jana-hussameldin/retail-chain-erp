{
    'name': 'Retail Chain - Travel Allowance',
    'version': '19.0.1.13.0',
    'category': 'Human Resources',
    'summary': 'Event-based travel and transfer allowances, approved before the trip',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    # Deliberately NOT depending on any payroll module. A travel allowance is reimbursement for a
    # specific journey, not a line in a monthly salary structure -- it is claimed, approved and
    # paid against evidence, and an employee may go a year without one. Tying it to the salary
    # structure would make an occasional event into a permanent field on everybody.
    'depends': [
        'ar_hr',
    ],
    'data': [
        'security/retail_travel_security.xml',
        'security/ir.model.access.csv',
        'data/retail_travel_data.xml',
        'data/retail_governorate_data.xml',
        'views/retail_governorate_views.xml',
        'views/retail_travel_rate_views.xml',
        'views/retail_travel_request_views.xml',
        'views/retail_travel_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
