from odoo import _, api, fields, models
from odoo.exceptions import UserError


class DuranCorteCambio(models.Model):
    """ Historial de cambios de un corte guardado: un registro por campo
    corregido. Solo lo crea duran.corte.guardar_cambios; nadie lo edita ni lo
    borra (ni administradores). Se borra solo junto con su corte, cuando el
    grupo Editor elimina el corte (ondelete cascade en la base). """
    _name = "duran.corte.cambio"
    _description = "Cambio en un corte guardado"
    _order = "fecha desc, id desc"

    corte_id = fields.Many2one("duran.corte", string="Corte", required=True, readonly=True,
                               ondelete="cascade", index=True)
    linea_id = fields.Many2one("duran.corte.linea", string="Renglón", required=True, readonly=True,
                               ondelete="cascade")
    variante = fields.Char(string="Variante", required=True, readonly=True)
    campo = fields.Selection(
        [("gasto_base", "Gasto base"), ("costo_recuperado", "Costo de compra recuperado")],
        string="Campo", required=True, readonly=True,
    )
    valor_anterior = fields.Float(string="Valor anterior", digits=(16, 2), readonly=True)
    valor_nuevo = fields.Float(string="Valor nuevo", digits=(16, 2), readonly=True)
    usuario_id = fields.Many2one("res.users", string="Quién", required=True, readonly=True, ondelete="restrict")
    fecha = fields.Datetime(string="Cuándo", required=True, readonly=True)

    def write(self, vals):
        raise UserError(_("El historial de cambios de un corte no se puede modificar."))

    @api.ondelete(at_uninstall=False)
    def _unlink_nunca(self):
        raise UserError(_("El historial de cambios de un corte no se puede borrar."))
