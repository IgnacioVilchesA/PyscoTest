import uuid

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

from .utils import formatear_rut, generar_codigo_plano, hash_identificador, normalizar_rut


class PerfilPsicologo(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='perfil_psicologo',
    )
    nombre_completo = models.CharField(max_length=150)
    email = models.EmailField(max_length=150, unique=True)
    rut = models.CharField(max_length=20)
    rut_normalizado = models.CharField(max_length=16, unique=True)
    correo_verificado = models.BooleanField(default=False)
    fecha_verificacion = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        elif self.usuario_id and self.usuario.email:
            self.email = self.usuario.email.strip().lower()
        if self.rut:
            self.rut = formatear_rut(self.rut)
            self.rut_normalizado = normalizar_rut(self.rut)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nombre_completo


class CodigoVerificacionCorreo(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='codigos_verificacion',
    )
    codigo_hash = models.CharField(max_length=128)
    creado_en = models.DateTimeField(auto_now_add=True)
    expira_en = models.DateTimeField(db_index=True)
    intentos = models.PositiveSmallIntegerField(default=0)
    usado = models.BooleanField(default=False)
    invalido = models.BooleanField(default=False)

    class Meta:
        ordering = ('-creado_en', '-id')
        indexes = [
            models.Index(
                fields=['usuario', 'usado', 'invalido', 'expira_en'],
                name='core_codver_usr_estado_idx',
            ),
        ]

    def esta_expirado(self) -> bool:
        return timezone.now() >= self.expira_en

    def esta_vigente(self) -> bool:
        return not self.usado and not self.invalido and not self.esta_expirado()

    def verificar_codigo(self, codigo_plano: str) -> bool:
        if not self.codigo_hash or not codigo_plano:
            return False
        return check_password(codigo_plano.strip(), self.codigo_hash)

    def __str__(self):
        estado = 'usado' if self.usado else ('inválido' if self.invalido else 'activo')
        return f'Código verificación user_id={self.usuario_id} ({estado})'


class Postulante(models.Model):
    TIPOS_DOCUMENTO = [
        ('rut_chileno', 'RUT chileno'),
        ('cedula_extranjera', 'Cédula de identidad extranjera'),
        ('pasaporte', 'Pasaporte'),
        ('otro', 'Otro documento'),
    ]

    nombre_completo = models.CharField(max_length=150)
    tipo_documento = models.CharField(
        max_length=24,
        choices=TIPOS_DOCUMENTO,
        default='rut_chileno',
    )
    pais_documento = models.CharField(max_length=80, default='Chile')
    rut = models.CharField(max_length=100)
    rut_normalizado = models.CharField(max_length=16, unique=True, blank=True, null=True)
    identificador_hash = models.CharField(max_length=64, unique=True, editable=False)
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
        self.rut = ' '.join(self.rut.strip().upper().split())
        if self.tipo_documento == 'rut_chileno':
            self.pais_documento = 'Chile'
            self.rut = formatear_rut(self.rut)
            self.rut_normalizado = normalizar_rut(self.rut) or None
        else:
            self.rut_normalizado = None
        self.identificador_hash = hash_identificador(
            self.tipo_documento,
            self.pais_documento,
            self.rut,
        )
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and {
            'rut',
            'tipo_documento',
            'pais_documento',
        }.intersection(update_fields):
            kwargs['update_fields'] = set(update_fields) | {
                'rut_normalizado',
                'identificador_hash',
            }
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
        total = getattr(self, 'total_preguntas_count', None)
        if total is None:
            total = self.instrumento.preguntas.count()
        if total == 0:
            return 0
        respondidas = getattr(self, 'respondidas_count', None)
        if respondidas is None:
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
