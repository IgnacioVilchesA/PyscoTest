"""Middleware de cabeceras de seguridad HTTP y control de caché para rutas sensibles."""

from __future__ import annotations

import secrets

from django.conf import settings


SENSITIVE_PATH_PREFIXES = (
    '/panel/',
    '/pacientes/',
    '/evaluaciones/',
    '/enlaces/',
    '/resultados/',
    '/mi-cuenta/',
    '/paciente/',
    '/evaluacion/',
    '/registro/',
    '/verificar-correo/',
    '/login/',
    '/password-reset/',
)


class SecurityHeadersMiddleware:
    """Agrega CSP con nonce, Permissions-Policy y Cache-Control no-store en vistas sensibles."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)

        # Permissions-Policy restrictiva: la plataforma no requiere hardware sensible.
        response.setdefault(
            'Permissions-Policy',
            'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
        )

        # Evita MIME sniffing (refuerzo adicional a SecurityMiddleware).
        response.setdefault('X-Content-Type-Options', 'nosniff')

        # Política de seguridad de contenido (CSP).
        # El panel de Django admin usa scripts propios, por lo que no se restringe con nonce.
        admin_prefix = '/' + getattr(settings, 'ADMIN_URL', 'admin/').lstrip('/')
        if not request.path.startswith(admin_prefix):
            nonce = request.csp_nonce
            csp = (
                "default-src 'self'; "
                f"script-src 'self' 'nonce-{nonce}' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "font-src 'self' https://cdn.jsdelivr.net data:; "
                "img-src 'self' data:; "
                "connect-src 'self' https://cdn.jsdelivr.net; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'; "
                "object-src 'none';"
            )
            response.setdefault('Content-Security-Policy', csp)

        # Datos clínicos, tokens y códigos de acceso no deben quedar en caché del navegador.
        if request.path.startswith(SENSITIVE_PATH_PREFIXES) or request.path.startswith(admin_prefix):
            response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0, private'
            response['Pragma'] = 'no-cache'
            response['Expires'] = '0'

        return response
