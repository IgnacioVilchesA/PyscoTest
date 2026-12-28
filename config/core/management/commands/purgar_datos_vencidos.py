"""Aplica política de retención sobre evaluaciones y postulantes antiguos."""

from __future__ import annotations

from datetime import timedelta
import logging

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from core.models import Evaluacion, Postulante
from core.utils import hash_identificador

logger = logging.getLogger('core.security')


class Command(BaseCommand):
    help = (
        'Evalúa, anonimiza o elimina evaluaciones y postulantes que superan '
        'el período de retención. Por defecto solo simula (--dry-run).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dias-retencion',
            type=int,
            default=getattr(settings, 'DATA_RETENTION_DAYS', 365),
            help='Antigüedad mínima en días para aplicar retención (por defecto: DATA_RETENTION_DAYS o 365).',
        )
        parser.add_argument(
            '--modo',
            choices=('eliminar', 'anonimizar'),
            default='eliminar',
            help='Acción a aplicar sobre los registros elegibles (por defecto: eliminar).',
        )
        parser.add_argument(
            '--incluir-postulantes-sin-evaluaciones',
            action='store_true',
            help='Incluye postulantes registrados antes de la fecha límite que nunca tuvieron evaluaciones.',
        )
        parser.add_argument(
            '--confirmar',
            action='store_true',
            help='Ejecuta efectivamente los cambios. Sin este flag solo se informa el impacto.',
        )

    def handle(self, *args, **options):
        dias = options['dias_retencion']
        if dias <= 0:
            raise CommandError('--dias-retencion debe ser un entero positivo.')

        modo = options['modo']
        confirmar = options['confirmar']
        incluir_sin_ev = options['incluir_postulantes_sin_evaluaciones']
        limite = timezone.now() - timedelta(days=dias)

        evals_qs = Evaluacion.objects.filter(fecha_creacion__lt=limite)
        evals_count = evals_qs.count()

        # Postulantes elegibles: ya no tienen evaluaciones recientes (posteriores al límite).
        postulantes_con_actividad_reciente = (
            Evaluacion.objects.filter(fecha_creacion__gte=limite)
            .values_list('postulante_id', flat=True)
            .distinct()
        )
        postulantes_qs = Postulante.objects.exclude(
            pk__in=postulantes_con_actividad_reciente
        ).exclude(
            rut__startswith='X',
            rut_normalizado__isnull=True,
        )

        if incluir_sin_ev:
            postulantes_elegibles = postulantes_qs.filter(fecha_registro__lt=limite)
        else:
            ids_antiguos = (
                Evaluacion.objects.values('postulante_id')
                .annotate(ultima=Max('fecha_creacion'))
                .filter(ultima__lt=limite)
                .values_list('postulante_id', flat=True)
            )
            postulantes_elegibles = postulantes_qs.filter(pk__in=ids_antiguos)

        postulantes_ids = list(postulantes_elegibles.values_list('pk', flat=True))
        postulantes_count = len(postulantes_ids)

        prefijo = 'EJECUCIÓN' if confirmar else 'SIMULACIÓN (dry-run)'
        self.stdout.write(
            f'[{prefijo}] Retención: {dias} días (anterior a {limite:%Y-%m-%d %H:%M %Z}) | modo={modo}'
        )
        self.stdout.write(f'  - Evaluaciones elegibles: {evals_count}')
        self.stdout.write(f'  - Postulantes elegibles: {postulantes_count}')

        if not confirmar:
            self.stdout.write(
                self.style.WARNING(
                    'No se modificaron datos. Ejecuta nuevamente con --confirmar para aplicar.'
                )
            )
            return

        with transaction.atomic():
            if modo == 'eliminar':
                evals_eliminadas, _ = evals_qs.delete()
                postulantes_afectados, _ = Postulante.objects.filter(pk__in=postulantes_ids).delete()
                logger.info(
                    'Retención aplicada modo=eliminar dias=%s evals_borradas=%s postulantes_borrados=%s',
                    dias,
                    evals_eliminadas,
                    postulantes_afectados,
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f'Eliminación completada (evaluaciones={evals_count}, postulantes={postulantes_count}).'
                    )
                )
            else:
                anonimizados = 0
                for pk in postulantes_ids:
                    Postulante.objects.filter(pk=pk).update(
                        nombre_completo=f'Postulante anonimizado #{pk}',
                        tipo_documento='otro',
                        pais_documento='Chile',
                        rut=f'X{pk}',
                        rut_normalizado=None,
                        identificador_hash=hash_identificador('otro', 'Chile', f'X{pk}'),
                        fecha_nacimiento=None,
                        correo='',
                        cargo='',
                        codigo_acceso_hash='',
                        codigo_acceso_actualizado=None,
                    )
                    anonimizados += 1
                logger.info(
                    'Retención aplicada modo=anonimizar dias=%s postulantes_anonimizados=%s',
                    dias,
                    anonimizados,
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f'Anonimización completada (postulantes={anonimizados}). '
                        'Las evaluaciones se conservan sin datos identificables.'
                    )
                )
