"""Calculo de puntajes e interpretaciones fieles a las fichas tecnicas."""

from __future__ import annotations

from typing import Any


PID5_DOMINIOS = {
    'Afecto Negativo': [8, 9, 10, 11, 15],
    'Desapego': [4, 13, 14, 16, 18],
    'Antagonismo': [17, 19, 20, 22, 25],
    'Desinhibición': [1, 2, 3, 5, 6],
    'Psicoticismo': [7, 12, 21, 23, 24],
}

PID5_BAREMOS = {
    0: ('Óptimo', 'Presenta poco o ningún deterioro en el rasgo de personalidad evaluado.'),
    1: ('Apto', 'Presenta leve deterioro en el rasgo de la personalidad; funcional para el desempeño laboral.'),
    2: (
        'Apto con reservas / No apto*',
        'Deterioro moderado. En psicosensotécnicos rigurosos o porte de armas califica como No apto cuando el rasgo involucra Impulsividad, Irresponsabilidad o Psicoticismo.',
    ),
    3: ('No apto', 'Deterioro grave en el dominio. Contraindicación transitoria y derivación clínica a especialista.'),
    4: ('No apto', 'Deterioro extremo. Incompatibilidad directa con funciones operativas o críticas de seguridad.'),
}


def _nivel_idare(puntaje: int) -> tuple[str, str]:
    if puntaje >= 45:
        return 'Alto', 'Puntuación igual o superior al punto de corte 45 (ansiedad alta).'
    if puntaje >= 30:
        return 'Medio', 'Rango 30 - 44.'
    return 'Bajo', 'Puntuación igual o inferior a 30.'


def _calcular_subescala_idare(
    nombre: str,
    items_directos: list[int],
    items_inversos: list[int],
    constante: int,
    por_orden: dict[int, Any],
    observacion_alta: str,
    observacion_baja: str,
) -> dict[str, Any]:
    items_esperados = set(items_directos) | set(items_inversos)
    faltantes = sorted(items_esperados - por_orden.keys())
    if faltantes:
        cantidad = len(faltantes)
        reactivo = 'reactivo' if cantidad == 1 else 'reactivos'
        return {
            'nombre': nombre,
            'bruta': None,
            'promedio': None,
            'dictamen': f'Inválido (faltan {cantidad} {reactivo})',
            'observacion': (
                'No se calcula esta subescala. Faltan los ítems: '
                f'{", ".join(map(str, faltantes))}.'
            ),
        }

    puntaje = (
        sum(por_orden[i].alternativa.valor for i in items_directos)
        - sum(por_orden[i].alternativa.valor for i in items_inversos)
        + constante
    )
    nivel, _ = _nivel_idare(puntaje)
    return {
        'nombre': nombre,
        'bruta': puntaje,
        'promedio': None,
        'dictamen': nivel,
        'observacion': observacion_alta if puntaje >= 45 else observacion_baja,
    }


