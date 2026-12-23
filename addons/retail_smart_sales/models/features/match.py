"""The match with True5, in the Control menu: what the agent
checked on True5 before it wrote the newest backup, and the newest day it wrote, branch by branch,
against what the mirror holds for it.

The agent (pos_sync_agent/) runs its controls on True5 itself and keeps their outcome on the run
(`sync_run.checks`); it keeps a digest of every day and store it wrote (`day_digest`: the invoices,
lines and payments it counted on True5). This page sets that count against the rows the screens read,
so a day the mirror holds only half of shows here instead of as a quiet low total on a page. The
controls ran on True5, whose rows are not in the mirror: they open nothing. The mirror's own counts
open their rows.
"""
from odoo import models

from ..advice.engine import _kpi_of, _note, _rows_of
from ..core.model import CAIRO
from ..core.sections import _column, _drill, _kpi, _table

# The sync runs listed under the match.
RUNS_SHOWN = 10


class RetailSmartSalesMatch(models.AbstractModel):
    _inherit = 'retail.smart.sales'

    def _check_labels(self):
        """{agent check name: what it checks, in the reader's words}. The agent
        names its checks in English (pos_sync_agent/checks.py); a name not here is shown as it is."""
        _ = self.env._
        return {
            'closed shift total = True5 PS_TOTAL_SALES': _("A closed shift's total equals True5's own total"),
            'sale lines = sale header': _("A sale's lines add up to its invoice"),
            'return lines = return header': _("A return's lines add up to its invoice"),
            'sale payments = sale net': _("A sale's payments equal its net"),
            'return payments = -return net': _("A return's payments equal its net"),
            'every sale/return has a started shift': _("Every sale and return belongs to a shift"),
            'every sale/return shift started before now': _("Every sale's shift started before now"),
            'every sale/return store exists': _("Every sale and return has a known branch"),
            'every sale/return line item exists': _("Every sold or returned item is a known item"),
            'sale status is 1 or 99': _("Every sale has a known status"),
            'sale/return payment type is 0 or 1': _("Every payment has a known type"),
            'sale/return unit factor is 1': _("Every sale is in single units"),
            'sale line unit exists': _("Every sale line has a known unit"),
            'sale line cost > 0 and <= price': _("Every sale line's cost is above zero and within its price"),
            'stock document lines = document': _("A stock document's lines add up to it"),
            'every stock document store exists': _("Every stock document has a known branch"),
            'one stock row per store and item': _("One stock row per branch and item"),
            'one supplier row per supplier': _("One row per supplier"),
            'every supplier balance has its supplier': _("Every supplier balance has its supplier"),
            'supplier branch balances add up to the company balance':
                _("A supplier's branch balances add up to the company's"),
        }

    def _page_match(self, cur, p, stores, names):
        _ = self.env._
        cur.execute("SELECT run_id, started_at, finished_at, status, checks, days_changed, days_deleted, message "
                    "FROM sync_run ORDER BY run_id DESC LIMIT %s", (RUNS_SHOWN,))
        runs = cur.fetchall()
        newest = next((r for r in runs if r[3] != 'running'), None)
        checks = (newest[4] or []) if newest else []
        passed = sum(1 for c in checks if c.get('passed'))

        day = p['last']
        cur.execute(f"""
            SELECT g.sto_id, g.invoices, g.lines, g.payments, g.run_id,
                   (SELECT count(*) FROM invoice i WHERE i.business_day = g.business_day AND i.sto_id = g.sto_id),
                   (SELECT count(*) FROM invoice_line l WHERE l.business_day = g.business_day AND l.sto_id = g.sto_id),
                   (SELECT count(*) FROM payment y WHERE y.business_day = g.business_day AND y.sto_id = g.sto_id)
            FROM day_digest g WHERE g.business_day = %(day)s {self._where_store(stores, 'g.sto_id')}
            ORDER BY g.sto_id""", {'day': day, 'stores': stores})  # nosec B608 # SQL constants only; values are %(name)s params
        days = []
        for sto, invoices, lines, payments, run, held, held_lines, held_payments in cur.fetchall():
            same = (invoices, lines, payments) == (held, held_lines, held_payments)
            days.append({
                'name': names.get(sto, str(sto)), 'invoices': invoices, 'held': held, 'lines': lines,
                'held_lines': held_lines, 'payments': payments, 'held_payments': held_payments, 'run': run,
                'matches': _("Matches") if same else _("Differs"), 'tone': None if same else 'bad',
                # True5's own counts and the run are not rows of the mirror; the mirror's invoices are.
                'drills': {'invoices': None, 'lines': None, 'payments': None, 'held_lines': None,
                           'held_payments': None, 'run': None, 'matches': None},
                'drill': _drill('invoices', start=day, end=day, stores=[sto]),
            })
        differ = sum(1 for d in days if d['tone'] == 'bad')
        labels = self._check_labels()
        check_rows = [{
            'name': labels.get(c.get('name'), c.get('name')), 'kind': _("Stops the backup") if c.get('hard') else _("Warns"),
            'total': c.get('total'), 'ok': c.get('ok'), 'result': _("Passed") if c.get('passed') else _("Failed"),
            'error': c.get('error') or '', 'tone': None if c.get('passed') else ('bad' if c.get('hard') else 'warn'),
        } for c in checks]
        statuses = {'ok': _("Written"), 'running': _("Being written"), 'rejected': _("Refused by a check"),
                    'failed': _("Failed")}
        run_rows = [{
            'run': run, 'started': self._egyptian_time(started.astimezone(CAIRO).replace(tzinfo=None))
            if started else None,
            'finished': self._egyptian_time(finished.astimezone(CAIRO).replace(tzinfo=None))
            if finished else None,
            'status': statuses.get(status, status), 'days_changed': changed, 'days_deleted': deleted,
            'message': message or '', 'tone': None if status in ('ok', 'running') else 'bad',
        } for run, started, finished, status, _c, changed, deleted, message in runs]
        return {'kpis': [
            _kpi('status', _("Newest backup"), statuses.get(newest[3], newest[3]) if newest else None, kind='text',
                 sub=self._egyptian_time(newest[2].astimezone(CAIRO).replace(tzinfo=None))
                 if newest and newest[2] else None,
                 tone='good' if newest and newest[3] == 'ok' else 'bad',
                 hint=_("The agent's last run over True5: written when every control passed, refused when one that "
                        "stops the backup failed (the screens then stay on the run before).")),
            _kpi('checks', _("Controls passed"), passed, kind='int',
                 sub=_("of %(count)s, run on True5 before writing", count=len(checks)),
                 tone='good' if checks and passed == len(checks) else 'bad' if checks else None,
                 hint=_("Each control is a rule the figures depend on, checked on True5 itself on every backup: a "
                        "shift's total against its invoices, an invoice against its lines and its payments.")),
            _kpi('days', _("Branches that match"), len(days) - differ, kind='int',
                 sub=_("of %(count)s on %(day)s", count=len(days), day=day), tone='bad' if differ else 'good',
                 hint=_("The invoices, lines and payments the agent counted on True5 for the day, against the rows "
                        "the mirror holds for it.")),
        ], 'sections': [
            _table('days', _("The newest day, branch by branch"), [
                _column('name', _("Branch"), 'text'), _column('invoices', _("Invoices in True5"), 'int'),
                _column('held', _("Invoices here"), 'int'), _column('lines', _("Lines in True5"), 'int'),
                _column('held_lines', _("Lines here"), 'int'), _column('payments', _("Payments in True5"), 'int'),
                _column('held_payments', _("Payments here"), 'int'), _column('matches', _("Match"), 'text'),
            ], days, span=12, sub=_("%(day)s: what the agent counted on True5 against what the screens read; "
                                    "click a branch for its invoices", day=day),
                   empty=_("The agent has written no digest of this day yet.")),
            _table('checks', _("The controls of the newest backup"), [
                _column('name', _("Control"), 'wrap'), _column('kind', _("If it fails"), 'text'),
                _column('total', _("Checked"), 'int'), _column('ok', _("Right"), 'int'),
                _column('result', _("Result"), 'text'), _column('error', _("Error"), 'wrap'),
            ], check_rows, span=12, sub=_("run on True5 itself, whose rows are not in the mirror: they open nothing"),
                   empty=_("This run kept no controls.")),
            _table('runs', _("The last backups"), [
                _column('run', "#", 'text'), _column('started', _("Started"), 'text'),
                _column('finished', _("Finished"), 'text'), _column('status', _("Status"), 'text'),
                _column('days_changed', _("Days written"), 'text'), _column('days_deleted', _("Days removed"), 'text'),
                _column('message', _("Message"), 'wrap'),
            ], run_rows, span=12),
        ]}

    def _advise_match(self, data):
        _ = self.env._
        notes = []
        status = _kpi_of(data, 'status')
        if status['tone'] == 'bad' and status['value']:
            notes.append(_note('bad', _("True5"), _("The newest backup was not written (%(status)s): the screens show "
                                                    "the run before it.", status=status['value']), page='match'))
        failed = [r for r in _rows_of(data, 'checks') if r['tone']]
        if failed:
            notes.append(_note('bad' if any(r['tone'] == 'bad' for r in failed) else 'warn', _("True5"),
                               _("%(count)s of the controls on True5 failed: %(names)s.", count=len(failed),
                                 names=", ".join(r['name'] for r in failed[:3])), page='match'))
        differ = [r for r in _rows_of(data, 'days') if r['tone'] == 'bad']
        if differ:
            notes.append(_note('bad', _("True5"), _(
                "%(branches)s: the mirror does not hold the day as True5 counted it.",
                branches=", ".join(r['name'] for r in differ)), page='match'))
        return notes
