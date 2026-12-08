""" Paso 1 del corte: gasto base por variante y costos de compra con fecha. """
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestBasesCostos(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usuario_corte = new_test_user(
            cls.env, login="corte_prueba", groups="base.group_user,duran_corte.group_corte",
        )
        # Administrador con Corte pero sin Editor: ya no registra costos.
        cls.usuario_admin = new_test_user(
            cls.env, login="admin_corte_prueba",
            groups="base.group_user,base.group_system,duran_corte.group_corte",
        )
        cls.usuario_editor = new_test_user(
            cls.env, login="editor_corte_prueba", groups="base.group_user,duran_corte.group_corte_editor",
        )
        cls.rollo = cls.env["product.template"].create({
            "name": "Rollo prueba corte", "es_peso_variable": True, "precio_por_kg": 50.0,
            "taxes_id": [Command.clear()],
        }).product_variant_id
        cls.caja = cls.env["product.template"].create({
            "name": "Caja prueba corte", "list_price": 30.0, "taxes_id": [Command.clear()],
        }).product_variant_id
        cls.hoy = fields.Date.context_today(cls.env["duran.corte.costo"])

    def _costo(self, producto, dias, costo):
        return self.env["duran.corte.costo"].with_user(self.usuario_editor).create({
            "product_id": producto.id, "fecha_desde": self.hoy + timedelta(days=dias), "costo": costo,
        })

    def test_corte_edita_gasto_base(self):
        caja = self.caja.with_user(self.usuario_corte)
        caja.gasto_base = 2.5
        self.assertEqual(self.caja.gasto_base, 2.5)

    def test_corte_no_edita_otros_campos_de_variante(self):
        with self.assertRaises(AccessError):
            self.caja.with_user(self.usuario_corte).write({"default_code": "X1"})
        with self.assertRaises(AccessError):
            self.caja.with_user(self.usuario_corte).write({"gasto_base": 1.0, "barcode": "123"})

    def test_corte_lee_pero_no_crea_ni_edita_costos(self):
        """ Grupo Corte, aunque sea administrador: solo lee los costos. """
        fila = self._costo(self.caja, -1, 10.0)
        for usuario in (self.usuario_corte, self.usuario_admin):
            Costo = self.env["duran.corte.costo"].with_user(usuario)
            self.assertEqual(Costo.browse(fila.id).costo, 10.0)
            with self.assertRaises(AccessError):
                Costo.create({"product_id": self.caja.id, "costo": 12.0})
            with self.assertRaises(AccessError):
                fila.with_user(usuario).costo = 11.0
            with self.assertRaises(AccessError):
                fila.with_user(usuario).unlink()
            self.assertEqual(fila.costo, 10.0)

    def test_editor_crea_edita_y_borra_costos(self):
        fila = self._costo(self.caja, -1, 10.0)
        fila.with_user(self.usuario_editor).costo = 11.0
        self.assertEqual(fila.costo, 11.0)
        fila.with_user(self.usuario_editor).unlink()
        self.assertFalse(fila.exists())

    def test_editor_edita_gasto_base_y_ve_costo_vigente(self):
        self._costo(self.caja, -1, 10.0)
        caja = self.caja.with_user(self.usuario_editor)
        caja.gasto_base = 3.0
        self.assertEqual((caja.gasto_base, caja.corte_costo_vigente), (3.0, 10.0))

    def test_costo_vigente_es_el_de_mayor_fecha_hasta_hoy(self):
        self.assertEqual(self.rollo.corte_costo_vigente, 0.0)
        self._costo(self.rollo, -30, 40.0)
        self._costo(self.rollo, -5, 42.0)
        self._costo(self.rollo, 3, 99.0)  # Todavía no entra en vigor.
        self.rollo.invalidate_recordset(["corte_costo_vigente"])
        self.assertEqual(self.rollo.with_user(self.usuario_corte).corte_costo_vigente, 42.0)

        # El Editor registra un costo nuevo con fecha de hoy.
        self._costo(self.rollo, 0, 45.0)
        self.rollo.invalidate_recordset(["corte_costo_vigente"])
        self.assertEqual(self.rollo.corte_costo_vigente, 45.0)

    def test_costos_en_otra_fecha(self):
        self._costo(self.rollo, -30, 40.0)
        self._costo(self.rollo, -5, 42.0)
        self._costo(self.caja, -10, 8.0)
        Costo = self.env["duran.corte.costo"]
        productos = self.rollo | self.caja
        self.assertEqual(Costo._costos_en_fecha(productos, self.hoy - timedelta(days=31)), {})
        self.assertEqual(
            Costo._costos_en_fecha(productos, self.hoy - timedelta(days=10)),
            {self.rollo.id: 40.0, self.caja.id: 8.0},
        )
        self.assertEqual(Costo._costos_en_fecha(productos, self.hoy - timedelta(days=5))[self.rollo.id], 42.0)

    def test_no_dos_costos_misma_fecha(self):
        self._costo(self.caja, 0, 8.0)
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError):
            self._costo(self.caja, 0, 9.0)

    def _botones_lista(self, usuario):
        vista = self.env.ref("duran_corte.bases_costos_view_list")
        arch = self.env["product.product"].with_user(usuario).get_views([(vista.id, "list")])["views"]["list"]["arch"]
        return "action_corte_registrar_costo" in arch, 'name="corte_costo_vigente"' in arch

    def test_boton_registrar_costo_solo_editor(self):
        self.assertEqual(self._botones_lista(self.usuario_editor), (True, True))
        # Corte (aunque sea administrador): ve el costo vigente, no el botón.
        self.assertEqual(self._botones_lista(self.usuario_corte), (False, True))
        self.assertEqual(self._botones_lista(self.usuario_admin), (False, True))

    def test_boton_registrar_costo(self):
        accion = self.caja.with_user(self.usuario_editor).action_corte_registrar_costo()
        self.assertEqual(accion["res_model"], "duran.corte.costo")
        self.assertEqual(accion["context"]["default_product_id"], self.caja.id)
