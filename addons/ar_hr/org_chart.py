"""The company's top of the organisation, as seeded on install.

One place for the names the install wires into the system: the owner's account, the senior
management left out of headcounts and payroll, the reporting chain under the owner, who gets a
chat on day one and who is the General Manager. Names are matched the way HR spells them
(res.users._retail_name_key folds the usual Arabic spelling variants), and each seeding step runs
once behind a marker, so a correction made in the interface afterwards is never undone.

A deployment for another company edits this file and nothing else.
"""

OWNER_LOGIN = 'karim.samy@example.com'
# Earlier logins of the same account, so an upgrade finds it instead of creating a second one.
OWNER_LEGACY_LOGINS = ('karim.samy',)
OWNER_NAME = "كريم سامي"
OWNER_TITLE = "صاحب الشركة"

CCO = "هشام نبيل"
GENERAL_MANAGER = "هاني فؤاد"
OPERATIONS_MANAGER = "وائل منير"

# Senior management, in the order the Senior Management list shows them after the owner.
EXECUTIVES = (CCO, GENERAL_MANAGER, OPERATIONS_MANAGER)
# Each reports to the one before it, the first to the owner; HR reports to the last.
MANAGEMENT_CHAIN = EXECUTIVES
# Opened a chat with the owner on install.
CHAT_WITH = EXECUTIVES
# Read everything, approve nothing.
WATCH_ONLY = (OWNER_NAME, CCO)
# Watch-only people who must not keep the General Manager's group.
NOT_GENERAL_MANAGER = (CCO,)
# Senior management with no day-to-day role.
NO_OPERATIONAL_ROLE = (CCO,)
# HR officers who must not hold management groups.
HR_NOT_MANAGEMENT_LOGINS = ('mona.hr@example.com',)