def calcular_resultado_evaluacion(evaluacion) -> tuple[float | None, dict[str, Any]]:
    """Calcula y devuelve (puntaje_total, resumen_dict) segun el codigo del instrumento."""
    codigo = evaluacion.instrumento.codigo or ''
    respuestas = evaluacion.respuestas.select_related('pregunta', 'alternativa')
    por_orden = {r.pregunta.orden: r for r in respuestas}

    if codigo == 'pid-5-bf':
        dominios = []
        total_bruta = 0
        items_esperados = {i for items in PID5_DOMINIOS.values() for i in items}
        total_respondidos = len(items_esperados & por_orden.keys())

        for nombre, items in PID5_DOMINIOS.items():
            respondidos_dom = [por_orden[i].alternativa.valor for i in items if i in por_orden]
            faltantes = len(items) - len(respondidos_dom)
            if faltantes >= 2:
                bruta = None
                promedio = None
                dictamen = 'Inválido (>=2 reactivos faltantes)'
                observacion = 'Regla de validez: con 2 o más ítems faltantes no se calcula.'
            else:
                parcial = sum(respondidos_dom)
                if faltantes == 1:
                    bruta = round((parcial * 5) / len(respondidos_dom))
                else:
                    bruta = parcial
                promedio = round(bruta / 5, 2)
                nivel = min(4, round(promedio))
                dictamen, observacion = PID5_BAREMOS[nivel]
                total_bruta += bruta

            dominios.append({
                'nombre': nombre,
                'bruta': bruta,
                'promedio': promedio,
                'dictamen': dictamen,
                'observacion': observacion,
            })

        faltantes_total = 25 - total_respondidos
        dominios_invalidos = [d['nombre'] for d in dominios if d['bruta'] is None]
        if faltantes_total >= 7:
            promedio_global = None
            dictamen_global = 'Prueba inválida (>25% sin responder)'
            nota = 'Faltan 7 o más apartados en la prueba total.'
            puntaje_principal = None
        elif dominios_invalidos:
            promedio_global = None
            dictamen_global = (
                'Prueba inválida (dominio(s) no calculable(s): '
                f'{", ".join(dominios_invalidos)})'
            )
            nota = (
                'No se calcula el resultado global porque al menos un dominio tiene '
                '2 o más reactivos faltantes.'
            )
            puntaje_principal = None
        else:
            promedio_global = round(total_bruta / 25, 2)
            nivel_global = min(4, round(promedio_global))
            dictamen_global, nota = PID5_BAREMOS[nivel_global]
            puntaje_principal = float(total_bruta)

        return puntaje_principal, {
            'tipo': 'pid-5-bf',
            'puntaje_total_bruto': total_bruta if puntaje_principal is not None else None,
            'rango_total': '0 a 75',
            'promedio_global': promedio_global,
            'dictamen_global': dictamen_global,
            'nota': nota,
            'subescalas': dominios,
        }

    if codigo == 'bis-11':
        items_esperados = set(range(1, 31))
        faltantes = sorted(items_esperados - por_orden.keys())
        if faltantes:
            cantidad = len(faltantes)
            reactivo = 'reactivo' if cantidad == 1 else 'reactivos'
            return None, {
                'tipo': 'bis-11',
                'puntaje_total_bruto': None,
                'rango_total': '30 a 120',
                'dictamen_global': f'Inválido (faltan {cantidad} {reactivo})',
                'nota': (
                    'No se calcula el puntaje BIS-11 sin los 30 ítems. '
                    f'Faltan los ítems: {", ".join(map(str, faltantes))}.'
                ),
                'subescalas': [],
            }

        total = sum(por_orden[i].alternativa.valor for i in items_esperados)
        if total >= 75:
            nivel = 'Mayor presencia de impulsividad (>= 75)'
            interpretacion = (
                'Puntuación total igual o superior a 75 (Percentil 50). '
                'Según la ficha técnica, se recomienda considerar como individuo de interés clínico '
                'con predisposición a actuar rápido y reacciones no planeadas.'
            )
        else:
            nivel = 'Rango normal (30 - 74)'
            interpretacion = (
                'Puntuación en rango 30 - 74. Según la ficha técnica, no presenta predisposición '
                'a actuar rápido y mantiene un patrón conductual de autocontrol adecuado.'
            )
        return float(total), {
            'tipo': 'bis-11',
            'puntaje_total_bruto': total,
            'rango_total': '30 a 120',
            'dictamen_global': nivel,
            'nota': (
                f'{interpretacion} Nota técnica: la ficha PDF no detalla qué ítems corresponden '
                'a cada subdimensión ni ítems inversos, por lo que se informa la suma directa.'
            ),
            'subescalas': [],
        }

    if codigo == 'idare':
        estado = _calcular_subescala_idare(
            'Ansiedad - Estado (Parte 1)',
            [3, 4, 6, 7, 9, 12, 13, 14, 17, 18],
            [1, 2, 5, 8, 10, 11, 15, 16, 19, 20],
            50,
            por_orden,
            'Frente a eventos estresantes puede sufrir altos niveles de ansiedad transitoria.',
            'Reacción apropiada frente a eventos que pueden ser estresantes.',
        )
        rasgo = _calcular_subescala_idare(
            'Ansiedad - Rasgo (Parte 2)',
            [22, 23, 24, 25, 28, 29, 31, 32, 34, 35, 37, 38, 40],
            [21, 26, 27, 30, 33, 36, 39],
            35,
            por_orden,
            'La ansiedad se presenta como propensión ansiosa relativamente estable.',
            'No se evidencia propensión ansiosa como rasgo de personalidad.',
        )
        estado_texto = (
            f'{estado["dictamen"]} ({estado["bruta"]})'
            if estado['bruta'] is not None else estado['dictamen']
        )
        rasgo_texto = (
            f'{rasgo["dictamen"]} ({rasgo["bruta"]})'
            if rasgo['bruta'] is not None else rasgo['dictamen']
        )
        puntaje_principal = (
            float(estado['bruta'])
            if estado['bruta'] is not None and rasgo['bruta'] is not None
            else None
        )
        return puntaje_principal, {
            'tipo': 'idare',
            'puntaje_total_bruto': None,
            'dictamen_global': f'Estado: {estado_texto} | Rasgo: {rasgo_texto}',
            'nota': (
                'Se informa Ansiedad-Estado y Ansiedad-Rasgo por separado. '
                'No se calcula una subescala si tiene respuestas faltantes.'
            ),
            'subescalas': [estado, rasgo],
        }

    if codigo == 'kostick':
        total_a = sum(1 for r in respuestas if r.alternativa.valor == 1)
        total_b = sum(1 for r in respuestas if r.alternativa.valor == 2)
        return None, {
            'tipo': 'kostick',
            'puntaje_total_bruto': None,
            'dictamen_global': f'Completado ({len(por_orden)} pares respondidos)',
            'nota': (
                'El archivo cuadernillo KOSTICK.doc no incluye plantilla ni reglas de puntuación, '
                'por lo que no se calcula puntaje automático y se muestran las elecciones registradas.'
            ),
            'subescalas': [
                {
                    'nombre': 'Elecciones opción (A)',
                    'bruta': total_a,
                    'promedio': None,
                    'dictamen': f'{total_a} de {len(por_orden)}',
                    'observacion': 'Conteo informativo de selecciones A.',
                },
                {
                    'nombre': 'Elecciones opción (B)',
                    'bruta': total_b,
                    'promedio': None,
                    'dictamen': f'{total_b} de {len(por_orden)}',
                    'observacion': 'Conteo informativo de selecciones B.',
                },
            ],
        }

    return None, {
        'tipo': codigo or 'personalizado',
        'puntaje_total_bruto': None,
        'dictamen_global': f'Completado ({len(por_orden)} preguntas respondidas)',
        'nota': 'Instrumento sin fórmula automática configurada.',
        'subescalas': [],
    }
