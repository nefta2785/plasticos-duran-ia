""" Paso 3 del corte: guardar un corte y consultar los cortes guardados. """
from datetime import date, datetime, timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.duran_peso_variable.tests.common import PesoVariableDatosPrueba

DIA = date(2026, 3, 10)


class CortesComun(PesoVariableDatosPrueba):
    """ Datos y ayudantes de los cortes guardados (también los usa test_editar_cortes). """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._crear_datos()
        cls.usuario_corte = new_test_user(
            cls.env, login="corte_guardar", name="Raúl prueba", groups="base.group_user,duran_corte.group_corte",
        )
        cls.usuario_sin_corte = new_test_user(cls.env, login="sin_corte_guardar", groups="base.group_user")
        cls.admin = new_test_user(cls.env, login="admin_cortes", groups="base.group_user,base.group_system")
        cls.normal.gasto_base = 2.0
        cls.rollo.gasto_base = 1.0
        for producto, costo in ((cls.rollo, 20.0), (cls.normal, 10.0)):
            cls.env["duran.corte.costo"].create({"product_id": producto.id, "fecha_desde": DIA, "costo": costo})

    # --- Ayudantes ---

    def _vender(self, lineas, pesos=(), dia=DIA):
        picking = self._entregar(self._orden(lineas), pesos=pesos)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE stock_move SET date = %s WHERE id IN %s",
            (datetime.combine(dia, datetime.min.time()) + timedelta(hours=18), tuple(picking.move_ids.ids)),
        )
        picking.move_ids.invalidate_recordset(["date"])
        return picking

    def _pantalla(self, desde=DIA, hasta=DIA, usuario=None, gastos=None):
        """ Lo que la pantalla recibe y, con los gastos base cambiados, lo que
        manda al guardar. """
        usuario = usuario or self.usuario_corte
        datos = self.env["duran.corte.reporte"].with_user(usuario).obtener_reporte(str(desde), str(hasta))
        filas = []
        for fila in datos["filas"]:
            fila = dict(fila)
            if gastos and fila["product_id"] in gastos:
                fila["gasto_base"] = gastos[fila["product_id"]]
            filas.append({campo: fila[campo] for campo in (
                "product_id", "gasto_base", "cantidad", "kg", "venta", "costo_recuperado", "sin_costo",
            )})
        return datos, filas

    def _guardar(self, desde=DIA, hasta=DIA, usuario=None, gastos=None):
        usuario = usuario or self.usuario_corte
        datos, filas = self._pantalla(desde, hasta, usuario, gastos)
        resultado = self.env["duran.corte"].with_user(usuario).guardar_corte(
            str(desde), str(hasta), filas, datos["rollos_incompletos"],
        )
        return self.env["duran.corte"].browse(resultado["id"])


