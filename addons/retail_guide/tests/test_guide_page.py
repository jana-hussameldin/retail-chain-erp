"""The HR handbook as a page of the system, and the mark that opens each person's own page
."""
from odoo.tests import HttpCase, new_test_user, tagged

URL = '/retail/guide'
MINE = '/welcome/me'


@tagged('post_install', '-at_install')
class TestGuidePage(HttpCase):

    def _sign_in(self, login, groups, **values):
        user = new_test_user(self.env, login=login, groups=groups, **values)
        self.authenticate(user.login, user.login)
        return user

    def _open_as(self, login, groups):
        self._sign_in(login, groups)
        return self.url_open(URL, allow_redirects=False)

    # ------------------------------------------------------------------ the mark's own page

    def test_the_mark_opens_his_name_his_position_and_his_permissions(self):
        user = self._sign_in('gh.guide.staff@example.com', 'base.group_user')
        self.env['hr.employee'].create({
            'name': "موظف تجريبي للتعليمات", 'job_title': "أمين مخزن", 'user_id': user.id})

        page = self.url_open(MINE).text

        self.assertIn("موظف تجريبي للتعليمات", page, "his name")
        self.assertIn("أمين مخزن", page, "his position")
        self.assertIn("صلاحياتك", page, "what he may and may not do")
        self.assertIn("تطلب إذنًا أو مأمورية", page, "the staff's own permissions, not another's")
        self.assertNotIn("الدليل الكامل", page, "the handbook is not his")

    def test_a_team_leader_gets_his_own_and_not_the_handbook(self):
        # The handbook is the deduction ladder and the approval map.
        self._sign_in('gh.guide.branch@example.com',
                      'base.group_user,ar_hr.group_team_leader')

        page = self.url_open(MINE).text

        self.assertIn("صلاحياتك", page)
        self.assertNotIn("الدليل الكامل", page)

    def test_hr_and_management_reach_the_handbook_from_their_own_page(self):
        # The mark lands them on their page like everybody else, so the handbook needs a way in
        # from there or it has none at all.
        for login, groups in (
            ('gh.guide.card.hr@example.com', 'base.group_user,hr.group_hr_user'),
            ('gh.guide.card.gm@example.com', 'base.group_user,ar_hr.group_ceo'),
            ('gh.guide.card.ops@example.com', 'base.group_user,ar_hr.group_operations_manager'),
            ('gh.guide.card.senior@example.com',
             'base.group_user,ar_hr.group_executive_viewer'),
        ):
            self._sign_in(login, groups)
            page = self.url_open(MINE).text
            with self.subTest(login=login):
                self.assertIn("الدليل الكامل", page)
                self.assertIn('href="/retail/guide"', page)
                self.assertIn("صلاحياتك", page, "his own permissions come first")

    # ------------------------------------------------------------------ the handbook itself

    def test_the_administrator_the_i_sends_there_finds_it(self):
        # A technical administrator with no HR or management group: the «i» opens the handbook for
        # them, so the page must not answer them 404.
        response = self._open_as('gh.guide.admin@example.com', 'base.group_user,base.group_system')
        self.assertEqual(response.status_code, 200)

    def test_an_employee_with_no_role_does_not_find_it(self):
        # Not 403: the address must not confirm it exists to somebody guessing.
        response = self._open_as('gh.guide.plain@example.com', 'base.group_user')
        self.assertEqual(response.status_code, 404)

    def test_a_branch_manager_does_not_find_it(self):
        response = self._open_as('gh.guide.bm@example.com',
                                 'base.group_user,ar_hr.group_team_leader')
        self.assertEqual(response.status_code, 404)

    def test_a_portal_user_has_nothing_here(self):
        response = self._open_as('gh.guide.portal@example.com', 'base.group_portal')
        self.assertEqual(response.status_code, 404)

    def test_hr_reads_the_handbook(self):
        response = self._open_as('gh.guide.hr@example.com',
                                 'base.group_user,hr.group_hr_user')
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn("أهلًا بفريق الموارد البشرية", html)
        self.assertIn("لائحة التأخير والغياب", html)
        self.assertIn("من يوافق على ماذا", html)
        self.assertIn('noindex', html)
        self.assertEqual(response.headers.get('X-Robots-Tag'), 'noindex, nofollow')

    def test_every_management_role_reads_it(self):
        for login, group in (
            ('gh.guide.gm@example.com', 'ar_hr.group_ceo'),
            ('gh.guide.ops@example.com', 'ar_hr.group_operations_manager'),
            ('gh.guide.senior@example.com', 'ar_hr.group_executive_viewer'),
        ):
            response = self._open_as(login, 'base.group_user,' + group)
            self.assertEqual(response.status_code, 200, group)

    def test_the_page_carries_its_own_stylesheet_and_script(self):
        # Both are served as module statics; a typo in either path is a page with no styling and
        # no search box, and nothing else would report it.
        self._open_as('gh.guide.assets@example.com', 'base.group_user,hr.group_hr_user')
        for path in ('/retail_guide/static/src/guide/guide.css',
                     '/retail_guide/static/src/guide/guide.js'):
            self.assertEqual(self.url_open(path).status_code, 200, path)

    def test_it_follows_the_dark_switch(self):
        self._open_as('gh.guide.dark@example.com', 'base.group_user,hr.group_hr_user')
        self.opener.cookies['color_scheme'] = 'dark'
        self.assertIn('data-theme="dark"', self.url_open(URL).text)
        self.opener.cookies['color_scheme'] = 'light'
        self.assertNotIn('data-theme', self.url_open(URL).text)

    # ------------------------------------------------------------------ the mark in the bar

    def _systray(self, name):
        return self.url_open('/retail_guide/static/src/systray/guide_systray.%s' % name).text

    def test_one_i_in_the_bar_and_it_is_in_the_bundle(self):
        """Two
        marks side by side, an exclamation mark and an «i», became one «i»."""
        # The dark switch taught this one: a mark that never reaches the browser reads as "it was
        # never built", and nothing but the compiled bundle says whether it shipped.
        paths = [path.lstrip('/') for path, *_rest in
                 self.env['ir.asset']._get_asset_paths('web.assets_backend', {})]
        for name in ('js', 'xml', 'scss'):
            self.assertIn('retail_guide/static/src/systray/guide_systray.%s' % name, paths)

        template = self._systray('xml')
        script = self._systray('js')
        self.assertEqual(template.count('t-name='), 1, "one mark, not two")
        self.assertEqual(script.count('.category("systray")'), 1)
        self.assertNotIn('fa-exclamation', template)
        self.assertIn('o_retail_guide_disc', template, "the ring the owner asked for (2026-11-02)")
        self.assertIn("طريقة الاستخدام", template)
        # Everybody's: the same disc in both branches, so nobody is left without the mark, and no
        # group gate in the template that could hide it from somebody.
        self.assertEqual(template.count('o_retail_guide_disc'), 2)
        self.assertNotIn('has_group', template)
        self.assertNotIn('groups=', template)

    def test_the_i_opens_the_handbook_or_the_persons_card(self):
        # The handbook for the administrator and HR, a card with his name, title and permissions for
        # everybody else. Which one is decided on the server and sent with the page
        # (test_handbook_mark.py); the card's content comes from the server too (retail_dashboard's
        # test_profile_card.py): the icon holds no list of its own.
        script = self._systray('js')
        template = self._systray('xml')
        self.assertIn('session.retail_i_opens_handbook', script)
        self.assertIn('"retail_profile_card"', script)
        self.assertIn('href="/retail/guide"', template)
        self.assertIn('state.card.page_url', template)
        self.assertIn('state.card.permissions', template)

    def test_the_handbook_links_its_readers_to_their_own_page(self):
        # The second mark that used to open it is gone, so the handbook is their way there.
        html = self._open_as('gh.guide.mine@example.com', 'base.group_user,hr.group_hr_user').text
        self.assertIn('href="/welcome/me"', html)

    # ------------------------------------------------------------------ the look

    def test_every_figure_in_latin_digits(self):
        """not «٢٠٢٦». latin_digits.js does not reach a page served
        outside the web client, so the template itself has to carry them."""
        html = self._open_as('gh.guide.digits@example.com', 'base.group_user,hr.group_hr_user').text
        arabic = [ch for ch in html if '٠' <= ch <= '٩' or ch in '٫٬٪']
        self.assertFalse(arabic, "Arabic-Indic digits on the page: %s" % ''.join(arabic[:20]))

    def test_the_page_wears_the_systems_tokens(self):
        """The page cannot load rc_ui.scss, so it repeats its tokens; this keeps the copy honest."""
        import re
        from odoo.tools import file_open
        with file_open('ar_hr/static/src/ui/rc_ui.scss') as handle:
            system = handle.read()
        with file_open('retail_guide/static/src/guide/guide.css') as handle:
            page = handle.read()

        def token(text, name):
            found = re.search(r'%s\s*:\s*([^;]+);' % re.escape(name), text)
            return found and re.sub(r'\s+', '', found.group(1))

        for name in ('--rc-plum', '--rc-radius', '--rc-radius-lg', '--rc-shadow', '--rc-lead'):
            with self.subTest(token=name):
                self.assertTrue(token(system, name), name)
                self.assertEqual(token(page, name), token(system, name))
        self.assertIn('font-family:var(--rc-kufi)', page.replace(' ', ''))
        self.assertNotIn('#2f7d4f', page, "the handbook's own green is gone")

    # ------------------------------------------------------------------ the content

    def test_the_handbook_carries_the_arithmetic(self):
        """The reason it was rewritten: every rule with its formula and a worked example, and the
        rules that changed after the first version."""
        html = self._open_as('gh.guide.calc@example.com', 'base.group_user,hr.group_hr_user').text
        for words in ("أجر اليوم = الراتب ÷ 30",
                      "سعر الساعة = الراتب ÷ 30 ÷ ساعات اليوم",
                      "يوم الراحة الذي عُمل فيه",
                      "دون أن يطلبها فرع",
                      "يأخذ مدير الفرع مكانه آليًا",
                      "العمل من الحاسوب فقط",
                      "الإجازات الرسمية ورصيدها",
                      "نقل أو تغطية فرع آخر",
                      "كشف الرواتب (Excel)"):
            self.assertIn(words, html, words)
        self.assertNotIn("Install app", html, "HR is shown no way to install the phone app")
        # Nor told about one at all, even to bar it.
        self.assertNotIn("تطبيق الموبايل", html)

    def test_the_handbook_states_the_overtime_hour_the_code_pays(self):
        """The handbook said an hour and a half the day the code went to hour for hour
, and nothing failed: a page of prose agrees with whatever it is told. This
        ties the two together, so changing the multiplier again fails here until the page
        follows."""
        Attendance = self.env['hr.attendance']
        if not hasattr(Attendance, '_retail_overtime_multiplier'):
            self.skipTest("ar_attendance is not installed alongside the handbook")
        multiplier = Attendance._retail_overtime_multiplier()
        html = self._open_as('gh.guide.rate@example.com', 'base.group_user,hr.group_hr_user').text
        if multiplier == 1.0:
            self.assertIn("ساعة بساعة", html)
            self.assertNotIn("× 1.5", html)
        else:
            self.fail("The overtime multiplier is now %s: update the handbook's overtime section "
                      "and this test together." % multiplier)

    def test_the_handbook_covers_what_changed_on_2026_10_13(self):
        """The second round of the twelve-reviewer review, told to HR."""
        html = self._open_as('gh.guide.round2@example.com', 'base.group_user,hr.group_hr_user').text
        # The yearly count of scattered absences was a task of its own from this round until the
        # owner took it off; the round of /19 checks it is gone.
        for words in ("أبلغه عبر واتساب", "المرضية والوضع عندكم أنتم",
                      "أرسله للمدير العام لقفله"):
            with self.subTest(words=words):
                self.assertIn(words, html)

    def test_the_handbook_covers_what_changed_on_2026_10_12(self):
        """every change of the round is told on this page."""
        html = self._open_as('gh.guide.round@example.com', 'base.group_user,hr.group_hr_user').text
        for words in ("تاريخ الميلاد والنوع من الرقم القومي",
                      "تذكير قبل نهاية العقد",
                      "رقم مجهول على الجهاز: من صاحبه؟",
                      "غالبًا الجهاز",
                      "الورديات: أنتم من يختار",
                      "ساعة جهاز البصمة",
                      "تعديل الرصيد: رصيد افتتاحي أو تصحيح",
                      "الصرف النقدي: الاثنان في مكان واحد",
                      "صار كشف الرواتب داخل إيصالات الرواتب",
                      "الشهر خطوة بخطوة",
                      "حضور البصمة ← الحضور والخصومات ← قفل الشهر",
                      "صندوق المدير العام",
                      "الغياب عندكم أنتم من أوله إلى آخره",
                      "ساعات العمل: الإدارة 48 والفروع 54",
                      "شريط أخضر فوق كل صفحة",
                      "رابط الموقع",
                      "يصل الساعة 12 ظهرًا"):
            self.assertIn(words, html, words)

    def test_the_handbook_is_level_with_the_system_of_2026_10_15(self):
        """-- the screens redesigned and the
        rules changed since the last round, each with the words that say it."""
        html = self._open_as('gh.guide.round3@example.com', 'base.group_user,hr.group_hr_user').text
        for words in ("لوحة الموظفين: بطاقة لكل موظف",
                      "جدول الأسبوع في نظرة",
                      "الشهر في نظرة",
                      "رأس الدفعة",
                      "الأجور ← دفعات إيصالات الرواتب",
                      "لا ينزل الصافي أبدًا تحت الصفر",
                      "في انتظار الجهاز",
                      "يسجّل المغادرة في ملف الموظف بنفسه",
                      "جزاءات الشهر الأخير",
                      "شاشة الوظائف: 5 أرقام أعلاها",
                      "موافق، انشرها",
                      "«تابع طلبك»: بالرقم القومي فقط",
                      "تطبيق «التقارير»: مفتوح لكم بالكامل",
                      "PDF أو Excel أو Word",
                      "يقرأ الرواتب أيضًا"):
            with self.subTest(words=words):
                self.assertIn(words, html)
        # What the system no longer does, so the page must not say it.
        for stale in ("برقم الطلب ورقم موبايله", "4 أرقام أعلاها", "الأجور ← كشوف الرواتب"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, html)

    def test_the_handbook_covers_what_changed_on_2026_10_18_and_19(self):
        """The owner's review of and the night of the 19th, each change told to HR with
        the words that say it, and what the system stopped doing taken off the page."""
        html = self._open_as('gh.guide.round4@example.com', 'base.group_user,hr.group_hr_user').text
        for words in ("ما تغيّر في 18 و19 أكتوبر",
                      # today's attendance and the silent terminal
                      "خمسة أرقام", "ليس «لم يصل بعد» ولا غائبًا حتى يرسل الجهاز",
                      # My Tasks
                      "«مهامي» مرة واحدة في الشريط", "هذه مهمة الغياب الوحيدة في «مهامي»",
                      # departures and the absconders
                      "أضف المنقطعين (بدون بصمة من 7 أيام)",
                      "يُسأل عن السبب عند الضغط على «سجّل المغادرة»",
                      # contract start and senior management
                      "أول عقد بلا تاريخ بداية يبدأ من تاريخ التعيين",
                      "المالك، وهشام نبيل، وهاني فؤاد، ووائل منير",
                      # transfers
                      "تعرض الشاشة الفروع والإدارة فقط", "يعمل في أكثر من فرع", "«سجّل نقل»",
                      # shifts
                      "إدخال الورديات بسحب الأسماء", "احفظ الفرع كله",
                      # the end-of-service settlement
                      "تُرقَّم فور إنشائها", "تسألكم عن سبب المغادرة",
                      "اكتبوها في التسوية نفسها",
                      # month close, overtime, unused leave, applications
                      "افتح شهر فرع", "كل رقم يفتح سجلاته",
                      "إلغاء الخصم (أتمّ الوردية كاملة)", "مدة التواجد",
                      "«الإعفاء من الخصم» المعتاد", "يسري من لحظته",
                      "«السبب» للأجر الإضافي",
                      "رصيد الإجازة السنوية غير المستخدم",
                      "طلبات توظيف للمراجعة",
                      # interviews
                      "أيام المقابلات تُعلَّم يومًا يومًا", "ساعات المقابلة على نظام 12 ساعة",
                      # payroll by branch
                      "الدفعة لكل فرع", "افتح قفل الشهر",
                      "قسيمة واحدة فيها مشكلة لا توقف الشهر"):
            with self.subTest(words=words):
                self.assertIn(words, html)
        for stale in ("أكثر من 20 يومًا متفرقًا في السنة",
                      "التعديل من زرار «توزيع الورديات»",
                      "الورديات ← توزيع الورديات",
                      "واعملوا سجل للفترة",
                      # The full-shift waiver is HR's deduction waiver, live at once, and the
                      # General Manager can refuse it; it never waited for him.
                      "على مواعيد الوردية نفسها بسبب مكتوب",
                      "حضور اليوم</b> في أربعة أرقام",
                      "<b>للأدمن فقط</b> — لا الموارد البشرية ولا المدير العام"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, html)

    def test_the_handbook_says_nothing_of_smart_sales(self):
        """HR's handbook is HR's: the sales screens, their figures and Zaki are not on it."""
        html = self._open_as('gh.guide.nosales@example.com', 'base.group_user,hr.group_hr_user').text
        for words in ("المبيعات الذكية", "Smart Sales", "True5", "زكي", "25 صفحة في 6 قوائم", "التسويق"):
            with self.subTest(words=words):
                self.assertNotIn(words, html)
