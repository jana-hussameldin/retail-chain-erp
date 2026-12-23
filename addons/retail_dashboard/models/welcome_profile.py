"""Who somebody is in the system, in one place: his role, his permissions, his apps.

Read by the welcome page (controllers/welcome.py) and by the card the «i» in the top bar opens
(retail_guide), so the two never tell one person two different things.

The sentences are Arabic, not translatable strings: both places that show them exist in Arabic
only, so there is nothing for a second language to point at.
"""
from odoo import api, models

# Names some user records already carry in front; the page adds «مستر» itself.
HONORIFICS = ('مستر ', 'Mr. ', 'Mr ')

# The first one a person holds decides his role. Senior management is decided apart (watch-only is
# a group plus the absence of every operational role); after it, the role an approval waits on
# most comes first, because a GM who is also in HR acts as the GM.
ROLE_GROUPS = (
    ('gm', 'ar_hr.group_ceo'),
    ('operations', 'ar_hr.group_operations_manager'),
    ('hr', 'hr.group_hr_user'),
)

ROLE_LABELS = {
    'owner': "صاحب الشركة",
    'senior': "الإدارة العليا",
    'gm': "المدير العام",
    'operations': "مدير التشغيل",
    'hr': "الموارد البشرية",
    'staff': "موظف",
}

# (mark, what he can do, what that means, whether it is something he can do).
PERMISSIONS = {
    'owner': (
        ('✓', 'ترى كل الفروع وكل رقم في الشركة.',
         'كل فرع بموظفيه وحضوره ومصاريفه ورواتبه، دون انتظار أن يرسلها إليك أحد.', True),
        ('✓', 'يمكنك تذكير أي فرع متأخر بضغطة زر.',
         'يصل التذكير إلى الموارد البشرية فورًا في صورة إشعار.', True),
        ('✓', 'تراسل أي شخص وتكلّفه بمهمة.',
         'من المحادثات أو من المهام، وتتابع المهمة حتى تنتهي.', True),
        ('✓', 'تحية صباح فقط.',
         'رسالة واحدة في الساعة 9:30 صباحًا، ولا إشعارات كثيرة بعدها.', True),
        ('–', 'ليست لديك «مهامي»: لا شيء ينتظر موافقتك.',
         'تمر الموافقات على المدير العام والمديرين، وأنت ترى النتيجة.', False),
        ('–', 'الحساب للاطّلاع، لا للتعديل.',
         'لا يمكن أن يتغيّر شيء بالخطأ من حسابك.', False),
    ),
    'senior': (
        ('✓', 'ترى كل الفروع وكل التفاصيل.',
         'كل فرع بموظفيه وحضوره وأرقامه، دون انتظار أن يرسلها إليك أحد.', True),
        ('✓', 'يمكنك تذكير أي فرع متأخر بضغطة زر.',
         'يصل التذكير إلى الموارد البشرية فورًا في صورة إشعار.', True),
        ('✓', 'تراسل الكل وتوزع المهام.',
         'من المحادثات أو من المهام، وتتابع المهمة حتى تنتهي.', True),
        ('✓', 'يصلك تقرير الصباح، وصورة سريعة للمتجر كل ساعة.',
         'إشعار على الهاتف من التطبيق المثبّت — دون أن تفتح أي شيء.', True),
        ('–', 'ليست لديك «مهامي»: لا شيء ينتظر موافقتك.',
         'تمر الموافقات على المديرين والموارد البشرية، وأنت ترى النتيجة.', False),
        ('–', 'لا تُدخل بيانات الموارد البشرية ولا التشغيل.',
         'الحساب للمتابعة، فلا يمكن أن يتغيّر شيء بالخطأ من حسابك.', False),
    ),
    'gm': (
        ('✓', '«مهامي» فيها كل اعتماد ينتظرك.',
         'كل طلب يحتاج توقيعك يظهر هناك بعدده، ويصلك إشعار به.', True),
        ('🧾', 'اعتماد قسائم الرواتب قبل الصرف.',
         'لا تُصرف القسيمة إلا بعد موافقتك.', True),
        ('📝', 'تغيير الرواتب والجزاءات الكبيرة.',
         'أي زيادة أو تخفيض في راتب، وأي جزاء كبير، يمر عليك أولًا.', True),
        ('🏖️', "بدل الإجازات وتسويات نهاية الخدمة.",
         'يُحسب المبلغ تلقائيًا، وأنت من يعتمده.', True),
        ('💳', "توقيع المدير العام على المصاريف.",
         'بعد اعتماد المالية، ينتظر المصروف توقيعك.', True),
        ('🏬', 'طلبات مديري الفروع أنفسهم.',
         'إذن مدير الفرع أو إجازته يصل إليك أنت.', True),
        ('📊', 'ترى كل الفروع وكل الأرقام.',
         'لوحة المتابعة وتحليل البيانات للسوبر ماركت كله.', True),
    ),
    'operations': (
        ('⏱️', 'القرار النهائي للأجر الإضافي.',
         'الساعات الزائدة من البصمة، وأنت من يعتمد أو يرفض.', True),
        ('🗓️', 'تعديل جدول أسبوع مُقفل.',
         'بعد قفل الجدول، يمر أي تعديل فيه عليك وحدك.', True),
        ('⏰', "الفروع المتأخرة في الجدول.",
         'ترى من لم يسلّم جدول الأسبوع، وتذكّره بضغطة زر.', True),
        ('📡', 'أجهزة البصمة المتوقفة.',
         'يظهر لك الجهاز الذي توقف عن إرسال البصمات، بفرعه وآخر مرة أرسل فيها.', True),
        ('–', 'لا تُدخل بيانات الموظفين ولا الرواتب.',
         'دورك في الوقت والجداول، والرواتب من اختصاص الموارد البشرية والمدير العام.', False),
    ),
    'hr': (
        ('🕘', "الحضور والبصمات المنسية والغياب.",
         'تراجع اليوم الذي تنقصه بصمة، وتحدد نوع الغياب وتعتمده.', True),
        ('💵', "الخصومات والسلف.",
         'تسجّل الخصم أو السلفة، فيُحتسب على راتب الشهر.', True),
        ('🏖️', "الإجازات والأذونات.",
         'تصلك طلبات موظفي الفروع لتوافق عليها أو ترفضها.', True),
        ('🧑‍💼', "التوظيف.",
         "طلبات الفروع، والمتقدمين، وتقييم فترة الاختبار.", True),
        ('🧾', 'تشغيل الرواتب.',
         'تجهّز دفعة الرواتب، ثم تذهب إلى المدير العام ليعتمدها.', True),
        ('📄', "التقرير الشهري للحضور.",
         "تقرير الشهر لكل فرع، جاهز للطباعة.", True),
        ('📥', 'الطلبات الموجّهة إلى الموارد البشرية.',
         'تظهر في «مهامي» ويصلك إشعار بها.', True),
    ),
    'staff': (
        ('✓', 'في «مهامي» كل ما ينتظرك.',
         'كل طلب أو موافقة تنتظرك تظهر هناك، ويصلك إشعار بها.', True),
        ('✋', 'تطلب إذنًا أو مأمورية.',
         'من «أذوناتي ومأمورياتي»، وتتابع الطلب حتى يُعتمد.', True),
        ('🏖️', "تطلب إجازة.",
         'من «الإجازات» (Time Off): تختار النوع والأيام، ويذهب الطلب إلى مديرك.', True),
        ('📲', 'إشعار بالرد فورًا.',
         'فور اعتماد طلبك أو رفضه، يصلك ذلك على الهاتف.', True),
        ('–', 'لا توافق على طلبات أحد.',
         "الموافقات عند مديرك والموارد البشرية.", False),
    ),
}

