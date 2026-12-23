"""Draft job descriptions for the positions a branch actually hires.

They exist so a staffing request or a job advert does not start from a blank page. They are drafts:
HR edits them on the job's form, and an edited description is never written over -- the seed only
fills a job whose description is still empty. Grades follow the organisation chart in
docs/reference/18-org-chart.md, which HR has not yet confirmed as final.

Jobs are matched by name after folding the spellings HR uses for one word (hamza forms, taa
marbuta, alef maqsura, extra spaces), so "امن" and "أمن" are one job.
"""
import re

from odoo import api, models
from odoo.tools import is_html_empty

FOLD = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ة': 'ه', 'ى': 'ي', 'ـ': None})


def _key(text):
    return ' '.join(re.sub('[ً-ْ]', '', (text or '').translate(FOLD)).split())


SUPERVISING_WORDS = ('مشرف', 'مدير', 'رئيس', 'supervisor', 'manager')
BRANCH_MANAGER_WORDS = ('مدير فرع', 'مدير الفرع', 'branch manager')
# Titles that name the branch manager without being him: his deputy, his assistant, his secretary. A
# title is folded before it is matched, so these are written folded too (مساعد needs nothing). Seen
# as the branch manager, an "مساعد مدير فرع" took the branch's manager seat from the real one and
# every request of the branch went to him.
NOT_BRANCH_MANAGER_WORDS = ('نائب', 'deputy', 'مساعد', 'assistant', 'سكرتير', 'سكرتاريه',
                            'secretary')


def job_level(name):
    """Who stands above a job, from its name: 'gm' for the branch manager
    himself, 'operations' for a supervisor, the night manager, a deputy or an assistant, 'staff'
    for everybody else. One answer for the second interview and for who decides a request."""
    key = _key(name).lower()
    if any(words in key for words in BRANCH_MANAGER_WORDS) \
            and not any(word in key for word in NOT_BRANCH_MANAGER_WORDS):
        return 'gm'
    if any(word in key for word in SUPERVISING_WORDS):
        return 'operations'
    return 'staff'


def _description(duties, requirements, hours, reports_to, grade):
    def items(lines):
        return ''.join('<li>%s</li>' % line for line in lines)
    return (
        '<p><b>المهام</b></p><ul>%s</ul>'
        '<p><b>الشروط</b></p><ul>%s</ul>'
        '<p><b>مواعيد العمل:</b> %s</p>'
        '<p><b>يتبع:</b> %s</p>'
        '<p><b>الدرجة:</b> %s</p>'
    ) % (items(duties), items(requirements), hours, reports_to, grade)


SHIFTS = "حسب جدول الورديات الأسبوعي للفرع، 9 ساعات في اليوم شاملة ساعة راحة"

