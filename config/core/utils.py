import hashlib
import re
import secrets
import unicodedata


CODIGOS_ALFABETO = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def normalizar_rut(rut: str) -> str:
    """Normaliza un RUT chileno quitando puntos, espacios y estandarizando guion y K."""
    limpio = re.sub(r'[^0-9kK]', '', (rut or '').strip()).upper()
    if len(limpio) <= 1:
        return limpio
    return f'{limpio[:-1]}-{limpio[-1]}'


def formatear_rut(rut: str) -> str:
    """Devuelve el RUT en formato legible (ej. 12.345.678-9) si tiene cuerpo y dv."""
    normalizado = normalizar_rut(rut)
    if '-' not in normalizado:
        return normalizado
    cuerpo, dv = normalizado.split('-', 1)
    if not cuerpo.isdigit():
        return normalizado
    grupos = []
    while cuerpo:
        grupos.append(cuerpo[-3:])
        cuerpo = cuerpo[:-3]
    return f'{".".join(reversed(grupos))}-{dv}'


def hash_identificador(tipo_documento: str, pais_documento: str, numero: str) -> str:
    """Genera una clave estable para identificar documentos por tipo y país emisor."""
    pais = unicodedata.normalize(
        'NFKD',
        unicodedata.normalize('NFKC', pais_documento or ''),
    ).casefold()
    pais = ''.join(caracter for caracter in pais if unicodedata.category(caracter) != 'Mn')
    partes = (
        (tipo_documento or '').strip().casefold(),
        ' '.join(pais.split()),
        ' '.join(unicodedata.normalize('NFKC', numero or '').split()).casefold(),
    )
    return hashlib.sha256('\0'.join(partes).encode('utf-8')).hexdigest()


def normalizar_nombre(nombre: str) -> str:
    """Normaliza un nombre para comparacion insensible a mayusculas, tildes y espacios extra."""
    texto = ' '.join((nombre or '').strip().split()).lower()
    sin_tildes = ''.join(
        c for c in unicodedata.normalize('NFD', texto)
        if unicodedata.category(c) != 'Mn'
    )
    return sin_tildes


def generar_codigo_plano(longitud: int = 8) -> str:
    """Genera un codigo alfanumerico aleatorio sin caracteres ambiguos."""
    return ''.join(secrets.choice(CODIGOS_ALFABETO) for _ in range(longitud))
