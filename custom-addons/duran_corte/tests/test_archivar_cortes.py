""" Archivar, desarchivar y eliminar cortes guardados con el menú Acciones
estándar de Odoo: solo el grupo "Corte: Editor" (no basta ser administrador). """
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_cortes_guardados import DIA, CortesComun


@tagged("post_install", "-at_install")
class TestArchivarCortes(CortesComun, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.editor = new_test_user(
            cls.env, login="editor_archivar", groups="base.group_user,duran_corte.group_corte_editor",
        )
        # Como Raúl en duranDEV: Corte y administrador, sin Editor.
        cls.corte_admin = new_test_user(
            cls.env, login="corte_admin_archivar",
            groups="base.group_user,base.group_system,duran_corte.group_corte",
        )
        cls.sin_editor = (cls.usuario_corte, cls.corte_admin, cls.admin)

    def setUp(self):
        super().setUp()
        self._vender([(self.normal, 3)])
        self.corte = self._guardar()

    def test_editor_archiva_desarchiva_y_elimina(self):
        Corte = self.env["duran.corte"].with_user(self.editor)
        self.corte.with_user(self.editor).action_archive()
        self.assertFalse(self.corte.active)
        self.assertNotIn(self.corte, Corte.search([]))
        self.assertIn(self.corte, Corte.search([("active", "=", False)]))  # Filtro Archivados.
        self.corte.with_user(self.editor).action_unarchive()
        self.assertTrue(self.corte.active)
        self.assertIn(self.corte, Corte.search([]))
        # Eliminar, también con historial de cambios: se borra con el corte.
        linea = self.corte.linea_ids[0]
        self.corte.with_user(self.editor).guardar_cambios([{"linea_id": linea.id, "gasto_base": 4.0}])
        cambios, lineas = self.corte.cambio_ids, self.corte.linea_ids
        self.assertTrue(cambios)
        self.corte.with_user(self.editor).unlink()
        self.assertFalse(self.corte.exists() or lineas.exists() or cambios.exists())

    def test_archivado_no_avisa_traslape(self):
        Corte = self.env["duran.corte"].with_user(self.usuario_corte)
        self.assertEqual([t["id"] for t in Corte.cortes_traslapados(str(DIA), str(DIA))], [self.corte.id])
        self.corte.with_user(self.editor).action_archive()
        self.assertFalse(Corte.cortes_traslapados(str(DIA), str(DIA)))

    def test_sin_editor_no_archiva_ni_elimina(self):
        """ Corte, Corte con administrador (como Raúl) y administrador: error de acceso por RPC. """
        archivado = self._guardar()
        archivado.with_user(self.editor).action_archive()
        for usuario in self.sin_editor:
            corte = self.corte.with_user(usuario)
            for intento in (corte.action_archive, lambda: corte.write({"active": False}), corte.unlink,
                            archivado.with_user(usuario).action_unarchive,
                            lambda: archivado.with_user(usuario).write({"active": True})):
                with self.assertRaises(AccessError):
                    intento()
        self.assertTrue(self.corte.exists() and self.corte.active)
        self.assertFalse(archivado.active)

    def test_editor_solo_escribe_active(self):
        with self.assertRaises(AccessError):
            self.corte.with_user(self.editor).write({"venta": 1.0, "active": False})
        self.assertEqual((self.corte.venta, self.corte.active), (90.0, True))

    def test_engrane_solo_editor(self):
        """ El menú Acciones muestra Archivar si `active` no es de solo lectura
        para el usuario, y Eliminar si la vista no trae delete="False". """
        def vistas(usuario):
            datos = self.env["duran.corte"].with_user(usuario).get_views(
                [(False, "list"), (False, "form"), (False, "search")])
            return datos["views"], datos["models"]["duran.corte"]["fields"]

        views, campos = vistas(self.editor)
        self.assertFalse(campos["active"]["readonly"])
        for tipo in ("list", "form"):
            self.assertNotIn('delete="false"', views[tipo]["arch"].lower())
        self.assertIn('name="archivados"', views["search"]["arch"])
        for usuario in (self.usuario_corte, self.corte_admin):
            views, campos = vistas(usuario)
            self.assertTrue(campos["active"]["readonly"])
            for tipo in ("list", "form"):
                self.assertIn('delete="false"', views[tipo]["arch"].lower())
            self.assertNotIn('name="archivados"', views["search"]["arch"])
