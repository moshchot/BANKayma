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

    def read(self, fields=None, load="_classic_read"):
        if set(fields or [None]) <= {"id", "display_name", "root_plan_id", "color"}:
            # allow reading fields necessary for analytic distribution widget for all
            # records
            self = self.sudo()
        return super().read(fields=fields, load=load)
