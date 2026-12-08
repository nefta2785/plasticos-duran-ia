/** Tabla del corte, compartida por el Reporte de corte (Gasto base editable)
 * y por el corte guardado (solo lectura, o Gasto base y Costo recuperado
 * editables para el grupo "Corte: Editor").
 *
 * Renglones agrupados por producto (plantilla) con subtotales y una fila de
 * total. En rojo: variantes "sin costo" o con ganancia negativa.
 *
 * Con `editable` (Gasto base) y `editarCosto` (Costo recuperado), al cambiar
 * un valor se recalculan, con las mismas fórmulas que el servidor
 * (duran.corte.reporte._derivados y duran.corte.linea._valores_corregidos):
 *   Gasto casa = Cantidad × Gasto base
 *   Reinversión = Venta − Gasto casa
 *   Ganancia = Reinversión − Costo recuperado
 * El cambio modifica el renglón recibido (estado de la pantalla), nunca el
 * producto. Un renglón con `original` (corte guardado) recalcula además las
 * marcas "sin costo" / "costo corregido" como lo hará el servidor al guardar. */
import { Component } from "@odoo/owl";
import { formatFloat, roundDecimals } from "@web/core/utils/numbers";

const CAMPOS_DINERO = ["venta", "gasto_casa", "costo_recuperado", "ganancia", "reinversion"];

export class CorteTabla extends Component {
    static template = "duran_corte.CorteTabla";
    static props = {
        filas: Array,
        moneda: Object,
        rollosIncompletos: { type: Number, optional: true },
        editable: { type: Boolean, optional: true },
        editarCosto: { type: Boolean, optional: true },
        // Totales guardados (corte guardado); sin ellos se suman los renglones.
        totales: { type: Object, optional: true },
    };

    get grupos() {
        const grupos = [];
        const porPlantilla = new Map();
        for (const fila of this.props.filas) {
            const clave = fila.plantilla_id || fila.producto;
            let grupo = porPlantilla.get(clave);
            if (!grupo) {
                grupo = { id: clave, producto: fila.producto, filas: [] };
                porPlantilla.set(clave, grupo);
                grupos.push(grupo);
            }
            grupo.filas.push(fila);
        }
        for (const grupo of grupos) {
            grupo.subtotal = this.sumar(grupo.filas);
        }
        return grupos;
    }

    get totales() {
        const suma = this.sumar(this.props.filas);
        return this.props.totales ? { ...suma, ...this.props.totales } : suma;
    }

    sumar(filas) {
        const suma = { cantidad: 0, kg: 0, hayKg: false };
        for (const campo of CAMPOS_DINERO) {
            suma[campo] = 0;
        }
        for (const fila of filas) {
            suma.cantidad += fila.cantidad;
            suma.kg += fila.kg;
            suma.hayKg = suma.hayKg || fila.es_peso_variable;
            for (const campo of CAMPOS_DINERO) {
                suma[campo] += fila[campo];
            }
        }
        for (const campo of CAMPOS_DINERO) {
            suma[campo] = this.redondear(suma[campo]);
        }
        return suma;
    }

    redondear(valor) {
        return roundDecimals(valor, this.props.moneda.decimales);
    }

    /** `campo`: "gasto_base" o "costo_recuperado". Vacío cuenta como 0; un
     * texto que no es número o es negativo se marca en rojo y cuenta como 0. */
    cambiar(fila, campo, ev) {
        const texto = ev.target.value;
        const vacio = texto.trim() === "";
        const valor = parseFloat(texto.replace(",", "."));
        fila[`${campo}_texto`] = texto;
        fila[`${campo}_invalido`] = !vacio && (isNaN(valor) || valor < 0);
        const numero = fila[`${campo}_invalido`] || vacio ? 0 : valor;
        fila[campo] = campo === "costo_recuperado" ? this.redondear(numero) : numero;
        if (campo === "costo_recuperado" && fila.original) {
            this.marcasDeCosto(fila);
        }
        fila.gasto_casa = this.redondear(fila.cantidad * fila.gasto_base);
        fila.reinversion = this.redondear(fila.venta - fila.gasto_casa);
        fila.ganancia = this.redondear(fila.reinversion - fila.costo_recuperado);
    }

    marcasDeCosto(fila) {
        const original = fila.original;
        if (fila.costo_recuperado === original.costo_recuperado) {
            fila.sin_costo = original.sin_costo;
            fila.costo_corregido = original.costo_corregido;
        } else if (fila.costo_recuperado > 0) {
            fila.sin_costo = false;
            fila.costo_corregido = true;
        } else {
            fila.costo_corregido = false;
            fila.sin_costo = original.costo_corregido ? original.sin_costo_original : original.sin_costo;
        }
    }

    filaEnRojo(fila) {
        return fila.sin_costo || fila.ganancia < 0;
    }

    dinero(valor) {
        const texto = formatFloat(Math.abs(valor), { digits: [16, this.props.moneda.decimales] });
        return `${valor < 0 ? "−" : ""}${this.props.moneda.simbolo}${texto}`;
    }

    cantidad(valor) {
        return formatFloat(valor, { digits: [16, Number.isInteger(valor) ? 0 : 2] });
    }

    kg(valor) {
        return formatFloat(valor, { digits: [16, 3] });
    }

    gastoBase(valor) {
        return formatFloat(valor, { digits: [16, Number.isInteger(valor) ? 0 : 2] });
    }
}
