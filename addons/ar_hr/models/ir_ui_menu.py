from odoo import api, models

# (xmlid, old name, new name). The old name is kept precisely so the correction can be skipped for
# a menu HR has already renamed themselves from the interface -- the same reasoning
# SEEDED_BRANCH_CORRECTIONS in hr_department.py uses for the branch names and addresses.
MENU_RENAME_CORRECTIONS = [
    ('hr.hr_menu_hr_reports', "Reporting", "Skills"),
    # Learning's entries joined it, so the one label names both.
    ('hr.hr_menu_hr_reports', "Skills", "Skills and Training"),
    # The one English label left on the Arabic screens.
    ('hr_recruitment.menu_hr_recruitment_utm', "UTMs", "Applicant Sources"),
]
# The Arabic of a renamed core menu. Odoo's own translation is stored on the record, so renaming
# the English left the Arabic screen saying "إعداد التقارير" over a dropdown of skills. No .po
# of ours carries a core menu's name. (xmlid, the Arabic names it may still carry, the new one.)
MENU_RENAME_ARABIC = [
    ('hr.hr_menu_hr_reports', ("إعداد التقارير", "المهارات"), "المهارات والتدريب"),
    ('hr_recruitment.menu_hr_recruitment_utm', ("UTMs",), "مصادر المتقدمين"),
]
LEARNING_MENU = 'hr_skills.hr_skill_learning_menu'
REPORTING_MENU = 'hr.hr_menu_hr_reports'


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _retail_apply_menu_renames(self):
        """Reach a menu already-installed databases seeded with the old name.

        The <record> in retail_menu_renames.xml carries the new name for a fresh install, but
        it sits in a noupdate block, so an upgrade never revisits it. Guarded on the name still
        being exactly what it was seeded with, so a menu HR has since renamed themselves is left
        alone.
        """
        for xmlid, old, new in MENU_RENAME_CORRECTIONS:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu and menu.name == old:
                menu.name = new
        arabic = self.env['res.lang'].search([('code', '=like', 'ar%')]).mapped('code')
        for xmlid, seeded, new in MENU_RENAME_ARABIC:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if not menu:
                continue
            english = menu.with_context(lang='en_US').name
            for code in arabic:
                # Untranslated, the Arabic reads the English; anything else is somebody's choice.
                if menu.with_context(lang=code).name in seeded + (english,):
                    menu.update_field_translations('name', {code: new})

    @api.model
    def _retail_fill_missing_arabic(self):
        """Odoo's own Arabic for every installed module, where a record has none.

        A deploy upgrades our modules only, so a term Odoo's .po carries but the database never
        received stays English until somebody presses "Update" on the language. A menu name may
        also hold the English itself under the Arabic key: that one is taken out first, so it is
        refilled from the .po. Nothing that reads differently from the English is touched -- a name
        HR chose, or one of ours.
        """
        arabic = self.env['res.lang'].search([('code', '=like', 'ar%')]).mapped('code')
        if not arabic:
            return
        self.env.flush_all()
        for code in arabic:
            self.env.cr.execute(
                "UPDATE ir_ui_menu SET name = name - %s WHERE name->>%s = name->>'en_US'",
                (code, code))
        modules = self.env['ir.module.module'].search([('state', '=', 'installed')])
        modules._load_module_terms(modules.mapped('name'), arabic, overwrite=False)

    @api.model
    def _retail_fold_learning_into_reporting(self):
        """Learning's entries under the skills dropdown, and Learning archived.

        Every upgrade, because hr_skills' own upgrade puts its entries back under Learning; an
        entry HR moved anywhere else is left where it is."""
        learning = self.env.ref(LEARNING_MENU, raise_if_not_found=False)
        reporting = self.env.ref(REPORTING_MENU, raise_if_not_found=False)
        if not (learning and reporting):
            return
        learning.with_context(active_test=False).child_id.write({'parent_id': reporting.id})
        if learning.active:
            learning.active = False
        # And the dropdown itself off the bar, for the administrator too: no skills or training are
        # recorded here.
        if reporting.active:
            reporting.active = False


# Applications only the administrator works in: Apps installs modules and Website is the site
# builder, and both stood in every internal user's drawer. The job pages are reached from
# Recruitment, and nobody's rights change -- only the drawer is shorter.
SYSTEM_ONLY_MENUS = (
    'website.menu_website_configuration',
    'base.menu_management',
    # Odoo screens nothing here uses.
    # The administrator keeps them; nothing is deleted and nobody's rights change.
    #   (Odoo's own Attendances app is archived outright, for the administrator too: see
    #   ar_attendance/views/hr_attendance_kiosk_hidden.xml.)
    #   Recruitment: the stages move by themselves (retail_applicant_stages.py) and editing them
    #   by hand breaks that; the rest is either unused or a copy of an Employees screen.
    'hr_recruitment.menu_hr_recruitment_stage',
    'hr_recruitment.menu_hr_recruitment_contract_type',
    'hr_recruitment.menu_hr_recruitment_utm_mediums',
    'hr_recruitment.menu_hr_recruitment_degree',
    'hr_recruitment.hr_applicant_category_menu',
    'hr_recruitment.menu_hr_recruitment_config_employees',
    'hr_recruitment.menu_hr_recruitment_config_activities',
    'hr_recruitment.menu_hr_job_boards',
    'hr_recruitment.report_hr_recruitment',
    #   Employees: no skills or training are recorded, the resignation and the settlement have
    #   their own screens, and contracts are not made from templates.
    'hr.hr_menu_hr_reports',
    'hr_skills.hr_skill_type_menu',
    'hr_skills.menu_human_resources_configuration_resume',
    'hr.menu_config_plan_plan',
    'hr.menu_hr_employee_contract_templates',
)


class IrUiMenuSystemOnly(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _visible_menu_ids(self, debug=False):
        visible = super()._visible_menu_ids(debug)
        if self.env.user._is_system():
            return visible
        hidden = {self.env['ir.model.data']._xmlid_to_res_id(xmlid, raise_if_not_found=False)
                  for xmlid in SYSTEM_ONLY_MENUS}
        return type(visible)(menu_id for menu_id in visible if menu_id not in hidden)
