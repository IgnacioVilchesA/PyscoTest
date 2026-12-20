"""Utilidades de seguridad para limitación de intentos, IP de cliente y validación."""

from __future__ import annotations

import hashlib
import logging

from django.conf import settings
from django.core.cache import cache

from .utils import normalizar_rut

logger = logging.getLogger('core.security')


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
    """Devuelve los segundos restantes de bloqueo (>0 si está bloqueado, 0 si no)."""
    clave_bloqueo = _clave_cache(f'{prefijo}:lock', *identificadores)
    if cache.get(clave_bloqueo):
        ttl = cache.get(f'{clave_bloqueo}:ttl')
        return max(1, int(ttl)) if ttl else 60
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

    intentos = cache.get(clave_intentos)
    if intentos is None:
        intentos = 1
        cache.set(clave_intentos, intentos, timeout=ventana_segundos)
    else:
        try:
            intentos = cache.incr(clave_intentos)
        except ValueError:
            intentos = 1
            cache.set(clave_intentos, intentos, timeout=ventana_segundos)

    if intentos >= max_intentos:
        cache.set(clave_bloqueo, True, timeout=bloqueo_segundos)
        cache.set(f'{clave_bloqueo}:ttl', bloqueo_segundos, timeout=bloqueo_segundos)
        cache.delete(clave_intentos)
        return True, intentos

    return False, intentos


def limpiar_intentos(prefijo: str, *identificadores: str) -> None:
    """Limpia los contadores de intentos y bloqueo tras un acceso exitoso."""
    cache.delete(_clave_cache(f'{prefijo}:attempts', *identificadores))
    clave_bloqueo = _clave_cache(f'{prefijo}:lock', *identificadores)
    cache.delete(clave_bloqueo)
    cache.delete(f'{clave_bloqueo}:ttl')


def validar_rut_chileno(rut: str) -> bool:
    """Valida formato y dígito verificador de un RUT chileno (algoritmo módulo 11)."""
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