@tagged("post_install", "-at_install")
class TestCortesGuardados(CortesComun, TransactionCase):

    def test_guarda_la_tabla_y_quien(self):
        self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        corte = self._guardar()
        self.assertEqual((corte.fecha_desde, corte.fecha_hasta), (DIA, DIA))
        self.assertEqual(corte.usuario_id, self.usuario_corte)
        self.assertTrue(corte.fecha_guardado)
        self.assertEqual(corte.display_name, "Corte del 10/03/2026")
        # Caja: 3 × $30 = $90; gasto casa 3 × 2 = 6; costo 3 × 10 = 30.
        # Rollo: 3.5 kg × $50 = $175; gasto casa 2 × 1 = 2; costo 3.5 × 20 = 70.
        caja = corte.linea_ids.filtered(lambda l: l.product_id == self.normal)
        self.assertEqual(
            (caja.cantidad, caja.venta, caja.gasto_base, caja.gasto_casa, caja.costo_recuperado,
             caja.reinversion, caja.ganancia),
            (3.0, 90.0, 2.0, 6.0, 30.0, 84.0, 54.0),
        )
        rollo = corte.linea_ids.filtered(lambda l: l.product_id == self.rollo)
        self.assertEqual((rollo.kg, rollo.venta, rollo.costo_recuperado, rollo.ganancia), (3.5, 175.0, 70.0, 103.0))
        self.assertEqual(
            (corte.venta, corte.gasto_casa, corte.costo_recuperado, corte.reinversion, corte.ganancia),
            (265.0, 8.0, 100.0, 257.0, 157.0),
        )
        self.assertFalse(corte.hay_sin_costo)
        self.assertEqual(corte.rollos_incompletos, 0)

    def test_igual_al_reporte(self):
        """ Al abrirlo sale la misma tabla que se veía en el reporte. """
        self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        datos, _filas = self._pantalla()
        corte = self._guardar()
        guardado = corte.with_user(self.usuario_corte).obtener_corte()
        extra = ("linea_id", "costo_corregido", "sin_costo_original")  # Para la edición (Paso 4).
        self.assertEqual([{k: v for k, v in f.items() if k not in extra} for f in guardado["filas"]], datos["filas"])
        self.assertEqual(guardado["totales"], datos["totales"])
        self.assertEqual(guardado["rollos_incompletos"], datos["rollos_incompletos"])

    def test_no_se_recalcula(self):
        """ Cambian costos, gasto base y ventas después: el corte guardado no cambia. """
        self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        corte = self._guardar()
        antes = corte.obtener_corte()
        self.env["duran.corte.costo"].search([("product_id", "=", self.normal.id)]).write({"costo": 99.0})
        self.normal.gasto_base = 7.0
        self.plantilla_rollo.precio_por_kg = 80.0
        self._vender([(self.normal, 5)])
        self.env.invalidate_all()
        self.assertEqual(corte.obtener_corte(), antes)
        # El reporte sí cambia.
        datos, _filas = self._pantalla()
        self.assertNotEqual(datos["totales"], antes["totales"])

    def test_gasto_base_de_pantalla_no_toca_el_producto(self):
        self._vender([(self.normal, 3)])
        corte = self._guardar(gastos={self.normal.id: 5.5})
        linea = corte.linea_ids
        self.assertEqual((linea.gasto_base, linea.gasto_casa, linea.reinversion), (5.5, 16.5, 73.5))
        self.assertEqual(self.normal.gasto_base, 2.0)

    def test_sin_costo_y_rollos_incompletos_se_guardan(self):
        self.env["duran.corte.costo"].search([("product_id", "=", self.rollo.id)]).unlink()
        self._vender([(self.rollo, 1)], pesos=[0.0])
        corte = self._guardar()
        self.assertTrue(corte.linea_ids.sin_costo)
        self.assertTrue(corte.hay_sin_costo)
        self.assertEqual(corte.rollos_incompletos, 1)

    def test_si_cambio_algo_despues_de_calcular_no_guarda(self):
        self._vender([(self.normal, 3)])
        datos, filas = self._pantalla()
        self._vender([(self.normal, 1)])  # Otra venta del mismo día después de Calcular.
        with self.assertRaisesRegex(UserError, "cambiaron desde que pulsaste Calcular"):
            self.env["duran.corte"].with_user(self.usuario_corte).guardar_corte(
                str(DIA), str(DIA), filas, datos["rollos_incompletos"],
            )
        self.assertFalse(self.env["duran.corte"].search([("fecha_desde", "=", DIA)]))

    def test_gasto_base_invalido_y_periodo_vacio(self):
        self._vender([(self.normal, 3)])
        datos, filas = self._pantalla()
        filas[0]["gasto_base"] = -1
        Corte = self.env["duran.corte"].with_user(self.usuario_corte)
        with self.assertRaisesRegex(UserError, "Gasto base inválido"):
            Corte.guardar_corte(str(DIA), str(DIA), filas, 0)
        otro_dia = str(DIA + timedelta(days=5))
        with self.assertRaisesRegex(UserError, "no hay corte que guardar"):
            Corte.guardar_corte(otro_dia, otro_dia, [], 0)

    def test_traslapes(self):
        self._vender([(self.normal, 3)])
        self._vender([(self.normal, 1)], dia=DIA + timedelta(days=1))
        primero = self._guardar(DIA, DIA + timedelta(days=1))
        Corte = self.env["duran.corte"].with_user(self.usuario_corte)
        traslapes = Corte.cortes_traslapados(str(DIA + timedelta(days=1)), str(DIA + timedelta(days=3)))
        self.assertEqual([t["id"] for t in traslapes], [primero.id])
        self.assertEqual(traslapes[0]["usuario"], "Raúl prueba")
        self.assertEqual(traslapes[0]["nombre"], "Corte del 10/03/2026 al 11/03/2026")
        self.assertFalse(Corte.cortes_traslapados(str(DIA + timedelta(days=2)), str(DIA + timedelta(days=3))))
        self.assertFalse(Corte.cortes_traslapados(str(DIA - timedelta(days=3)), str(DIA - timedelta(days=1))))
        # Sin bloqueo: se puede guardar otro corte con un día repetido.
        segundo = self._guardar(DIA + timedelta(days=1), DIA + timedelta(days=1))
        self.assertEqual(
            {t["id"] for t in Corte.cortes_traslapados(str(DIA), str(DIA + timedelta(days=1)))},
            {primero.id, segundo.id},
        )

    def test_corte_no_edita_ni_borra(self):
        self._vender([(self.normal, 3)])
        corte = self._guardar().with_user(self.usuario_corte)
        self.assertEqual(corte.venta, 90.0)  # Puede consultarlo.
        with self.assertRaises(AccessError):
            corte.write({"venta": 1.0})
        with self.assertRaises(AccessError):
            corte.unlink()
        with self.assertRaises(AccessError):
            corte.linea_ids.write({"gasto_base": 0.0})
        with self.assertRaises(AccessError):
            corte.linea_ids.unlink()

    def test_admin_consulta_y_guarda_pero_no_edita(self):
        self._vender([(self.normal, 3)])
        corte = self._guardar(usuario=self.admin).with_user(self.admin)
        self.assertEqual(corte.usuario_id, self.admin)
        self.assertEqual(corte.obtener_corte()["totales"]["venta"], 90.0)
        with self.assertRaises(AccessError):
            corte.write({"venta": 1.0})
        with self.assertRaises(AccessError):
            corte.unlink()

    def test_sin_grupo_no_guarda_ni_consulta(self):
        self._vender([(self.normal, 3)])
        corte = self._guardar()
        with self.assertRaises(AccessError):
            self.env["duran.corte"].with_user(self.usuario_sin_corte).guardar_corte(str(DIA), str(DIA), [], 0)
        with self.assertRaises(AccessError):
            self.env["duran.corte"].with_user(self.usuario_sin_corte).cortes_traslapados(str(DIA), str(DIA))
        with self.assertRaises(AccessError):
            corte.with_user(self.usuario_sin_corte).obtener_corte()

    def test_menu_y_vistas_de_solo_lectura(self):
        menu = self.env.ref("duran_corte.corte_menu_cortes_guardados")
        visibles = self.env["ir.ui.menu"].with_user(self.usuario_corte)._visible_menu_ids()
        self.assertIn(menu.id, visibles)
        self.assertNotIn(menu.id, self.env["ir.ui.menu"].with_user(self.usuario_sin_corte)._visible_menu_ids())
        Corte = self.env["duran.corte"].with_user(self.usuario_corte)
        for tipo in ("list", "form"):
            arch = Corte.get_views([(False, tipo)])["views"][tipo]["arch"].lower()
            self.assertIn('edit="0"', arch.replace("false", "0"))
            self.assertIn('delete="0"', arch.replace("false", "0"))
