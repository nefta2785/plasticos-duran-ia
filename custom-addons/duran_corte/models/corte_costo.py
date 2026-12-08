from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class DuranCorteCosto(models.Model):
    """ Costo de compra de una variante a partir de una fecha.

    El costo vigente de una variante en una fecha es el de la fila con la
    mayor `fecha_desde` que no pase de esa fecha. """
    _name = "duran.corte.costo"
    _description = "Costo de compra por variante"
    _order = "product_id, fecha_desde desc"
    _rec_name = "product_id"

    product_id = fields.Many2one(
        "product.product", string="Producto", required=True, ondelete="restrict", index=True,
    )
    es_peso_variable = fields.Boolean(related="product_id.product_tmpl_id.es_peso_variable")
    medida = fields.Char(related="product_id.corte_medida", string="Medida")
    unidad = fields.Char(
        string="Unidad", compute="_compute_unidad",
        help="kg si el producto es de peso variable (costo por kg); pieza en los demás.",
    )
    fecha_desde = fields.Date(
        string="Fecha desde", required=True, default=fields.Date.context_today,
        help="El costo cuenta desde este día (inclusive) hasta el día anterior al siguiente costo.",
    )
    costo = fields.Float(
        string="Costo", required=True, digits="Product Price",
        help="Por kg si el producto es de peso variable; por pieza en los demás.",
    )

    # Solo informativos. Lo capturado a mano o importado es "Manual"; lo que
    # registra la validación de una recepción de compra es "Orden de compra".
    origen = fields.Selection(
        [("manual", "Manual"), ("compra", "Orden de compra")],
        string="Origen", required=True, default="manual", readonly=True,
    )
    recepcion_id = fields.Many2one(
        "stock.picking", string="Recepción", readonly=True, ondelete="set null",
        help="Recepción de proveedor cuya validación registró este costo.",
    )

    _producto_fecha_unica = models.Constraint(
        "UNIQUE(product_id, fecha_desde)",
        "Esa variante ya tiene un costo con esa misma «Fecha desde». Cada variante solo puede tener "
        "un costo por fecha: corrige el que ya existe o usa otra fecha.",
    )

    @api.depends("es_peso_variable")
    def _compute_unidad(self):
        for fila in self:
            fila.unidad = _("kg") if fila.es_peso_variable else _("pieza")

    @api.constrains("costo")
    def _check_costo_positivo(self):
        for fila in self:
            if fila.costo <= 0:
                raise ValidationError(_(
                    "El costo de «%(producto)s» con fecha %(fecha)s debe ser mayor a cero. "
                    "Si al importar dejaste filas con el Costo vacío, quítalas del archivo.",
                    producto=fila.product_id.display_name, fecha=fila.fecha_desde,
                ))

    @api.model
    def _costos_en_fecha(self, productos, fecha):
        """ {product_id: costo} vigente en `fecha` para cada variante de
        `productos` que tenga costo; las que no tienen no aparecen. """
        costos = {}
        if not productos:
            return costos
        filas = self.search(
            [("product_id", "in", productos.ids), ("fecha_desde", "<=", fecha)],
            order="product_id, fecha_desde desc",
        )
        for fila in filas:
            costos.setdefault(fila.product_id.id, fila.costo)
        return costos
