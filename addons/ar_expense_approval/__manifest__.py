{
    'name': 'Retail Chain - Expense Approval',
    'version': '19.0.1.4.0',
    'category': 'Accounting/Accounting',
    'summary': 'Finance approves a total. It never sees what the total is made of.',
    'author': 'Jana Hussam',
    'website': 'https://github.com/jana-hussameldin/retail-chain-erp',
    'license': 'LGPL-3',
    # DELIBERATELY STANDALONE. It depends on nothing of ours -- not payroll, not attendance, not
    # even ar_hr. That is the design rather than an omission: this module exists so that the Finance
    # Manager can approve a figure without being given a door into the system that produced it, and
    # a dependency is exactly such a door. Payroll raises requests here by depending on THIS module,
    # never the other way round. It also means the next kind of expense -- rent, suppliers, anything
    # -- is a new value in a selection field and a caller, not a new approval workflow.
    'depends': ['mail'],
    'data': [
        'security/retail_expense_security.xml',
        'security/ir.model.access.csv',
        'views/retail_expense_approval_views.xml',
    ],
    'installable': True,
    'application': True,
    'auto_install': False,
}