JOB_DESCRIPTIONS = {
    'كاشير': _description(
        ["استقبال العملاء على الكاشير وتسجيل المشتريات بدقة وسرعة",
         "تحصيل المبالغ نقدًا وبالبطاقات وإعطاء الباقي والإيصال",
         'تسليم الدرج وإقفاله في آخر الوردية ومطابقته مع التقرير',
         "التعامل مع المرتجعات والاستبدال حسب سياسة الفرع",
         "الحفاظ على نظافة وترتيب منطقة الكاشير"],
        ["مؤهل متوسط على الأقل", 'إجادة الحساب والتعامل مع النقود',
         "حسن المظهر والتعامل مع العملاء", "تُفضّل خبرة سابقة في سوبر ماركت"],
        SHIFTS, "مشرف المنطقة العمومية / مدير الفرع", "G7"),
    'خلف كاشير': _description(
        ["تعبئة مشتريات العملاء في الأكياس بعناية",
         "مساعدة الكاشير في تسريع الطابور", 'توصيل المشتريات إلى سيارة العميل عند الطلب',
         "ترتيب الأكياس ومستلزمات الكاشير"],
        ["القراءة والكتابة", "النشاط وحسن التعامل"],
        SHIFTS, "الكاشير / مشرف المنطقة العمومية", "G8"),
    'خدمه عملاء': _description(
        ["استقبال استفسارات وشكاوى العملاء وحلها أو تصعيدها",
         "متابعة طلبات التوصيل والمرتجعات", "مساعدة العملاء في الوصول للأصناف"],
        ["مؤهل متوسط على الأقل", "مهارات تواصل ممتازة وهدوء في التعامل"],
        SHIFTS, "مشرف المنطقة العمومية", "G9"),
    'منسق ممرات': _description(
        ["رص البضاعة على الأرفف وتنظيم الممرات حسب التخطيط",
         "متابعة الأصناف الناقصة وطلبها من المخزن",
         "مراجعة تواريخ الصلاحية وسحب المنتهي",
         "تركيب أسعار الأرفف والعروض", "الحفاظ على نظافة الممر"],
        ["القراءة والكتابة", "النشاط والقدرة على المجهود البدني"],
        SHIFTS, "مشرف الممرات", "G7"),
    'بقال': _description(
        ["البيع في قسم البقالة والوزن والتعبئة",
         "استلام أصناف البقالة ورصها", "مراجعة الصلاحية والتخزين السليم",
         "نظافة القسم والموازين"],
        ["القراءة والكتابة", "خبرة في البقالة مفضّلة"],
        SHIFTS, "مشرف الفريشات", "G7"),
    'جزار': _description(
        ["تقطيع وتجهيز اللحوم حسب طلبات العملاء",
         "استلام اللحوم ومراجعة جودتها ودرجة حرارتها",
         "الالتزام بقواعد النظافة وسلامة الغذاء",
         "عرض اللحوم في الثلاجات وتسعيرها"],
        ["خبرة في الجزارة", "شهادة صحية سارية"],
        SHIFTS, "مشرف الفريشات", "G7"),
    'عطاره': _description(
        ["البيع في قسم العطارة والوزن والتعبئة", "رص الأصناف ومراجعة الصلاحية",
         "نظافة القسم والموازين"],
        ["القراءة والكتابة", "معرفة بأصناف العطارة مفضّلة"],
        SHIFTS, "مشرف الفريشات", "G7"),
    'استلامات': _description(
        ["استلام البضاعة من الموردين ومطابقتها مع أمر الشراء والفاتورة",
         "فحص الجودة والصلاحية والكميات قبل الاستلام",
         "تسجيل الوارد على النظام وتسليمه للمخزن أو الأقسام",
         "إثبات أي عجز أو تالف في محضر"],
        ["مؤهل متوسط على الأقل", "الدقة والأمانة", "خبرة في الاستلام مفضّلة"],
        SHIFTS, "مدير الفرع", "G6"),
    'امن': _description(
        ["تأمين مداخل ومخارج الفرع ومراقبة الكاميرات",
         'التفتيش عند الخروج إذا لزم', "متابعة دخول وخروج البضاعة والموردين",
         "التبليغ عن أي حادث أو اشتباه فورًا"],
        ["اللياقة البدنية", "حسن السير والسلوك", "تُفضّل خبرة في الأمن"],
        SHIFTS, "الإدارية / مدير الفرع", "G7"),
    'عامل خدمات': _description(
        ["نظافة الفرع والممرات ودورات المياه", "مساعدة الأقسام في نقل البضاعة",
         "التخلص من الكراتين والمخلفات"],
        ["النشاط والالتزام بالمواعيد"],
        SHIFTS, "الإدارية", "G8"),
    'محاسب فرع': _description(
        ["تسجيل الخصومات والسلف والعجز لموظفي الفرع على النظام",
         'مراجعة إقفال الخزنة وأجهزة الكاشير يوميًا', "متابعة المصروفات النثرية للفرع",
         "إعداد تقارير الفرع المالية لإدارة الحسابات"],
        ["بكالوريوس تجارة", "خبرة سنة على الأقل", "إجادة الحاسب"],
        "8 ساعات في اليوم حسب جدول الفرع", "مدير الفرع / رئيس قسم الحسابات", "G6"),
    'مشرف صاله': _description(
        ["الإشراف على العاملين في الصالة وتوزيع المهام",
         "متابعة ترتيب الممرات والعروض ونظافة الصالة",
         "حل مشاكل العملاء في الصالة", "متابعة الحضور والانصراف للوردية"],
        ["مؤهل متوسط على الأقل", "خبرة إشرافية في سوبر ماركت"],
        SHIFTS, "مدير الفرع", "G6"),
    'مدير ليلي': _description(
        ["إدارة الفرع في الوردية الليلية بكل أقسامها",
         "متابعة أجهزة الكاشير والإقفال الليلي للخزنة",
         "متابعة الاستلامات الليلية وأمن الفرع",
         "تسليم الوردية للمدير بتقرير مكتوب"],
        ["مؤهل عالٍ", "خبرة إشرافية في سوبر ماركت"],
        "الوردية الليلية حسب جدول الفرع", "مدير الفرع", "G6"),
    'مدير فرع': _description(
        ["إدارة الفرع بالكامل: المبيعات والعاملين والمخزون",
         "إدخال جدول الورديات الأسبوعي في موعده ومتابعة الحضور",
         'اقتراح الأجر الإضافي وتصنيف الغياب لموظفي الفرع',
         "متابعة الأداء والمخالفات والتقارير اليومية",
         "التواصل مع إدارة التشغيل والمركز الرئيسي"],
        ["مؤهل عالٍ", "خبرة لا تقل عن 3 سنوات في إدارة سوبر ماركت",
         "مهارات قيادة وحل مشكلات"],
        "حسب احتياج الفرع", "مدير التشغيل", "G5"),
}


class HrJob(models.Model):
    _inherit = 'hr.job'

    @api.model
    def _retail_seed_job_descriptions(self):
        """Give each known job its draft description, only where the description is still empty."""
        wanted = {_key(name): html for name, html in JOB_DESCRIPTIONS.items()}
        filled = 0
        for job in self.sudo().with_context(active_test=False).search([]):
            html = wanted.get(_key(job.name))
            if html and is_html_empty(job.description):
                job.description = html
                filled += 1
        return filled
