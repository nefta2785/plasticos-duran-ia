from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare, float_round

# Campos del renglón que vienen del cálculo (no del Gasto base que se edita en
# pantalla). Al guardar se comparan con lo que se veía: si no coinciden, las
# ventas o los costos cambiaron después de pulsar Calcular.
CAMPOS_CALCULADOS = ("cantidad", "kg", "venta", "costo_recuperado")

GRUPO_EDITOR = "duran_corte.group_corte_editor"
# Lo único que el grupo Editor corrige en un renglón de un corte guardado.
CAMPOS_EDITABLES = ("gasto_base", "costo_recuperado")
TOTALES = ("cantidad", "kg", "venta", "gasto_casa", "costo_recuperado", "ganancia", "reinversion")


class DuranCorte(models.Model):
    """ Corte guardado (Corte › Cortes guardados): copia fija del Reporte de
    corte tal como se veía al pulsar "Guardar corte". No se recalcula: si
    después cambian costos, gastos base o ventas, el corte guardado sigue igual.

    Corte y administradores guardan y consultan. Solo el grupo "Corte: Editor"
    corrige, con guardar_cambios, el Gasto base y el Costo recuperado de cada
    renglón; cada corrección queda en duran.corte.cambio.

    Archivar/desarchivar (campo active) y eliminar, con las opciones estándar
    del menú Acciones: solo el grupo "Corte: Editor" (ACL de borrar y
    _has_field_access para escribir active). Un corte archivado no cuenta para
    el aviso de traslape. Al eliminar un corte se borran con él sus renglones y
    su historial de cambios. """
    _name = "duran.corte"
    _description = "Corte guardado"
    _order = "fecha_desde desc, fecha_hasta desc, id desc"

    active = fields.Boolean(string="Activo", default=True)
    fecha_desde = fields.Date(string="Desde", required=True, readonly=True)
    fecha_hasta = fields.Date(string="Hasta", required=True, readonly=True)
    usuario_id = fields.Many2one(
        "res.users", string="Guardado por", required=True, readonly=True, ondelete="restrict",
    )
    fecha_guardado = fields.Datetime(string="Guardado el", required=True, readonly=True)
    currency_id = fields.Many2one("res.currency", string="Moneda", required=True, readonly=True)
    linea_ids = fields.One2many("duran.corte.linea", "corte_id", string="Renglones", readonly=True)

    cantidad = fields.Float(string="Cantidad", digits=(16, 3), readonly=True)
    kg = fields.Float(string="Kg", digits=(16, 3), readonly=True)
    venta = fields.Monetary(string="Venta", readonly=True)
    gasto_casa = fields.Monetary(string="Gasto casa", readonly=True)
    costo_recuperado = fields.Monetary(string="Costo recuperado", readonly=True)
    ganancia = fields.Monetary(string="Ganancia", readonly=True)
    reinversion = fields.Monetary(string="Reinversión", readonly=True)
    rollos_incompletos = fields.Integer(
        string="Rollos sin peso o sin precio", readonly=True,
        help="Entregas de rollos del periodo sin peso real o sin precio por kg al guardar el corte.",
    )
    hay_sin_costo = fields.Boolean(string="Con variantes sin costo", readonly=True)
    cambio_ids = fields.One2many("duran.corte.cambio", "corte_id", string="Historial de cambios", readonly=True)
    editado_por_id = fields.Many2one("res.users", string="Editado por", compute="_compute_editado")
    editado_el = fields.Datetime(string="Editado el", compute="_compute_editado")

    _rango_valido = models.Constraint(
        "CHECK(fecha_desde <= fecha_hasta)",
        "La fecha «desde» no puede ser después de la fecha «hasta».",
    )

    @api.depends("cambio_ids")
    def _compute_editado(self):
        for corte in self:
            ultimo = corte.cambio_ids.sorted(lambda c: (c.fecha, c.id))[-1:]
            corte.editado_por_id = ultimo.usuario_id
            corte.editado_el = ultimo.fecha

    @api.model
    def _has_field_access(self, field, operation):
        """ Solo el grupo Editor escribe `active` (Archivar/Desarchivar). Para
        los demás Odoo lo marca de solo lectura, así que el menú Acciones no
        ofrece Archivar, y write() da error de acceso. """
        if field.name == "active" and operation == "write" and not self.env.su:
            return self.env.user.has_group(GRUPO_EDITOR)
        return super()._has_field_access(field, operation)

    def write(self, vals):
        # El Editor tiene permiso de escritura solo para archivar: el corte es
        # una copia fija y se corrige únicamente con guardar_cambios (sudo).
        if not self.env.su and set(vals) - {"active"}:
            raise AccessError(_("Los cortes guardados no se editan directamente."))
        return super().write(vals)

    @api.depends("fecha_desde", "fecha_hasta")
    def _compute_display_name(self):
        for corte in self:
            if not corte.fecha_desde or not corte.fecha_hasta:
                corte.display_name = _("Corte")
            elif corte.fecha_desde == corte.fecha_hasta:
                corte.display_name = _("Corte del %s", corte._fecha_texto(corte.fecha_desde))
            else:
                corte.display_name = _(
                    "Corte del %(desde)s al %(hasta)s",
                    desde=corte._fecha_texto(corte.fecha_desde), hasta=corte._fecha_texto(corte.fecha_hasta),
                )

    @api.model
    def _fecha_texto(self, fecha):
        return fecha.strftime("%d/%m/%Y")

    # ------------------------------------------------------------------
    # Desde el Reporte de corte

    @api.model
    def cortes_traslapados(self, fecha_desde, fecha_hasta):
        """ Cortes guardados que tienen al menos un día dentro del rango. """
        self.env["duran.corte.reporte"]._revisar_acceso()
        desde, hasta = fields.Date.to_date(fecha_desde), fields.Date.to_date(fecha_hasta)
        cortes = self.search([("fecha_desde", "<=", hasta), ("fecha_hasta", ">=", desde)])
        return [{
            "id": corte.id,
            "nombre": corte.display_name,
            "usuario": corte.usuario_id.name,
            "guardado": fields.Datetime.to_string(fields.Datetime.context_timestamp(corte, corte.fecha_guardado)),
        } for corte in cortes]

    @api.model
    def guardar_corte(self, fecha_desde, fecha_hasta, filas_pantalla, rollos_incompletos=0):
        """ Guarda el reporte del rango tal como se ve en pantalla.

        `filas_pantalla`: [{"product_id", "gasto_base", "cantidad", "kg",
        "venta", "costo_recuperado", "sin_costo"}, ...]. El Gasto base es el de
        la pantalla (puede ser distinto al del producto y no se escribe en él).
        El servidor vuelve a calcular con esos gastos base y, si cantidades,
        ventas o costos ya no coinciden con lo que se veía, no guarda y pide
        volver a calcular. """
        Reporte = self.env["duran.corte.reporte"]
        Reporte._revisar_acceso()
        desde, hasta = fields.Date.to_date(fecha_desde), fields.Date.to_date(fecha_hasta)
        if not desde or not hasta:
            raise UserError(_("Falta el rango de fechas del corte."))
        if desde > hasta:
            raise UserError(_("La fecha «desde» no puede ser después de la fecha «hasta»."))

        gastos_base = {}
        for fila in filas_pantalla:
            gasto = fila.get("gasto_base")
            if not isinstance(gasto, (int, float)) or isinstance(gasto, bool) or gasto < 0:
                raise UserError(_("Hay un Gasto base inválido: corrígelo antes de guardar."))
            gastos_base[fila["product_id"]] = float(gasto)

        resultado = Reporte._calcular(desde, hasta, gastos_base=gastos_base)
        if not resultado["filas"]:
            raise UserError(_("No hubo entregas ni devoluciones en este periodo: no hay corte que guardar."))
        if not self._coincide_con_pantalla(resultado, filas_pantalla, rollos_incompletos):
            raise UserError(_(
                "Las ventas o los costos cambiaron desde que pulsaste Calcular. "
                "Pulsa Calcular, revisa la tabla y vuelve a guardar."
            ))

        totales = resultado["totales"]
        corte = self.create({
            "fecha_desde": desde,
            "fecha_hasta": hasta,
            "usuario_id": self.env.user.id,
            "fecha_guardado": fields.Datetime.now(),
            "currency_id": self.env.company.currency_id.id,
            "cantidad": totales["cantidad"],
            "kg": totales["kg"],
            "venta": totales["venta"],
            "gasto_casa": totales["gasto_casa"],
            "costo_recuperado": totales["costo_recuperado"],
            "ganancia": totales["ganancia"],
            "reinversion": totales["reinversion"],
            "rollos_incompletos": resultado["rollos_incompletos"],
            "hay_sin_costo": any(fila["sin_costo"] for fila in resultado["filas"]),
            "linea_ids": [fields.Command.create({
                "secuencia": secuencia,
                "product_id": fila["product_id"],
                "plantilla_id": fila["plantilla_id"],
                "producto": fila["producto"],
                "medida": fila["medida"],
                "es_peso_variable": fila["es_peso_variable"],
                "cantidad": fila["cantidad"],
                "kg": fila["kg"],
                "venta": fila["venta"],
                "gasto_base": fila["gasto_base"],
                "gasto_casa": fila["gasto_casa"],
                "costo_recuperado": fila["costo_recuperado"],
                "sin_costo": fila["sin_costo"],
                "ganancia": fila["ganancia"],
                "reinversion": fila["reinversion"],
            }) for secuencia, fila in enumerate(resultado["filas"], start=1)],
        })
        return {"id": corte.id, "nombre": corte.display_name}

    @api.model
    def _coincide_con_pantalla(self, resultado, filas_pantalla, rollos_incompletos):
        if resultado["rollos_incompletos"] != rollos_incompletos:
            return False
        pantalla = {fila["product_id"]: fila for fila in filas_pantalla}
        if set(pantalla) != {fila["product_id"] for fila in resultado["filas"]}:
            return False
        for fila in resultado["filas"]:
            vista = pantalla[fila["product_id"]]
            if bool(vista.get("sin_costo")) != fila["sin_costo"]:
                return False
            for campo in CAMPOS_CALCULADOS:
                if float_compare(float(vista.get(campo) or 0.0), fila[campo], precision_digits=3):
                    return False
        return True

    # ------------------------------------------------------------------
    # Para la pantalla del corte guardado

    def obtener_corte(self):
        """ Los datos guardados con la misma forma que obtener_reporte. """
        self.ensure_one()
        self.check_access("read")
        moneda = self.currency_id
        return {
            "id": self.id,
            "nombre": self.display_name,
            "puede_editar": self.env.user.has_group(GRUPO_EDITOR),
            "fecha_desde": fields.Date.to_string(self.fecha_desde),
            "fecha_hasta": fields.Date.to_string(self.fecha_hasta),
            "usuario": self.usuario_id.name,
            "guardado": fields.Datetime.to_string(fields.Datetime.context_timestamp(self, self.fecha_guardado)),
            "moneda": {"simbolo": moneda.symbol, "decimales": moneda.decimal_places},
            "rollos_incompletos": self.rollos_incompletos,
            "totales": {campo: self[campo] for campo in (
                "cantidad", "kg", "venta", "gasto_casa", "costo_recuperado", "ganancia", "reinversion",
            )},
            "filas": [{
                "linea_id": linea.id,
                "product_id": linea.product_id.id,
                "plantilla_id": linea.plantilla_id.id,
                "producto": linea.producto,
                "medida": linea.medida or "",
                "es_peso_variable": linea.es_peso_variable,
                "cantidad": linea.cantidad,
                "kg": linea.kg,
                "venta": linea.venta,
                "gasto_base": linea.gasto_base,
                "gasto_casa": linea.gasto_casa,
                "costo_recuperado": linea.costo_recuperado,
                "sin_costo": linea.sin_costo,
                "costo_corregido": linea.costo_corregido,
                "sin_costo_original": linea.sin_costo_original,
                "ganancia": linea.ganancia,
                "reinversion": linea.reinversion,
            } for linea in self.linea_ids.sorted("secuencia")],
        }

    # ------------------------------------------------------------------
    # Corrección (grupo Corte: Editor)

    def guardar_cambios(self, cambios):
        """ Corrige renglones del corte. `cambios`: [{"linea_id",
        "gasto_base", "costo_recuperado"}, ...] con los valores nuevos.

        Por renglón recalcula Gasto casa = Cantidad × Gasto base,
        Reinversión = Venta − Gasto casa y Ganancia = Reinversión − Costo
        recuperado; luego los totales del corte. Cantidad, kg y venta no
        cambian. Cada campo que cambia queda en el historial; si nada cambia
        no se registra nada. Devuelve {"cambios": n}.

        Solo el grupo Editor (ser administrador no basta). El corte, sus
        renglones y el historial no tienen permiso de escritura para nadie:
        después de revisar el grupo, se escriben con sudo. """
        self.ensure_one()
        if not self.env.user.has_group(GRUPO_EDITOR):
            raise AccessError(_("Solo el grupo «Corte: Editor» puede corregir cortes guardados."))
        self.check_access("read")
        moneda = self.currency_id
        digitos_gasto = self.env["decimal.precision"].precision_get("Product Price")
        precision = {"gasto_base": digitos_gasto, "costo_recuperado": moneda.decimal_places}
        lineas = {linea.id: linea for linea in self.sudo().linea_ids}

        ahora = fields.Datetime.now()
        historial, por_linea = [], []
        for cambio in cambios:
            linea = lineas.get(cambio.get("linea_id"))
            if not linea:
                raise UserError(_("Ese renglón no es de este corte."))
            nuevos = {}
            for campo in CAMPOS_EDITABLES:
                valor = cambio.get(campo, linea[campo])
                if not isinstance(valor, (int, float)) or isinstance(valor, bool) or valor < 0:
                    raise UserError(_(
                        "«%(variante)s»: el Gasto base y el Costo recuperado deben ser números iguales o mayores a cero.",
                        variante=linea._nombre_variante(),
                    ))
                valor = float_round(float(valor), precision_digits=precision[campo])
                if float_compare(valor, linea[campo], precision_digits=precision[campo]):
                    nuevos[campo] = valor
                    historial.append({
                        "corte_id": self.id,
                        "linea_id": linea.id,
                        "variante": linea._nombre_variante(),
                        "campo": campo,
                        "valor_anterior": linea[campo],
                        "valor_nuevo": valor,
                        "usuario_id": self.env.user.id,
                        "fecha": ahora,
                    })
            if nuevos:
                por_linea.append((linea, nuevos))
        if not historial:
            return {"cambios": 0}

        for linea, nuevos in por_linea:
            linea.write(linea._valores_corregidos(nuevos))
        self.env["duran.corte.cambio"].sudo().create(historial)
        lineas_todas = self.sudo().linea_ids
        totales = {campo: sum(lineas_todas.mapped(campo)) for campo in TOTALES}
        for campo in ("cantidad", "kg"):
            totales[campo] = float_round(totales[campo], precision_digits=3)
        for campo in TOTALES[2:]:
            totales[campo] = moneda.round(totales[campo])
        totales["hay_sin_costo"] = any(lineas_todas.mapped("sin_costo"))
        self.sudo().write(totales)
        return {"cambios": len(historial)}


