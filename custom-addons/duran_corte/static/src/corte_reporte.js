/** Reporte de corte (Corte › Reporte de corte).
 *
 * Pide los renglones al servidor (duran.corte.reporte.obtener_reporte) y los
 * muestra con CorteTabla. El Gasto base se puede cambiar en cada renglón para
 * ver cómo quedaría el corte; el cambio se queda en esta pantalla (no se
 * escribe en el producto) y se pierde al volver a calcular, salvo que se
 * pulse "Guardar corte": entonces queda en el corte guardado.
 *
 * Guardar corte (duran.corte.guardar_corte) guarda la tabla tal como se ve,
 * para el rango que se calculó. Antes pide confirmar si hay variantes
 * "sin costo" y si algún día del rango ya está en otro corte guardado.
 *
 * El último rango calculado se recuerda en el navegador, por usuario. */
import { Component, onWillStart, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { CorteTabla } from "./corte_tabla";

export class CorteReporte extends Component {
    static template = "duran_corte.CorteReporte";
    static components = { CorteTabla };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.action = useService("action");
        const rango = this.leerRango();
        this.state = useState({
            desde: rango.desde || "",
            hasta: rango.hasta || "",
            // Rango de la tabla que se ve (el de la última vez que se calculó).
            rango: null,
            filas: [],
            rollosIncompletos: 0,
            moneda: { simbolo: "$", decimales: 2 },
            calculado: false,
            cargando: false,
            guardando: false,
        });
        onWillStart(() => this.calcular());
    }

    get claveRango() {
        return `duran_corte.reporte.rango.${user.userId}`;
    }

    leerRango() {
        try {
            return JSON.parse(browser.localStorage.getItem(this.claveRango)) || {};
        } catch {
            return {};
        }
    }

    async calcular() {
        this.state.cargando = true;
        try {
            const datos = await this.orm.call("duran.corte.reporte", "obtener_reporte", [
                this.state.desde || false,
                this.state.hasta || false,
            ]);
            this.state.moneda = datos.moneda;
            this.state.desde = datos.fecha_desde;
            this.state.hasta = datos.fecha_hasta;
            this.state.rango = { desde: datos.fecha_desde, hasta: datos.fecha_hasta };
            this.state.filas = datos.filas.map((fila) => ({ ...fila, gasto_base_texto: String(fila.gasto_base) }));
            this.state.rollosIncompletos = datos.rollos_incompletos;
            this.state.calculado = true;
            browser.localStorage.setItem(this.claveRango, JSON.stringify(this.state.rango));
        } finally {
            this.state.cargando = false;
        }
    }

    get textoRango() {
        const { desde, hasta } = this.state.rango;
        const corta = (fecha) => fecha.split("-").reverse().join("/");
        return desde === hasta ? `del ${corta(desde)}` : `del ${corta(desde)} al ${corta(hasta)}`;
    }

    confirmar(titulo, texto, botonSi) {
        return new Promise((resolve) => {
            this.dialog.add(
                ConfirmationDialog,
                {
                    title: titulo,
                    body: texto,
                    confirmLabel: botonSi,
                    cancelLabel: "Cancelar",
                    confirm: () => resolve(true),
                    cancel: () => resolve(false),
                },
                { onClose: () => resolve(false) },
            );
        });
    }

    async guardar() {
        const { rango } = this.state;
        if (this.state.desde !== rango.desde || this.state.hasta !== rango.hasta) {
            this.notification.add("Cambiaste las fechas: pulsa Calcular antes de guardar el corte.", {
                type: "warning",
            });
            return;
        }
        if (this.state.filas.some((fila) => fila.gasto_base_invalido)) {
            this.notification.add("Hay un Gasto base inválido (en rojo): corrígelo antes de guardar.", {
                type: "danger",
            });
            return;
        }
        this.state.guardando = true;
        try {
            const sinCosto = this.state.filas.filter((fila) => fila.sin_costo);
            if (sinCosto.length) {
                const nombres = sinCosto.map((fila) => `• ${fila.producto}${fila.medida ? " " + fila.medida : ""}`);
                const seguir = await this.confirmar(
                    "Hay variantes sin costo",
                    `${sinCosto.length === 1 ? "Esta variante no tiene" : "Estas variantes no tienen"} costo de compra ` +
                        `en algún día del periodo:\n${nombres.join("\n")}\n\n` +
                        "Su costo recuperado sale incompleto y su ganancia sale más alta de lo real.\n" +
                        "¿Guardar el corte así?",
                    "Guardar así",
                );
                if (!seguir) {
                    return;
                }
            }
            const traslapes = await this.orm.call("duran.corte", "cortes_traslapados", [rango.desde, rango.hasta]);
            if (traslapes.length) {
                const lista = traslapes.map((corte) => `• ${corte.nombre} (guardó ${corte.usuario})`);
                const seguir = await this.confirmar(
                    "Días ya guardados",
                    `Algún día de este corte ya está en ${traslapes.length === 1 ? "este corte guardado" : "estos cortes guardados"}:\n` +
                        `${lista.join("\n")}\n\n¿Guardar este corte de todos modos?`,
                    "Guardar de todos modos",
                );
                if (!seguir) {
                    return;
                }
            }
            const filas = this.state.filas.map((fila) => ({
                product_id: fila.product_id,
                gasto_base: fila.gasto_base,
                cantidad: fila.cantidad,
                kg: fila.kg,
                venta: fila.venta,
                costo_recuperado: fila.costo_recuperado,
                sin_costo: fila.sin_costo,
            }));
            const corte = await this.orm.call("duran.corte", "guardar_corte", [
                rango.desde,
                rango.hasta,
                filas,
                this.state.rollosIncompletos,
            ]);
            this.notification.add(`${corte.nombre}: guardado.`, {
                type: "success",
                buttons: [{ name: "Ver corte", primary: true, onClick: () => this.abrirCorte(corte.id) }],
            });
        } finally {
            this.state.guardando = false;
        }
    }

    abrirCorte(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "duran.corte",
            res_id: id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("duran_corte.reporte", CorteReporte);
