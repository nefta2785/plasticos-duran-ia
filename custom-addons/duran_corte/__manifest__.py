{
    "name": "Durán - Corte diario",
    "version": "19.0.1.0.0",
    "category": "Sales/Sales",
    "summary": "Datos para el corte diario: gasto base y costo de compra por variante",
    "description": """
Paso 1 del corte diario: datos maestros.

- Gasto base por pieza en cada variante (editable por el grupo "Corte").
- Historial de costos de compra por variante con fecha de inicio
  (solo administradores lo registran). El costo es por kg en productos de
  peso variable y por pieza en los demás.
- Menú Corte > Bases y costos.
- Corte > Reporte de corte: venta, gasto casa, costo recuperado, ganancia y
  reinversión por variante en un periodo, con botón "Guardar corte".
- Corte > Cortes guardados: copia fija de cada corte guardado (no se
  recalcula; solo el grupo "Corte / Editor" corrige gasto base y costo).
- Órdenes de compra: "Peso total (kg)" y "Costo por kg" en las líneas de peso
  variable; el importe de la línea es kg × costo por kg y el precio unitario
  queda de referencia. Confirmada la OC, solo un administrador los cambia.
- Al validar una recepción de proveedor ligada a una OC, el costo (por kg en
  peso variable, precio unitario en lo demás) pasa al Historial de costos con
  la fecha del día y origen "Orden de compra".
- En la recepción de una OC, el Peso real de los rollos se llena solo con los
  kg de la línea (repartidos por piezas en recepciones parciales) y no se edita.
""",
    "author": "Plásticos Durán",
    "license": "LGPL-3",
    # purchase_stock: las líneas de OC (purchase) y su paso a la recepción y a la
    # valuación (stock.move.purchase_line_id, stock_account).
    "depends": ["product", "duran_peso_variable", "duran_captura_tianguis", "purchase_stock"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/corte_costo_views.xml",
        "views/bases_costos_views.xml",
        "views/corte_reporte_views.xml",
        "views/corte_guardado_views.xml",
        "views/purchase_order_views.xml",
        "views/stock_picking_views.xml",
        "views/corte_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "duran_corte/static/src/corte_tabla.js",
            "duran_corte/static/src/corte_tabla.xml",
            "duran_corte/static/src/corte_reporte.js",
            "duran_corte/static/src/corte_reporte.xml",
            "duran_corte/static/src/corte_reporte.scss",
            "duran_corte/static/src/corte_guardado.js",
            "duran_corte/static/src/corte_guardado.xml",
        ],
    },
    "installable": True,
    "application": True,
}
