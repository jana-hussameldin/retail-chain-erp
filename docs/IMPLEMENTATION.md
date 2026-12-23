# Implementation guide

How the project went from the first meeting to nine branches in production, and how a change is
delivered today. Each phase ends at a gate the business signs off.

## Phase 0 – Discovery

- Interviews with the owner, HR, finance and two branch managers; every rule written down with an
  example from last month's real data.
- The month as HR actually runs it: 21st to 20th, a 15-minute grace, permissions by the minute up
  to 240 a month, penalties in quarter days.
- Hardware survey: the fingerprint terminals are pull-only (no cloud push in their firmware), and
  the branches have no fixed IPs. This one finding decided the agent design.

**Gate:** HR signs the rule book. Anything undecided goes to an open-questions list, not into code.

## Phase 1 – Foundation (`ar_hr`, `ar_branch_management`)

- Employees, grades, branches as companies, roles and record rules.
- Employee codes built from the branch code and the HR file number, so the codes people already
  use keep working.
- Data loaded from HR's spreadsheets through scripts with a dry run first, never by hand.

**Gate:** each role logs in and sees exactly its branch.

## Phase 2 – Attendance (`ar_attendance`, `attendance_agent`)

- The branch agent: reads the terminal on the LAN, pushes over HTTPS with a per-agent key, spools
  to disk when offline, updates itself only from a release signed with Ed25519.
- Pairing, rosters, the day's judgement, permissions, missions, overtime, month close.
- Two weeks in parallel with the paper process; every difference explained before go-live.

**Gate:** two consecutive weeks with no unexplained difference against HR's sheet.

## Phase 3 – Payroll (`ar_payroll`, `ar_leave`, `ar_travel`, `ar_expense_approval`)

- OCA `payroll` with an Egyptian structure: tax, social insurance, overtime, leave, penalties,
  advances in instalments, final settlement.
- Each line opens its records, so a disputed figure is answered on screen.
- Performance: confirming a run went from about 15 minutes to 44 seconds. "Confirm all"
  refreshed Finance's approval request after every payslip, so a run of 157 payslips hit the
  server's CPU limit and confirmed none; it now refreshes once per run. The salary sheet reads one
  query per kind of figure instead of one per row, and sick leave is read once per leave year
  instead of once per sick day.

**Gate:** one month computed in Odoo and on paper, matching to the pound, then Finance approval.

## Phase 4 – Management (`retail_dashboard`, `retail_insights`, `retail_reports`, `retail_attendance_analytics`)

- One home screen per role, the morning brief, the monthly report, printable reports.
- Arabic PDFs rendered through LibreOffice rather than wkhtmltopdf, after a test showed wkhtmltopdf
  silently dropping Arabic ligatures; the suite reads every generated PDF back to prove it.

## Phase 5 – Sales intelligence (`retail_smart_sales`, `pos_sync_agent`, `market_agent`)

- Data dictionary of the POS database built on a restored copy; every indicator's SQL matched to
  the POS's own report before a screen was designed.
- The mirror agent with its controls; the 25 pages; Zaki; the price agent for competitors' public
  pages.

**Gate:** every figure on the owner's board equals the POS's own figure.

## Phase 6 – Training and go-live

- Training by role: branch staff (scanning, permissions, their own payslip), branch managers
  (approvals, the day's board), HR (the month from roster to close), finance (approvals and
  reports), management (dashboard, brief, sales).
- The handbook lives inside the system (`retail_guide`) so it stays current with the screens.

## How a change ships today

1. Branch and pull request. CI runs static checks, security scans, agent tests and the Odoo suite.
2. Translations: new strings are exported to `.pot` and translated in `ar.po` in the same pull
   request; CI fails if the `.pot` files no longer match the code.
3. A schema change ships with a migration script and a manifest version bump.
4. Staging: a fresh copy of production, `-u` the changed modules, check the affected screens as
   each role.
5. Production: workers and crons stopped during `-u`, then the change is verified in the data, not
   assumed from the exit code.
