""" Paso 6 del corte: el costo de la OC pasa al historial al validar la recepción. """
from datetime import date, datetime, timedelta

import pytz

from odoo import Command
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from odoo.addons.duran_captura_tianguis.models.captura import ZONA_HORARIA_OPERACION

from .test_compra_por_kg import CompraComun


def hoy_mexico():
    return datetime.now(pytz.timezone(ZONA_HORARIA_OPERACION)).date()


@tagged("post_install", "-at_install")
class TestCostoDeCompra(CompraComun, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Costo = cls.env["duran.corte.costo"]
        # Valida recepciones: compras e inventario, sin administrador ni Corte.
        cls.almacenista = new_test_user(
            cls.env, login="almacenista_costo",
            groups="base.group_user,purchase.group_purchase_user,stock.group_stock_user",
        )

    def _filas(self, producto):
        return self.Costo.search([("product_id", "=", producto.id)])

    def _comprar_y_recibir(self, lineas, usuario=None):
        oc = self._oc(lineas)
        oc.button_confirm()
        picking = oc.picking_ids
        if usuario:
            picking = picking.with_user(usuario)
        return oc, self._recibir_picking(picking)

    # --- Pruebas ---

    def test_criterio_rollos_y_bolsas(self):
        oc, picking = self._comprar_y_recibir(
            [(self.rollo, 15, 0.0, 240, 45), (self.bolsa, 100, 12.5, 0, 0)],
        )
        rollo, bolsa = self._filas(self.rollo), self._filas(self.bolsa)
        self.assertEqual(len(rollo), 1)
        self.assertEqual(
            (rollo.costo, rollo.origen, rollo.recepcion_id, rollo.fecha_desde),
            (45.0, "compra", picking, hoy_mexico()),
        )
        self.assertEqual((bolsa.costo, bolsa.origen, bolsa.recepcion_id), (12.5, "compra", picking))

    def test_usuario_sin_permisos_de_costos(self):
        self.assertFalse(self.almacenista.has_group("base.group_system"))
        self._comprar_y_recibir([(self.bolsa, 10, 12.5, 0, 0)], usuario=self.almacenista)
        self.assertEqual(self._filas(self.bolsa).costo, 12.5)
        # Y sigue sin poder tocar el historial por su cuenta.
        self.assertFalse(self.Costo.with_user(self.almacenista).has_access("create"))

    def test_recepcion_sin_oc_no_crea_fila(self):
        tipo = self.env["stock.picking.type"].search(
            [("code", "=", "incoming"), ("company_id", "=", self.env.company.id)], limit=1,
        )
        picking = self.env["stock.picking"].create({
            "picking_type_id": tipo.id,
            "partner_id": self.proveedor.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": tipo.default_location_dest_id.id,
            "move_ids": [Command.create({
                "product_id": self.bolsa.id, "product_uom_qty": 5, "price_unit": 12.5,
                "location_id": self.env.ref("stock.stock_location_suppliers").id,
                "location_dest_id": tipo.default_location_dest_id.id,
            })],
        })
        picking.action_confirm()
        self._recibir_picking(picking)
        self.assertFalse(self._filas(self.bolsa))

    def test_sin_costo_no_crea_fila_ni_bloquea(self):
        # Bolsa a $0; rollo sin kg (su precio es por rollo, no por kg); rollo con kg y costo 0.
        self._comprar_y_recibir([(self.bolsa, 10, 0.0, 0, 0), (self.rollo, 5, 300.0, 0, 0)])
        self._comprar_y_recibir([(self.rollo, 5, 300.0, 80, 0)])
        self.assertFalse(self._filas(self.bolsa))
        self.assertFalse(self._filas(self.rollo))

    def test_mismo_dia_otro_costo_actualiza(self):
        _oc1, primera = self._comprar_y_recibir([(self.bolsa, 10, 12.5, 0, 0)])
        _oc2, segunda = self._comprar_y_recibir([(self.bolsa, 10, 13.0, 0, 0)])
        fila = self._filas(self.bolsa)
        self.assertEqual(len(fila), 1)
        self.assertEqual((fila.costo, fila.recepcion_id), (13.0, segunda))
        self.assertNotEqual(primera, segunda)

    def test_mismo_dia_fila_manual_se_actualiza(self):
        manual = self.Costo.create({"product_id": self.bolsa.id, "fecha_desde": hoy_mexico(), "costo": 11.0})
        self.assertEqual(manual.origen, "manual")
        _oc, picking = self._comprar_y_recibir([(self.bolsa, 10, 12.5, 0, 0)])
        self.assertEqual(self._filas(self.bolsa), manual)
        self.assertEqual((manual.costo, manual.origen, manual.recepcion_id), (12.5, "compra", picking))

    def test_mismo_costo_vigente_no_crea_fila(self):
        anterior = self.Costo.create({
            "product_id": self.rollo.id, "fecha_desde": hoy_mexico() - timedelta(days=10), "costo": 45.0,
        })
        self._comprar_y_recibir([(self.rollo, 15, 0.0, 240, 45)])
        self.assertEqual(self._filas(self.rollo), anterior)
        self.assertEqual(anterior.origen, "manual")

    def test_otro_costo_vigente_crea_fila_nueva(self):
        anterior = self.Costo.create({
            "product_id": self.rollo.id, "fecha_desde": hoy_mexico() - timedelta(days=10), "costo": 40.0,
        })
        self._comprar_y_recibir([(self.rollo, 15, 0.0, 240, 45)])
        filas = self._filas(self.rollo)
        self.assertEqual(len(filas), 2)
        self.assertEqual(anterior.costo, 40.0)
        self.assertEqual((filas - anterior).costo, 45.0)

    def test_parcial_y_backorder_cada_validacion(self):
        oc = self._oc([(self.bolsa, 10, 12.5, 0, 0)])
        oc.button_confirm()
        picking = oc.picking_ids
        picking.move_ids.write({"quantity": 4, "picked": True})
        accion = picking.button_validate()
        Form(self.env[accion["res_model"]].with_context(accion["context"])).save().process()
        fila = self._filas(self.bolsa)
        self.assertEqual((fila.costo, fila.recepcion_id), (12.5, picking))
        # El administrador cambia el precio antes de recibir el resto: el mismo
        # día, la fila se actualiza con el costo de la segunda validación.
        self._linea(oc, self.bolsa).price_unit = 14.0
        backorder = oc.picking_ids - picking
        self._recibir_picking(backorder)
        self.assertEqual(self._filas(self.bolsa), fila)
        self.assertEqual((fila.costo, fila.recepcion_id), (14.0, backorder))

    def test_devolucion_a_proveedor_no_registra(self):
        _oc, picking = self._comprar_y_recibir([(self.bolsa, 10, 12.5, 0, 0)])
        fila = self._filas(self.bolsa)
        fila.costo = 99.0  # Para notar si la devolución lo tocara.
        asistente = self.env["stock.return.picking"].with_context(
            active_id=picking.id, active_model="stock.picking",
        ).create({})
        asistente.product_return_moves.quantity = 3
        devolucion = asistente._create_return()
        self._recibir_picking(devolucion)
        self.assertTrue(devolucion.move_ids.purchase_line_id)
        self.assertEqual(self._filas(self.bolsa), fila)
        self.assertEqual(fila.costo, 99.0)

    def test_fecha_es_dia_de_mexico(self):
        """ Validada a las 03:00 UTC del 10 de marzo = 21:00 del 9 en México. """
        _oc, picking = self._comprar_y_recibir([(self.bolsa, 10, 12.5, 0, 0)])
        self._filas(self.bolsa).unlink()
        picking.move_ids.date = datetime(2026, 3, 10, 3, 0)
        picking.move_ids._registrar_costo_de_compra()
        self.assertEqual(self._filas(self.bolsa).fecha_desde, date(2026, 3, 9))

    def test_reporte_usa_el_costo_desde_la_recepcion(self):
        hoy = hoy_mexico()
        ayer = hoy - timedelta(days=1)
        self.Costo.create({"product_id": self.bolsa.id, "fecha_desde": hoy - timedelta(days=30), "costo": 10.0})
        self._comprar_y_recibir([(self.bolsa, 10, 12.5, 0, 0)])
        cliente = self.env["res.partner"].create({"name": "Cliente prueba costo de compra"})
        for dia in (ayer, hoy):
            orden = self.env["sale.order"].create({
                "partner_id": cliente.id,
                "order_line": [Command.create({"product_id": self.bolsa.id, "product_uom_qty": 2})],
            })
            orden.action_confirm()
            entrega = self._entregar(orden)
            self.env.flush_all()
            self.env.cr.execute(
                "UPDATE stock_move SET date = %s WHERE id IN %s",
                (datetime.combine(dia, datetime.min.time()) + timedelta(hours=18), tuple(entrega.move_ids.ids)),
            )
            entrega.move_ids.invalidate_recordset(["date"])
        Reporte = self.env["duran.corte.reporte"]
        for dia, costo in ((ayer, 20.0), (hoy, 25.0)):  # 2 piezas × costo vigente
            fila = next(f for f in Reporte._calcular(dia, dia)["filas"] if f["product_id"] == self.bolsa.id)
            self.assertAlmostEqual(fila["costo_recuperado"], costo, places=2)
