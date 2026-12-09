# Copyright 2023 Hunki Enterprises BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AccountAnalyticAccount(models.Model):
    _inherit = "account.analytic.account"

    balance = fields.Monetary(
        groups="account.group_account_readonly,bankayma_base.group_user,"
        "bankayma_base.group_org_manager"
    )
    credit = fields.Monetary(
        groups="account.group_account_readonly,bankayma_base.group_user,"
        "bankayma_base.group_org_manager"
    )
    debit = fields.Monetary(
        groups="account.group_account_readonly,bankayma_base.group_user,"
        "bankayma_base.group_org_manager"
    )
    operating_unit_ids = fields.Many2many(
        default=lambda self: self._default_operating_unit_ids()
    )
    plan_id = fields.Many2one(default=lambda self: self._default_plan_id())

    def _default_operating_unit_ids(self):
        default_ou = self.env.user._get_default_operating_unit()
        return default_ou or self.env["operating.unit"].browse([])

    def _default_plan_id(self):
        return self.env["account.analytic.plan"].search([], limit=1)

    def read(self, fields=None, load="_classic_read"):
        if set(fields or [None]) <= {"id", "display_name", "root_plan_id", "color"}:
            # allow reading fields necessary for analytic distribution widget for all
            # records
            self = self.sudo()
        return super().read(fields=fields, load=load)
