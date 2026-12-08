from collections import defaultdict
from datetime import datetime

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, float_round

from odoo.addons.duran_captura_tianguis.models.captura import ZONA_HORARIA_OPERACION

GRUPOS_REPORTE = ("duran_corte.group_corte", "base.group_system")
MAX_DIAS = 400


class DuranCorteReporte(models.AbstractModel):
    """ Reporte de corte (Corte › Reporte de corte). Solo lectura: calcula y
    devuelve los renglones; no guarda nada.

    Movimientos: los mismos que "Productos vendidos"
    (duran.productos.vendidos): entregas validadas al cliente de una venta que
    no son devolución, menos las devoluciones validadas del cliente. El día es
    el de calendario en México en que se validó el movimiento.

    - Unidades: cantidad_entregada (un rollo = 1).
    - Kg: peso_real, solo en productos de peso variable.
    - Venta: importe_entregado de la entrega. Una devolución resta:
        * peso variable: peso real devuelto × precio por kg congelado en la
          entrega que devuelve, con el descuento de la línea (el
          importe_entregado de un rollo devuelto es 0 porque el precio por kg
          solo se congela en la salida al cliente);
        * lo demás: su propio importe_entregado (cantidad × precio de la línea).

    La venta se lee con SQL directo de la columna guardada: el campo
    importe_entregado sigue siendo solo del gerente de ventas en el resto de
    Odoo; aquí solo se ven totales por variante y solo los grupos Corte y
    administradores pueden pedir el reporte. """
    _name = "duran.corte.reporte"
    _description = "Reporte de corte"

    @api.model
    def _revisar_acceso(self):
        if not any(self.env.user.has_group(grupo) for grupo in GRUPOS_REPORTE):
            raise AccessError(_("No tienes permiso para ver el reporte de corte."))

    @api.model
    def _hoy(self):
        return datetime.now(pytz.timezone(ZONA_HORARIA_OPERACION)).date()

    @api.model
    def obtener_reporte(self, fecha_desde=None, fecha_hasta=None):
        """ Para la pantalla. Fechas en texto AAAA-MM-DD; sin fecha, hoy. """
        self._revisar_acceso()
        hoy = self._hoy()
        desde = fields.Date.to_date(fecha_desde) or hoy
        hasta = fields.Date.to_date(fecha_hasta) or hoy
        if desde > hasta:
            raise UserError(_("La fecha «desde» no puede ser después de la fecha «hasta»."))
        if (hasta - desde).days >= MAX_DIAS:
            raise UserError(_("El periodo es muy largo: elige como máximo %s días.", MAX_DIAS))
        resultado = self._calcular(desde, hasta)
        resultado.update({
            "fecha_desde": fields.Date.to_string(desde),
            "fecha_hasta": fields.Date.to_string(hasta),
            "moneda": {
                "simbolo": self.env.company.currency_id.symbol,
                "decimales": self.env.company.currency_id.decimal_places,
            },
        })
        return resultado

    # ------------------------------------------------------------------
    # Cálculo

    @api.model
    def _calcular(self, desde, hasta, gastos_base=None):
        """ {"filas": [...], "totales": {...}, "rollos_incompletos": n}.

        `gastos_base` ({product_id: gasto}) sustituye al gasto base del
        producto en el cálculo (no se escribe en el producto). """
        gastos_base = gastos_base or {}
        por_dia = self._movimientos_por_dia(desde, hasta)

        productos = self.env["product.product"].browse(sorted({p for p, _dia in por_dia})).with_context(
            active_test=False,
        )
        Costo = self.env["duran.corte.costo"]
        costos_por_dia = {
            dia: Costo._costos_en_fecha(productos, dia) for dia in sorted({dia for _p, dia in por_dia})
        }

        acumulado = defaultdict(lambda: {"cantidad": 0.0, "kg": 0.0, "venta": 0.0, "costo": 0.0, "sin_costo": False})
        for (producto_id, dia), valores in por_dia.items():
            producto = productos.browse(producto_id)
            fila = acumulado[producto_id]
            fila["cantidad"] += valores["cantidad"]
            fila["kg"] += valores["kg"]
            fila["venta"] += valores["venta"]
            costo = costos_por_dia[dia].get(producto_id)
            if costo is None:
                fila["sin_costo"] = True
                continue
            base = valores["kg"] if producto.product_tmpl_id.es_peso_variable else valores["cantidad"]
            fila["costo"] += base * costo

        moneda = self.env.company.currency_id
        filas = []
        for producto in productos.sorted(lambda p: (p.product_tmpl_id.name or "", p.product_tmpl_id.id, p.id)):
            valores = acumulado[producto.id]
            gasto_base = gastos_base.get(producto.id, producto.gasto_base)
            fila = {
                "product_id": producto.id,
                "plantilla_id": producto.product_tmpl_id.id,
                "producto": producto.product_tmpl_id.name,
                "medida": producto.corte_medida or "",
                "es_peso_variable": producto.product_tmpl_id.es_peso_variable,
                "cantidad": float_round(valores["cantidad"], precision_digits=3),
                "kg": float_round(valores["kg"], precision_digits=3),
                "venta": moneda.round(valores["venta"]),
                "gasto_base": gasto_base,
                "costo_recuperado": moneda.round(valores["costo"]),
                "sin_costo": valores["sin_costo"],
            }
            fila.update(self._derivados(fila))
            filas.append(fila)

        return {
            "filas": filas,
            "totales": self._totales(filas),
            "rollos_incompletos": self._rollos_incompletos(desde, hasta),
        }

    @api.model
    def _derivados(self, fila):
        """ Lo que cambia con el Gasto base (la pantalla repite estas mismas
        fórmulas al editarlo). """
        moneda = self.env.company.currency_id
        gasto_casa = moneda.round(fila["cantidad"] * fila["gasto_base"])
        reinversion = moneda.round(fila["venta"] - gasto_casa)
        return {
            "gasto_casa": gasto_casa,
            "reinversion": reinversion,
            "ganancia": moneda.round(reinversion - fila["costo_recuperado"]),
        }

    @api.model
    def _totales(self, filas):
        moneda = self.env.company.currency_id
        totales = {"cantidad": 0.0, "kg": 0.0}
        for campo in ("cantidad", "kg"):
            totales[campo] = float_round(sum(f[campo] for f in filas), precision_digits=3)
        for campo in ("venta", "gasto_casa", "costo_recuperado", "ganancia", "reinversion"):
            totales[campo] = moneda.round(sum(f[campo] for f in filas))
        return totales

    # ------------------------------------------------------------------
    # Lectura de movimientos (SQL, sin pasar por los permisos de campo)

    @api.model
    def _dia_sql(self):
        return SQL("(sm.date AT TIME ZONE 'UTC' AT TIME ZONE %s)::date", ZONA_HORARIA_OPERACION)

    @api.model
    def _movimientos_por_dia(self, desde, hasta):
        """ {(product_id, día): {"cantidad", "kg", "venta"}}, ya con las
        devoluciones restadas. """
        self.env["stock.move"].flush_model()
        self.env["sale.order.line"].flush_model(["discount"])
        self.env.cr.execute(SQL(
            """
            WITH movimientos AS (
                SELECT sm.product_id,
                       %(dia)s AS dia,
                       (destino.usage = 'customer') AS es_venta,
                       COALESCE(pt.es_peso_variable, FALSE) AS es_peso_variable,
                       COALESCE(sm.cantidad_entregada, 0) AS cantidad,
                       COALESCE(sm.peso_real, 0) AS peso_real,
                       COALESCE(sm.importe_entregado, 0) AS importe,
                       COALESCE(entrega_origen.precio_por_kg, 0) AS precio_kg_origen,
                       COALESCE(sol.discount, 0) AS descuento
                  FROM stock_move sm
                  JOIN stock_picking sp ON sp.id = sm.picking_id
                  JOIN stock_picking_type spt ON spt.id = sp.picking_type_id
                  JOIN stock_location origen ON origen.id = sm.location_id
                  JOIN stock_location destino ON destino.id = sm.location_dest_id
                  JOIN product_product pp ON pp.id = sm.product_id
                  JOIN product_template pt ON pt.id = pp.product_tmpl_id
             LEFT JOIN stock_move entrega_origen ON entrega_origen.id = sm.origin_returned_move_id
             LEFT JOIN sale_order_line sol ON sol.id = sm.sale_line_id
                 WHERE sm.state = 'done'
                   AND sm.sale_line_id IS NOT NULL
                   AND %(dia)s BETWEEN %(desde)s AND %(hasta)s
                   AND (
                       -- Entrega al cliente (igual que Productos vendidos).
                       (spt.code = 'outgoing' AND destino.usage = 'customer'
                        AND sp.sale_id IS NOT NULL AND sp.return_id IS NULL)
                       -- Devolución del cliente (igual que Productos vendidos).
                       OR (sm.origin_returned_move_id IS NOT NULL
                           AND origen.usage = 'customer' AND destino.usage <> 'customer')
                   )
            )
            SELECT product_id, dia,
                   SUM(CASE WHEN es_venta THEN cantidad ELSE -cantidad END) AS cantidad,
                   SUM(CASE WHEN NOT es_peso_variable THEN 0
                            WHEN es_venta THEN peso_real ELSE -peso_real END) AS kg,
                   SUM(CASE WHEN es_venta THEN importe
                            WHEN es_peso_variable
                                THEN -ROUND(peso_real * precio_kg_origen * (1 - descuento / 100.0), 2)
                            ELSE -importe END) AS venta
              FROM movimientos
             GROUP BY product_id, dia
            """,
            dia=self._dia_sql(), desde=desde, hasta=hasta,
        ))
        return {
            (producto_id, dia): {"cantidad": float(cantidad), "kg": float(kg), "venta": float(venta)}
            for producto_id, dia, cantidad, kg, venta in self.env.cr.fetchall()
        }

    @api.model
    def _rollos_incompletos(self, desde, hasta):
        """ Entregas de rollos del periodo sin peso real o sin precio por kg
        congelado: su venta y sus kg salen incompletos. """
        self.env["stock.move"].flush_model()
        self.env.cr.execute(SQL(
            """
            SELECT COUNT(*)
              FROM stock_move sm
              JOIN stock_picking sp ON sp.id = sm.picking_id
              JOIN stock_picking_type spt ON spt.id = sp.picking_type_id
              JOIN stock_location destino ON destino.id = sm.location_dest_id
              JOIN product_product pp ON pp.id = sm.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE sm.state = 'done'
               AND sm.sale_line_id IS NOT NULL
               AND spt.code = 'outgoing' AND destino.usage = 'customer'
               AND sp.sale_id IS NOT NULL AND sp.return_id IS NULL
               AND pt.es_peso_variable
               AND (COALESCE(sm.peso_real, 0) <= 0 OR COALESCE(sm.precio_por_kg, 0) <= 0)
               AND %(dia)s BETWEEN %(desde)s AND %(hasta)s
            """,
            dia=self._dia_sql(), desde=desde, hasta=hasta,
        ))
        return self.env.cr.fetchone()[0]
