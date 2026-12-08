""" Paso 8 del corte: el Peso real de la recepción sale de los kg de la OC. """
from lxml import etree

from odoo import Command
from odoo.tests import Form, TransactionCase, tagged

from .test_compra_por_kg import CompraComun


@tagged("post_install", "-at_install")
class TestPesoDeOc(CompraComun, TransactionCase):

    def _confirmada(self, lineas):
        oc = self._oc(lineas)
        oc.button_confirm()
        return oc

    def _movimiento(self, picking, producto):
        return picking.move_ids.filtered(lambda m: m.product_id == producto)

    def _recibir_parcial(self, picking, cantidades):
        """ cantidades: {producto: piezas}; lo demás queda en backorder. """
        for move in picking.move_ids:
            move.write({"quantity": cantidades.get(move.product_id, move.product_uom_qty), "picked": True})
        accion = picking.button_validate()
        Form(self.env[accion["res_model"]].with_context(accion["context"])).save().process()
        return picking.backorder_ids

    # --- Pruebas ---

    def test_recepcion_completa_trae_los_kg(self):
        oc = self._confirmada([(self.rollo, 15, 0.0, 240, 45), (self.bolsa, 100, 12.5, 0, 0)])
        picking = oc.picking_ids
        self.assertEqual(self._movimiento(picking, self.rollo).peso_real, 240)
        self.assertEqual(self._movimiento(picking, self.bolsa).peso_real, 0)
        self._recibir_picking(picking)
        rollos = self._movimiento(picking, self.rollo)
        self.assertEqual(rollos.peso_real, 240)
        # El valor y el costo registrado no cambian (Pasos 5 y 6).
        self.assertAlmostEqual(rollos.value, 10800.00, places=2)
        fila = self.env["duran.corte.costo"].search([("product_id", "=", self.rollo.id)])
        self.assertEqual(fila.costo, 45.0)

    def test_parcial_y_backorder_reparten_los_kg(self):
        oc = self._confirmada([(self.rollo, 15, 0.0, 240, 45)])
        picking = oc.picking_ids
        backorder = self._recibir_parcial(picking, {self.rollo: 5})
        recibido = self._movimiento(picking, self.rollo)
        pendiente = self._movimiento(backorder, self.rollo)
        self.assertEqual((recibido.state, recibido.quantity, recibido.peso_real), ("done", 5, 80))
        self.assertEqual((pendiente.product_uom_qty, pendiente.peso_real), (10, 160))
        self.assertAlmostEqual(recibido.value, 3600.00, places=2)
        # Otro parcial del backorder: 4 y 6 rollos.
        segundo = self._recibir_parcial(backorder, {self.rollo: 4})
        self.assertEqual(self._movimiento(backorder, self.rollo).peso_real, 64)
        self.assertEqual(self._movimiento(segundo, self.rollo).peso_real, 96)
        self._recibir_picking(segundo)
        total = sum(oc.picking_ids.move_ids.mapped("peso_real"))
        self.assertAlmostEqual(total, 240, places=3)
        self.assertAlmostEqual(sum(oc.picking_ids.move_ids.mapped("value")), 10800.00, places=2)

    def test_sin_kg_no_llena_nada(self):
        oc = self._confirmada([(self.rollo, 10, 300.0, 0, 0), (self.rollo, 5, 300.0, 0, 45)])
        self.assertEqual(oc.picking_ids.move_ids.mapped("peso_real"), [0.0, 0.0])

    def test_cambiar_kg_en_oc_confirmada_solo_cambia_lo_pendiente(self):
        oc = self._confirmada([(self.rollo, 15, 0.0, 240, 45)])
        picking = oc.picking_ids
        backorder = self._recibir_parcial(picking, {self.rollo: 5})
        self._linea(oc, self.rollo).with_user(self.admin).kg_total = 300
        self.assertEqual(self._movimiento(picking, self.rollo).peso_real, 80)  # Ya recibido.
        self.assertEqual(self._movimiento(backorder, self.rollo).peso_real, 200)  # 300 × 10 ÷ 15.

    def test_mas_piezas_en_oc_confirmada(self):
        oc = self._confirmada([(self.rollo, 15, 0.0, 240, 45)])
        self._linea(oc, self.rollo).product_qty = 16
        movimientos = oc.picking_ids.move_ids
        self.assertAlmostEqual(sum(movimientos.mapped("peso_real")), 240, places=3)
        self.assertEqual(sorted(movimientos.mapped("peso_real")), [15.0, 225.0])

    def test_recepcion_sin_oc_igual_que_antes(self):
        tipo = self.env["stock.picking.type"].search(
            [("code", "=", "incoming"), ("company_id", "=", self.env.company.id)], limit=1,
        )
        proveedor = self.env.ref("stock.stock_location_suppliers")
        picking = self.env["stock.picking"].create({
            "picking_type_id": tipo.id,
            "location_id": proveedor.id,
            "location_dest_id": tipo.default_location_dest_id.id,
            "move_ids": [Command.create({
                "product_id": self.rollo.id, "product_uom_qty": 3,
                "location_id": proveedor.id, "location_dest_id": tipo.default_location_dest_id.id,
            })],
        })
        picking.action_confirm()
        movimiento = picking.move_ids
        self.assertEqual(movimiento.peso_real, 0)
        movimiento.peso_real = 47.5  # Se captura a mano como siempre.
        self._recibir_picking(picking)
        self.assertEqual(movimiento.peso_real, 47.5)

    def test_vista_solo_lectura_en_recepcion_de_oc(self):
        arch = self.env["stock.picking"].get_views([(False, "form")])["views"]["form"]["arch"]
        campo = etree.fromstring(arch).xpath("//field[@name='move_ids']/list/field[@name='peso_real']")[0]
        self.assertEqual(campo.get("readonly"), "purchase_line_id and location_usage == 'supplier'")

    def test_devolucion_a_proveedor_no_cambia(self):
        oc = self._confirmada([(self.rollo, 15, 0.0, 240, 45)])
        picking = self._recibir_picking(oc.picking_ids)
        asistente = self.env["stock.return.picking"].with_context(
            active_id=picking.id, active_model="stock.picking",
        ).create({})
        asistente.product_return_moves.quantity = 2
        devolucion = asistente._create_return()
        self.assertEqual(devolucion.move_ids.peso_real, 0)  # Como hoy (duran_peso_variable).
        self.assertNotEqual(devolucion.move_ids.location_usage, "supplier")
