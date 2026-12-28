"""Utilidades de seguridad para limitación de intentos, IP de cliente y validación."""

from __future__ import annotations

import hashlib
import logging
import secrets
import time

from django.conf import settings
from django.core import signing
from django.core.cache import cache

from .utils import normalizar_rut
from .validators import es_formato_rut_valido

logger = logging.getLogger('core.security')
FORM_TOKEN_SALT = 'core.registro.form-token'


def obtener_ip_cliente(request) -> str:
    """Obtiene la IP del cliente respetando X-Forwarded-For solo si hay proxy confiable."""
    if getattr(settings, 'TRUST_X_FORWARDED_FOR', False):
        xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if xff:
            return xff.split(',')[0].strip()
    return (request.META.get('REMOTE_ADDR') or 'unknown').strip()


def _clave_cache(prefijo: str, *partes: str) -> str:
    raw = '|'.join(str(p or '').strip().lower() for p in partes)
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()
    return f'sec:{prefijo}:{digest}'


def obtener_bloqueo_segundos(prefijo: str, *identificadores: str) -> int:
    """Devuelve los segundos restantes reales de bloqueo (>0 si está bloqueado, 0 si no)."""
    clave_bloqueo = _clave_cache(f'{prefijo}:lock', *identificadores)
    if cache.get(clave_bloqueo):
        bloqueado_hasta = cache.get(f'{clave_bloqueo}:until')
        if bloqueado_hasta is not None:
            restante = int(float(bloqueado_hasta) - time.time())
            return max(1, restante)
        return 60
    return 0


def esta_bloqueado(prefijo: str, *identificadores: str) -> bool:
    """Indica si el identificador está actualmente bloqueado en caché."""
    clave_bloqueo = _clave_cache(f'{prefijo}:lock', *identificadores)
    return bool(cache.get(clave_bloqueo))


def registrar_intento_fallido(
    prefijo: str,
    *identificadores: str,
    max_intentos: int = 5,
    ventana_segundos: int = 300,
    bloqueo_segundos: int = 300,
) -> tuple[bool, int]:
    """Incrementa el contador en servidor y activa bloqueo al superar max_intentos.

    Devuelve (quedo_bloqueado, intentos_actuales).
    """
    clave_intentos = _clave_cache(f'{prefijo}:attempts', *identificadores)
    clave_bloqueo = _clave_cache(f'{prefijo}:lock', *identificadores)

    # Uso atómico de add() antes de incr() para evitar condiciones de carrera entre workers.
    if cache.add(clave_intentos, 1, timeout=ventana_segundos):
        intentos = 1
    else:
        try:
            intentos = cache.incr(clave_intentos)
        except ValueError:
            cache.add(clave_intentos, 1, timeout=ventana_segundos)
            intentos = 1

    if intentos >= max_intentos:
        cache.set(clave_bloqueo, True, timeout=bloqueo_segundos)
        cache.set(
            f'{clave_bloqueo}:until',
            time.time() + bloqueo_segundos,
            timeout=bloqueo_segundos,
        )
        cache.delete(clave_intentos)
        return True, intentos

    return False, intentos


def limpiar_intentos(prefijo: str, *identificadores: str) -> None:
    """Limpia los contadores de intentos y bloqueo tras un acceso exitoso."""
    cache.delete(_clave_cache(f'{prefijo}:attempts', *identificadores))
    clave_bloqueo = _clave_cache(f'{prefijo}:lock', *identificadores)
    cache.delete(clave_bloqueo)
    cache.delete(f'{clave_bloqueo}:until')


def comparar_secreto(ingresado: str, esperado: str) -> bool:
    """Compara secretos en tiempo constante soportando caracteres Unicode (UTF-8)."""
    if not isinstance(ingresado, str) or not isinstance(esperado, str):
        return False
    return secrets.compare_digest(
        ingresado.encode('utf-8'),
        esperado.encode('utf-8'),
    )


def enmascarar_identificador(valor: str) -> str:
    """Devuelve una huella corta SHA-256 para auditar sin exponer datos personales."""
    limpio = (valor or '').strip().lower()
    if not limpio:
        return 'none'
    return hashlib.sha256(limpio.encode('utf-8')).hexdigest()[:12]


def generar_token_formulario() -> str:
    """Genera un token firmado con marca de tiempo para protección anti-bot en formularios."""
    return signing.dumps(
        {'ts': time.time(), 'n': secrets.token_urlsafe(8)},
        salt=FORM_TOKEN_SALT,
    )


def validar_token_formulario(
    token: str,
    min_segundos: int = 2,
    max_segundos: int = 3600,
) -> tuple[bool, str]:
    """Valida firma, antigüedad máxima y tiempo mínimo de llenado del token del formulario."""
    token = (token or '').strip()
    if not token:
        return False, 'missing'

    try:
        datos = signing.loads(token, salt=FORM_TOKEN_SALT, max_age=max_segundos)
    except signing.SignatureExpired:
        return False, 'expired'
    except signing.BadSignature:
        return False, 'invalid'

    if not isinstance(datos, dict) or not isinstance(datos.get('ts'), (int, float)):
        return False, 'invalid'

    edad = time.time() - float(datos['ts'])
    if edad < -5:
        # Marca de tiempo manipulada o en el futuro.
        return False, 'invalid'
    if min_segundos > 0 and edad < min_segundos:
        return False, 'too_fast'

    return True, 'ok'


def validar_rut_chileno(rut: str) -> bool:
    """Valida formato estricto y dígito verificador de un RUT chileno (algoritmo módulo 11)."""
    if not es_formato_rut_valido(rut):
        return False
    normalizado = normalizar_rut(rut)
    if '-' not in normalizado:
        return False
    cuerpo, dv = normalizado.split('-', 1)
    if not cuerpo.isdigit() or not (6 <= len(cuerpo) <= 9) or len(dv) != 1:
        return False
    if dv not in '0123456789K':
        return False

    suma = 0
    multiplicador = 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplicador
        multiplicador = 2 if multiplicador == 7 else multiplicador + 1

    resto = 11 - (suma % 11)
    if resto == 11:
        dv_esperado = '0'
    elif resto == 10:
        dv_esperado = 'K'
    else:
        dv_esperado = str(resto)

    return dv == dv_esperado
