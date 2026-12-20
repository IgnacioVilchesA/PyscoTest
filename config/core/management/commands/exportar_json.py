"""Exporta los datos configurados por la aplicacion a archivos JSON legibles."""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand

from core.data_instrumentos import INSTRUMENTOS_CATALOGO
from core.scoring import PID5_BAREMOS, PID5_DOMINIOS


def _ejemplos_resultado() -> dict:
    """Devuelve ejemplos que respetan la estructura almacenada en resultado_resumen."""
    return {
        "descripcion": "Ejemplos de la estructura almacenada en Evaluacion.resultado_resumen.",
        "resultados": {
            "pid-5-bf": {
                "tipo": "pid-5-bf",
                "puntaje_total_bruto": 25,
                "rango_total": "0 a 75",
                "promedio_global": 1.0,
                "dictamen_global": PID5_BAREMOS[1][0],
                "nota": PID5_BAREMOS[1][1],
                "subescalas": [
                    {
                        "nombre": nombre,
                        "bruta": 5,
                        "promedio": 1.0,
                        "dictamen": PID5_BAREMOS[1][0],
                        "observacion": PID5_BAREMOS[1][1],
                    }
                    for nombre in PID5_DOMINIOS
                ],
            },
            "bis-11": {
                "tipo": "bis-11",
                "puntaje_total_bruto": 60,
                "rango_total": "30 a 120",
                "dictamen_global": "Rango normal (30 - 74)",
                "nota": "Puntuación en rango 30 - 74. Se informa la suma directa.",
                "subescalas": [],
            },
            "idare": {
                "tipo": "idare",
                "puntaje_total_bruto": None,
                "dictamen_global": "Estado: Medio (35) | Rasgo: Medio (35)",
                "nota": "Estado: (A-B)+50; Rasgo: (A-B)+35; punto de corte ansiedad alta: 45.",
                "subescalas": [
                    {
                        "nombre": "Ansiedad - Estado (Parte 1)",
                        "bruta": 35,
                        "promedio": None,
                        "dictamen": "Medio",
                        "observacion": "Reacción apropiada frente a eventos que pueden ser estresantes.",
                    },
                    {
                        "nombre": "Ansiedad - Rasgo (Parte 2)",
                        "bruta": 35,
                        "promedio": None,
                        "dictamen": "Medio",
                        "observacion": "No se evidencia propensión ansiosa como rasgo de personalidad.",
                    },
                ],
            },
            "kostick": {
                "tipo": "kostick",
                "puntaje_total_bruto": None,
                "dictamen_global": "Completado (90 pares respondidos)",
                "nota": "No se calcula puntaje automático; se muestran las elecciones registradas.",
                "subescalas": [
                    {
                        "nombre": "Elecciones opción (A)",
                        "bruta": 45,
                        "promedio": None,
                        "dictamen": "45 de 90",
                        "observacion": "Conteo informativo de selecciones A.",
                    },
                    {
                        "nombre": "Elecciones opción (B)",
                        "bruta": 45,
                        "promedio": None,
                        "dictamen": "45 de 90",
                        "observacion": "Conteo informativo de selecciones B.",
                    },
                ],
            },
        },
    }


class Command(BaseCommand):
    help = "Genera instrumentos.json y resultados_ejemplo.json desde la configuración actual."

    def handle(self, *args, **options):
        destino = Path(__file__).resolve().parents[2] / "json"
        destino.mkdir(exist_ok=True)

        archivos = {
            "instrumentos.json": {"instrumentos": INSTRUMENTOS_CATALOGO},
            "resultados_ejemplo.json": _ejemplos_resultado(),
        }
        for nombre, contenido in archivos.items():
            ruta = destino / nombre
            ruta.write_text(
                json.dumps(contenido, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            self.stdout.write(self.style.SUCCESS(f"JSON generado: {ruta}"))
