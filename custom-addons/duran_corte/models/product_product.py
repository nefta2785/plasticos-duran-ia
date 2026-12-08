from odoo import _, api, fields, models
from odoo.exceptions import AccessError

GRUPOS_CORTE = "duran_corte.group_corte,base.group_system"


class ProductProduct(models.Model):
    _inherit = "product.product"

    gasto_base = fields.Float(
        string="Gasto base", digits="Product Price", groups=GRUPOS_CORTE,
        help="Gasto por pieza de esta variante.",
    )
    corte_medida = fields.Char(
        string="Medida", compute="_compute_corte_medida", groups=GRUPOS_CORTE,
    )
    corte_costo_vigente = fields.Float(
        string="Costo vigente", compute="_compute_corte_costo_vigente",
        digits="Product Price", groups=GRUPOS_CORTE,
        help="Costo de compra vigente hoy: por kg si es peso variable, por pieza en los demás.",
    )

    @api.depends("product_template_variant_value_ids")
    def _compute_corte_medida(self):
        for producto in self:
            producto.corte_medida = ", ".join(producto.product_template_variant_value_ids.mapped("name"))

    def _compute_corte_costo_vigente(self):
        hoy = fields.Date.context_today(self)
        costos = self.env["duran.corte.costo"]._costos_en_fecha(self, hoy)
        for producto in self:
            producto.corte_costo_vigente = costos.get(producto.id, 0.0)

    def write(self, vals):
        # El grupo Corte tiene escritura en variantes solo para el gasto base:
        # quien no es gestor de productos no puede cambiar nada más (igual que
        # antes de instalar este módulo).
        if (set(vals) - {"gasto_base"} and not self.env.su
                and not self.env.user.has_group("product.group_product_manager")
                and self.env.user.has_group("duran_corte.group_corte")):
            raise AccessError(_("Desde Corte solo se puede cambiar el gasto base."))
        return super().write(vals)

    def action_corte_registrar_costo(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Registrar costo"),
            "res_model": "duran.corte.costo",
            "view_mode": "form",
            "views": [(self.env.ref("duran_corte.corte_costo_view_form").id, "form")],
            "target": "new",
            "context": {"default_product_id": self.id},
        }