class DuranCorteLinea(models.Model):
    """ Un renglón (variante) de un corte guardado. Los nombres se copian al
    guardar para que el corte no cambie si después se renombra el producto. """
    _name = "duran.corte.linea"
    _description = "Renglón de corte guardado"
    _order = "corte_id, secuencia, id"

    corte_id = fields.Many2one("duran.corte", string="Corte", required=True, ondelete="cascade", index=True)
    secuencia = fields.Integer(string="Orden")
    currency_id = fields.Many2one(related="corte_id.currency_id")
    product_id = fields.Many2one("product.product", string="Variante", required=True, ondelete="restrict")
    plantilla_id = fields.Many2one("product.template", string="Producto (plantilla)", ondelete="restrict")
    producto = fields.Char(string="Producto", required=True)
    medida = fields.Char(string="Medida")
    es_peso_variable = fields.Boolean(string="Peso variable")
    cantidad = fields.Float(string="Cantidad", digits=(16, 3))
    kg = fields.Float(string="Kg", digits=(16, 3))
    venta = fields.Monetary(string="Venta")
    gasto_base = fields.Float(string="Gasto base usado", digits="Product Price")
    gasto_casa = fields.Monetary(string="Gasto casa")
    costo_recuperado = fields.Monetary(string="Costo recuperado")
    sin_costo = fields.Boolean(string="Sin costo")
    costo_corregido = fields.Boolean(
        string="Costo corregido", help="El Costo recuperado se corrigió a mano después de guardar el corte.",
    )
    sin_costo_original = fields.Boolean(
        string="Sin costo al guardar", help="Marca «sin costo» que tenía el renglón antes de corregir su costo.",
    )
    ganancia = fields.Monetary(string="Ganancia")
    reinversion = fields.Monetary(string="Reinversión")

    def _nombre_variante(self):
        self.ensure_one()
        return f"{self.producto} {self.medida}" if self.medida else self.producto

    def _valores_corregidos(self, nuevos):
        """ Valores a escribir en el renglón con `nuevos` (gasto_base y/o
        costo_recuperado), con lo que se deriva de ellos. """
        self.ensure_one()
        moneda = self.currency_id
        valores = dict(nuevos)
        gasto_base = valores.get("gasto_base", self.gasto_base)
        costo = valores.get("costo_recuperado", self.costo_recuperado)
        valores["gasto_casa"] = moneda.round(self.cantidad * gasto_base)
        valores["reinversion"] = moneda.round(self.venta - valores["gasto_casa"])
        valores["ganancia"] = moneda.round(valores["reinversion"] - costo)
        if "costo_recuperado" in nuevos:
            original = self.sin_costo_original if self.costo_corregido else self.sin_costo
            if costo > 0:
                # Costo puesto a mano: deja de estar "sin costo".
                valores.update(costo_corregido=True, sin_costo=False, sin_costo_original=original)
            else:
                # Costo regresado a cero: vuelve a la marca que tenía al guardar.
                valores.update(costo_corregido=False, sin_costo=original, sin_costo_original=False)
        return valores
