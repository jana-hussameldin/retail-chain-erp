"""Staffing requests and probation reviews have one waiting state, with HR."""


def migrate(cr, version):
    if not version:
        return
    for table in ('retail_staffing_request', 'retail_probation_review'):
        cr.execute("UPDATE " + table + " SET state = 'draft' WHERE state = 'submitted'")
