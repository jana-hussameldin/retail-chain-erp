"""Shared steps for the recruitment tests."""


def accept_with_trial(decision, user):
    """Accept a second interview the way the decider does it: an ordinary job's trial scored in
    the decision first, then Accept."""
    decision = decision.with_user(user)
    if decision.evaluation_id:
        decision.write({
            'evaluation_line_ids': [(1, line.id, {'score': '1'})
                                    for line in decision.evaluation_line_ids],
            'trial_date_start': '2026-10-01', 'trial_date_end': '2026-10-03'})
    decision.action_accept()
