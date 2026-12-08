/** Tabla de un corte guardado (vista formulario de duran.corte).
 *
 * Muestra lo que se guardó (duran.corte.obtener_corte) con la misma tabla del
 * Reporte de corte. No recalcula nada desde ventas ni costos.
 *
 * Grupo "Corte: Editor" (puede_editar): Gasto base y Costo recuperado
 * editables por renglón; "Guardar cambios" pide confirmación y manda solo los
 * renglones que cambiaron a duran.corte.guardar_cambios, que recalcula,
 * actualiza los totales y deja el historial. */
import { Component, onWillStart, onWillUpdateProps, useState } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { CorteTabla } from "./corte_tabla";

const EDITABLES = { gasto_base: "Gasto base", costo_recuperado: "Costo recuperado" };

export class CorteTablaGuardada extends Component {
    static template = "duran_corte.CorteTablaGuardada";
    static components = { CorteTabla };
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        this.state = useState({ datos: null, guardando: false });
        onWillStart(() => this.cargar(this.props.record.resId));
        onWillUpdateProps((siguientes) => {
            if (siguientes.record.resId !== this.props.record.resId) {
                return this.cargar(siguientes.record.resId);
            }
        });
    }

    async cargar(id) {
        if (!id) {
            this.state.datos = null;
            return;
        }
        const datos = await this.orm.call("duran.corte", "obtener_corte", [[id]]);
        datos.filas = datos.filas.map((fila) => ({
            ...fila,
            original: { ...fila },
            gasto_base_texto: String(fila.gasto_base),
            costo_recuperado_texto: String(fila.costo_recuperado),
        }));
        this.state.datos = datos;
    }

    get cambios() {
        if (!this.state.datos) {
            return [];
        }
        const cambios = [];
        for (const fila of this.state.datos.filas) {
            for (const campo of Object.keys(EDITABLES)) {
                if (fila[campo] !== fila.original[campo]) {
                    cambios.push({ fila, campo });
                }
            }
        }
        return cambios;
    }

    get hayInvalidos() {
        return this.state.datos.filas.some((f) => f.gasto_base_invalido || f.costo_recuperado_invalido);
    }

    // Con cambios sin guardar, los totales se suman de los renglones en pantalla.
    get totales() {
        return this.cambios.length ? undefined : this.state.datos.totales;
    }

    numero(valor) {
        return formatFloat(valor, { digits: [16, 2] });
    }

    descartar() {
        return this.cargar(this.props.record.resId);
    }

    guardarCambios() {
        if (this.hayInvalidos) {
            this.notification.add("Hay un valor inválido (en rojo): deben ser números iguales o mayores a cero.", {
                type: "danger",
            });
            return;
        }
        const cambios = this.cambios;
        if (!cambios.length) {
            return;
        }
        const lista = cambios.map(({ fila, campo }) => {
            const variante = fila.medida ? `${fila.producto} ${fila.medida}` : fila.producto;
            return `• ${variante}: ${EDITABLES[campo]} ${this.numero(fila.original[campo])} → ${this.numero(fila[campo])}`;
        });
        this.dialog.add(ConfirmationDialog, {
            title: "Guardar cambios del corte",
            body: `Se van a corregir estos valores:\n${lista.join("\n")}\n\n` +
                "Los totales del corte se recalculan y el cambio queda en el historial.",
            confirmLabel: "Guardar cambios",
            cancelLabel: "Cancelar",
            confirm: () => this.enviar(),
            cancel: () => {},
        });
    }

    async enviar() {
        const porLinea = new Map();
        for (const { fila } of this.cambios) {
            porLinea.set(fila.linea_id, {
                linea_id: fila.linea_id,
                gasto_base: fila.gasto_base,
                costo_recuperado: fila.costo_recuperado,
            });
        }
        this.state.guardando = true;
        try {
            const resultado = await this.orm.call("duran.corte", "guardar_cambios", [
                [this.props.record.resId],
                [...porLinea.values()],
            ]);
            await this.props.record.load();
            await this.cargar(this.props.record.resId);
            this.notification.add(
                resultado.cambios ? "Cambios guardados." : "No había cambios que guardar.",
                { type: resultado.cambios ? "success" : "info" },
            );
        } finally {
            this.state.guardando = false;
        }
    }
}

registry.category("view_widgets").add("duran_corte_tabla_guardada", { component: CorteTablaGuardada });
