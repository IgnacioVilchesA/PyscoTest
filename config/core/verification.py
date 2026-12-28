"""Servicio de verificación de correo electrónico mediante código numérico de 6 dígitos."""

from __future__ import annotations

from datetime import timedelta
import logging
import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from .models import CodigoVerificacionCorreo, PerfilPsicologo
from .security import enmascarar_identificador

logger = logging.getLogger('core.security')

# Hash ficticio para igualar tiempos de respuesta cuando el correo no existe o no aplica.
DUMMY_OTP_HASH = make_password('000000')


def _minutos_expiracion() -> int:
    return int(getattr(settings, 'EMAIL_VERIFICATION_EXPIRY_MINUTES', 10))


def _max_intentos() -> int:
    return int(getattr(settings, 'EMAIL_VERIFICATION_MAX_ATTEMPTS', 5))


def _max_reenvios_hora() -> int:
    return int(getattr(settings, 'EMAIL_VERIFICATION_MAX_RESENDS_PER_HOUR', 5))


def generar_codigo_6_digitos() -> str:
    """Genera un código numérico aleatorio criptográficamente seguro de 6 dígitos."""
    return f'{secrets.randbelow(1_000_000):06d}'


def emitir_codigo_verificacion(usuario: User) -> tuple[CodigoVerificacionCorreo, str]:
    """Invalida códigos anteriores, crea uno nuevo con hash y expiración de 10 minutos."""
    codigo_plano = generar_codigo_6_digitos()
    expira_en = timezone.now() + timedelta(minutes=_minutos_expiracion())

    with transaction.atomic():
        User.objects.select_for_update().get(pk=usuario.pk)
        CodigoVerificacionCorreo.objects.filter(
            usuario=usuario,
            usado=False,
            invalido=False,
        ).update(invalido=True)
        registro = CodigoVerificacionCorreo.objects.create(
            usuario=usuario,
            codigo_hash=make_password(codigo_plano),
            expira_en=expira_en,
        )

    return registro, codigo_plano


def enviar_correo_verificacion(
    destinatario: str,
    codigo_plano: str,
    nombre_completo: str = '',
) -> bool:
    """Envía el código de verificación de 6 dígitos por correo sin registrar el código en logs."""
    minutos = _minutos_expiracion()
    contexto = {
        'nombre': nombre_completo or 'Profesional',
        'codigo': codigo_plano,
        'minutos_expiracion': minutos,
    }
    asunto = 'Verifica tu correo electrónico en PsychoTest'
    cuerpo = render_to_string('verificar_correo_email.txt', contexto)

    try:
        send_mail(
            subject=asunto,
            message=cuerpo,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[destinatario],
            fail_silently=False,
        )
        return True
    except Exception as exc:
        logger.error(
            'Error al enviar correo de verificación email_hash=%s error_type=%s',
            enmascarar_identificador(destinatario),
            type(exc).__name__,
        )
        return False


def excede_limite_reenvios_db(usuario: User) -> bool:
    """Comprueba en base de datos si el usuario ya agotó las solicitudes de código en la última hora."""
    hace_una_hora = timezone.now() - timedelta(hours=1)
    enviados = CodigoVerificacionCorreo.objects.filter(
        usuario=usuario,
        creado_en__gte=hace_una_hora,
    ).count()
    return enviados >= _max_reenvios_hora()


def verificar_codigo_usuario(email: str, codigo_plano: str) -> tuple[bool, str]:
    """Valida el código de 6 dígitos de forma atómica y mitiga timing attacks.

    Devuelve (es_valido, motivo). El motivo es solo para auditoría interna;
    la vista debe mostrar un mensaje genérico para evitar enumeración de usuarios.
    """
    email_norm = (email or '').strip().lower()
    codigo_limpio = (codigo_plano or '').strip()

    with transaction.atomic():
        perfil = (
            PerfilPsicologo.objects.select_for_update()
            .select_related('usuario')
            .filter(email__iexact=email_norm)
            .first()
        )
        if perfil is None or perfil.correo_verificado:
            check_password(codigo_limpio, DUMMY_OTP_HASH)
            return False, 'not_found_or_verified'

        codigo_obj = (
            CodigoVerificacionCorreo.objects.select_for_update()
            .filter(usuario=perfil.usuario, usado=False, invalido=False)
            .order_by('-creado_en', '-id')
            .first()
        )
        if codigo_obj is None:
            check_password(codigo_limpio, DUMMY_OTP_HASH)
            return False, 'no_active_code'

        if codigo_obj.esta_expirado():
            codigo_obj.invalido = True
            codigo_obj.save(update_fields=['invalido'])
            check_password(codigo_limpio, DUMMY_OTP_HASH)
            return False, 'expired'

        max_int = _max_intentos()
        if codigo_obj.intentos >= max_int:
            codigo_obj.invalido = True
            codigo_obj.save(update_fields=['invalido'])
            check_password(codigo_limpio, DUMMY_OTP_HASH)
            return False, 'max_attempts'

        if not codigo_obj.verificar_codigo(codigo_limpio):
            codigo_obj.intentos += 1
            campos = ['intentos']
            if codigo_obj.intentos >= max_int:
                codigo_obj.invalido = True
                campos.append('invalido')
            codigo_obj.save(update_fields=campos)
            return False, 'wrong_code'

        ahora = timezone.now()
        codigo_obj.usado = True
        codigo_obj.save(update_fields=['usado'])
        CodigoVerificacionCorreo.objects.filter(
            usuario=perfil.usuario,
            usado=False,
            invalido=False,
        ).exclude(pk=codigo_obj.pk).update(invalido=True)

        perfil.correo_verificado = True
        perfil.fecha_verificacion = ahora
        perfil.save(update_fields=['correo_verificado', 'fecha_verificacion'])

        usuario = perfil.usuario
        if not usuario.is_active:
            usuario.is_active = True
            usuario.save(update_fields=['is_active'])

        return True, 'ok'
