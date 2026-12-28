"""Validadores reutilizables para registro de usuarios y seguridad de contraseñas."""

from __future__ import annotations

import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError


# Dominios temporales/desechables bloqueados por defecto durante el registro.
DEFAULT_BLOCKED_EMAIL_DOMAINS = (
    '10minutemail.com',
    'guerrillamail.com',
    'guerrillamail.info',
    'maildrop.cc',
    'mailinator.com',
    'sharklasers.com',
    'temp-mail.org',
    'tempmail.com',
    'throwawaymail.com',
    'trashmail.com',
    'yopmail.com',
)


class MaximumLengthValidator:
    """Limita la longitud máxima de la contraseña para mitigar DoS de CPU en hashing."""

    def __init__(self, max_length: int = 128):
        self.max_length = max_length

    def validate(self, password: str, user=None) -> None:
        if len(password) > self.max_length:
            raise ValidationError(
                f'La contraseña no puede superar los {self.max_length} caracteres.',
                code='password_too_long',
                params={'max_length': self.max_length},
            )

    def get_help_text(self) -> str:
        return f'Su contraseña debe tener como máximo {self.max_length} caracteres.'


class PasswordComplexityValidator:
    """Exige diversidad de caracteres y rechaza caracteres de control."""

    def __init__(
        self,
        min_uppercase: int = 1,
        min_lowercase: int = 1,
        min_digits: int = 1,
        min_special: int = 1,
    ):
        self.min_uppercase = min_uppercase
        self.min_lowercase = min_lowercase
        self.min_digits = min_digits
        self.min_special = min_special

    def validate(self, password: str, user=None) -> None:
        if any(unicodedata.category(ch) in ('Cc', 'Cf') for ch in password):
            raise ValidationError(
                'La contraseña contiene caracteres no permitidos.',
                code='password_control_chars',
            )
        if password != password.strip():
            raise ValidationError(
                'La contraseña no debe comenzar ni terminar con espacios.',
                code='password_edge_whitespace',
            )

        faltantes = []
        if sum(1 for ch in password if ch.isupper()) < self.min_uppercase:
            faltantes.append('una letra mayúscula')
        if sum(1 for ch in password if ch.islower()) < self.min_lowercase:
            faltantes.append('una letra minúscula')
        if sum(1 for ch in password if ch.isdigit()) < self.min_digits:
            faltantes.append('un número')
        if sum(1 for ch in password if not ch.isalnum() and not ch.isspace()) < self.min_special:
            faltantes.append('un símbolo especial (ej. - _ ! @ # $ % & *)')

        if faltantes:
            raise ValidationError(
                'La contraseña debe incluir al menos: ' + ', '.join(faltantes) + '.',
                code='password_insufficient_complexity',
            )

    def get_help_text(self) -> str:
        return (
            'Su contraseña debe incluir al menos una letra mayúscula, '
            'una minúscula, un número y un símbolo especial.'
        )


def validar_password_sin_rut(password: str, rut_normalizado: str) -> None:
    """Impide que la contraseña contenga el cuerpo numérico del RUT del usuario."""
    if not password or not rut_normalizado or '-' not in rut_normalizado:
        return
    cuerpo = rut_normalizado.split('-', 1)[0]
    if len(cuerpo) >= 6 and cuerpo in password:
        raise ValidationError(
            'La contraseña no puede contener su número de RUT.',
            code='password_contains_rut',
        )


def validar_nombre_completo(valor: str) -> str:
    """Valida y normaliza un nombre completo evitando inyecciones y caracteres invisibles."""
    bruto = valor or ''
    if any(unicodedata.category(ch) in ('Cc', 'Cf') for ch in bruto):
        raise ValidationError(
            'El nombre completo contiene caracteres no permitidos.',
            code='invalid_name_control_chars',
        )

    normalizado = ' '.join(bruto.split())
    if len(normalizado) < 3 or len(normalizado) > 150:
        raise ValidationError(
            'El nombre completo debe tener entre 3 y 150 caracteres.',
            code='invalid_name_length',
        )

    for ch in normalizado:
        cat = unicodedata.category(ch)
        if cat[0] in ('L', 'M'):
            continue
        if ch in (" ", "-", "'", "’", "."):
            continue
        raise ValidationError(
            'El nombre completo solo puede contener letras, espacios, guiones, apóstrofos o puntos.',
            code='invalid_name_chars',
        )

    # Evita nombres compuestos solo por puntuación o iniciales sueltas sin apellido.
    partes = [p for p in normalizado.split(' ') if any(unicodedata.category(c).startswith('L') for c in p)]
    letras_totales = sum(1 for c in normalizado if unicodedata.category(c).startswith('L'))
    if len(partes) < 2 or letras_totales < 4:
        raise ValidationError(
            'Ingrese su nombre y al menos un apellido.',
            code='incomplete_name',
        )

    return normalizado


def validar_email_registro(email: str) -> str:
    """Normaliza y valida el correo electrónico frente a longitudes RFC y dominios bloqueados."""
    bruto = email or ''
    if any(unicodedata.category(ch) in ('Cc', 'Cf') for ch in bruto):
        raise ValidationError(
            'El correo electrónico contiene caracteres no permitidos.',
            code='invalid_email_control_chars',
        )

    normalizado = bruto.strip().lower()
    if len(normalizado) > 254 or '@' not in normalizado:
        raise ValidationError(
            'Ingrese un correo electrónico válido.',
            code='invalid_email_format',
        )

    local, dominio = normalizado.rsplit('@', 1)
    if not local or not dominio or len(local) > 64 or len(dominio) > 253:
        raise ValidationError(
            'Ingrese un correo electrónico válido.',
            code='invalid_email_length',
        )

    if '..' in local or local.startswith('.') or local.endswith('.'):
        raise ValidationError(
            'Ingrese un correo electrónico válido.',
            code='invalid_email_local',
        )

    dominios_bloqueados = {
        d.strip().lower()
        for d in getattr(settings, 'BLOCKED_EMAIL_DOMAINS', DEFAULT_BLOCKED_EMAIL_DOMAINS)
        if d.strip()
    }
    if dominio in dominios_bloqueados or any(dominio.endswith(f'.{d}') for d in dominios_bloqueados):
        raise ValidationError(
            'No se permiten correos electrónicos temporales o desechables.',
            code='disposable_email_domain',
        )

    return normalizado


def es_formato_rut_valido(rut: str) -> bool:
    """Comprueba que el texto de entrada respete caracteres válidos de RUT chileno."""
    if not rut:
        return False
    return bool(re.fullmatch(
        r'\s*(?:\d{1,3}(?:\.\s*\d{3}){1,2}|\d{1,3}(?:\s+\d{3}){1,2}|\d{6,9})'
        r'(?:\s*[-‐‑‒–—−]\s*|\s*)[\dkK]\s*',
        rut,
    ))
