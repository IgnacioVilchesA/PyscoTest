import uuid

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

from .utils import generar_codigo_plano, normalizar_rut


class PerfilPsicologo(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='perfil_psicologo',
    )
    nombre_completo = models.CharField(max_length=150)
    rut = models.CharField(max_length=20)
    rut_normalizado = models.CharField(max_length=16, unique=True)

    def __str__(self):
        return self.nombre_completo


class Postulante(models.Model):
    nombre_completo = models.CharField(max_length=150)
    rut = models.CharField(max_length=12, unique=True)
    rut_normalizado = models.CharField(max_length=16, unique=True, blank=True, null=True)
    fecha_nacimiento = models.DateField(null=True, blank=True)
    correo = models.EmailField(blank=True)
    cargo = models.CharField(max_length=100, blank=True)
    codigo_acceso_hash = models.CharField(max_length=128, blank=True)
    codigo_acceso_actualizado = models.DateTimeField(null=True, blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pacientes_registrados',
    )
    fecha_registro = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        self.rut = self.rut.strip().upper()
        norm = normalizar_rut(self.rut)
        self.rut_normalizado = norm or None
        super().save(*args, **kwargs)

    def generar_codigo_acceso(self) -> str:
        """Genera, guarda en hash y retorna un nuevo codigo de acceso individual."""
        codigo = generar_codigo_plano(8)
        self.codigo_acceso_hash = make_password(codigo)
        self.codigo_acceso_actualizado = timezone.now()
        self.save(update_fields=['codigo_acceso_hash', 'codigo_acceso_actualizado'])
        return codigo

    def verificar_codigo_acceso(self, codigo: str) -> bool:
        """Valida el codigo ingresado contra el hash almacenado."""
        if not self.codigo_acceso_hash or not codigo:
            return False
        return check_password(codigo.strip().upper(), self.codigo_acceso_hash)

    def tiene_codigo_acceso(self) -> bool:
        return bool(self.codigo_acceso_hash)

    def __str__(self):
        return self.nombre_completo


class Instrumento(models.Model):
    TIPOS_RESPUESTA = [
        ('likert_4', 'Escala Likert (4 opciones)'),
        ('likert_4_secciones', 'Escala Likert por secciones'),
        ('eleccion_forzada_ab', 'Elección forzada (A / B)'),
        ('libre', 'Personalizada'),
    ]

    codigo = models.SlugField(max_length=40, unique=True, null=True, blank=True)
    nombre = models.CharField(max_length=150)
    cantidad_preguntas = models.PositiveIntegerField()
    descripcion = models.TextField(blank=True)
    instrucciones = models.TextField(blank=True)
    tipo_respuesta = models.CharField(
        max_length=30,
        choices=TIPOS_RESPUESTA,
        default='likert_4',
    )
    activo = models.BooleanField(default=True)

    def __str__(self):
        return self.nombre


class Pregunta(models.Model):
    instrumento = models.ForeignKey(
        Instrumento,
        on_delete=models.CASCADE,
        related_name='preguntas',
    )
    texto = models.CharField(max_length=500)
    orden = models.PositiveIntegerField(default=1)
    seccion = models.CharField(max_length=120, blank=True)
    instruccion_seccion = models.TextField(blank=True)

    class Meta:
        ordering = ('orden', 'id')
        unique_together = ('instrumento', 'orden')

    def __str__(self):
        return f'{self.instrumento.nombre}: {self.texto}'


class Alternativa(models.Model):
    pregunta = models.ForeignKey(
        Pregunta,
        on_delete=models.CASCADE,
        related_name='alternativas',
    )
    texto = models.CharField(max_length=400)
    valor = models.IntegerField(default=0)
    orden = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ('orden', 'id')
        unique_together = ('pregunta', 'orden')

    def __str__(self):
        return f'{self.texto} ({self.valor})'


class Evaluacion(models.Model):
    ESTADOS = [
        ('pendiente', 'Pendiente'),
        ('en_proceso', 'En proceso'),
        ('completada', 'Completada'),
        ('vencida', 'Vencida'),
    ]

    postulante = models.ForeignKey(
        Postulante,
        on_delete=models.CASCADE,
        related_name='evaluaciones',
    )
    instrumento = models.ForeignKey(
        Instrumento,
        on_delete=models.PROTECT,
        related_name='evaluaciones',
    )
    asignado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='evaluaciones_asignadas',
    )
    token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    estado = models.CharField(
        max_length=20,
        choices=ESTADOS,
        default='pendiente',
    )
    es_reaplicacion = models.BooleanField(default=False)
    ultima_pregunta_orden = models.PositiveIntegerField(default=1)
    puntaje_total = models.FloatField(null=True, blank=True)
    resultado_resumen = models.JSONField(default=dict, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_vencimiento = models.DateTimeField()
    fecha_completada = models.DateTimeField(null=True, blank=True)

    def esta_vencida(self) -> bool:
        return (
            self.estado != 'completada'
            and self.fecha_vencimiento is not None
            and timezone.now() > self.fecha_vencimiento
        )

    def actualizar_estado_si_vencida(self) -> bool:
        if self.esta_vencida() and self.estado != 'vencida':
            self.estado = 'vencida'
            self.save(update_fields=['estado'])
            return True
        return False

    def progreso_porcentaje(self) -> int:
        total = self.instrumento.preguntas.count()
        if total == 0:
            return 0
        respondidas = self.respuestas.count()
        return min(100, int((respondidas * 100) / total))

    def __str__(self):
        return f'{self.postulante} - {self.instrumento}'


class Respuesta(models.Model):
    evaluacion = models.ForeignKey(
        Evaluacion,
        on_delete=models.CASCADE,
        related_name='respuestas',
    )
    pregunta = models.ForeignKey(
        Pregunta,
        on_delete=models.CASCADE,
        related_name='respuestas',
    )
    alternativa = models.ForeignKey(
        Alternativa,
        on_delete=models.PROTECT,
        related_name='respuestas',
    )
    fecha_respuesta = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('pregunta__orden', 'id')
        unique_together = ('evaluacion', 'pregunta')

    def __str__(self):
        return f'{self.evaluacion} | P{self.pregunta.orden}: {self.alternativa.texto}'
