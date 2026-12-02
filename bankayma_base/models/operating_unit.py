# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, fields, models

from .. import fields as bankayma_base_fields


class OperatingUnit(models.Model):
    _inherit = "operating.unit"

    image_1920 = fields.Image(related="partner_id.image_1920", readonly=False)
    avatar_128 = fields.Image(related="partner_id.avatar_128")
    name = bankayma_base_fields.TranslatedComputedChar(
        related="partner_id.name", readonly=False
    )
    street = bankayma_base_fields.TranslatedComputedChar(
        related="partner_id.street", readonly=False
    )
    street2 = bankayma_base_fields.TranslatedComputedChar(
        related="partner_id.street2", readonly=False
    )
    city = bankayma_base_fields.TranslatedComputedChar(
        related="partner_id.city", readonly=False
    )
    zip = fields.Char(related="partner_id.zip", readonly=False)
    country_id = fields.Many2one(related="partner_id.country_id", readonly=False)
    phone = fields.Char(related="partner_id.phone", readonly=False)
    mobile = fields.Char(related="partner_id.mobile", readonly=False)
    email = fields.Char(related="partner_id.email", readonly=False)
    website = fields.Char(related="partner_id.website", readonly=False)
    parent_id = fields.Many2one("operating.unit")
    category_id = fields.Many2one("operating.unit.category")
    tag_ids = fields.Many2many("operating.unit.tag", string="Tags")

    @api.model_create_multi
    def create(self, vals_list):
        result = super().create(vals_list)
        group = self.env.ref("bankayma_base.group_org_manager")
        self.env["res.users"].sudo().search([("groups_id", "=", group.id)]).write(
            {
                "operating_unit_ids": [fields.Command.link(this.id) for this in result],
            }
        )
        return result
