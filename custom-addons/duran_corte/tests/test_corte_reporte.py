""" Paso 2 del corte: cálculo del Reporte de corte (sin guardar nada). """
from datetime import date, datetime, timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.duran_peso_variable.tests.common import PesoVariableDatosPrueba

DIA = date(2026, 3, 10)


@tagged("post_install", "-at_install")
class TestCorteReporte(PesoVariableDatosPrueba, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._crear_datos()
        cls.usuario_corte = new_test_user(
            cls.env, login="corte_reporte", groups="base.group_user,duran_corte.group_corte",
        )
        cls.usuario_sin_corte = new_test_user(cls.env, login="sin_corte_reporte", groups="base.group_user")
        cls.Reporte = cls.env["duran.corte.reporte"]

    # --- Ayudantes ---

    def _en_dia(self, registros, dia, hora_utc=18):
        """ Pone la fecha de validación de los movimientos en `dia` (México). """
        movimientos = registros.move_ids if registros._name == "stock.picking" else registros
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE stock_move SET date = %s WHERE id IN %s",
            (datetime.combine(dia, datetime.min.time()) + timedelta(hours=hora_utc), tuple(movimientos.ids)),
        )
        movimientos.invalidate_recordset(["date"])

    def _vender(self, lineas, pesos=(), dia=DIA):
        picking = self._entregar(self._orden(lineas), pesos=pesos)
        self._en_dia(picking, dia)
        return picking

    def _devolver(self, picking, producto, peso=0.0, cantidad=1, dia=DIA):
        asistente = self.env["stock.return.picking"].with_context(
            active_id=picking.id, active_model="stock.picking",
        ).create({})
        # Solo la primera línea del producto (los rollos van uno por línea).
        a_devolver = asistente.product_return_moves.filtered(lambda l: l.product_id == producto)[:1]
        for linea in asistente.product_return_moves:
            linea.quantity = cantidad if linea == a_devolver else 0
        devolucion = asistente._create_return()
        vals = {"quantity": cantidad, "picked": True}
        if producto.es_peso_variable:
            vals["peso_real"] = peso
        devolucion.move_ids.write(vals)
        devolucion.button_validate()
        self.assertEqual(devolucion.state, "done")
        self._en_dia(devolucion, dia)
        return devolucion

    def _costo(self, producto, desde, costo):
        self.env["duran.corte.costo"].create({"product_id": producto.id, "fecha_desde": desde, "costo": costo})

    def _filas(self, desde=DIA, hasta=DIA, **kwargs):
        resultado = self.Reporte._calcular(desde, hasta, **kwargs)
        return {fila["product_id"]: fila for fila in resultado["filas"]}, resultado

    def _cuadra(self, resultado):
        for fila in resultado["filas"] + [resultado["totales"]]:
            self.assertAlmostEqual(fila["gasto_casa"] + fila["reinversion"], fila["venta"], places=2)
            self.assertAlmostEqual(fila["reinversion"] - fila["costo_recuperado"], fila["ganancia"], places=2)

    # --- Pruebas ---

    def test_un_dia_cantidades_kg_y_venta(self):
        self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        self._vender([(self.normal, 1)], dia=DIA + timedelta(days=1))  # Otro día: no cuenta.
        filas, resultado = self._filas()
        self.assertEqual(set(filas), {self.rollo.id, self.normal.id})
        rollo, caja = filas[self.rollo.id], filas[self.normal.id]
        self.assertEqual((rollo["cantidad"], rollo["kg"], rollo["venta"]), (2.0, 3.5, 175.0))
        self.assertEqual((caja["cantidad"], caja["kg"], caja["venta"]), (3.0, 0.0, 90.0))
        self.assertEqual(resultado["totales"]["venta"], 265.0)
        self.assertEqual(resultado["rollos_incompletos"], 0)
        self._cuadra(resultado)

    def test_igual_que_productos_vendidos(self):
        self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        filas, _resultado = self._filas()
        vendidos = self.env["duran.productos.vendidos"].search([("dia", "=", DIA)])
        for renglon in vendidos:
            self.assertEqual(filas[renglon.product_id.id]["cantidad"], renglon.vendido_unidades)
            self.assertEqual(filas[renglon.product_id.id]["kg"], renglon.vendido_kg or 0.0)

    def test_dia_en_hora_de_mexico(self):
        """ A las 21:00 de México ya es otro día en UTC; cuenta en el de México. """
        picking = self._entregar(self._orden([(self.normal, 1)]))
        self._en_dia(picking, DIA + timedelta(days=1), hora_utc=3)
        filas, _resultado = self._filas()
        self.assertEqual(filas[self.normal.id]["cantidad"], 1.0)

    def test_devoluciones_restan(self):
        picking = self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        # El precio cambia después: la devolución resta al precio con que se entregó.
        self.plantilla_rollo.precio_por_kg = 60.0
        self._devolver(picking, self.rollo, peso=0.5)
        self._devolver(picking, self.normal)
        filas, resultado = self._filas()
        rollo, caja = filas[self.rollo.id], filas[self.normal.id]
        self.assertEqual((rollo["cantidad"], rollo["kg"], rollo["venta"]), (1.0, 3.0, 150.0))
        self.assertEqual((caja["cantidad"], caja["venta"]), (2.0, 60.0))
        self._cuadra(resultado)

    def test_devolucion_otro_dia_resta_ese_dia(self):
        picking = self._vender([(self.normal, 3)])
        self._devolver(picking, self.normal, dia=DIA + timedelta(days=1))
        filas, _resultado = self._filas()
        self.assertEqual(filas[self.normal.id]["cantidad"], 3.0)
        filas, _resultado = self._filas(DIA + timedelta(days=1), DIA + timedelta(days=1))
        self.assertEqual((filas[self.normal.id]["cantidad"], filas[self.normal.id]["venta"]), (-1.0, -30.0))

    def test_costo_por_dia_con_cambio_a_medio_rango(self):
        self._costo(self.rollo, DIA - timedelta(days=10), 20.0)
        self._costo(self.rollo, DIA + timedelta(days=1), 30.0)
        self._costo(self.normal, DIA, 10.0)
        self._vender([(self.rollo, 1), (self.normal, 2)], pesos=[1.5])
        self._vender([(self.rollo, 1), (self.normal, 1)], pesos=[2.0], dia=DIA + timedelta(days=2))
        filas, resultado = self._filas(DIA, DIA + timedelta(days=2))
        rollo, caja = filas[self.rollo.id], filas[self.normal.id]
        # Rollo: 1.5 kg × 20 (costo viejo) + 2.0 kg × 30 (costo nuevo).
        self.assertEqual(rollo["costo_recuperado"], 90.0)
        # Caja: por pieza, 3 × 10.
        self.assertEqual(caja["costo_recuperado"], 30.0)
        self.assertFalse(rollo["sin_costo"] or caja["sin_costo"])
        # El rango suma los dos días por variante.
        self.assertEqual((rollo["cantidad"], rollo["kg"], rollo["venta"]), (2.0, 3.5, 175.0))
        self.assertEqual((caja["cantidad"], caja["venta"]), (3.0, 90.0))
        self.assertEqual(resultado["totales"]["costo_recuperado"], 120.0)
        self._cuadra(resultado)

    def test_gasto_base_y_ganancia(self):
        self.normal.gasto_base = 5.0
        self._costo(self.normal, DIA, 10.0)
        self._vender([(self.normal, 3)])
        filas, resultado = self._filas()
        caja = filas[self.normal.id]
        self.assertEqual(
            (caja["gasto_base"], caja["gasto_casa"], caja["reinversion"], caja["ganancia"]),
            (5.0, 15.0, 75.0, 45.0),
        )
        self._cuadra(resultado)

        # Otro gasto base solo para el cálculo: el producto no cambia.
        filas, resultado = self._filas(gastos_base={self.normal.id: 28.0})
        caja = filas[self.normal.id]
        self.assertEqual((caja["gasto_casa"], caja["reinversion"], caja["ganancia"]), (84.0, 6.0, -24.0))
        self.assertEqual(self.normal.gasto_base, 5.0)
        self._cuadra(resultado)

    def test_sin_costo(self):
        self._costo(self.normal, DIA + timedelta(days=1), 10.0)  # Todavía no vigente.
        self._vender([(self.normal, 1)])
        filas, _resultado = self._filas()
        self.assertTrue(filas[self.normal.id]["sin_costo"])
        self.assertEqual(filas[self.normal.id]["costo_recuperado"], 0.0)

    def test_aviso_rollos_sin_peso_o_sin_precio(self):
        picking = self._vender([(self.rollo, 2)], pesos=[1.5, 2.0])
        self.env.flush_all()
        self.env.cr.execute("UPDATE stock_move SET precio_por_kg = NULL WHERE id = %s", (picking.move_ids[0].id,))
        _filas, resultado = self._filas()
        self.assertEqual(resultado["rollos_incompletos"], 1)

    def test_acceso(self):
        self._vender([(self.normal, 3)])
        hoy = DIA.isoformat()
        resultado = self.Reporte.with_user(self.usuario_corte).obtener_reporte(hoy, hoy)
        self.assertEqual(resultado["totales"]["venta"], 90.0)
        # La venta del movimiento sigue siendo solo del gerente de ventas.
        with self.assertRaises(AccessError):
            self.env["stock.move"].with_user(self.usuario_corte).search([], limit=1).read(["importe_entregado"])
        with self.assertRaises(AccessError):
            self.Reporte.with_user(self.usuario_sin_corte).obtener_reporte(hoy, hoy)

    def test_fechas(self):
        resultado = self.Reporte.obtener_reporte()
        self.assertEqual(resultado["fecha_desde"], resultado["fecha_hasta"])
        with self.assertRaises(UserError):
            self.Reporte.obtener_reporte("2026-03-10", "2026-03-09")

