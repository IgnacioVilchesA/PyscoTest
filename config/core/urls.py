from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

urlpatterns = [
    path('', views.inicio, name='inicio'),
    path(
        'login/',
        views.PsicologoLoginView.as_view(),
        name='login',
    ),

    # Panel del psicologo
    path('panel/', views.panel, name='panel'),
    path('pacientes/', views.pacientes, name='pacientes'),
    path('pacientes/nuevo/', views.paciente_editar, name='paciente_nuevo'),
    path('pacientes/<int:pk>/', views.paciente_detalle, name='paciente_detalle'),
    path('pacientes/<int:pk>/editar/', views.paciente_editar, name='paciente_editar'),
    path('pacientes/<int:pk>/codigo/', views.paciente_regenerar_codigo, name='paciente_regenerar_codigo'),
    path('evaluaciones/', views.evaluaciones, name='evaluaciones'),
    path('evaluaciones/nueva/', views.instrumento_editar, name='instrumento_nuevo'),
    path('evaluaciones/<int:pk>/editar/', views.instrumento_editar, name='instrumento_editar'),
    path('evaluaciones/<int:pk>/eliminar/', views.instrumento_eliminar, name='instrumento_eliminar'),
    path('evaluaciones/<int:pk>/preguntas/', views.instrumento_preguntas, name='instrumento_preguntas'),
    path('enlaces/', views.enlaces, name='enlaces'),
    path('resultados/', views.resultados, name='resultados'),
    path('resultados/<int:pk>/', views.resultado_detalle, name='resultado_detalle'),
    path('mi-cuenta/', views.mi_cuenta, name='mi_cuenta'),

    # Portal del paciente y evaluacion interactiva
    path('paciente/acceso/', views.paciente_acceso, name='paciente_acceso'),
    path('paciente/salir/', views.paciente_salir, name='paciente_salir'),
    path('paciente/evaluaciones/', views.paciente_panel, name='paciente_panel'),
    path('paciente/evaluaciones/<uuid:token>/', views.evaluacion_realizar, name='evaluacion_realizar'),
    path('evaluacion/<uuid:token>/', views.evaluacion_por_token, name='evaluacion_por_token'),

    path('logout/', views.cerrar_sesion, name='logout'),
    path('registro/', views.registro, name='registro'),
    path('verificar-correo/', views.verificar_correo, name='verificar_correo'),
    path('verificar-correo/reenviar/', views.reenviar_codigo, name='reenviar_codigo'),

    path(
        'password-reset/',
        auth_views.PasswordResetView.as_view(
            template_name='password_reset.html',
            email_template_name='password_reset_email.txt',
            subject_template_name='password_reset_subject.txt',
            success_url=reverse_lazy('password_reset_done'),
        ),
        name='password_reset',
    ),
    path(
        'password-reset/enviado/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='password_reset_done.html',
        ),
        name='password_reset_done',
    ),
    path(
        'password-reset/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='password_reset_confirm.html',
            success_url=reverse_lazy('password_reset_complete'),
        ),
        name='password_reset_confirm',
    ),
    path(
        'password-reset/completo/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='password_reset_complete.html',
        ),
        name='password_reset_complete',
    ),
]
