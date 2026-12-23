"""The commitment ranking: the best branch, and the most committed people in
each, so that they can be rewarded.

It reads the judged attendance days. A day kept to the rules -- within them, covered by a
permission, or out on the company's business -- is committed; a warning, a deduction or an absence
is not. A rest day and approved leave neither earn nor cost, and a day still in review has no
verdict yet, so those three are left out on both sides. Most branches have little roster data
yet, so the page also says how many days the ranking rests on and how many are still in review.

A share is committed days over counted days, summed before dividing. A branch's share is all its
people's days together, not an average of their percentages: somebody with three days must not
weigh as much as somebody with thirty.

One definition, read by the analytics page and by the dashboard card, so the two cannot name
different winners.
"""
from odoo import _, api, models

DAY = 'retail.attendance.day'

COMMITTED_STATES = ('ok', 'permission', 'mission')
UNCOMMITTED_STATES = ('warning', 'deduction', 'absent')
COUNTED_STATES = COMMITTED_STATES + UNCOMMITTED_STATES
# Under ten counted days a single bad day moves a share by ten points or more, so a person is
# ranked only from ten; the page says so.
MIN_COUNTED_DAYS = 10
TOP_PER_BRANCH = 5
TOP_OVERALL = 5
COMMITMENT_ACTION = 'retail_attendance_analytics.action_analytics_commitment'


