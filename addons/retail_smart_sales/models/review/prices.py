"""Competitors' prices dropped in Odoo as files, and competitors added by hand
with a sheet of their own.

The price collector on the branch machine (market_agent/) never ran, so «our prices against
competitors» stayed empty. The owner now drops any price file he has here (core/price_file.py): the
prices are kept in this database, a price carrying one of our barcodes is compared at once, and the
rest are suggested against our items by name and size on the competitor links list, for him to
approve (review/market.py, core/market.py `suggest`).

A price is kept per competitor, product and day: the same product dropped again for the same day
replaces its price, another day adds one, and the page reads the newest.
"""
import base64
import io
import logging
import re

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.translate import LazyGettext

from ..core import price_file

_logger = logging.getLogger(__name__)

# How many of a file's bad rows the message names.
ERRORS_SHOWN = 8
TEMPLATE_NAME = 'competitor-prices-template.xlsx'


def _code(name):
    """A competitor's code from its name: what links and prices are kept under."""
    spelt = re.sub(r'\s+', '-', (name or '').strip().lower())
    return re.sub(r'[^\w\-]', '', spelt) or 'competitor'


class RetailSalesCompetitor(models.Model):
    _name = 'retail.sales.competitor'
    _description = "Smart Sales competitor"
    _order = 'name'

    name = fields.Char(required=True)
    code = fields.Char(required=True, readonly=True, index=True)
    # The branch or area its prices were seen at, said beside them on the comparison page.
    area = fields.Char(string="Branch or area")
    price_count = fields.Integer(string="Prices", compute='_compute_price_count')

    _code_unique = models.Constraint("UNIQUE (code)", "This competitor is already on the list.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault('code', _code(vals.get('name')))
        return super().create(vals_list)

    def _compute_price_count(self):
        counts = dict(self.env['retail.sales.market.price']._read_group(
            [('competitor_id', 'in', self.ids)], ['competitor_id'], ['__count']))
        for competitor in self:
            competitor.price_count = counts.get(competitor, 0)

    @api.model
    def _named(self, name):
        """The competitor of that name, made when it is new: a file names its chain the way it likes."""
        spelt = (name or '').strip()
        found = self.search([('name', '=ilike', spelt)], limit=1) or self.search([('code', '=', _code(spelt))], limit=1)
        return found or self.create({'name': spelt})


class RetailSalesMarketPrice(models.Model):
    _name = 'retail.sales.market.price'
    _description = "Smart Sales competitor price from a file"
    _order = 'observed_on desc, id desc'

    competitor_id = fields.Many2one('retail.sales.competitor', required=True, ondelete='cascade', index=True)
    product_key = fields.Char(required=True, index=True,
                              help="Its barcode, else its name and size spelling-proof: the same product next time.")
    name = fields.Char(string="Their product", required=True)
    size = fields.Char(string="Size")
    barcode = fields.Char(index=True)
    price = fields.Float(digits=(16, 2), required=True)
    regular_price = fields.Float(string="Before the discount", digits=(16, 2),
                                 help="The competitor's price before its offer, when the file gives one.")
    observed_on = fields.Date(string="Seen on", required=True)
    source = fields.Selection([('file', "File"), ('staff', "Staff check")], default='file', required=True)
    file_name = fields.Char(string="From the file")

    _day_unique = models.Constraint("UNIQUE (competitor_id, product_key, observed_on)",
                                    "This competitor's product already has a price that day.")

    @api.model
    def _newest(self):
        """{(competitor code, product key): (day, price, name, size, source, barcode, competitor name,
        price before the discount, area)}: each product's newest price. Sudo: the page reads it for
        whoever opens it."""
        self.flush_model()
        self.env['retail.sales.competitor'].flush_model()
        self.env.cr.execute("""
            SELECT DISTINCT ON (p.competitor_id, p.product_key) c.code, p.product_key, p.observed_on, p.price,
                   p.name, p.size, p.source, p.barcode, c.name, nullif(p.regular_price, 0), nullif(c.area, '')
            FROM retail_sales_market_price p JOIN retail_sales_competitor c ON c.id = p.competitor_id
            ORDER BY p.competitor_id, p.product_key, p.observed_on DESC, p.id DESC""")
        return {(c, k): (day, price, name, size, source, barcode, who, regular, area)
                for c, k, day, price, name, size, source, barcode, who, regular, area in self.env.cr.fetchall()}

    @api.model
    def _fingerprint(self):
        """What the pages' cache key carries of these prices: a file dropped is another page."""
        self.flush_model()
        self.env.cr.execute("SELECT count(*), max(id), max(write_date) FROM retail_sales_market_price")
        count, last, written = self.env.cr.fetchone()
        return [count, last, written and written.isoformat()]

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result

    # ------------------------------------------------------------------ the template

    @api.model
    def action_download_template(self):
        """The template the owner may fill: the columns in Arabic, one example row."""
        self.env['retail.smart.sales']._check_smart_sales_access()
        _ = self.env._
        import xlsxwriter
        buffer = io.BytesIO()
        book = xlsxwriter.Workbook(buffer, {'in_memory': True})
        sheet = book.add_worksheet(_("Prices"))
        sheet.right_to_left()
        head = book.add_format({'bold': True, 'bg_color': '#F1EBEF', 'font_color': '#714B67', 'border': 1})
        headers = [_("Competitor"), _("Item"), _("Size"), _("Price"), _("Before the discount"), _("Barcode"),
                   _("Date")]
        example = [_("Carrefour"), _("Crystal sunflower oil"), _("1 litre"), 84.95, 89.95, '6223000410028',
                   fields.Date.context_today(self).isoformat()]
        for col, (title, value) in enumerate(zip(headers, example)):
            sheet.write(0, col, title, head)
            sheet.write(1, col, value)
            sheet.set_column(col, col, 28 if col == 1 else 16)
        book.close()
        attachment = self.env['ir.attachment'].create({
            'name': TEMPLATE_NAME, 'datas': base64.b64encode(buffer.getvalue()), 'res_model': self._name,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {'type': 'ir.actions.act_url', 'url': f'/web/content/{attachment.id}?download=true', 'target': 'self'}

    @api.model
    def action_upload(self):
        self.env['retail.smart.sales']._check_smart_sales_access()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'retail.sales.market.import', 'view_mode': 'form',
            'target': 'new', 'name': self.env._("Drop a competitor's price file"),
        }


class RetailSalesMarketImport(models.TransientModel):
    _name = 'retail.sales.market.import'
    _description = "Smart Sales competitor price file being read"

    file = fields.Binary(string="Price file", attachment=False)
    file_name = fields.Char()
    step = fields.Selection([('drop', "Drop"), ('check', "Check")], default='drop', required=True)
    competitor_id = fields.Many2one('retail.sales.competitor', string="Competitor",
                                    help="Whose prices these are, when the file has no column that says it: type "
                                         "a new name to add a competitor.")
    area = fields.Char(string="Branch or area", help="Where the prices were seen, said beside them. Optional.")
    observed_on = fields.Date(string="Prices of the day", default=fields.Date.context_today,
                              help="The day the prices were seen, when the file has no date column.")
    header_at = fields.Integer(default=0)
    rows = fields.Integer(string="Rows", readonly=True)
    column_ids = fields.One2many('retail.sales.market.import.column', 'import_id', string="Columns")
    needs_competitor = fields.Boolean(compute='_compute_needs')
    needs_day = fields.Boolean(compute='_compute_needs')
    unsure = fields.Integer(compute='_compute_needs')

    @api.depends('column_ids.role', 'column_ids.sure')
    def _compute_needs(self):
        for wizard in self:
            roles = set(wizard.column_ids.mapped('role'))
            wizard.needs_competitor = 'competitor' not in roles
            wizard.needs_day = 'date' not in roles
            wizard.unsure = len(wizard.column_ids.filtered(lambda c: not c.sure))

    def _reason(self, why):
        """What core/price_file.py found wrong, in the reader's language."""
        return self.env._(why) if isinstance(why, LazyGettext) else str(why)

    def _rows(self):
        if not self.file:
            raise UserError(self.env._("Choose the price file first."))
        try:
            return price_file.read_rows(base64.b64decode(self.file), self.file_name)
        except price_file.FileError as error:
            raise UserError(self.env._("%(file)s cannot be read: %(why)s. Save it as xlsx, xls, csv or pdf and drop it again.",
                                       file=self.file_name or '', why=self._reason(error.args[0]))) from None

    def action_read(self):
        """Reads the file and says what each column holds: the next step asks only about the unsure ones."""
        self.ensure_one()
        self.env['retail.smart.sales']._check_smart_sales_access()
        rows = self._rows()
        at, columns = price_file.detect(rows)
        if not columns:
            raise UserError(self.env._("%(file)s holds no rows.", file=self.file_name or ''))
        vals = {'step': 'check', 'header_at': at, 'rows': max(0, len(rows) - at - 1),
                'column_ids': [Command.clear()] + [Command.create({
                    'index': c['index'], 'header': c['header'] or self.env._("Column %(n)s", n=c['index'] + 1),
                    'sample': (c['sample'] or '')[:120], 'role': c['role'], 'sure': c['sure'], 'why': c['why'],
                }) for c in columns]}
        if not self.competitor_id:
            vals['competitor_id'] = self._competitor_in_name().id
        self.write(vals)
        return self._reopen()

    def _competitor_in_name(self):
        """The competitor the file's name says, when it is one on the list."""
        named = (self.file_name or '').lower()
        return self.env['retail.sales.competitor'].search([]).filtered(
            lambda c: c.name.lower() in named or c.code in named)[:1]

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._("Drop a competitor's price file")}

    def action_download_template(self):
        return self.env['retail.sales.market.price'].action_download_template()

    def action_back(self):
        self.write({'step': 'drop', 'column_ids': [Command.clear()]})
        return self._reopen()

    def action_save(self):
        """Keeps the file's prices, then suggests the links: a barcode compares at once, a name and size
        waits on the links list."""
        _ = self.env._
        self.ensure_one()
        self.env['retail.smart.sales']._check_smart_sales_access()
        roles = {c.index: c.role for c in self.column_ids}
        if self.needs_competitor and not self.competitor_id:
            raise UserError(_("Say whose prices these are: the file has no competitor column."))
        try:
            found, errors, skipped = price_file.offers(
                self._rows(), self.header_at, roles, competitor=self.competitor_id.name, day=self.observed_on,
                today=fields.Date.context_today(self))
        except price_file.FileError:
            raise UserError(_("Say which column is the item and which is the price.")) from None
        if errors:
            lines = "\n".join(_("line %(line)s: %(why)s", line=line, why=self._reason(why))
                              for line, why in errors[:ERRORS_SHOWN])
            raise UserError(_("Nothing was saved: %(count)s rows cannot be read. Correct them in the file and drop it "
                              "again.\n%(lines)s", count=len(errors), lines=lines))
        if not found:
            raise UserError(_("The file holds no price to save."))
        if self.area and self.competitor_id:
            self.competitor_id.sudo().area = self.area
        saved = self._keep(found)
        Links = self.env['retail.sales.market.link']
        try:
            # Within a savepoint: the mirror down or still being written leaves the prices kept, the
            # links made on the next refresh.
            with self.env.cr.savepoint():
                counts = (Links._retail_sync_market_links() or {}) if self.env['retail.smart.sales']._dsn() else {}
                linked = Links._barcode_count(saved)
        except UserError as error:
            _logger.warning("retail: competitor links not refreshed after a price file: %s", error.args[0])
            counts, linked = {}, 0
        message = _("%(saved)s prices saved: %(linked)s linked to our items by barcode, %(new)s new links suggested "
                    "for you to approve.", saved=len(saved), linked=linked, new=counts.get('new', 0))
        if skipped:
            message += " " + _("%(count)s empty rows passed over.", count=skipped)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'message': message, 'sticky': True,
                       'next': {'type': 'ir.actions.act_window_close'}},
        }

    def _keep(self, found):
        """Saves the offers, one per competitor, product and day: the newest row of the file wins."""
        Price = self.env['retail.sales.market.price'].sudo()
        Competitor = self.env['retail.sales.competitor'].sudo()
        by_name, rows = {}, {}
        for offer in found:
            who = by_name.get(offer['competitor']) or Competitor._named(offer['competitor'])
            by_name[offer['competitor']] = who
            key = price_file.product_key(offer)
            rows[who.id, key, offer['day']] = {
                'competitor_id': who.id, 'product_key': key, 'name': offer['name'][:250], 'size': offer['size'],
                'barcode': offer['barcode'], 'price': float(offer['price']), 'observed_on': offer['day'],
                'regular_price': float(offer['was']) if offer.get('was') else 0.0, 'file_name': self.file_name,
            }
        existing = {(p.competitor_id.id, p.product_key, p.observed_on): p for p in Price.search([
            ('competitor_id', 'in', list({c for c, _k, _d in rows})),
            ('product_key', 'in', list({k for _c, k, _d in rows}))])}
        saved = Price.browse()
        new = []
        for key, vals in rows.items():
            if key in existing:
                existing[key].write(vals)
                saved |= existing[key]
            else:
                new.append(vals)
        saved |= Price.create(new)
        self.env.registry.clear_cache()
        return saved


class RetailSalesMarketImportColumn(models.TransientModel):
    _name = 'retail.sales.market.import.column'
    _description = "A column of a competitor price file"
    _order = 'sure, index'

    import_id = fields.Many2one('retail.sales.market.import', required=True, ondelete='cascade')
    index = fields.Integer(readonly=True)
    header = fields.Char(string="Column in the file", readonly=True)
    sample = fields.Char(string="First value", readonly=True)
    role = fields.Selection([
        ('product', "Item name"), ('price', "Price"), ('was', "Price before the discount"), ('size', "Size"),
        ('barcode', "Barcode"), ('date', "Date"),
        ('competitor', "Competitor"), ('ignore', "Leave out"),
    ], string="Read as", required=True, default='ignore')
    sure = fields.Boolean(string="Sure", readonly=True)
    why = fields.Selection([('read_from_cells', "Read from what is in it"), ('other_price', "A second price"),
                            ('twice', "Two columns look alike")], string="Check", readonly=True)

    def write(self, vals):
        # A column the owner chose for is sure.
        if 'role' in vals:
            vals = {**vals, 'sure': True, 'why': False}
        return super().write(vals)
