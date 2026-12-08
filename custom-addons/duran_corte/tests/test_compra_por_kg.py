""" Paso 5 del corte: peso total y costo por kg en las líneas de orden de compra. """
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from odoo.addons.duran_peso_variable.tests.common import PesoVariableDatosPrueba


class CompraComun(PesoVariableDatosPrueba):
    """ Proveedor, rollo y bolsa con existencias (AVCO), comprador y
    administrador. Mezclar con TransactionCase. """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._sin_gastar_folios()
        cls.proveedor = cls.env["res.partner"].create({"name": "Proveedor prueba compra por kg"})
        categoria = cls.env["product.category"].create({
            "name": "Categoría prueba compra por kg", "property_cost_method": "average",
        })
        comunes = {
            "categ_id": categoria.id, "is_storable": True, "purchase_ok": True,
            "supplier_taxes_id": [Command.clear()], "taxes_id": [Command.clear()],
        }
        cls.rollo = cls.env["product.template"].create({
            "name": "Rollo prueba compra por kg", "es_peso_variable": True, "precio_por_kg": 60.0,
            **comunes,
        }).product_variant_id
        cls.bolsa = cls.env["product.template"].create({
            "name": "Bolsa prueba compra por kg", "list_price": 30.0, **comunes,
        }).product_variant_id
        cls.comprador = new_test_user(
            cls.env, login="comprador_kg", groups="base.group_user,purchase.group_purchase_user,stock.group_stock_user",
        )
        cls.admin = new_test_user(
            cls.env, login="admin_kg",
            groups="base.group_user,base.group_system,purchase.group_purchase_manager,stock.group_stock_manager",
        )

    # --- Ayudantes ---

    def _oc(self, lineas, usuario=None):
        """ lineas: [(producto, piezas, precio unitario, kg, costo por kg)] """
        env = self.env(user=usuario) if usuario else self.env
        return env["purchase.order"].create({
            "partner_id": self.proveedor.id,
            "order_line": [
                Command.create({
                    "product_id": producto.id, "product_qty": piezas, "price_unit": precio,
                    "kg_total": kg, "costo_kg": costo,
                })
                for producto, piezas, precio, kg, costo in lineas
            ],
        })

    def _linea(self, oc, producto):
        return oc.order_line.filtered(lambda l: l.product_id == producto)

    def _recibir(self, oc):
        self.assertEqual(len(oc.picking_ids), 1)
        return self._recibir_picking(oc.picking_ids)

    def _recibir_picking(self, picking):
        for move in picking.move_ids:
            move.write({"quantity": move.product_uom_qty, "picked": True})
        self.assertIs(picking.button_validate(), True)
        self.assertEqual(picking.state, "done")
        return picking