class RetailAttendanceAnalyticsCommitment(models.AbstractModel):
    _inherit = 'retail.attendance.analytics'

    @api.model
    def _retail_not_expected_ids(self):
        """People the terminals are not expected to see. The flag is HR's field, so it is read in
        sudo; only ids leave this method, and the days are still read as the viewer."""
        return self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('no_fingerprint_expected', '=', True)]).ids

    def _commitment(self, filters, window):
        """Every commitment figure of the window, each with the domain of the days it counted.

        {'counted': {'value', 'domain'}, 'review': {'value', 'domain'},
         'branches': [...], 'people': [...]} -- branches and people ranked best first. A branch
        carries its own ranked people. A person is ranked only from MIN_COUNTED_DAYS counted days,
        but every day counts towards the branch.

        Archived people, people with no fingerprint expected and senior management are left out
        of every figure: the first have gone, the second have no terminal to keep time on, and
        the third are not staff to count.

        Read as the viewer, like every page here: a team leader's record rules leave him his
        own team and nothing of another one.
        """
        period = self._day_scope(filters) + self._dates('date', window['start'], window['end']) + [
            ('employee_id.active', '=', True),
            ('employee_id', 'not in', self._retail_not_expected_ids())]
        counted = period + [('state', 'in', COUNTED_STATES)]
        review = period + [('state', '=', 'review')]

        by_department, by_employee, total = {}, {}, 0
        for department, employee, state, count, late in self._group(
                DAY, counted, ['department_id', 'employee_id', 'state'],
                ['__count', 'late_minutes:sum']):
            committed = count if state in COMMITTED_STATES else 0
            total += count
            sums = by_department.setdefault(department.id, [0, 0])
            sums[0] += committed
            sums[1] += count
            person = by_employee.setdefault(employee, {
                'employee': employee, 'department': department, 'branch': None,
                'committed': 0, 'counted': 0, 'absent': 0, 'deduction': 0, 'late': 0,
                'domain': counted + [('employee_id', '=', employee.id)]})
            person['committed'] += committed
            person['counted'] += count
            person['late'] += late or 0
            if state in ('absent', 'deduction'):
                person[state] += count
        for person in by_employee.values():
            person['rate'] = person['committed'] / person['counted']
        ranked = sorted((person for person in by_employee.values()
                         if person['counted'] >= MIN_COUNTED_DAYS), key=self._commitment_order)

        branches = []
        for branch, department_ids in self._branch_tree(filters):
            inside = set(department_ids)
            committed = sum(by_department.get(d, (0, 0))[0] for d in inside)
            days = sum(by_department.get(d, (0, 0))[1] for d in inside)
            if not days:
                continue
            people = [person for person in ranked if person['department'].id in inside]
            for person in people:
                person['branch'] = branch
            branches.append({
                'branch': branch, 'committed': committed, 'counted': days,
                'rate': committed / days, 'people': people,
                'domain': counted + [('department_id', 'in', department_ids)],
            })
        branches.sort(key=lambda row: (-row['rate'], -row['counted'], row['branch'].name or ''))
        return {
            'counted': {'value': total, 'domain': counted},
            'review': {'value': self._count(DAY, review), 'domain': review},
            'branches': branches,
            'people': ranked,
            'people_counted': len(by_employee),
        }

    @staticmethod
    def _commitment_order(person):
        """Best first: the higher share, then between equal shares fewer absences, fewer days with
        a deduction, fewer minutes late, and more days counted. The name only
        settles the order on screen between people the rules cannot tell apart."""
        return (-person['rate'], person['absent'], person['deduction'], person['late'],
                -person['counted'], person['employee'].name or '', person['employee'].id)

    @staticmethod
    def _commitment_percent(row):
        return round(100.0 * row['rate'], 1) if row else None

    @api.model
    def _commitment_person(self, person, with_branch=False):
        """A ranked person as a list row: the share, how many days it is of, and their days.
        `with_branch` names the branch too, for a list that mixes branches."""
        if with_branch and person['branch']:
            secondary = _("%(branch)s · %(committed)s of %(counted)s days",
                          branch=person['branch'].name, committed=person['committed'],
                          counted=person['counted'])
        else:
            secondary = _("%(committed)s of %(counted)s days", committed=person['committed'],
                          counted=person['counted'])
        return {
            'id': person['employee'].id, 'name': person['employee'].display_name,
            'value': self._commitment_percent(person), 'secondary': secondary,
            'domain': person['domain'],
        }

    @api.model
    def _commitment_spotlight(self, figures):
        """The one person the owner rewards: the head of the ranking of
        everybody, so the same share, the same ten-day floor and the same tie-breaks as every list
        on the page. Across the branches the viewer can read -- for a team leader that is his
        own team -- so the title names no scope the record rules might not give him."""
        person = figures['people'][0] if figures['people'] else None
        block = {
            'kind': 'spotlight', 'key': 'spotlight', 'width': 12, 'model': DAY,
            'title': _("Most committed of the period"),
            'subtitle': _("First of everybody in every branch you can see. Ranked from %(days)s "
                          "counted days.", days=MIN_COUNTED_DAYS),
            'empty': _("Nobody has %(days)s counted days yet.", days=MIN_COUNTED_DAYS),
            'person': None,
        }
        if person:
            block['person'] = {
                'id': person['employee'].id, 'name': person['employee'].display_name,
                'branch': person['branch'].name if person['branch'] else '',
                'value': self._commitment_percent(person),
                'committed': person['committed'], 'counted': person['counted'],
                'late': person['late'], 'domain': person['domain'],
                'facts': [
                    _("%(committed)s of %(counted)s days committed",
                      committed=person['committed'], counted=person['counted']),
                    _("%(minutes)s minutes late", minutes=person['late']),
                    _("%(count)s absences", count=person['absent']),
                    _("%(count)s days with a deduction", count=person['deduction']),
                ],
            }
        return block

    @api.model
    def _page_commitment(self, filters, window):
        cards, blocks = [], []
        if not self._readable(DAY):
            return cards, blocks

        figures = self._commitment(filters, window)
        branches = figures['branches']
        best = branches[0] if branches else None
        best_there = best['people'][0] if best and best['people'] else None
        best_anywhere = figures['people'][0] if figures['people'] else None
        nothing = _("Nothing counted yet")
        rule = _("Ranked from %(days)s counted days. Between equal shares: fewer absences, fewer "
                 "days with a deduction, fewer minutes late, then more days counted.",
                 days=MIN_COUNTED_DAYS)

        def named(person):
            return '%s · %s' % (person['employee'].display_name, person['branch'].name) \
                if person['branch'] else person['employee'].display_name

        cards += [
            self._card('best_branch', _("Best branch"), self._commitment_percent(best), DAY,
                       best['domain'] if best else figures['counted']['domain'],
                       unit='percent', tone='positive',
                       caption=best['branch'].name if best else nothing,
                       hint=_("Committed days out of counted days, everybody in the branch "
                              "together.")),
            self._card('best_in_best_branch', _("Most committed in the best branch"),
                       self._commitment_percent(best_there), DAY,
                       (best_there or best or figures['counted'])['domain'],
                       unit='percent', tone='positive', hint=rule,
                       caption=named(best_there) if best_there else (
                           _("Nobody there has %(days)s counted days yet",
                             days=MIN_COUNTED_DAYS) if best else nothing)),
            self._card('best_overall', _("Most committed overall"),
                       self._commitment_percent(best_anywhere), DAY,
                       (best_anywhere or figures['counted'])['domain'],
                       unit='percent', tone='positive', hint=rule,
                       caption=named(best_anywhere) if best_anywhere else (
                           _("Nobody has %(days)s counted days yet", days=MIN_COUNTED_DAYS)
                           if best else nothing)),
        ]

        blocks.append(self._commitment_spotlight(figures))
        blocks.append(self._ranking(
            'overall', _("Most committed across the branches"), DAY,
            [self._commitment_person(person, with_branch=True)
             for person in figures['people'][:TOP_OVERALL]],
            unit='percent', width=12, limit=TOP_OVERALL, ordered=True,
            subtitle=rule,
            empty=_("Nobody has %(days)s counted days yet.", days=MIN_COUNTED_DAYS)))

        counted, review = figures['counted'], figures['review']
        ranked_ids = [person['employee'].id for person in figures['people']]
        blocks.append({
            'kind': 'coverage', 'key': 'coverage', 'width': 12, 'model': DAY,
            'title': _("What the ranking rests on"),
            'items': [
                {'key': 'counted', 'tone': 'positive', 'value': counted['value'],
                 'domain': counted['domain'],
                 'label': _("%(count)s days counted", count=counted['value'])},
                {'key': 'review', 'tone': 'warning', 'value': review['value'],
                 'domain': review['domain'],
                 'label': _("%(count)s days still in review, not counted",
                            count=review['value'])},
                # A count of people over a list of days: grouped by person, the list shows as
                # many groups as the figure says.
                {'key': 'ranked', 'tone': 'neutral', 'value': len(ranked_ids),
                 'domain': counted['domain'] + [('employee_id', 'in', ranked_ids)],
                 'context': {'group_by': ['employee_id']},
                 'label': _("%(ranked)s of %(people)s people ranked", ranked=len(ranked_ids),
                            people=figures['people_counted'])},
            ],
            'note': _("Committed: within the rules, covered by a permission, or on an official "
                      "errand. Not committed: a warning, a deduction or an absence. Rest days "
                      "and approved leave neither earn nor cost. %(rule)s", rule=rule),
        })

        blocks.append(self._ranking(
            'branches', _("Branches by commitment"), DAY,
            [{'id': row['branch'].id, 'name': row['branch'].name,
              'value': self._commitment_percent(row),
              'secondary': _("%(committed)s of %(counted)s days", committed=row['committed'],
                             counted=row['counted']),
              # Every branch's best person on its own row, so the branches can be read side by side
              # without scrolling through a list per branch.
              'note': _("Most committed here: %(name)s, %(rate)s%%",
                        name=row['people'][0]['employee'].display_name,
                        rate=self._commitment_percent(row['people'][0]))
              if row['people'] else _("Nobody here has %(days)s counted days yet.",
                                      days=MIN_COUNTED_DAYS),
              'top': not index,
              'domain': row['domain']} for index, row in enumerate(branches)],
            unit='percent', width=12, limit=None, ordered=True,
            subtitle=_("Committed days out of counted days, everybody in the branch together."),
            empty=_("No branch has a counted day in this period yet.")))

        for row in branches:
            blocks.append(self._ranking(
                'branch_%s' % row['branch'].id,
                _("Most committed in %(branch)s", branch=row['branch'].name), DAY,
                [self._commitment_person(person) for person in row['people']],
                unit='percent', width=6, limit=TOP_PER_BRANCH, ordered=True,
                subtitle=_("The branch: %(rate)s%% of %(counted)s days",
                           rate=self._commitment_percent(row), counted=row['counted']),
                empty=_("Nobody here has %(days)s counted days yet.", days=MIN_COUNTED_DAYS)))
        return cards, blocks


