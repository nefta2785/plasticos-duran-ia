from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import float_round

GRUPO_ADMIN = "base.group_system"
CAMPOS_KG = ("kg_total", "costo_kg")
# Estados en que la OC aún no está confirmada: cualquiera que edite la OC
# puede capturar kg y costo. Ya confirmada, solo un administrador.
ESTADOS_SIN_CONFIRMAR = ("draft", "sent", "to approve")


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    es_peso_variable = fields.Boolean(related="product_id.es_peso_variable")
    kg_total = fields.Float(
        string="Peso total (kg)",
        digits=(16, 3),
        copy=True,
        help="Kilos de toda la línea (todos los rollos). Con el costo por kg, el importe "
        "de la línea es peso total × costo por kg y el precio unitario se calcula solo.",
    )
    costo_kg = fields.Monetary(
        string="Costo por kg",
        currency_field="currency_id",
        copy=True,
        help="Lo que cuesta cada kg de este producto de peso variable.",
    )
    # Para la vista: el precio unitario no se edita a mano cuando sale de kg × costo.
    usa_kg = fields.Boolean(compute="_compute_usa_kg")
    # Para la vista: kg y costo editables (sin confirmar, o administrador).
    kg_editable = fields.Boolean(compute="_compute_kg_editable")

    # --- Cálculo por kg ---

    def _importe_por_kg(self):
        """ (kg, costo) si la línea se calcula por kg; si no, None. Solo peso
        variable con kg y costo mayores a cero; en lo demás la línea funciona
        como siempre (precio unitario × cantidad). """
        self.ensure_one()
        if self.display_type or not self.es_peso_variable:
            return None
        if self.kg_total > 0 and self.costo_kg > 0:
            return self.kg_total, self.costo_kg
        return None

    @api.depends("product_id", "kg_total", "costo_kg", "display_type")
    def _compute_usa_kg(self):
        for linea in self:
            linea.usa_kg = bool(linea._importe_por_kg())

    @api.depends("state")
    @api.depends_context("uid")
    def _compute_kg_editable(self):
        es_admin = self.env.user.has_group(GRUPO_ADMIN)
        for linea in self:
            linea.kg_editable = es_admin or (linea.state or "draft") in ESTADOS_SIN_CONFIRMAR

    def _prepare_base_line_for_taxes_computation(self):
        """ Peso variable con kg y costo: el importe es kg × costo por kg,
        exacto al centavo, sin pasar por el precio unitario redondeado. De aquí
        salen el subtotal de la línea y los totales de la OC. """
        por_kg = self._importe_por_kg()
        if not por_kg:
            return super()._prepare_base_line_for_taxes_computation()
        kg, costo = por_kg
        company = self.order_id.company_id or self.env.company
        return self.env["account.tax"]._prepare_base_line_for_taxes_computation(
            self,
            tax_ids=self.tax_ids,
            quantity=kg,
            price_unit=costo,
            partner_id=self.order_id.partner_id,
            currency_id=self.order_id.currency_id or company.currency_id,
            rate=self.order_id.currency_rate,
            name=self.name,
        )

    @api.depends("kg_total", "costo_kg")
    def _compute_amount(self):
        return super()._compute_amount()

    @api.depends("kg_total", "costo_kg")
    def _compute_price_unit_and_date_planned_and_name(self):
        """ Con kg y costo, el precio unitario es de referencia: importe ÷ piezas. """
        super()._compute_price_unit_and_date_planned_and_name()
        self._poner_precio_de_referencia()

    def _precio_de_referencia(self):
        """ (kg × costo, al centavo) ÷ piezas; None si la línea no va por kg,
        no tiene piezas o ya está facturada (su precio ya no cambia). """
        self.ensure_one()
        por_kg = self._importe_por_kg()
        if not por_kg or not self.product_qty or self.invoice_lines:
            return None
        kg, costo = por_kg
        moneda = self.currency_id or self.company_id.currency_id
        precision = self.env["decimal.precision"].precision_get("Product Price")
        return float_round(moneda.round(kg * costo) / self.product_qty, precision_digits=precision)

    def _poner_precio_de_referencia(self):
        for linea in self:
            precio = linea._precio_de_referencia()
            if precio is not None and precio != linea.price_unit:
                linea._reset_price_unit(precio)

    # --- Peso real de la recepción (Paso 8) ---

    def _kg_para_movimiento(self, cantidad):
        """ Kilos que le tocan a un movimiento de recepción de `cantidad`
        piezas (en la unidad del producto): kg de la línea × cantidad ÷ piezas
        de la línea. None si no es peso variable; 0 si la línea no tiene kg. """
        self.ensure_one()
        if self.display_type or not self.es_peso_variable:
            return None
        if self.kg_total <= 0 or not self.product_uom_qty:
            return 0.0
        return float_round(self.kg_total * cantidad / self.product_uom_qty, precision_digits=3)

    def _prepare_stock_move_vals(self, picking, price_unit, product_uom_qty, product_uom):
        vals = super()._prepare_stock_move_vals(picking, price_unit, product_uom_qty, product_uom)
        kg = self._kg_para_movimiento(product_uom._compute_quantity(product_uom_qty, self.product_id.uom_id))
        if kg:
            vals["peso_real"] = kg
        return vals

    # --- Permisos y sincronización con la recepción ---

    def _revisar_permiso_kg(self, vals, pedidos, al_crear=False):
        """ Ya confirmada la OC, kg y costo solo los cambia un administrador.
        Un 0 al crear la línea no cuenta como captura. """
        capturados = {campo for campo in CAMPOS_KG if campo in vals}
        if al_crear:
            capturados = {campo for campo in capturados if vals[campo]}
        if not capturados or self.env.su or self.env.user.has_group(GRUPO_ADMIN):
            return
        if any(pedido.state not in ESTADOS_SIN_CONFIRMAR for pedido in pedidos):
            raise AccessError(_(
                "La orden de compra ya está confirmada: solo un administrador puede "
                "cambiar el peso total o el costo por kg."
            ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("order_id"):
                self._revisar_permiso_kg(vals, self.env["purchase.order"].browse(vals["order_id"]), al_crear=True)
        lineas = super().create(vals_list)
        # Si el precio unitario viene escrito (importación, código), Odoo no lo
        # recalcula al crear: se pone el de referencia después.
        lineas._poner_precio_de_referencia()
        return lineas

    def write(self, vals):
        self._revisar_permiso_kg(vals, self.order_id)
        antes = {linea.id: linea.price_unit for linea in self}
        resultado = super().write(vals)
        if {"kg_total", "costo_kg", "product_qty"} & set(vals):
            self._poner_precio_de_referencia()
            # El precio de referencia cambió sin pasar por write: lo mismo que
            # hace purchase_stock cuando cambia el precio unitario de una OC
            # confirmada (movimientos pendientes y valor de lo ya recibido).
            confirmadas = self.filtered(
                lambda l: l.order_id.state == "purchase" and not l.display_type
                and (l.price_unit != antes[l.id] or set(CAMPOS_KG) & set(vals))
            )
            for linea in confirmadas:
                pendientes = linea.move_ids.filtered(
                    lambda m: m.state not in ("cancel", "done") and m.product_id == linea.product_id
                )
                pendientes.write({"price_unit": linea._get_stock_move_price_unit()})
            confirmadas.move_ids.filtered(lambda m: m.is_valued)._set_value()
        if {"kg_total", "product_qty"} & set(vals):
            # Lo pendiente de recibir toma los kg nuevos; lo recibido no cambia.
            self.filtered(lambda l: l.order_id.state == "purchase").move_ids._poner_kg_de_oc()
        return resultado
