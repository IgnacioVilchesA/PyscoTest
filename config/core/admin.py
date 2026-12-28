from django.contrib import admin
from .models import (
    Alternativa,
    CodigoVerificacionCorreo,
    Evaluacion,
    Instrumento,
    PerfilPsicologo,
    Postulante,
    Pregunta,
    Respuesta,
)


@admin.register(PerfilPsicologo)
class PerfilPsicologoAdmin(admin.ModelAdmin):
    list_display = ('nombre_completo', 'email', 'rut', 'correo_verificado', 'usuario')
    list_filter = ('correo_verificado',)
    search_fields = ('nombre_completo', 'email', 'rut', 'rut_normalizado', 'usuario__email')
    readonly_fields = ('rut_normalizado', 'fecha_verificacion')


@admin.register(CodigoVerificacionCorreo)
class CodigoVerificacionCorreoAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'creado_en', 'expira_en', 'intentos', 'usado', 'invalido')
    list_filter = ('usado', 'invalido')
    exclude = ('codigo_hash',)
    readonly_fields = ('usuario', 'creado_en', 'expira_en', 'intentos', 'usado', 'invalido')


@admin.register(Postulante)
class PostulanteAdmin(admin.ModelAdmin):
    list_display = (
        'nombre_completo',
        'tipo_documento',
        'rut',
        'pais_documento',
        'fecha_nacimiento',
        'correo',
        'cargo',
        'creado_por',
    )
    search_fields = ('nombre_completo', 'rut', 'rut_normalizado', 'correo')
    exclude = ('codigo_acceso_hash',)
    readonly_fields = ('rut_normalizado', 'codigo_acceso_actualizado', 'fecha_registro')


@admin.register(Instrumento)
class InstrumentoAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'codigo', 'tipo_respuesta', 'cantidad_preguntas', 'activo')


@admin.register(Pregunta)
class PreguntaAdmin(admin.ModelAdmin):
    list_display = ('instrumento', 'orden', 'seccion', 'texto')
    list_filter = ('instrumento',)


@admin.register(Alternativa)
class AlternativaAdmin(admin.ModelAdmin):
    list_display = ('pregunta', 'orden', 'texto', 'valor')
    list_filter = ('pregunta__instrumento',)


@admin.register(Evaluacion)
class EvaluacionAdmin(admin.ModelAdmin):
    list_display = (
        'postulante',
        'instrumento',
        'estado',
        'fecha_creacion',
        'fecha_vencimiento',
        'fecha_completada',
    )
    list_filter = ('estado', 'instrumento')
    search_fields = ('postulante__nombre_completo', 'postulante__rut')


@admin.register(Respuesta)
class RespuestaAdmin(admin.ModelAdmin):
    list_display = ('evaluacion', 'pregunta', 'alternativa', 'fecha_respuesta')
    list_filter = ('evaluacion__instrumento',)
