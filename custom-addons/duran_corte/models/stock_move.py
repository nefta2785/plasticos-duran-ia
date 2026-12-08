import pytz

from odoo import models
from odoo.tools import float_compare

from odoo.addons.duran_captura_tianguis.models.captura import ZONA_HORARIA_OPERACION


class StockMove(models.Model):
    _inherit = "stock.move"

    def _get_value_from_quotation(self, quantity, at_date=None):
        """ Recepción de una línea de OC de peso variable con kg y costo: el
        valor es la parte proporcional del subtotal exacto de la línea
        (kg × costo por kg), no precio de referencia redondeado × piezas. Así
        lo recibido completo vale lo mismo que la línea, al centavo.

        Solo en MXN (moneda de la OC = moneda de la empresa) y sin impuestos;
        en otro caso, como Odoo. Lo que da Odoo sigue mandando si hay factura
        o un valor puesto a mano (eso se revisa antes que la OC). """
        valor = super()._get_value_from_quotation(quantity, at_date=at_date)
        linea = self.purchase_line_id
        if (
            not linea
            or not linea._importe_por_kg()
            or linea.tax_ids
            or linea.order_id.currency_id != linea.company_id.currency_id
            or not linea.product_uom_qty
            or not valor.get("quantity")
        ):
            return valor
        # product_uom_qty: piezas de la línea en la unidad del producto, la
        # misma en que viene `quantity`.
        valor["value"] = linea.price_subtotal * valor["quantity"] / linea.product_uom_qty
        return valor

    # --- Peso real desde la OC (Paso 8) ---

    def _es_recepcion_de_oc(self):
        self.ensure_one()
        return bool(self.purchase_line_id) and self.location_id.usage == "supplier"

    def _poner_kg_de_oc(self):
        """ Movimientos de recepción pendientes de una línea de OC de peso
        variable: Peso real = kg de la línea × piezas del movimiento ÷ piezas
        de la línea. Lo ya recibido (o cancelado) no se toca. """
        for movimiento in self:
            if movimiento.state in ("done", "cancel") or not movimiento._es_recepcion_de_oc():
                continue
            linea = movimiento.purchase_line_id
            if movimiento.product_id != linea.product_id:
                continue
            kg = linea._kg_para_movimiento(movimiento.product_qty)
            if kg is not None and movimiento.peso_real != kg:
                movimiento.peso_real = kg

    def _split(self, qty, restrict_partner_id=False):
        """ Recepción parcial: el movimiento que queda pendiente (backorder) y el
        que se recibe se reparten los kg de la OC en proporción a sus piezas
        (sin esto, el pendiente copiaría el peso completo). """
        vals_list = super()._split(qty, restrict_partner_id=restrict_partner_id)
        if vals_list and self._es_recepcion_de_oc() and self.product_id == self.purchase_line_id.product_id:
            linea = self.purchase_line_id
            for vals in vals_list:
                unidad = self.env["uom.uom"].browse(vals.get("product_uom") or self.product_uom.id)
                kg = linea._kg_para_movimiento(unidad._compute_quantity(vals["product_uom_qty"], self.product_id.uom_id))
                if kg is not None:
                    vals["peso_real"] = kg
            self._poner_kg_de_oc()
        return vals_list

    # --- Costo de compra al historial (Paso 6) ---

    def _action_done(self, cancel_backorder=False):
        movimientos = super()._action_done(cancel_backorder=cancel_backorder)
        movimientos._registrar_costo_de_compra()
        return movimientos

    def _costo_de_compra(self):
        """ Costo que este movimiento lleva al historial, o None.

        - Peso variable: costo por kg de la línea de OC (con kg y costo > 0).
          Sin ellos no hay costo: el precio unitario es por rollo y el
          historial guarda costo por kg.
        - Lo demás: precio unitario de la línea de OC, si es > 0. """
        linea = self.purchase_line_id
        if linea.order_id.currency_id != linea.company_id.currency_id:
            return None  # Solo MXN.
        if self.product_id.es_peso_variable:
            por_kg = linea._importe_por_kg()
            return por_kg[1] if por_kg else None
        return linea.price_unit if linea.price_unit > 0 else None

    def _registrar_costo_de_compra(self):
        """ Entradas desde proveedor ligadas a una OC, ya hechas: el costo de la
        línea de OC pasa al historial con fecha del día de validación (hora de
        México). Si esa variante ya tiene fila en esa fecha, se actualiza (gana
        el último); si el costo vigente ese día ya es el mismo, no se crea fila.

        Con sudo solo para buscar, crear o actualizar esas filas: quien valida
        la recepción no necesita permisos de costos. Nada de esto bloquea la
        validación: sin costo válido simplemente no se registra nada. """
        recepciones = self.filtered(
            lambda m: m.state == "done"
            and m.purchase_line_id
            and m.location_id.usage == "supplier"
            and m.location_dest_id.usage == "internal"
        ).sorted("id")
        if not recepciones:
            return
        Costo = self.env["duran.corte.costo"].sudo()
        precision = self.env["decimal.precision"].precision_get("Product Price")
        zona = pytz.timezone(ZONA_HORARIA_OPERACION)
        for movimiento in recepciones:
            costo = movimiento._costo_de_compra()
            if not costo:
                continue
            fecha = pytz.utc.localize(movimiento.date).astimezone(zona).date()
            producto = movimiento.product_id
            valores = {"costo": costo, "origen": "compra", "recepcion_id": movimiento.picking_id.id}
            misma_fecha = Costo.search([("product_id", "=", producto.id), ("fecha_desde", "=", fecha)], limit=1)
            if misma_fecha:
                if float_compare(misma_fecha.costo, costo, precision_digits=precision):
                    misma_fecha.write(valores)
                continue
            vigente = Costo._costos_en_fecha(producto, fecha).get(producto.id)
            if vigente is not None and not float_compare(vigente, costo, precision_digits=precision):
                continue
            Costo.create({"product_id": producto.id, "fecha_desde": fecha, **valores})
