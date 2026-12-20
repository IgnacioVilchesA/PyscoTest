from django.core.management.base import BaseCommand
from django.db import transaction

from core.data_instrumentos import INSTRUMENTOS_CATALOGO
from core.models import Alternativa, Instrumento, Pregunta


@transaction.atomic
def cargar_catalogo_instrumentos() -> list[Instrumento]:
    """Carga o actualiza los 4 instrumentos psicologicos oficiales de forma idempotente."""
    cargados = []
    for data in INSTRUMENTOS_CATALOGO:
        instrumento, _ = Instrumento.objects.update_or_create(
            codigo=data['codigo'],
            defaults={
                'nombre': data['nombre'],
                'cantidad_preguntas': len(data['preguntas']),
                'descripcion': data['descripcion'],
                'instrucciones': data['instrucciones'],
                'tipo_respuesta': data['tipo_respuesta'],
                'activo': True,
            },
        )

        preguntas_existentes = {
            pregunta.orden: pregunta
            for pregunta in Pregunta.objects.filter(instrumento=instrumento)
        }
        preguntas_nuevas = []
        preguntas_actualizadas = []
        for p_data in data['preguntas']:
            pregunta = preguntas_existentes.get(p_data['orden'])
            if pregunta is None:
                preguntas_nuevas.append(
                    Pregunta(
                        instrumento=instrumento,
                        orden=p_data['orden'],
                        texto=p_data['texto'],
                        seccion=p_data.get('seccion', ''),
                        instruccion_seccion=p_data.get('instruccion_seccion', ''),
                    )
                )
                continue
            pregunta.texto = p_data['texto']
            pregunta.seccion = p_data.get('seccion', '')
            pregunta.instruccion_seccion = p_data.get('instruccion_seccion', '')
            preguntas_actualizadas.append(pregunta)

        if preguntas_nuevas:
            Pregunta.objects.bulk_create(preguntas_nuevas, batch_size=200)
        if preguntas_actualizadas:
            Pregunta.objects.bulk_update(
                preguntas_actualizadas,
                ['texto', 'seccion', 'instruccion_seccion'],
                batch_size=200,
            )

        preguntas_por_orden = {
            pregunta.orden: pregunta
            for pregunta in Pregunta.objects.filter(instrumento=instrumento)
        }
        alternativas_existentes = {
            (alternativa.pregunta_id, alternativa.orden): alternativa
            for alternativa in Alternativa.objects.filter(
                pregunta__instrumento=instrumento
            )
        }
        alternativas_nuevas = []
        alternativas_actualizadas = []
        for p_data in data['preguntas']:
            pregunta = preguntas_por_orden[p_data['orden']]
            for alt_orden, (alt_texto, alt_valor) in enumerate(p_data['opciones'], start=1):
                alternativa = alternativas_existentes.get(
                    (pregunta.pk, alt_orden)
                )
                if alternativa is None:
                    alternativas_nuevas.append(
                        Alternativa(
                            pregunta=pregunta,
                            orden=alt_orden,
                            texto=alt_texto,
                            valor=alt_valor,
                        )
                    )
                    continue
                alternativa.texto = alt_texto
                alternativa.valor = alt_valor
                alternativas_actualizadas.append(alternativa)

        if alternativas_nuevas:
            Alternativa.objects.bulk_create(alternativas_nuevas, batch_size=200)
        if alternativas_actualizadas:
            Alternativa.objects.bulk_update(
                alternativas_actualizadas,
                ['texto', 'valor'],
                batch_size=200,
            )

        cargados.append(instrumento)
    return cargados


class Command(BaseCommand):
    help = 'Carga los 4 instrumentos psicologicos (BIS-11, IDARE, PID-5-BF y KOSTICK).'

    def handle(self, *args, **options):
        instrumentos = cargar_catalogo_instrumentos()
        for inst in instrumentos:
            self.stdout.write(
                self.style.SUCCESS(
                    f'Instrumento cargado: {inst.nombre} ({inst.preguntas.count()} preguntas)'
                )
            )