SMART_SALES_MENU = 'retail_smart_sales.menu_smart_sales_root'
SMART_SALES_URL = '/odoo/action-retail_smart_sales.action_smart_sales_owner'


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _retail_welcome_role(self):
        """'owner', 'senior', 'gm', 'operations', 'hr' or 'staff'."""
        self.ensure_one()
        # The owner by his account, not by a group: he holds the GM's group for reading, and his
        # page is his company's, not a list of approvals.
        if self.login in self.OWNER_LOGINS:
            return 'owner'
        if self.env['retail.task.board'].sudo()._retail_is_watch_only(self):
            return 'senior'
        for role, xmlid in ROLE_GROUPS:
            if self.has_group(xmlid):
                return role
        return 'staff'

    def _retail_welcome_identity(self):
        """(name, job title) as the page and the card show them: the employee's name without a
        stored honorific, falling back on the account's."""
        self.ensure_one()
        # employee_id resolves against the ACTIVE company of whoever is reading, not the company of
        # the account being read -- and the welcome page's token route runs as the public user,
        # whose company is the group's. Every employee filed under الإدارة or a branch then read as
        # absent and the title went missing; only the active company counts, so it is set to the
        # account's own.
        employee = self.with_company(self.company_id).employee_id
        name = employee.name or self.name
        for honorific in HONORIFICS:
            if name.startswith(honorific):
                name = name[len(honorific):].strip()
        return name, employee.job_title or employee.job_id.name or ''

    def _retail_opens_smart_sales(self):
        """Whether smart sales is one of his apps. Asked of the app's own menu,
        by its groups, so nothing offers an app the menu hides -- marketing included -- and nothing
        here depends on the app being installed."""
        self.ensure_one()
        menu = self.env.ref(SMART_SALES_MENU, raise_if_not_found=False)
        return bool(menu) and not self.share and bool(menu.sudo().group_ids & self.all_group_ids)

    @api.model
    def retail_profile_card(self):
        """The card the «i» opens: the signed-in person only, never anybody else."""
        user = self.env.user
        if user.share:
            return {}
        role = user._retail_welcome_role()
        name, title = user._retail_welcome_identity()
        apps = []
        if user._retail_opens_smart_sales():
            apps.append({'name': "المبيعات الذكية", 'icon': '🛒', 'url': SMART_SALES_URL})
        return {
            'name': name,
            # One letter: two Arabic initials join into a word of their own.
            'initials': name[:1],
            'title': title,
            'role': ROLE_LABELS[role],
            'permissions': [{'mark': mark, 'line': line, 'allowed': allowed}
                            for mark, line, _detail, allowed in PERMISSIONS[role]],
            'apps': apps,
            'page_url': '/welcome/me',
        }
