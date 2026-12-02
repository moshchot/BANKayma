# Copyright 2023 Hunki Enterprises BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from base64 import b64encode
from datetime import date

from lxml import etree
from markupsafe import Markup

from odoo import Command, _, api, exceptions, fields, models
from odoo.exceptions import UserError
from odoo.osv.expression import OR
from odoo.tools import float_utils, html2plaintext
from odoo.tools.safe_eval import const_eval
from odoo.tools.translate import code_translations

from odoo.addons.account.models.account_move import PAYMENT_STATE_SELECTION
from odoo.addons.bankayma_base import fields as bankayma_base_fields
from odoo.addons.operating_unit_switcher import fields as ou_fields

VALIDATED_STATE_SELECTION = [
    ("0_draft", "Draft"),
    ("1_needs_validation", "Needs validation"),
    ("2_validated", "Validated"),
    ("3_rejected", "Rejected"),
    ("4_paid", "Paid"),
]


class AccountMove(models.Model):
    _inherit = "account.move"

    company_id = fields.Many2one(tracking=True)
    bankayma_amount_paid = fields.Monetary(
        string="Total net paid",
        compute="_compute_amount",
        currency_field="company_currency_id",
        compute_sudo=True,
        store=True,
    )
    bankayma_payment_method_id = fields.Many2one(
        "account.payment.method",
        string="Payment method",
        compute="_compute_bankayma_payment_method_id",
        store=True,
    )
    bankayma_move_line_name = fields.Char(
        compute="_compute_bankayma_move_line_fields",
        store=True,
        string="Description",
    )
    bankayma_move_line_product_id = fields.Many2one(
        related="invoice_line_ids.product_id",
        store=True,
    )
    bankayma_move_line_product_category_id = fields.Many2one(
        related="invoice_line_ids.product_id.categ_id",
        store=True,
    )
    bankayma_move_line_account_id = fields.Many2one(
        related="invoice_line_ids.account_id"
    )
    bankayma_move_line_analytic_distribution = fields.Json(
        compute="_compute_bankayma_move_line_fields",
        store=True,
        string="Tag",
    )
    bankayma_move_line_analytic_account_id = fields.Many2one(
        "account.analytic.account",
        string="Tag",
        store=False,
        search="_search_bankayma_move_line_analytic_account_id",
        tracking=True,
    )
    analytic_precision = fields.Integer(related="invoice_line_ids.analytic_precision")
    bankayma_partner_vat = fields.Char(related="partner_id.vat")
    bankayma_attachment_ids = fields.One2many(
        "ir.attachment", "res_id", domain=[("res_model", "=", _inherit)]
    )
    bankayma_partner_domain = fields.Binary(compute="_compute_bankayma_partner_domain")
    validated_state = fields.Selection(
        VALIDATED_STATE_SELECTION,
        store=True,
        default="1_needs_validation",
        compute="_compute_validated_state",
        compute_sudo=True,
    )
    bankayma_intercompany_grouping = ou_fields.Selection(
        [
            ("draft", "Draft"),
            ("to_confirm", "To confirm"),
            ("expected", "Expected"),
            ("paid_out", "Paid (out)"),
            ("paid_in", "Paid (in)"),
            ("done", "Paid"),
        ],
        store=True,
        default={"0": "draft"},
        compute="_compute_bankayma_intercompany_grouping",
        compute_sudo=True,
    )
    bankayma_payment_state = fields.Selection(
        [("draft", "Draft")] + PAYMENT_STATE_SELECTION,
        store=True,
        compute="_compute_payment_state",
    )
    bankayma_payment_date = fields.Date(
        string="Payment Date",
        store=True,
        compute="_compute_payment_state",
    )
    need_validation = fields.Boolean(compute_sudo=True)
    show_fiscal_position_id = fields.Boolean(compute="_compute_show_fiscal_position_id")
    bankayma_deduct_tax = fields.Boolean(
        related="fiscal_position_id.bankayma_deduct_tax"
    )
    bankayma_deduct_tax_use_max_amount = fields.Boolean(
        related="fiscal_position_id.bankayma_deduct_tax_use_max_amount"
    )
    bankayma_vendor_max_amount = fields.Monetary(
        related="partner_id.bankayma_vendor_max_amount", readonly=False
    )
    bankayma_vendor_amount_this_year = fields.Monetary(
        related="partner_id.bankayma_vendor_amount_this_year",
    )
    bankayma_vendor_tax_percentage = fields.Float(
        related="partner_id.bankayma_vendor_tax_percentage",
        readonly=False,
    )
    bankayma_vendor_tax_exists = fields.Boolean(
        compute="_compute_bankayma_vendor_tax_exists"
    )
    bankayma_tax_removal_label = fields.Char(
        compute="_compute_bankayma_tax_removal_label"
    )
    bankayma_tax_totals = fields.Html(compute="_compute_bankayma_tax_totals")
    show_bankayma_tax_totals = fields.Boolean(compute="_compute_bankayma_tax_totals")
    bankayma_show_edit_tax_totals = fields.Boolean(
        compute="_compute_bankayma_show_edit_tax_totals"
    )
    system1000_error_message = fields.Char()
    bankayma_waive_overhead = fields.Boolean(
        "Waive overhead",
        help="Exceptionally don't charge overhead for this move",
        copy=False,
        tracking=True,
    )
    bankayma_overhead_percentage = fields.Float(
        "Custom overhead percentage",
        copy=False,
        tracking=True,
    )
    invoice_partner_display_name = bankayma_base_fields.TranslatedComputedChar()
    invoice_date = fields.Date(default=fields.Date.context_today)
    inter_ou_source_id = fields.Many2one(
        "operating.unit.proxy",
        "Sending Party",
        help="The party that gives money",
    )
    inter_ou_target_id = fields.Many2one(
        "operating.unit.proxy",
        "Receiving Party",
        help="The party that receives money",
        default=lambda self: self.env["operating.unit.proxy"].browse(
            self.env.context.get("default_operating_unit_id") or []
        ),
    )
    inter_ou_line_ids = fields.One2many(
        "account.move.line", "move_id", domain=[("balance", ">", 0)]
    )

    def _compute_amount(self):
        """
        Calculate amount paid from amount_residual, but not by summing payment
        transactions as amount_paid does
        """
        result = super()._compute_amount()
        for this in self:
            this.bankayma_amount_paid = (
                this.amount_total_signed - this.amount_residual_signed
            )
        return result

    def _compute_name(self):
        """
        Call the sequence version of compute_name to avoid assignment of wrong numbers
        """
        return self._compute_name_by_sequence()

    def _search_default_journal(self):
        """React on a context key to choose company's intercompany sale journal"""
        if self.env.context.get("bankayma_internal_move"):
            return self.env.company.inter_ou_journal_id
        return super()._search_default_journal()

    @api.depends("payment_state", "validated_state")
    def _compute_show_reset_to_draft_button(self):
        result = super()._compute_show_reset_to_draft_button()
        has_group = self.env.user.has_group
        for this in self:
            this.show_reset_to_draft_button &= this.payment_state != "paid"
            if has_group("bankayma_base.group_manager") and not (
                has_group("bankayma_base.group_org_manager")
                or has_group("bankayma_base.group_full")
            ):
                this.show_reset_to_draft_button &= (
                    not this.validated_state
                    or this.validated_state
                    in (
                        "0_draft",
                        "3_rejected",
                    )
                )
        return result

    def _compute_tax_totals(self):
        result = super()._compute_tax_totals()
        AccountTaxGroup = self.env["account.tax.group"]
        for this in self:
            if not this.tax_totals:
                continue
            for subtotal in this.tax_totals.get("subtotals", []):
                for tax_group in subtotal.get("tax_groups", []):
                    tax_group["bankayma_editable"] = AccountTaxGroup.browse(
                        tax_group["id"]
                    ).bankayma_editable
        return result

    @api.depends(
        "line_ids.full_reconcile_id.reconciled_line_ids.move_id."
        "transaction_ids.payment_id.payment_method_id"
    )
    def _compute_bankayma_payment_method_id(self):
        for this in self:
            this.bankayma_payment_method_id = this.mapped(
                "line_ids.full_reconcile_id.reconciled_line_ids.move_id."
                "transaction_ids.payment_id.payment_method_id"
            )[:1]

    @api.depends(
        "line_ids.analytic_distribution",
        "line_ids.name",
    )
    def _compute_bankayma_move_line_fields(self):
        for this in self:
            this.bankayma_move_line_name = "\n".join(
                filter(None, this.invoice_line_ids.mapped("name"))
            )
            this.bankayma_move_line_analytic_distribution = {
                key: value
                for distribution in this.invoice_line_ids.mapped(
                    lambda x: x.analytic_distribution
                )
                for key, value in (distribution or {}).items()
            }

    def _search_bankayma_move_line_analytic_account_id(self, operator, value):
        if isinstance(value, int | list | tuple):
            value = self.env["account.analytic.account"].browse(value)[:1].name
        return [("invoice_line_ids.analytic_distribution_search", operator, value)]

    @api.depends("journal_id.bankayma_restrict_partner")
    def _compute_bankayma_partner_domain(self):
        for this in self:
            domain = [("company_id", "in", (False, this.company_id.id))]
            if this.journal_id.bankayma_restrict_partner == "intercompany":
                domain += [
                    (
                        "id",
                        "in",
                        self.env["operating.unit"]
                        .sudo()
                        .search(
                            [
                                "|",
                                ("category_id", "=", False),
                                (
                                    "category_id.available_for_intercompany_invoices",
                                    "=",
                                    True,
                                ),
                            ]
                        )
                        .mapped("partner_id.id"),
                    )
                ]
            elif this.journal_id.bankayma_restrict_partner == "no_intercompany":
                domain += [
                    (
                        "id",
                        "not in",
                        self.env["operating.unit"]
                        .sudo()
                        .search([])
                        .mapped("partner_id.id"),
                    )
                ]
            this.bankayma_partner_domain = domain

    @api.depends("review_ids.status", "payment_state", "state")
    def _compute_validated_state(self):
        for this in self:
            this.validated_state = (
                "4_paid"
                if this.payment_state == "paid"
                else "2_validated"
                if this.validated
                else "3_rejected"
                if this.rejected
                else "1_needs_validation"
                if bool(this.sudo().review_ids)
                else "0_draft"
            )

    @api.depends("review_ids.status", "payment_state", "state")
    def _compute_bankayma_intercompany_grouping(self):
        for this in self:
            default_value = (
                "done"
                if this.state == "posted"
                else "to_confirm"
                if this.state == "posted" and this.move_type == "in_invoice"
                else "expected"
                if bool(this.sudo().review_ids)
                or this.state == "posted"
                and this.move_type == "out_invoice"
                else "draft"
            )
            vals = {
                0: default_value,
            }
            if this.state == "posted":
                if this.inter_ou_source_id:
                    vals[this.inter_ou_source_id.id] = "paid_out"
                if this.inter_ou_target_id:
                    vals[this.inter_ou_target_id.id] = "paid_in"
            this.bankayma_intercompany_grouping = vals

    @api.depends()
    def _compute_payment_state(self):
        result = super()._compute_payment_state()
        for this in self:
            this.bankayma_payment_state = (
                "draft" if this.state == "draft" else this.payment_state
            )
            this.bankayma_payment_date = max(
                this.line_ids.mapped(
                    "full_reconcile_id.reconciled_line_ids.move_id.transaction_ids.payment_id"
                ).mapped("date")
                or [False]
            )
        return result

    @api.depends("journal_id")
    def _compute_show_fiscal_position_id(self):
        for this in self:
            this.show_fiscal_position_id = (
                not this.journal_id.inter_ou_company_id
                and not this.journal_id.overhead_company_id
                and this.move_type != "out_invoice"
                or self.env.context.get("default_show_fiscal_position_id")
                or self.env.user.has_group("bankayma_base.group_full")
            )

    @api.depends("bankayma_vendor_tax_percentage")
    def _compute_bankayma_vendor_tax_exists(self):
        for this in self:
            this.bankayma_vendor_tax_exists = self._portal_get_or_create_tax(
                this.fiscal_position_id,
                this.bankayma_vendor_tax_percentage,
                create=False,
            )

    @api.depends("reviewer_ids", "state")
    def _compute_hide_post_button(self):
        result = super()._compute_hide_post_button()
        for this in self:
            this.hide_post_button |= this.state == "draft" and bool(this.reviewer_ids)
        return result

    @api.depends("line_ids.tax_ids")
    def _compute_bankayma_tax_removal_label(self):
        for this in self:
            this.bankayma_tax_removal_label = False
            if this.move_type != "in_invoice" or this.state != "draft":
                continue
            groups = this.line_ids.tax_ids.tax_group_id.filtered(
                "bankayma_offer_removal",
            )
            if groups:
                this.bankayma_tax_removal_label = _("Remove %s") % ", ".join(
                    groups.mapped("name")
                )

    @api.depends(
        "invoice_line_ids.currency_rate",
        "invoice_line_ids.tax_base_amount",
        "invoice_line_ids.tax_line_id",
        "invoice_line_ids.price_total",
        "invoice_line_ids.price_subtotal",
        "invoice_payment_term_id",
        "partner_id",
        "currency_id",
    )
    def _compute_bankayma_tax_totals(self):
        get_param = self.env["ir.config_parameter"].sudo().get_param
        for this in self:
            this.bankayma_tax_totals = self.env["ir.qweb"]._render(
                "bankayma_account.template_tax_totals", {"object": this}
            )
            this.show_bankayma_tax_totals = bool(
                bool(this.id)
                and bool(this.line_ids.tax_ids)
                and get_param(f"bankayma_show_bankayma_tax_totals_{this.move_type}")
            )

    @api.depends("invoice_line_ids.tax_ids")
    def _compute_bankayma_show_edit_tax_totals(self):
        for this in self:
            this.bankayma_show_edit_tax_totals = this.state == "draft" and any(
                this.line_ids.tax_ids.tax_group_id.mapped("bankayma_editable")
            )

    @api.depends_context("bankayma_force_operating_unit_id")
    def _compute_operating_unit(self):
        if "bankayma_force_operating_unit_id" in self.env.context:
            self.operating_unit_id = self.env.context[
                "bankayma_force_operating_unit_id"
            ]
            return
        else:
            return super()._compute_operating_unit()

    @api.onchange("inter_ou_target_id")
    def _onchange_inter_ou_target_id(self):
        for line in self.line_ids:
            if (
                line._origin.sudo().operating_unit_id.id
                == self._origin.sudo().inter_ou_target_id.id
            ):
                line.operating_unit_id = self.inter_ou_target_id.id

    @api.onchange("inter_ou_source_id")
    def _onchange_inter_ou_source_id(self):
        for line in self.line_ids:
            if (
                line._origin.sudo().operating_unit_id.id
                == self._origin.sudo().inter_ou_source_id.id
            ):
                line.operating_unit_id = self.inter_ou_source_id.id

    def default_get(self, fields_list):
        result = super().default_get(fields_list)
        if (
            "bankayma_force_operating_unit_id" in self.env.context
            and "operating_unit_id" in result
        ):
            result["operating_unit_id"] = self.env.context[
                "bankayma_force_operating_unit_id"
            ]
        return result

    @api.model
    def _add_missing_default_values(self, values):
        remove_inter_ou_line_ids = False
        if "inter_ou_line_ids" not in values:
            remove_inter_ou_line_ids = True
        values = super()._add_missing_default_values(values)
        if remove_inter_ou_line_ids:
            values.pop("inter_ou_line_ids", False)
        return values

    @api.model_create_multi
    def create(self, vals_list):
        """
        Subscribe partner_id to message_subtype_vendor
        """
        subtypes = self.env.ref(
            "bankayma_account.message_subtype_vendor"
        ) + self.env.ref("mail.mt_comment")

        for vals in vals_list:
            self._handle_inter_ou_line_ids_create(vals)
        result = super().create(vals_list)
        for this in result:
            this.message_subscribe(this.partner_id.ids, subtypes.ids)
        return result

    def write(self, vals):
        self._handle_inter_ou_line_ids_write(vals)
        result = super().write(vals)
        if "bankayma_vendor_tax_percentage" in vals:
            self.button_bankayma_vendor_tax_create()
        if "fiscal_position_id" in vals:
            for line in self.mapped("invoice_line_ids"):
                line.tax_ids = line.move_id.fiscal_position_id.map_tax(line.tax_ids)
        if "partner_id" in vals:
            subtypes = self.env.ref(
                "bankayma_account.message_subtype_vendor"
            ) + self.env.ref("mail.mt_comment")

            for this in self:
                this.message_subscribe(this.partner_id.ids, subtypes.ids)

        return result

    def _handle_inter_ou_line_ids_create(self, vals):
        if "inter_ou_line_ids" not in vals:
            return
        this = self.new(vals)
        product = this.company_id.inter_ou_product_id.sudo()
        account_out = product.with_ou(
            this.inter_ou_source_id._as_ou().sudo()
        ).product_tmpl_id.get_product_accounts()["expense"]
        account_in = product.with_ou(
            this.inter_ou_target_id._as_ou().sudo()
        ).product_tmpl_id.get_product_accounts()["income"]
        for line, (_1, _2, line_vals) in zip(
            this.inter_ou_line_ids, vals["inter_ou_line_ids"], strict=False
        ):
            line_vals["balance"] = line.quantity * line.price_unit
            line_vals["product_id"] = product.id
            line_vals["account_id"] = account_out.id
            line_vals["operating_unit_id"] = this.inter_ou_source_id.id
            counter_vals = dict(
                line_vals,
                balance=-line_vals["balance"],
                operating_unit_id=this.inter_ou_target_id.id,
                account_id=account_in.id,
            )
            counter_vals.pop("analytic_distribution", False)
            vals["inter_ou_line_ids"].append(fields.Command.create(counter_vals))

    def _handle_inter_ou_line_ids_write(self, vals):
        if "inter_ou_line_ids" not in vals:
            return
        self.ensure_one()

        new_vals = {
            field: vals.get(field, self[field])
            for field in (
                "inter_ou_line_ids",
                "company_id",
                "inter_ou_target_id",
                "inter_ou_source_id",
            )
        }
        self_new = self.new(new_vals)
        available_lines = self.line_ids.filtered(
            lambda x: x not in self.inter_ou_line_ids
        )

        def _available(line_org, available_lines=available_lines):
            available = available_lines.filtered(
                lambda x: x.balance == -line_org.balance and x.name == line_org.name
            )[:1]
            available_lines -= available
            return available

        new_commands = []
        for command in vals["inter_ou_line_ids"]:
            if command[0] == fields.Command.UPDATE:
                line = self_new.inter_ou_line_ids.filtered(
                    lambda x, command=command: x.id.origin == command[1]
                )
                line_vals = command[2]
                counter_vals = dict(line_vals)
                counter_vals.pop("analytic_distribution", False)
                if "quantity" or "price_unit" in line_vals:
                    line_vals["balance"] = line_vals.get(
                        "quantity", line.quantity
                    ) * line_vals.get("price_unit", line.price_unit)
                    counter_vals["balance"] = -line_vals["balance"]
                line_org = self.inter_ou_line_ids.filtered(
                    lambda x, command=command: x.id == command[1]
                )
                counter_line = _available(line_org)
                new_commands.append(
                    fields.Command.update(counter_line.id, counter_vals)
                )

            elif command[0] == fields.Command.CREATE:
                tmp_vals = dict(new_vals, inter_ou_line_ids=[command])
                self._handle_inter_ou_line_ids_create(tmp_vals)
                new_commands.append(tmp_vals["inter_ou_line_ids"][-1])

            elif command[0] == fields.Command.DELETE:
                line_org = self.inter_ou_line_ids.filtered(
                    lambda x, command=command: x.id == command[1]
                )
                counter_line = _available(line_org)
                new_commands.append(fields.Command.unlink(counter_line.id))

        vals["inter_ou_line_ids"].extend(new_commands)

    def action_post(self):
        """
        Enforce amount != 0
        Mail non-inter-ou invoices on post
        """
        for this in self:
            if float_utils.float_is_zero(
                this.amount_total, precision_rounding=self.currency_id.rounding
            ):
                raise exceptions.UserError(
                    _("You cannot post an item with amount zero")
                )
        result = super().action_post()
        if self.env.user.has_group(
            "bankayma_base.group_org_manager"
        ) or self.env.user.has_group("bankayma_base.group_user"):
            for to_send in self.filtered(
                lambda x: (
                    x.move_type in ("out_invoice", "in_refund", "out_refund")
                    and not x.journal_id.inter_ou_company_id
                    and not x.journal_id.bankayma_inhibit_mails
                    and (
                        "sale_line_ids" not in x.invoice_line_ids._fields
                        or not x.invoice_line_ids.sale_line_ids
                    )
                )
            ):
                action = to_send.with_company(
                    to_send[:1].company_id
                ).action_invoice_sent()
                if action.get("res_model") != "account.move.send.wizard":
                    # this happens if the document layout isn't configured yet
                    return action
                wizard = (
                    self.env[action["res_model"]]
                    .with_context(**action["context"])
                    .create({})
                )
                wizard.action_send_and_print()

        return result

    def _bankayma_invoice_child_income_get_parent(self):
        """Get the parent that invoices overhead"""
        return (
            self.operating_unit_id.parent_id
            or self.invoice_line_ids.operating_unit_id.parent_id
        )

    def _bankayma_invoice_child_income(
        self,
        post=True,
    ):
        """Create invoices for income if self is eligible"""
        invoices = self.browse([])
        for this in self.filtered(
            lambda x: (
                x.payment_state == "paid"
                and x.move_type == "out_invoice"
                and x._bankayma_invoice_child_income_get_parent()
            )
        ):
            company = this.company_id
            if not company.overhead_journal_id or not company.overhead_product_id:
                continue
            parent = this._bankayma_invoice_child_income_get_parent()
            product_parent = company.overhead_product_id.with_ou(parent)
            account_parent = product_parent.product_tmpl_id.get_product_accounts()[
                "income"
            ]
            for child in this.invoice_line_ids.operating_unit_id:
                fraction = (
                    this.bankayma_overhead_percentage
                    or child.bankayma_overhead_percentage
                ) / 100
                if this.bankayma_waive_overhead or not fraction:
                    this.message_post(
                        body=Markup(
                            _(
                                "Overhead of %d%% was waived on this move",
                                child.bankayma_overhead_percentage,
                            )
                        )
                    )
                    continue
                invoice = (
                    self.env["account.move"]
                    .with_context(
                        default_move_type="entry",
                        default_journal_id=company.overhead_journal_id.id,
                    )
                    .with_ou(parent)
                    .create(
                        {
                            "partner_id": child.partner_id.id,
                            "operating_unit_id": False,
                            "inter_ou_source_id": child.id,
                            "inter_ou_target_id": parent.id,
                        }
                    )
                )
                product_child = product_parent.with_ou(child)
                account_child = product_child.product_tmpl_id.get_product_accounts()[
                    "expense"
                ]
                for line in this.invoice_line_ids.filtered(
                    lambda x, child=child: x.operating_unit_id == child
                ):
                    parent_line = (
                        self.env["account.move.line"]
                        .with_ou(parent + child)
                        .create(
                            {
                                "move_id": invoice.id,
                                "product_id": product_child.id,
                                "account_id": account_child.id,
                                "quantity": 1,
                                "balance": line.price_total * fraction,
                                "name": f"{this.name} {this.partner_id.name}",
                                "tax_ids": False,
                                "operating_unit_id": parent.id,
                                "analytic_distribution": line.analytic_distribution,
                            }
                        )
                    )
                    parent_line.copy(
                        {
                            "operating_unit_id": child.id,
                            "balance": -parent_line.balance,
                            "amount_currency": -parent_line.amount_currency,
                            "account_id": account_parent.id,
                        }
                    )
                    line.bankayma_parent_move_line_id = parent_line
                if post:
                    invoice.action_post()
                invoice.message_post(
                    body=Markup(
                        _(
                            'Overhead invoice for <a data-oe-model="account.move" '
                            'data-oe-id="%(id)s" href="#">%(display_name)s</a>',
                        )
                        % this
                    )
                )
                this.message_post(
                    body=Markup(
                        _(
                            'Overhead created in <a data-oe-model="account.move" '
                            'data-oe-id="%(id)s" href="#">%(display_name)s</a>',
                        )
                        % invoice
                    )
                )
                invoices += invoice
        return invoices

    def _bankayma_pay(
        self,
        journal=None,
        payment_communication=None,
        payment_comment=None,
        payment_method_code=None,
    ):
        """Pay an invoice with the payment register wizard"""
        action = self.action_register_payment()
        payment = (
            self.env[action["res_model"]].with_context(**action["context"]).create({})
        )
        if journal:
            payment.journal_id = journal
        if payment_communication:
            payment.communication = payment_communication
        if payment_comment:
            payment.comment = payment_comment
        if payment_method_code:
            payment.payment_method_line_id = (
                sum(
                    [
                        line
                        for line in payment.available_payment_method_line_ids
                        if line.code == payment_method_code
                    ],
                    self.env["account.payment.method.line"],
                )
                or payment.payment_method_line_id
            )
        payment.action_create_payments()

    def request_validation(self):
        """Set invoice_date before requesting validation"""
        for this in self:
            if this.is_invoice(include_receipts=True) and not this.invoice_date:
                this.invoice_date = fields.Date.context_today(this)
        portal_product = self.env.ref("bankayma_account.product_portal")
        if any(
            product == portal_product
            for product in self.mapped("invoice_line_ids.product_id")
        ):
            raise UserError(_("Please set up proper product to request validation"))
        if not all(self.mapped("amount_total")):
            raise UserError(_("You need to fill in at least one amount"))
        result = super().request_validation()
        for tier_review in result:
            if tier_review.definition_id.bankayma_enforce_fpos_restrictions:
                this = self.env[tier_review["model"]].browse(tier_review.res_id)
                this.request_validation_check_fpos()

        self.invalidate_recordset(["review_ids"])
        self.env.add_to_compute(self._fields["validated_state"], self)
        self.env.add_to_compute(self._fields["bankayma_intercompany_grouping"], self)
        self._recompute_recordset(["validated_state", "bankayma_intercompany_grouping"])
        return result

    def request_validation_check_fpos(self):
        if self.fiscal_position_id.vendor_doc_mandatory and not self.env[
            "ir.attachment"
        ].search([("res_model", "=", self._name), ("res_id", "in", self.ids)]):
            raise UserError(
                _("Missing attachment: %s")
                % html2plaintext(self.fiscal_position_id.vendor_doc_description)
            )

    def _portal_create_vendor_bill(self, post_data, uploaded_files):
        invoice = self.with_context(
            default_move_type="in_invoice",
        ).create(
            {
                "operating_unit_id": int(
                    post_data.get("operating_unit_id")
                    or self.env.user.main_operating_unit_id.id
                ),
                "partner_id": self.env.user.partner_id.id,
                "fiscal_position_id": int(post_data.get("fpos")),
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.env.ref(
                                "bankayma_account.product_portal"
                            ).id,
                            "name": post_data.get("description"),
                            "price_unit": post_data.get("amount"),
                        }
                    ),
                ],
            }
        )

        if invoice.bankayma_vendor_tax_percentage:
            invoice.button_bankayma_vendor_tax_create()
        # TODO: check if needed
        invoice.invoice_line_ids.invalidate_recordset()

        attachments = self.env["ir.attachment"]
        for uploaded_file in uploaded_files.getlist("upload"):
            datas = uploaded_file.stream.read()
            if not datas:
                continue
            attachments += self.env["ir.attachment"].create(
                {
                    "res_model": self._name,
                    "res_id": invoice.id,
                    "datas": b64encode(datas),
                    "store_fname": uploaded_file.filename,
                    "name": uploaded_file.filename,
                }
            )
        if attachments:
            invoice.with_context(no_new_invoice=True).message_post(
                body=_("Attachments"),
                message_type="comment",
                subtype_xmlid="mail.mt_comment",
                attachment_ids=attachments.ids,
            )

        if invoice.journal_id.bankayma_mail_template_portal_vendor_bill:
            invoice.journal_id.bankayma_mail_template_portal_vendor_bill.send_mail(
                invoice.id,
            )

        return invoice

    def _portal_remove_tax(self):
        """Remove custom taxes from all lines"""
        self.mapped("invoice_line_ids").write(
            {
                "tax_ids": [
                    (3, tax.id)
                    for tax in self.mapped("invoice_line_ids.tax_ids").filtered(
                        "bankayma_vendor_specific"
                    )
                ],
            }
        )

    def _portal_get_or_create_tax(self, fpos, tax_percentage, create=True):
        AccountTax = self.env["account.tax"]
        tax_group = fpos.bankayma_deduct_tax_group_id
        if not fpos.bankayma_deduct_tax or not tax_group:
            return AccountTax
        result = AccountTax.search(
            [
                ("type_tax_use", "=", "purchase"),
                ("amount", "=", tax_percentage),
                ("price_include_override", "=", "tax_included"),
                ("include_base_amount", "=", False),
                ("is_base_affected", "=", False),
                ("amount_type", "=", "code"),
                ("tax_group_id", "=", tax_group.id),
                ("bankayma_vendor_specific", "=", True),
                ("analytic", "=", True),
            ]
        )
        if not result and create:
            result = AccountTax.create(
                {
                    "name": _("%(name)s %(percentage)d%%")
                    % {"name": tax_group.name, "percentage": tax_percentage},
                    "type_tax_use": "purchase",
                    "amount": tax_percentage,
                    "price_include_override": "tax_included",
                    "include_base_amount": False,
                    "is_base_affected": False,
                    "amount_type": "code",
                    "invoice_repartition_line_ids": [
                        (0, 0, {"repartition_type": "base"}),
                        (
                            0,
                            0,
                            {
                                "repartition_type": "tax",
                                "account_id": fpos.bankayma_deduct_tax_account_id.id,
                            },
                        ),
                    ],
                    "sequence": -1,
                    "bankayma_vendor_specific": True,
                    "tax_group_id": tax_group.id,
                    "formula": "quantity * price_unit * %f" % (tax_percentage / 100),
                    "analytic": True,
                }
            )
            for lang in self.env["res.lang"].search([]).mapped("code"):
                result.with_context(lang=lang).write(
                    {
                        "name": code_translations.get_python_translations(
                            "bankayma_account", lang
                        ).get("%(name)s %(percentage)d%%", "%(name)s %(percentage)d%%")
                        % {
                            "name": tax_group.with_context(lang=lang).name,
                            "percentage": tax_percentage,
                        }
                    }
                )
        return result

    def button_cancel_unlink(self):
        self.button_cancel()
        self.unlink()
        return {"type": "ir.actions.act_window.page.list"}

    def button_bankayma_vendor_tax_create(self):
        self._portal_get_or_create_tax(
            self.fiscal_position_id,
            self.bankayma_vendor_tax_percentage,
        )
        for line in self.invoice_line_ids.filtered(
            lambda x: x.display_type == "product"
        ):
            line._compute_tax_ids()

    def _get_exception_fields(self, extra_domain=None):
        return super()._get_exception_fields(extra_domain=extra_domain) + [
            "validated_state",
            "system1000_error_message",
            "message_main_attachment_id",
            "invoice_line_ids",
            "bankayma_waive_overhead",
            "bankayma_overhead_percentage",
        ]

    def action_register_payment(self):
        result = super().action_register_payment()
        result.get("context", {})["dont_redirect_to_payments"] = True
        return result

    def action_bankayma_remove_taxes(self):
        to_delete_taxes = self.mapped("invoice_line_ids.tax_ids").filtered(
            "tax_group_id.bankayma_offer_removal"
        )
        self.mapped("line_ids").with_context(dynamic_unlink=True).filtered(
            lambda x: x.tax_line_id in to_delete_taxes
        ).unlink()
        return self.line_ids.write(
            {"tax_ids": [fields.Command.unlink(tax.id) for tax in to_delete_taxes]}
        )

    def action_bankayma_move_edit_tax_totals(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Edit tax totals",
            "res_model": "bankayma.move.edit.tax.totals",
            "target": "new",
            "views": [(False, "form")],
        }

    def validate_tier(self):
        result = super().validate_tier()
        if result:
            return result
        else:
            return {"type": "ir.actions.act_window.page.list"}

    def _notify_review_requested(self, tier_reviews):
        return super(
            AccountMove, self.with_context(mail_notify_force_inbox=True)
        )._notify_review_requested(tier_reviews)

    def _notify_rejected_review(self):
        if self.journal_id.bankayma_mail_template_tier_validation_reject:
            self.journal_id.bankayma_mail_template_tier_validation_reject.send_mail(
                self.id,
            )
        return super(
            AccountMove, self.with_context(mail_notify_force_inbox=True)
        )._notify_rejected_review()

    def _notify_get_recipients(self, message, msg_vals, **kwargs):
        """Force all notifcations to inbox if context key is set"""
        result = super()._notify_get_recipients(message, msg_vals, **kwargs)
        if self.env.context.get("mail_notify_force_inbox"):
            for data in result:
                data.update(notif="inbox")
        return result

    def _to_sumit_vals(self):
        result = super()._to_sumit_vals()
        product_sumit_types = self.invoice_line_ids.mapped("product_id.sumit_type")
        if len(product_sumit_types) == 1 and all(product_sumit_types):
            result["Details"]["Type"] = product_sumit_types[0]
        result["Details"]["Date"] = date.today().isoformat()
        result["Details"]["DueDate"] = date.today().isoformat()
        payments = self.line_ids.mapped(
            "full_reconcile_id.reconciled_line_ids.move_id.payment_ids"
        )
        if any(payments.mapped("bankayma_comment")):
            result["Details"]["Description"] = "\n".join(
                payments.mapped("bankayma_comment")
            )
        if self.journal_id.bankayma_mail_template_invoice_paid:
            result["Details"]["SendByEmail"] = None
        return result

    def _invoice_paid_hook(self):
        """Invoice overhead if necessary"""
        for this in self.sudo().with_context(  # pylint: disable=context-overridden
            {
                key: value
                for key, value in self.env.context.items()
                if key
                not in [
                    "bankayma_force_sumit",
                    "default_use_sumit_this_payment",
                    "skip_invoice_sync",
                ]
            }
        ):
            journal = this.journal_id
            if journal.bankayma_charge_overhead:
                this.with_ou(this.operating_unit_id)._bankayma_invoice_child_income()
        result = super()._invoice_paid_hook()
        for this in self:
            if this.journal_id.bankayma_mail_template_invoice_paid:
                this.journal_id.bankayma_mail_template_invoice_paid.send_mail(
                    this.id,
                )
        return result

    def _invoice_paid_hook_use_sumit(self):
        if all(self.mapped(lambda x: x.sumit_document_url and x.sumit_document_number)):
            return False
        if "bankayma_force_sumit" in self.env.context:
            return self and self.env.context["bankayma_force_sumit"]
        return super()._invoice_paid_hook_use_sumit()

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        result = super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
        if ["bankayma_move_line_analytic_distribution"] in fields:
            idx = fields.index(["bankayma_move_line_analytic_distribution"])
            AnalyticAccount = self.env["account.analytic.account"]
            for row in result:
                distribution = const_eval(row[idx] or "{}")
                row[idx] = (
                    ", ".join(
                        AnalyticAccount.browse(int(_id)).name for _id in distribution
                    )
                    or ""
                )
        return result

    @api.model
    def get_view(self, view_id=None, view_type="form", **options):
        """
        Make all invoice line fields except analytic_distribution readonly under
        validation
        """
        result = super().get_view(view_id=view_id, view_type=view_type, **options)

        if view_type != "form":
            return result

        arch = etree.fromstring(result["arch"])
        for node in arch.xpath("//field[@name='invoice_line_ids']/*/field[@name]"):
            if node.attrib.get("name") == "analytic_distribution":
                continue
            modifiers = json.loads(node.attrib.get("modifiers", '{"readonly": false}'))
            if modifiers.get("readonly") is not True:
                modifiers["readonly"] = OR(
                    [
                        modifiers.get("readonly", []) or [],
                        [("parent.review_ids", "!=", [])],
                    ]
                )
            node.attrib["modifiers"] = json.dumps(modifiers)
        for node in arch.xpath("//field[@name='partner_id']"):
            options = const_eval(node.attrib.get("options") or "{}")
            node.attrib["options"] = str(
                dict(
                    options,
                    no_create=bool(self.env.context.get("bankayma_internal_move")),
                )
            )
        result["arch"] = etree.tostring(arch)
        return result
