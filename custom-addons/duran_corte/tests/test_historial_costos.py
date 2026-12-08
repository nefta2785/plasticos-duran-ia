""" Paso 1b y 7: historial de costos e importación. Lo ve el grupo Corte;
crear, editar, borrar e importar: solo "Corte / Editor". """
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestHistorialCostos(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usuario_corte = new_test_user(
            cls.env, login="corte_historial", groups="base.group_user,duran_corte.group_corte",
        )
        # Administrador con Corte, sin Editor (como el papá en duranDEV).
        cls.usuario_admin = new_test_user(
            cls.env, login="admin_historial",
            groups="base.group_user,base.group_system,duran_corte.group_corte",
        )
        cls.usuario_solo_admin = new_test_user(
            cls.env, login="solo_admin_historial", groups="base.group_user,base.group_system",
        )
        cls.usuario_editor = new_test_user(
            cls.env, login="editor_historial", groups="base.group_user,duran_corte.group_corte_editor",
        )
        cls.rollo = cls.env["product.template"].create({
            "name": "Rollo historial", "es_peso_variable": True, "taxes_id": [Command.clear()],
        }).product_variant_id
        cls.caja = cls.env["product.template"].create({
            "name": "Caja historial", "taxes_id": [Command.clear()],
        }).product_variant_id
        cls.Costo = cls.env["duran.corte.costo"].with_user(cls.usuario_editor)

    def test_unidad_y_medida(self):
        filas = self.Costo.create([
            {"product_id": self.rollo.id, "fecha_desde": "2026-09-01", "costo": 40.0},
            {"product_id": self.caja.id, "fecha_desde": "2026-09-01", "costo": 8.0},
        ])
        self.assertEqual(filas.mapped("unidad"), ["kg", "pieza"])
        self.assertEqual(filas[0].medida, self.rollo.corte_medida)

    def test_costo_cero_o_negativo(self):
        for costo in (0.0, -5.0):
            with self.assertRaises(ValidationError):
                self.Costo.create({"product_id": self.caja.id, "fecha_desde": "2026-09-01", "costo": costo})
        fila = self.Costo.create({"product_id": self.caja.id, "fecha_desde": "2026-09-01", "costo": 8.0})
        with self.assertRaises(ValidationError):
            fila.costo = -1.0

    def test_editor_corrige_y_borra(self):
        fila = self.Costo.create({"product_id": self.caja.id, "fecha_desde": "2026-09-01", "costo": 8.0})
        fila.write({"costo": 9.5, "fecha_desde": "2026-09-02"})
        self.assertEqual((fila.costo, str(fila.fecha_desde)), (9.5, "2026-09-02"))
        fila.unlink()
        self.assertFalse(fila.exists())

    def test_menu_lo_ven_corte_y_editor(self):
        menu = self.env.ref("duran_corte.corte_menu_historial_costos")
        Menu = self.env["ir.ui.menu"]
        for usuario in (self.usuario_corte, self.usuario_admin, self.usuario_editor):
            self.assertIn(menu.id, Menu.with_user(usuario)._visible_menu_ids())
        # Administrador sin el grupo Corte: no lo ve.
        self.assertNotIn(menu.id, Menu.with_user(self.usuario_solo_admin)._visible_menu_ids())

    def test_corte_solo_lectura(self):
        """ Corte (aunque sea administrador): lee, pero no crea, edita, borra ni importa. """
        fila = self.Costo.create({"product_id": self.caja.id, "fecha_desde": "2026-09-01", "costo": 8.0})
        ids = self._ids_externos(self.caja)
        for usuario in (self.usuario_corte, self.usuario_admin, self.usuario_solo_admin):
            Costo = self.env["duran.corte.costo"].with_user(usuario)
            self.assertEqual(Costo.search([("id", "=", fila.id)]).costo, 8.0)
            with self.assertRaises(AccessError):
                Costo.create({"product_id": self.caja.id, "fecha_desde": "2026-09-02", "costo": 9.0})
            with self.assertRaises(AccessError):
                fila.with_user(usuario).costo = 1.0
            with self.assertRaises(AccessError):
                fila.with_user(usuario).unlink()
            with mute_logger("odoo.models"):
                resultado = Costo.load(["product_id/id", "fecha_desde", "costo"], [[ids[self.caja.id], "2026-09-03", "9"]])
            self.assertFalse(resultado["ids"])
        self.assertEqual(self.Costo.search_count([("product_id", "=", self.caja.id)]), 1)

    def _lista(self, usuario):
        arch = self.env["duran.corte.costo"].with_user(usuario).get_views([(False, "list")])["views"]["list"]["arch"]
        # Sin permiso, Odoo pone create="False" (etc.) en la etiqueta <list>.
        lista = etree.fromstring(arch)
        return {atributo: lista.get(atributo, "true").lower() != "false" for atributo in ("create", "edit", "delete")}

    def test_lista_sin_nuevo_ni_edicion_para_corte(self):
        todo = {"create": True, "edit": True, "delete": True}
        nada = {"create": False, "edit": False, "delete": False}
        self.assertEqual(self._lista(self.usuario_editor), todo)
        self.assertEqual(self._lista(self.usuario_corte), nada)
        self.assertEqual(self._lista(self.usuario_admin), nada)

    def _ids_externos(self, productos):
        """ Los mismos que crea la exportación de Odoo (__export__.…). """
        filas = productos.export_data(["id"])["datas"]
        return {producto.id: fila[0] for producto, fila in zip(productos, filas)}

    def _importar(self, filas):
        """ Como la importación nativa, con el ID externo que da la exportación. """
        return self.Costo.load(["product_id/id", "fecha_desde", "costo"], filas)

    def test_importar_por_id_externo(self):
        ids = self._ids_externos(self.rollo | self.caja)
        resultado = self._importar([
            [ids[self.rollo.id], "2026-09-01", "40"],
            [ids[self.caja.id], "2026-09-01", "8.5"],
        ])
        self.assertFalse(resultado["messages"])
        filas = self.Costo.browse(resultado["ids"])
        self.assertEqual(filas.mapped("product_id"), self.rollo | self.caja)
        self.assertEqual(filas.mapped("costo"), [40.0, 8.5])

    @mute_logger("odoo.sql_db", "odoo.models")
    def test_importar_duplicado_o_negativo_avisa(self):
        ids = self._ids_externos(self.caja)
        resultado = self._importar([
            [ids[self.caja.id], "2026-09-01", "8"],
            [ids[self.caja.id], "2026-09-01", "9"],
        ])
        self.assertFalse(resultado["ids"])
        self.assertIn("misma «Fecha desde»", " ".join(m["message"] for m in resultado["messages"]))

        resultado = self._importar([[ids[self.caja.id], "2026-09-05", "-3"]])
        self.assertFalse(resultado["ids"])
        self.assertIn("mayor a cero", " ".join(m["message"] for m in resultado["messages"]))