@tagged("post_install", "-at_install")
class TestCompraPorKg(CompraComun, TransactionCase):

    def test_criterio_rollos_y_bolsas(self):
        """ 15 rollos, 240 kg a $45/kg: $10,800.00. Las bolsas siguen igual. """
        oc = self._oc([(self.rollo, 15, 0.0, 240, 45), (self.bolsa, 100, 2.5, 0, 0)], usuario=self.comprador)
        rollos, bolsas = self._linea(oc, self.rollo), self._linea(oc, self.bolsa)
        self.assertEqual(rollos.price_subtotal, 10800.00)
        self.assertEqual(rollos.price_unit, 720.00)  # Referencia: 10,800 ÷ 15.
        self.assertTrue(rollos.usa_kg)
        self.assertEqual((bolsas.price_unit, bolsas.price_subtotal), (2.5, 250.0))
        self.assertFalse(bolsas.usa_kg)
        self.assertEqual(oc.amount_untaxed, 11050.00)
        self.assertEqual(oc.amount_total, 11050.00)

    def test_exacto_al_centavo_aunque_el_precio_no_divida(self):
        """ 100 kg × $45.67 = $4,567.00 en 7 rollos: el precio de referencia
        (652.43) × 7 daría 4,567.01; el subtotal y lo recibido son 4,567.00. """
        oc = self._oc([(self.rollo, 7, 0.0, 100, 45.67)])
        linea = self._linea(oc, self.rollo)
        self.assertEqual(linea.price_subtotal, 4567.00)
        self.assertEqual(linea.price_unit, 652.43)
        self.assertEqual(oc.amount_total, 4567.00)
        oc.button_confirm()
        picking = self._recibir(oc)
        self.assertAlmostEqual(picking.move_ids.value, 4567.00, places=2)

    def test_sin_kg_o_sin_costo_funciona_como_antes(self):
        oc = self._oc([(self.rollo, 10, 80.0, 0, 45)])
        linea = self._linea(oc, self.rollo)
        self.assertFalse(linea.usa_kg)
        self.assertEqual((linea.price_unit, linea.price_subtotal), (80.0, 800.0))
        linea.write({"kg_total": 150, "costo_kg": 0})
        self.assertEqual((linea.price_unit, linea.price_subtotal), (80.0, 800.0))
        linea.costo_kg = 40  # Ya con los dos: 150 × 40.
        self.assertEqual((linea.price_unit, linea.price_subtotal), (600.0, 6000.0))

    def test_kg_en_producto_sin_peso_variable_no_cuenta(self):
        oc = self._oc([(self.bolsa, 10, 3.0, 50, 45)])
        linea = self._linea(oc, self.bolsa)
        self.assertFalse(linea.usa_kg)
        self.assertEqual(linea.price_subtotal, 30.0)

    def test_cambiar_piezas_recalcula_la_referencia(self):
        oc = self._oc([(self.rollo, 15, 0.0, 240, 45)])
        linea = self._linea(oc, self.rollo)
        linea.product_qty = 16
        self.assertEqual(linea.price_subtotal, 10800.00)
        self.assertEqual(linea.price_unit, 675.00)

    def test_formulario_calcula_en_pantalla(self):
        with Form(self.env["purchase.order"].with_user(self.comprador)) as oc:
            oc.partner_id = self.proveedor
            with oc.order_line.new() as linea:
                linea.product_id = self.rollo
                linea.product_qty = 15
                linea.kg_total = 240
                linea.costo_kg = 45
                self.assertEqual(linea.price_unit, 720.00)
                self.assertEqual(linea.price_subtotal, 10800.00)
        self.assertEqual(oc.record.amount_total, 10800.00)

    def test_confirmada_solo_admin_cambia_kg_y_costo(self):
        oc = self._oc([(self.rollo, 15, 0.0, 240, 45), (self.bolsa, 100, 2.5, 0, 0)], usuario=self.comprador)
        oc.with_user(self.comprador).button_confirm()
        self.assertEqual(oc.state, "purchase")
        linea = self._linea(oc, self.rollo).with_user(self.comprador)
        self.assertFalse(linea.kg_editable)
        for vals in ({"kg_total": 250}, {"costo_kg": 50}):
            with self.assertRaises(AccessError):
                linea.write(vals)
        # Lo demás de la línea sí lo puede cambiar como siempre.
        self._linea(oc, self.bolsa).with_user(self.comprador).product_qty = 120
        # Tampoco puede agregar una línea nueva con kg en la OC confirmada.
        with self.assertRaises(AccessError):
            oc.with_user(self.comprador).write({"order_line": [Command.create({
                "product_id": self.rollo.id, "product_qty": 2, "kg_total": 30, "costo_kg": 45,
            })]})
        # El administrador sí, y la recepción pendiente toma el precio nuevo.
        linea_admin = linea.with_user(self.admin)
        self.assertTrue(linea_admin.kg_editable)
        linea_admin.write({"kg_total": 250})
        self.assertEqual(linea.price_subtotal, 11250.00)
        self.assertEqual(linea.price_unit, 750.00)
        self.assertEqual(linea.move_ids.price_unit, 750.00)

    def test_confirmada_cambiar_piezas_pasa_a_la_recepcion(self):
        oc = self._oc([(self.rollo, 15, 0.0, 240, 45)])
        oc.button_confirm()
        linea = self._linea(oc, self.rollo)
        linea.product_qty = 16
        self.assertEqual(linea.price_subtotal, 10800.00)
        self.assertEqual(linea.price_unit, 675.00)
        # Odoo agrega un movimiento por la pieza extra: todos con el precio nuevo.
        self.assertEqual(set(linea.move_ids.mapped("price_unit")), {675.00})
        self.assertEqual(sum(linea.move_ids.mapped("product_uom_qty")), 16)

    def test_sin_confirmar_cualquier_comprador_edita(self):
        oc = self._oc([(self.rollo, 15, 0.0, 240, 45)], usuario=self.comprador)
        linea = self._linea(oc, self.rollo).with_user(self.comprador)
        self.assertTrue(linea.kg_editable)
        linea.write({"kg_total": 250, "costo_kg": 44})
        self.assertEqual(linea.price_subtotal, 11000.00)

    def test_recepcion_inventario_y_valor(self):
        """ Se recibe y valida sin errores; el inventario sube por piezas como
        siempre y el valor de lo recibido es el subtotal de la línea. """
        oc = self._oc([(self.rollo, 15, 0.0, 240, 45), (self.bolsa, 100, 2.5, 0, 0)], usuario=self.comprador)
        oc.with_user(self.comprador).button_confirm()
        picking = self._recibir(oc.with_user(self.comprador))
        self.assertEqual(self.rollo.qty_available, 15)
        self.assertEqual(self.bolsa.qty_available, 100)
        movimiento_rollos = picking.move_ids.filtered(lambda m: m.product_id == self.rollo)
        movimiento_bolsas = picking.move_ids.filtered(lambda m: m.product_id == self.bolsa)
        self.assertAlmostEqual(movimiento_rollos.value, 10800.00, places=2)
        self.assertAlmostEqual(movimiento_bolsas.value, 250.00, places=2)
        self.assertEqual(self._linea(oc, self.rollo).qty_received, 15)
        # AVCO por rollo (pieza): costo promedio = 10,800 ÷ 15.
        self.assertAlmostEqual(self.rollo.standard_price, 720.00, places=2)
        self.assertAlmostEqual(self.bolsa.standard_price, 2.5, places=2)

    def test_recepcion_parcial(self):
        oc = self._oc([(self.rollo, 7, 0.0, 100, 45.67)])
        oc.button_confirm()
        picking = oc.picking_ids
        picking.move_ids.write({"quantity": 3, "picked": True})
        accion = picking.button_validate()
        Form(self.env[accion["res_model"]].with_context(accion["context"])).save().process()
        hecho = picking.move_ids.filtered(lambda m: m.state == "done")
        self.assertEqual(hecho.quantity, 3)
        self.assertAlmostEqual(hecho.value, 4567.00 * 3 / 7, places=2)
        resto = oc.picking_ids - picking
        self._recibir_picking(resto)
        self.assertAlmostEqual(sum(oc.picking_ids.move_ids.mapped("value")), 4567.00, places=2)
