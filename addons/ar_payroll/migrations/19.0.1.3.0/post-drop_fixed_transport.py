"""Remove the fixed monthly transport allowance, which paid for journeys nobody recorded.

The TRANSPORT salary rule used to read a Monetary on the contract and pay it every month to
anybody whose value was above zero. Confirmed with the user: transport is earned by a journey,
not by the calendar, so the rule now reads approved travel and transfer requests instead.

The column goes rather than being left unused. A "Transport Allowance" box still on the contract
form, still writable, and paying nothing is an invitation to fill it in and expect money -- the
same reasoning that dropped deduction_state rather than leaving it dormant.

What was in it is reported before it is dropped, because it is money: anybody who had a figure
here was being paid it monthly, and whoever reads this log later should be able to see who.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        select 1 from information_schema.columns
         where table_name = 'hr_version' and column_name = 'retail_transport_allowance'
    """)
    if not cr.fetchone():
        _logger.info("retail payroll: no fixed transport allowance column to remove")
        return

    cr.execute("""
        select e.name, v.retail_transport_allowance
          from hr_version v
          join hr_employee e on e.id = v.employee_id
         where v.retail_transport_allowance > 0
         order by v.retail_transport_allowance desc
    """)
    carried = cr.fetchall()

    cr.execute("alter table hr_version drop column retail_transport_allowance")

    if carried:
        _logger.warning(
            "retail payroll: dropped the fixed monthly transport allowance. %s contract(s) "
            "carried one and were being paid it every month with no journey behind it: %s. From "
            "now on the TRANSPORT line comes only from an approved travel or transfer request.",
            len(carried), "; ".join("%s=%.2f" % (name or "?", amount) for name, amount in carried))
    else:
        _logger.info(
            "retail payroll: dropped the fixed monthly transport allowance; no contract "
            "carried one")
