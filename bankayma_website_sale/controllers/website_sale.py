# Copyright 2025 Hunki Enterprises BV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo.http import request, route

from odoo.addons.bankayma_website.controllers.main import ProjectsController
from odoo.addons.website_sale.controllers import main


class WebsiteSale(main.WebsiteSale):
    def _shop_get_query_url_kwargs(self, *args, **kwargs):
        result = super()._shop_get_query_url_kwargs(*args, **kwargs)
        if "project" in kwargs:
            result["project"] = kwargs["project"]
        return result

    def _get_search_options(self, *args, **kwargs):
        result = super()._get_search_options(*args, **kwargs)
        if "project" in kwargs:
            result["project"] = kwargs["project"]
        return result

    def _get_additional_shop_values(self, values):
        result = super()._get_additional_shop_values(values)
        (
            operating_unit_tags_available,
            operating_units_available,
        ) = ProjectsController._search_combined(self)
        result.update(
            operating_unit_tags_available=operating_unit_tags_available,
            operating_units_available=operating_units_available,
            all_tags=values["all_tags"].filtered(
                lambda x: x.product_template_ids.operating_unit_id
                & operating_units_available
            )
            if values.get("project")
            else values["all_tags"],
        )
        return result

    def _get_additional_extra_shop_values(self, values, **post):
        result = super()._get_additional_extra_shop_values(values, **post)
        result.update(
            project=request.env["operating.unit"]
            .sudo()
            .browse(int(post.get("project", 0)) or [])
        )
        result.update(
            active_tags=request.env["product.tag"]
            .sudo()
            .browse(result.get("tags") or [])
        )
        return result

    def _create_or_edit_partner(self, *args, **kwargs):
        partner_id = super()._create_or_edit_partner(*args, **kwargs)
        request.env["res.partner"].browse(partner_id).sudo().company_id = False
        return partner_id

    def _checkout_form_save(self, mode, *args, **kwargs):
        partner_id = super()._checkout_form_save(mode, *args, **kwargs)
        partner = request.env["res.partner"].browse(partner_id).sudo()
        if partner.company_id:
            partner.company_id = False
        return partner_id

    def _get_mandatory_address_fields(self, country_sudo):
        return self._bankayma_skip_checkout_address_required_fields(
            super()._get_mandatory_address_fields(country_sudo)
        )

    def _bankayma_skip_checkout_address_required_fields(self, required_fields):
        order = request.website.sale_get_order()
        if not order._bankayma_checkout_address_required():
            return set(
                [
                    field_name
                    for field_name in required_fields
                    if field_name not in ("street", "city", "country_id", "zip")
                ]
            )
        return required_fields

    @route()
    def shop_country_info(self, *args, **kwargs):
        result = super().shop_country_info(*args, **kwargs)
        result["required_fields"] = (
            self._bankayma_skip_checkout_address_required_fields(
                result["required_fields"]
            )
        )
        return result
