""" Paso 4 del corte: el grupo "Corte: Editor" corrige cortes guardados. """
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_cortes_guardados import DIA, CortesComun


@tagged("post_install", "-at_install")
class TestEditarCortes(CortesComun, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.editor = new_test_user(
            cls.env, login="editor_cortes", name="Nefta prueba",
            groups="base.group_user,duran_corte.group_corte_editor",
        )

    def setUp(self):
        super().setUp()
        # Caja 3 × $30 (gasto base 2, costo 10); rollo 3.5 kg × $50 (gasto base 1, costo 20).
        self._vender([(self.rollo, 2), (self.normal, 3)], pesos=[1.5, 2.0])
        self.corte = self._guardar()
        self.caja = self.corte.linea_ids.filtered(lambda l: l.product_id == self.normal)
        self.linea_rollo = self.corte.linea_ids.filtered(lambda l: l.product_id == self.rollo)

    def _editar(self, cambios, usuario=None, corte=None):
        corte = (corte or self.corte).with_user(usuario or self.editor)
        return corte.guardar_cambios([{"linea_id": linea.id, **valores} for linea, valores in cambios])

    def _cuadra(self, registros):
        for r in registros:
            self.assertAlmostEqual(r.gasto_casa + r.reinversion, r.venta, places=2)
            self.assertAlmostEqual(r.venta - r.gasto_casa - r.costo_recuperado, r.ganancia, places=2)
            self.assertAlmostEqual(r.costo_recuperado + r.ganancia, r.reinversion, places=2)

    def test_grupo_editor_no_asignado_ni_implicado(self):
        grupo = self.env.ref("duran_corte.group_corte_editor")
        self.assertIn(self.env.ref("duran_corte.group_corte"), grupo.implied_ids)
        self.assertNotIn(grupo, self.env.ref("base.group_system").all_implied_ids)
        self.assertFalse(self.admin.has_group("duran_corte.group_corte_editor"))
        self.assertTrue(self.editor.has_group("duran_corte.group_corte"))

    def test_editor_corrige_y_recalcula(self):
        resultado = self._editar([
            (self.caja, {"gasto_base": 4.0, "costo_recuperado": 30.0}),
            (self.linea_rollo, {"gasto_base": 1.0, "costo_recuperado": 80.5}),
        ])
        self.assertEqual(resultado, {"cambios": 2})
        # Caja: gasto casa 3 × 4 = 12; reinversión 90 − 12 = 78; ganancia 78 − 30 = 48.
        self.assertEqual(
            (self.caja.gasto_base, self.caja.gasto_casa, self.caja.reinversion, self.caja.ganancia),
            (4.0, 12.0, 78.0, 48.0),
        )
        # Rollo: gasto casa 2; reinversión 173; ganancia 173 − 80.50 = 92.50.
        self.assertEqual((self.linea_rollo.costo_recuperado, self.linea_rollo.ganancia), (80.5, 92.5))
        self.assertTrue(self.linea_rollo.costo_corregido)
        # Cantidad, kg y venta no cambian.
        self.assertEqual((self.caja.cantidad, self.caja.venta, self.linea_rollo.kg), (3.0, 90.0, 3.5))
        self.assertEqual(
            (self.corte.venta, self.corte.gasto_casa, self.corte.costo_recuperado,
             self.corte.reinversion, self.corte.ganancia),
            (265.0, 14.0, 110.5, 251.0, 140.5),
        )
        self._cuadra(list(self.corte.linea_ids) + [self.corte])
        # La pantalla del corte recibe los valores corregidos.
        datos = self.corte.with_user(self.usuario_corte).obtener_corte()
        self.assertEqual(datos["totales"]["ganancia"], 140.5)
        self.assertFalse(datos["puede_editar"])
        self.assertTrue(self.corte.with_user(self.editor).obtener_corte()["puede_editar"])

    def test_historial_y_editado_por(self):
        self._editar([(self.caja, {"gasto_base": 4.0, "costo_recuperado": 30.0})])  # Solo cambia el gasto base.
        cambio = self.corte.cambio_ids
        self.assertEqual(len(cambio), 1)
        self.assertEqual(
            (cambio.linea_id, cambio.campo, cambio.valor_anterior, cambio.valor_nuevo, cambio.usuario_id),
            (self.caja, "gasto_base", 2.0, 4.0, self.editor),
        )
        self.assertEqual(cambio.variante, self.caja.producto)
        self.assertTrue(cambio.fecha)
        self.assertEqual((self.corte.editado_por_id, self.corte.editado_el), (self.editor, cambio.fecha))
        # El historial se ve como Corte y como administrador.
        self.assertEqual(self.corte.with_user(self.usuario_corte).cambio_ids.valor_nuevo, 4.0)
        self.assertEqual(self.corte.with_user(self.admin).cambio_ids.valor_nuevo, 4.0)

    def test_historial_no_se_edita_ni_borra(self):
        self._editar([(self.caja, {"costo_recuperado": 33.0})])
        cambio = self.corte.cambio_ids
        for usuario in (self.editor, self.admin, self.usuario_corte):
            for intento in (lambda: cambio.with_user(usuario).write({"valor_nuevo": 1.0}),
                            lambda: cambio.with_user(usuario).unlink()):
                with self.assertRaises(UserError):  # AccessError es subclase de UserError.
                    intento()
            with self.assertRaises(AccessError):
                self.env["duran.corte.cambio"].with_user(usuario).create({
                    "corte_id": self.corte.id, "linea_id": self.caja.id, "variante": "x",
                    "campo": "gasto_base", "usuario_id": usuario.id, "fecha": cambio.fecha,
                })
        # Ni con superusuario.
        with self.assertRaisesRegex(UserError, "no se puede modificar"):
            cambio.sudo().write({"valor_nuevo": 1.0})
        with self.assertRaisesRegex(UserError, "no se puede borrar"):
            cambio.sudo().unlink()
        with self.assertRaisesRegex(UserError, "no se borran"):
            self.corte.sudo().unlink()

    def test_sin_costo_pasa_a_costo_corregido(self):
        self.env["duran.corte.costo"].search([("product_id", "=", self.normal.id)]).unlink()
        corte = self._guardar(DIA, DIA)
        linea = corte.linea_ids.filtered(lambda l: l.product_id == self.normal)
        self.assertTrue(linea.sin_costo and corte.hay_sin_costo)
        self._editar([(linea, {"costo_recuperado": 25.0})], corte=corte)
        self.assertEqual((linea.sin_costo, linea.costo_corregido), (False, True))
        self.assertFalse(corte.hay_sin_costo)
        fila = next(f for f in corte.obtener_corte()["filas"] if f["linea_id"] == linea.id)
        self.assertEqual((fila["sin_costo"], fila["costo_corregido"]), (False, True))
        # Si el costo se regresa a cero, vuelve a "sin costo".
        self._editar([(linea, {"costo_recuperado": 0})], corte=corte)
        self.assertEqual((linea.sin_costo, linea.costo_corregido), (True, False))
        self.assertTrue(corte.hay_sin_costo)

    def test_sin_cambios_no_registra(self):
        resultado = self._editar([(self.caja, {"gasto_base": 2.0, "costo_recuperado": 30.0})])
        self.assertEqual(resultado, {"cambios": 0})
        self.assertFalse(self.corte.cambio_ids)
        self.assertFalse(self.corte.editado_por_id)

    def test_validaciones(self):
        for valores in ({"gasto_base": -1}, {"costo_recuperado": -0.5}, {"gasto_base": "abc"}):
            with self.assertRaisesRegex(UserError, "iguales o mayores a cero"):
                self._editar([(self.caja, valores)])
        otro = self._guardar(DIA, DIA)
        with self.assertRaisesRegex(UserError, "no es de este corte"):
            self._editar([(otro.linea_ids[0], {"gasto_base": 5.0})])
        self.assertFalse(self.corte.cambio_ids)
        self.assertEqual(self.caja.gasto_base, 2.0)

    def test_sin_grupo_editor_no_edita(self):
        """ Corte y administradores (aunque sean administradores) consultan pero no editan. """
        for usuario in (self.usuario_corte, self.admin):
            with self.assertRaisesRegex(AccessError, "Corte: Editor"):
                self._editar([(self.caja, {"gasto_base": 9.0})], usuario=usuario)
            with self.assertRaises(AccessError):
                self.caja.with_user(usuario).write({"gasto_base": 9.0})
            with self.assertRaises(AccessError):
                self.corte.with_user(usuario).write({"venta": 1.0})
        # El editor tampoco escribe directo: solo con guardar_cambios.
        with self.assertRaises(AccessError):
            self.caja.with_user(self.editor).write({"venta": 1.0})
        with self.assertRaises(AccessError):
            self.corte.with_user(self.editor).unlink()
        self.assertEqual(self.caja.gasto_base, 2.0)

    def test_otros_cortes_no_cambian(self):
        otro = self._guardar(DIA, DIA)
        antes = otro.obtener_corte()
        self._editar([(self.caja, {"gasto_base": 7.0, "costo_recuperado": 1.0})])
        self.env.invalidate_all()
        self.assertEqual(otro.obtener_corte(), antes)
        self.assertFalse(otro.cambio_ids)