class RetailDashboardCommitment(models.AbstractModel):
    """«الالتزام هذا الشهر» on the follow-up board, for the owner and the CCO.

    Added from here rather than in the dashboard module: this module depends on the dashboard,
    not the other way round, and the card must read the very ranking the page shows.
    """
    _inherit = 'retail.dashboard'

    # The GM, and senior management who only watch: the ranking is theirs.
    COMMITMENT_GROUPS = ('ar_hr.group_ceo', 'ar_hr.group_executive_viewer')

    @api.model
    def _retail_overview(self, filters=None):
        result = super()._retail_overview(filters)
        card = self._commitment_card()
        if card:
            result['cards'].append(card)
        return result

    @api.model
    def _commitment_card(self):
        """This financial month's best branch and the most committed person in it, whatever the
        board's own period and branch chips say: the card names a month, and it ranks branches.
        None when nothing has been counted yet -- a 0% would read as a verdict on everybody."""
        if not any(self.env.user.has_group(group) for group in self.COMMITMENT_GROUPS):
            return None
        Analytics = self.env['retail.attendance.analytics']
        if not Analytics._readable(DAY):
            return None
        filters = {'period': 'month'}
        figures = Analytics._commitment(filters, Analytics._window(filters))
        if not figures['branches']:
            return None
        best = figures['branches'][0]
        person = best['people'][0] if best['people'] else None
        if person:
            sub = _("%(branch)s. Most committed there: %(name)s, %(rate)s%%",
                    branch=best['branch'].name, name=person['employee'].display_name,
                    rate=Analytics._commitment_percent(person))
        else:
            sub = _("%(branch)s. Nobody there has %(days)s counted days yet",
                    branch=best['branch'].name, days=MIN_COUNTED_DAYS)
        card = self._card(
            'commitment', _("Commitment this month"), Analytics._commitment_percent(best), None,
            DAY, best['domain'], unit='percent', tone='positive', group='commitment',
            icon='fa-trophy', sub=sub,
            hint=_("The best branch's committed days out of its counted days. Opens the "
                   "commitment ranking."))
        card['action'] = COMMITMENT_ACTION
        return card
