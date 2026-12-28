from django.apps import AppConfig
from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def check_production_email_and_cache(app_configs, **kwargs):
    warnings = []
    if settings.DEBUG:
        return warnings

    email_backend = getattr(settings, 'EMAIL_BACKEND', '')
    if 'console' in email_backend or 'locmem' in email_backend or 'dummy' in email_backend:
        warnings.append(
            Warning(
                'El backend de correo no envía mensajes reales en producción.',
                hint=(
                    'Configura EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend '
                    'junto con EMAIL_HOST, EMAIL_PORT, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD '
                    'y DEFAULT_FROM_EMAIL.'
                ),
                id='core.W001',
            )
        )
    elif 'smtp' in email_backend and not getattr(settings, 'EMAIL_HOST', '').strip():
        warnings.append(
            Warning(
                'EMAIL_BACKEND SMTP está activo pero EMAIL_HOST está vacío.',
                hint='Define EMAIL_HOST y las credenciales SMTP para habilitar la recuperación de contraseña.',
                id='core.W001',
            )
        )

    cache_backend = settings.CACHES.get('default', {}).get('BACKEND', '')
    if 'LocMemCache' in cache_backend:
        warnings.append(
            Warning(
                'CACHES["default"] usa LocMemCache en producción.',
                hint=(
                    'En despliegues multi-proceso o serverless (como Vercel), configura REDIS_URL '
                    'o DJANGO_CACHE_BACKEND (RedisCache, PyMemcacheCache o DatabaseCache) para compartir '
                    'los contadores de bloqueo por fuerza bruta.'
                ),
                id='core.W002',
            )
        )

    return warnings


class CoreConfig(AppConfig):
    name = 'core'
