from functools import wraps
import logging
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    AccesoPacienteForm,
    AsignarEvaluacionesForm,
    AlternativaFormSet,
    CuentaForm,
    EvaluacionForm,
    InstrumentoForm,
    PostulanteForm,
    PreguntaForm,
    ReenviarCodigoForm,
    RegistroForm,
    StyledPasswordChangeForm,
    VerificarCorreoForm,
)
from .models import (
    Alternativa,
    Evaluacion,
    Instrumento,
    PerfilPsicologo,
    Postulante,
    Pregunta,
    Respuesta,
)
from .scoring import calcular_resultado_evaluacion
from .security import (
    enmascarar_identificador,
    esta_bloqueado,
    generar_token_formulario,
    limpiar_intentos,
    obtener_bloqueo_segundos,
    obtener_ip_cliente,
    registrar_intento_fallido,
)
from .utils import normalizar_nombre, normalizar_rut
from .verification import (
    emitir_codigo_verificacion,
    enviar_correo_verificacion,
    excede_limite_reenvios_db,
    verificar_codigo_usuario,
)

logger = logging.getLogger('core.security')

PACIENTE_SESSION_KEY = 'paciente_autenticado_id'
VERIFICACION_EMAIL_SESSION_KEY = 'verificacion_correo_pendiente'
MAX_INTENTOS_PACIENTE = 5
SEGUNDOS_BLOQUEO_PACIENTE = 300
MAX_INTENTOS_LOGIN = 5
SEGUNDOS_BLOQUEO_LOGIN = 300
MAX_INTENTOS_REGISTRO = 10
VENTANA_REGISTRO_SEGUNDOS = 600
DUMMY_PASSWORD_HASH = make_password('psychotest-timing-mitigation-dummy-secret')


def _pacientes_permitidos(user):
    if user.is_superuser:
        return Postulante.objects.all()
    return Postulante.objects.filter(creado_por=user)


def _evaluaciones_permitidas(user):
    if user.is_superuser:
        return Evaluacion.objects.all()
    return Evaluacion.objects.filter(
        Q(postulante__creado_por=user) | Q(asignado_por=user)
    ).distinct()


def _con_progreso(qs):
    return qs.annotate(
        total_preguntas_count=Count('instrumento__preguntas', distinct=True),
        respondidas_count=Count('respuestas', distinct=True),
    )


def _url_redireccion_segura(request, url: str) -> str | None:
    if not url:
        return None
    if url_has_allowed_host_and_scheme(
        url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return url
    return None


class PsicologoLoginView(LoginView):
    """Login de psicólogos con rate limiting en servidor por IP y usuario."""

    template_name = 'login.html'
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        ip = obtener_ip_cliente(request)
        usuario = (request.POST.get('username') or '').strip().lower()
        bloqueado_ip = esta_bloqueado('login_ip', ip)
        bloqueado_user = bool(usuario) and esta_bloqueado('login_user', ip, usuario)
        if bloqueado_ip or bloqueado_user:
            restante = max(
                obtener_bloqueo_segundos('login_ip', ip),
                obtener_bloqueo_segundos('login_user', ip, usuario) if usuario else 0,
            )
            minutos = max(1, (restante + 59) // 60)
            logger.warning('Login de psicólogo bloqueado por intentos fallidos ip=%s', ip)
            messages.error(
                request,
                f'Demasiados intentos fallidos. Intente nuevamente en {minutos} minuto(s).',
            )
            form = self.get_form()
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        ip = obtener_ip_cliente(self.request)
        user = form.get_user()
        perfil = PerfilPsicologo.objects.filter(usuario=user).first()
        if perfil is not None and not perfil.correo_verificado:
            logger.warning(
                'Login rechazado por correo no verificado user_id=%s ip=%s',
                user.pk,
                ip,
            )
            self.request.session[VERIFICACION_EMAIL_SESSION_KEY] = perfil.email
            messages.error(
                self.request,
                'Debes verificar tu correo electrónico antes de iniciar sesión.',
            )
            return redirect('verificar_correo')

        usuario = (self.request.POST.get('username') or '').strip().lower()
        limpiar_intentos('login_ip', ip)
        if usuario:
            limpiar_intentos('login_user', ip, usuario)
        self.request.session.pop(PACIENTE_SESSION_KEY, None)
        logger.info('Inicio de sesión exitoso de psicólogo user_id=%s ip=%s', user.pk, ip)
        return super().form_valid(form)

    def form_invalid(self, form):
        ip = obtener_ip_cliente(self.request)
        usuario = (self.request.POST.get('username') or '').strip().lower()
        bloqueado_ip, _ = registrar_intento_fallido(
            'login_ip',
            ip,
            max_intentos=MAX_INTENTOS_LOGIN * 2,
            ventana_segundos=SEGUNDOS_BLOQUEO_LOGIN,
            bloqueo_segundos=SEGUNDOS_BLOQUEO_LOGIN,
        )
        bloqueado_user = False
        if usuario:
            bloqueado_user, _ = registrar_intento_fallido(
                'login_user',
                ip,
                usuario,
                max_intentos=MAX_INTENTOS_LOGIN,
                ventana_segundos=SEGUNDOS_BLOQUEO_LOGIN,
                bloqueo_segundos=SEGUNDOS_BLOQUEO_LOGIN,
            )
        if bloqueado_ip or bloqueado_user:
            logger.warning('Cuenta/IP bloqueada temporalmente tras intentos fallidos de login ip=%s', ip)
            messages.error(
                self.request,
                'Se superó el límite de intentos fallidos. Acceso bloqueado temporalmente por 5 minutos.',
            )
        else:
            logger.warning('Intento fallido de inicio de sesión de psicólogo ip=%s', ip)
        return super().form_invalid(form)


def _actualizar_vencidas(postulante=None):
    qs = Evaluacion.objects.filter(
        estado__in=['pendiente', 'en_proceso'],
        fecha_vencimiento__lt=timezone.now(),
    )
    if postulante is not None:
        qs = qs.filter(postulante=postulante)
    qs.update(estado='vencida')


def paciente_requerido(view_func):
    """Exige sesion valida del postulante independiente de la sesion de psicologo."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        paciente_id = request.session.get(PACIENTE_SESSION_KEY)
        if not paciente_id:
            next_url = quote(request.get_full_path(), safe='/:?=')
            return redirect(f"{reverse('paciente_acceso')}?next={next_url}")
        paciente = Postulante.objects.filter(pk=paciente_id).first()
        if not paciente:
            request.session.pop(PACIENTE_SESSION_KEY, None)
            return redirect('paciente_acceso')
        request.paciente_actual = paciente
        return view_func(request, *args, **kwargs)

    return _wrapped


def inicio(request):
    return render(request, 'inicio.html')


@login_required
def panel(request):
    _actualizar_vencidas()
    pacientes_qs = _pacientes_permitidos(request.user)
    evaluaciones_qs = _evaluaciones_permitidas(request.user)
    evaluaciones_recientes = evaluaciones_qs.select_related(
        'postulante', 'instrumento'
    ).order_by('-fecha_creacion')[:8]
    context = {
        'total_postulantes': pacientes_qs.count(),
        'total_evaluaciones': evaluaciones_qs.count(),
        'evaluaciones_pendientes': evaluaciones_qs.filter(
            estado__in=['pendiente', 'en_proceso']
        ).count(),
        'evaluaciones_completadas': evaluaciones_qs.filter(
            estado='completada'
        ).count(),
        'evaluaciones_recientes': evaluaciones_recientes,
    }
    return render(request, 'panel.html', context)


@login_required
def pacientes(request):
    _actualizar_vencidas()
    q = (request.GET.get('q') or '').strip()
    qs = _pacientes_permitidos(request.user).annotate(
        total_evaluaciones=Count('evaluaciones'),
        pendientes_count=Count(
            'evaluaciones',
            filter=Q(evaluaciones__estado__in=['pendiente', 'en_proceso']),
        ),
        completadas_count=Count(
            'evaluaciones',
            filter=Q(evaluaciones__estado='completada'),
        ),
    ).order_by('-fecha_registro')

    if q:
        q_rut = normalizar_rut(q)
        filtros = Q(nombre_completo__icontains=q) | Q(rut__icontains=q)
        if q_rut:
            filtros |= Q(rut_normalizado__icontains=q_rut)
        qs = qs.filter(filtros)

    return render(request, 'pacientes.html', {'pacientes': qs, 'q': q})


@login_required
def paciente_editar(request, pk=None):
    paciente = get_object_or_404(_pacientes_permitidos(request.user), pk=pk) if pk else None
    es_nuevo = paciente is None
    if request.method == 'POST':
        form = PostulanteForm(request.POST, instance=paciente)
        if form.is_valid():
            paciente_guardado = form.save(commit=False)
            if es_nuevo and not paciente_guardado.creado_por:
                paciente_guardado.creado_por = request.user
            paciente_guardado.save()
            if es_nuevo:
                messages.success(
                    request,
                    'Postulante guardado. Asigne una evaluación para compartir su enlace.',
                )
            else:
                messages.success(request, 'Datos del postulante actualizados correctamente.')
            return redirect('paciente_detalle', pk=paciente_guardado.pk)
    else:
        form = PostulanteForm(instance=paciente)
    return render(request, 'paciente_form.html', {'form': form, 'paciente': paciente})


@login_required
def paciente_detalle(request, pk):
    paciente = get_object_or_404(_pacientes_permitidos(request.user), pk=pk)
    _actualizar_vencidas(postulante=paciente)
    request.session.pop(f'codigo_recien_generado_{paciente.pk}', None)

    asignaciones = list(
        _con_progreso(paciente.evaluaciones.select_related('instrumento')).order_by('-fecha_creacion')
    )

    estados_por_instrumento = {}
    for ev in asignaciones:
        estados_por_instrumento.setdefault(ev.instrumento_id, []).append(ev.get_estado_display())
        ev.enlace_compartir = request.build_absolute_uri(
            reverse('evaluacion_por_token', kwargs={'token': ev.token})
        )

    if request.method == 'POST':
        form = AsignarEvaluacionesForm(request.POST)
        if form.is_valid():
            instrumentos_seleccionados = form.cleaned_data['instrumentos']
            fecha_vencimiento = form.cleaned_data['fecha_vencimiento']
            permitir_reaplicacion = form.cleaned_data['permitir_reaplicacion']

            creadas = []
            omitidas = []
            for inst in instrumentos_seleccionados:
                ya_existe = Evaluacion.objects.filter(
                    postulante=paciente,
                    instrumento=inst,
                ).exists()
                if ya_existe and not permitir_reaplicacion:
                    omitidas.append(inst.nombre)
                    continue
                Evaluacion.objects.create(
                    postulante=paciente,
                    instrumento=inst,
                    asignado_por=request.user,
                    fecha_vencimiento=fecha_vencimiento,
                    es_reaplicacion=ya_existe and permitir_reaplicacion,
                )
                creadas.append(inst.nombre)

            if creadas:
                messages.success(
                    request,
                    f'Se asignaron {len(creadas)} evaluación(es): {", ".join(creadas)}.',
                )
            if omitidas:
                messages.warning(
                    request,
                    f'Se omitieron por duplicidad ({", ".join(omitidas)}). '
                    'Marque "Permitir nueva aplicación" si desea reasignarlas.',
                )
            return redirect('paciente_detalle', pk=paciente.pk)
    else:
        form = AsignarEvaluacionesForm()

    instrumentos_qs = (
        Instrumento.objects.filter(activo=True)
        .annotate(preguntas_count=Count('preguntas'))
        .order_by('nombre')
    )
    instrumentos_info = [
        {
            'instrumento': inst,
            'preguntas_count': inst.preguntas_count,
            'estados_previos': estados_por_instrumento.get(inst.id, []),
        }
        for inst in instrumentos_qs
    ]
    instrumentos_seleccionados = (
        form.data.getlist('instrumentos') if form.is_bound else []
    )

    return render(
        request,
        'paciente_detalle.html',
        {
            'paciente': paciente,
            'form': form,
            'asignaciones': asignaciones,
            'instrumentos_info': instrumentos_info,
            'instrumentos_seleccionados': instrumentos_seleccionados,
        },
    )


@login_required
@require_POST
def paciente_regenerar_codigo(request, pk):
    paciente = get_object_or_404(_pacientes_permitidos(request.user), pk=pk)
    codigo = paciente.generar_codigo_acceso()
    request.session[f'codigo_recien_generado_{paciente.pk}'] = codigo
    logger.info(
        'Código de acceso regenerado para postulante_id=%s por user_id=%s',
        paciente.pk,
        request.user.pk,
    )
    messages.success(
        request,
        'Se generó un nuevo código de acceso individual. El código anterior quedó invalidado.',
    )
    return redirect('paciente_detalle', pk=paciente.pk)


@login_required
def evaluaciones(request):
    _actualizar_vencidas()
    instrumentos = Instrumento.objects.annotate(preguntas_count=Count('preguntas')).order_by('nombre')
    asignaciones = _evaluaciones_permitidas(request.user).select_related(
        'postulante', 'instrumento'
    ).order_by('-fecha_creacion')
    return render(
        request,
        'evaluaciones.html',
        {'instrumentos': instrumentos, 'asignaciones': asignaciones},
    )


@login_required
def instrumento_editar(request, pk=None):
    instrumento = get_object_or_404(Instrumento, pk=pk) if pk else None
    if request.method == 'POST':
        form = InstrumentoForm(request.POST, instance=instrumento)
        if form.is_valid():
            instrumento = form.save()
            messages.success(request, 'Prueba guardada correctamente.')
            return redirect('instrumento_preguntas', pk=instrumento.pk)
    else:
        form = InstrumentoForm(instance=instrumento)
    return render(
        request,
        'instrumento_form.html',
        {'form': form, 'instrumento': instrumento},
    )


@login_required
@require_POST
def instrumento_eliminar(request, pk):
    instrumento = get_object_or_404(Instrumento, pk=pk)
    if instrumento.evaluaciones.exists():
        messages.error(
            request,
            'No se puede eliminar esta prueba porque tiene evaluaciones asignadas. '
            'Puedes desactivarla desde Editar prueba.',
        )
        return redirect('evaluaciones')

    try:
        instrumento.delete()
    except ProtectedError:
        messages.error(
            request,
            'No se puede eliminar esta prueba porque tiene evaluaciones asignadas. '
            'Puedes desactivarla desde Editar prueba.',
        )
        return redirect('evaluaciones')

    messages.success(request, 'Prueba eliminada correctamente.')
    return redirect('evaluaciones')


@login_required
def instrumento_preguntas(request, pk):
    instrumento = get_object_or_404(Instrumento, pk=pk)
    pregunta_vacia = Pregunta(instrumento=instrumento)
    if request.method == 'POST':
        form = PreguntaForm(request.POST)
        alternativa_formset = AlternativaFormSet(
            request.POST,
            instance=pregunta_vacia,
            prefix='alternativas',
        )
        if form.is_valid() and alternativa_formset.is_valid():
            orden = form.cleaned_data['orden']
            if Pregunta.objects.filter(instrumento=instrumento, orden=orden).exists():
                form.add_error('orden', 'Ya existe una pregunta con ese número.')
            else:
                with transaction.atomic():
                    pregunta = form.save(commit=False)
                    pregunta.instrumento = instrumento
                    pregunta.save()
                    alternativa_formset.instance = pregunta
                    siguiente_orden = 1
                    for alternativa_form in alternativa_formset.forms:
                        if alternativa_form.has_changed():
                            alternativa_form.instance.orden = siguiente_orden
                            siguiente_orden += 1
                    alternativa_formset.save()
                    instrumento.cantidad_preguntas = instrumento.preguntas.count()
                    instrumento.save(update_fields=['cantidad_preguntas'])
                messages.success(request, 'Pregunta y alternativas agregadas.')
                return redirect('instrumento_preguntas', pk=pk)
    else:
        ultimo_orden = instrumento.preguntas.aggregate(max_orden=Max('orden'))['max_orden'] or 0
        form = PreguntaForm(initial={'orden': ultimo_orden + 1})
        alternativa_formset = AlternativaFormSet(
            instance=pregunta_vacia,
            prefix='alternativas',
        )
    return render(
        request,
        'instrumento_preguntas.html',
        {
            'instrumento': instrumento,
            'preguntas': instrumento.preguntas.prefetch_related('alternativas'),
            'form': form,
            'alternativa_formset': alternativa_formset,
        },
    )


@login_required
def enlaces(request):
    _actualizar_vencidas()
    asignaciones = _evaluaciones_permitidas(request.user).select_related(
        'postulante', 'instrumento'
    ).order_by('-fecha_creacion')
    for asignacion in asignaciones:
        asignacion.enlace_compartir = request.build_absolute_uri(
            reverse('evaluacion_por_token', kwargs={'token': asignacion.token})
        )
    if request.method == 'POST':
        form = EvaluacionForm(request.POST, user=request.user)
        if form.is_valid():
            postulante = form.cleaned_data['postulante']
            instrumento = form.cleaned_data['instrumento']
            permitir = request.POST.get('permitir_reaplicacion') == 'on'
            ya_existe = Evaluacion.objects.filter(
                postulante=postulante,
                instrumento=instrumento,
            ).exists()
            if ya_existe and not permitir:
                messages.warning(
                    request,
                    'Este postulante ya tiene asignada esa evaluación. '
                    'Use la ficha del postulante o marque "Permitir nueva aplicación".',
                )
            else:
                ev = form.save(commit=False)
                ev.asignado_por = request.user
                ev.es_reaplicacion = ya_existe and permitir
                ev.save()
                messages.success(request, 'Evaluación asignada correctamente.')
                return redirect('enlaces')
    else:
        form = EvaluacionForm(user=request.user)
    return render(
        request,
        'enlaces.html',
        {'asignaciones': asignaciones, 'form': form},
    )


@login_required
def resultados(request):
    _actualizar_vencidas()
    estado_filtro = (request.GET.get('estado') or '').strip()
    estados_validos = {val for val, _ in Evaluacion.ESTADOS}
    evaluaciones_qs = _con_progreso(
        _evaluaciones_permitidas(request.user).select_related('postulante', 'instrumento')
    ).order_by('-fecha_creacion')
    if estado_filtro in estados_validos:
        evaluaciones_qs = evaluaciones_qs.filter(estado=estado_filtro)
    else:
        estado_filtro = ''
    return render(
        request,
        'resultados.html',
        {
            'evaluaciones': evaluaciones_qs,
            'estado_filtro': estado_filtro,
            'estados': Evaluacion.ESTADOS,
        },
    )


@login_required
def resultado_detalle(request, pk):
    evaluacion = get_object_or_404(
        _evaluaciones_permitidas(request.user).select_related('postulante', 'instrumento'),
        pk=pk,
    )
    evaluacion.actualizar_estado_si_vencida()
    preguntas = evaluacion.instrumento.preguntas.prefetch_related('alternativas').order_by('orden', 'id')
    respuestas_map = {
        r.pregunta_id: r
        for r in evaluacion.respuestas.select_related('alternativa')
    }
    detalle_preguntas = [
        {
            'pregunta': p,
            'respuesta': respuestas_map.get(p.id),
        }
        for p in preguntas
    ]
    return render(
        request,
        'resultado_detalle.html',
        {
            'evaluacion': evaluacion,
            'detalle_preguntas': detalle_preguntas,
            'total_preguntas': preguntas.count(),
            'total_respondidas': len(respuestas_map),
        },
    )


@login_required
def mi_cuenta(request):
    cuenta_form = CuentaForm(instance=request.user)
    password_form = StyledPasswordChangeForm(request.user)
    if request.method == 'POST':
        if 'guardar_perfil' in request.POST:
            cuenta_form = CuentaForm(request.POST, instance=request.user)
            if cuenta_form.is_valid():
                cuenta_form.save()
                messages.success(request, 'Información actualizada.')
                return redirect('mi_cuenta')
        elif 'cambiar_password' in request.POST:
            password_form = StyledPasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                password_form.save()
                update_session_auth_hash(request, request.user)
                logger.info('Contraseña cambiada para user_id=%s', request.user.pk)
                messages.success(request, 'Contraseña cambiada.')
                return redirect('mi_cuenta')
    return render(
        request,
        'mi_cuenta.html',
        {'cuenta_form': cuenta_form, 'password_form': password_form},
    )


@require_POST
def cerrar_sesion(request):
    user_id = request.user.pk if request.user.is_authenticated else None
    logout(request)
    if user_id:
        logger.info('Cierre de sesión de psicólogo user_id=%s', user_id)
    return redirect('login')


@require_http_methods(['GET', 'POST'])
def registro(request):
    if request.user.is_authenticated:
        return redirect('panel')

    ip = obtener_ip_cliente(request)
    max_fallos = getattr(settings, 'REGISTRATION_MAX_FAILED_ATTEMPTS', MAX_INTENTOS_REGISTRO)
    ventana_fallos = getattr(settings, 'REGISTRATION_RATE_WINDOW_SECONDS', VENTANA_REGISTRO_SEGUNDOS)
    max_cuotas = getattr(settings, 'REGISTRATION_MAX_ACCOUNTS_PER_IP', 5)
    ventana_cuotas = getattr(settings, 'REGISTRATION_QUOTA_WINDOW_SECONDS', 3600)
    minutos_exp = getattr(settings, 'EMAIL_VERIFICATION_EXPIRY_MINUTES', 10)
    cooldown_reenvio = getattr(settings, 'EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS', 60)

    def _respuesta_bloqueo(segundos: int, motivo: str):
        minutos = max(1, (segundos + 59) // 60)
        logger.warning('Registro bloqueado motivo=%s ip=%s retry_after=%s', motivo, ip, segundos)
        messages.error(
            request,
            f'Demasiados intentos de registro. Intente nuevamente en {minutos} minuto(s).',
        )
        form_bloqueado = RegistroForm(initial={'form_token': generar_token_formulario()})
        resp = render(request, 'registro.html', {'form': form_bloqueado}, status=429)
        resp['Retry-After'] = str(segundos)
        return resp

    mensaje_neutro = (
        'Si los datos son válidos y corresponden a una cuenta nueva, enviamos un código '
        f'de verificación de 6 dígitos a tu correo electrónico (válido por {minutos_exp} minutos).'
    )

    if request.method == 'POST':
        email_raw = (request.POST.get('email') or '').strip().lower()
        email_hash = enmascarar_identificador(email_raw)

        bloqueado_fallos = esta_bloqueado('registro_ip', ip)
        bloqueado_cuota = esta_bloqueado('registro_ok_ip', ip)
        bloqueado_email = bool(email_raw) and esta_bloqueado('registro_email', email_raw)
        if bloqueado_fallos or bloqueado_cuota or bloqueado_email:
            restante = max(
                obtener_bloqueo_segundos('registro_ip', ip),
                obtener_bloqueo_segundos('registro_ok_ip', ip),
                obtener_bloqueo_segundos('registro_email', email_raw) if email_raw else 0,
            )
            motivo = (
                'quota_ip' if bloqueado_cuota
                else ('rate_limit_email' if bloqueado_email else 'rate_limit_ip')
            )
            return _respuesta_bloqueo(restante, motivo)

        form = RegistroForm(request.POST)
        if form.is_valid():
            email_norm = form.cleaned_data['email']
            rut_norm = normalizar_rut(form.cleaned_data['rut'])
            email_hash = enmascarar_identificador(email_norm)
            nombre_completo = form.cleaned_data['nombre_completo']

            user_creado = None
            codigo_plano = None
            duplicado = False

            try:
                with transaction.atomic():
                    existe_usuario = (
                        User.objects.filter(Q(email__iexact=email_norm) | Q(username__iexact=email_norm)).exists()
                        or PerfilPsicologo.objects.filter(
                            Q(email__iexact=email_norm) | Q(rut_normalizado=rut_norm)
                        ).exists()
                    )
                    if existe_usuario:
                        duplicado = True
                    else:
                        user_creado = form.save()
                        _, codigo_plano = emitir_codigo_verificacion(user_creado)
            except IntegrityError:
                duplicado = True
                user_creado = None
                codigo_plano = None
                logger.warning(
                    'Conflicto de integridad concurrente en registro email_hash=%s ip=%s',
                    email_hash,
                    ip,
                )

            if duplicado:
                # Igualar tiempo de respuesta y no revelar si el correo o RUT ya existen.
                make_password('psychotest-anti-enumeration-dummy-password')
                logger.warning(
                    'Intento de registro con identificador existente email_hash=%s ip=%s',
                    email_hash,
                    ip,
                )
            else:
                enviar_correo_verificacion(email_norm, codigo_plano, nombre_completo=nombre_completo)
                # Activar cooldown de reenvío para evitar abuso inmediatamente después del registro.
                registrar_intento_fallido(
                    'resend_cooldown',
                    email_norm,
                    max_intentos=1,
                    ventana_segundos=cooldown_reenvio,
                    bloqueo_segundos=cooldown_reenvio,
                )
                # Cuota de cuentas creadas exitosamente por IP (no se reinicia tras éxito).
                registrar_intento_fallido(
                    'registro_ok_ip',
                    ip,
                    max_intentos=max_cuotas,
                    ventana_segundos=ventana_cuotas,
                    bloqueo_segundos=ventana_cuotas,
                )
                logger.info(
                    'Cuenta de psicólogo creada pendiente de verificación user_id=%s ip=%s',
                    user_creado.pk,
                    ip,
                )

            limpiar_intentos('registro_ip', ip)
            if email_raw:
                limpiar_intentos('registro_email', email_raw)
            request.session[VERIFICACION_EMAIL_SESSION_KEY] = email_norm
            messages.info(request, mensaje_neutro)
            return redirect('verificar_correo')

        motivo_fallo = form.security_failure_reason or 'validation_error'
        registrar_intento_fallido(
            'registro_ip',
            ip,
            max_intentos=max_fallos,
            ventana_segundos=ventana_fallos,
            bloqueo_segundos=ventana_fallos,
        )
        if email_raw:
            registrar_intento_fallido(
                'registro_email',
                email_raw,
                max_intentos=max_fallos,
                ventana_segundos=ventana_fallos,
                bloqueo_segundos=ventana_fallos,
            )
        logger.warning(
            'Intento fallido de registro motivo=%s email_hash=%s ip=%s',
            motivo_fallo,
            email_hash,
            ip,
        )
        if motivo_fallo.startswith('form_token_'):
            form.renovar_token_formulario()
    else:
        form = RegistroForm(initial={'form_token': generar_token_formulario()})

    return render(request, 'registro.html', {'form': form})


@require_http_methods(['GET', 'POST'])
def verificar_correo(request):
    if request.user.is_authenticated:
        return redirect('panel')

    ip = obtener_ip_cliente(request)
    minutos_exp = getattr(settings, 'EMAIL_VERIFICATION_EXPIRY_MINUTES', 10)
    max_intentos = getattr(settings, 'EMAIL_VERIFICATION_MAX_ATTEMPTS', 5)
    ventana_segundos = minutos_exp * 60
    email_sesion = request.session.get(VERIFICACION_EMAIL_SESSION_KEY, '')

    if request.method == 'POST':
        email_raw = (request.POST.get('email') or '').strip().lower()
        email_hash = enmascarar_identificador(email_raw)

        bloqueado_ip = esta_bloqueado('verify_ip', ip)
        bloqueado_email = bool(email_raw) and esta_bloqueado('verify_email', email_raw)
        if bloqueado_ip or bloqueado_email:
            restante = max(
                obtener_bloqueo_segundos('verify_ip', ip),
                obtener_bloqueo_segundos('verify_email', email_raw) if email_raw else 0,
            )
            minutos = max(1, (restante + 59) // 60)
            logger.warning(
                'Verificación de correo bloqueada email_hash=%s ip=%s retry_after=%s',
                email_hash,
                ip,
                restante,
            )
            messages.error(
                request,
                f'Demasiados intentos de verificación. Intente nuevamente en {minutos} minuto(s).',
            )
            resp = render(
                request,
                'verificar_correo.html',
                {
                    'form': VerificarCorreoForm(initial={'email': email_raw or email_sesion}),
                    'email_inicial': email_raw or email_sesion,
                    'minutos_expiracion': minutos_exp,
                },
                status=429,
            )
            resp['Retry-After'] = str(restante)
            return resp

        form = VerificarCorreoForm(request.POST)
        if form.is_valid():
            email_norm = form.cleaned_data['email']
            codigo = form.cleaned_data['codigo']
            es_valido, motivo = verificar_codigo_usuario(email_norm, codigo)
            if es_valido:
                limpiar_intentos('verify_ip', ip)
                limpiar_intentos('verify_email', email_norm)
                request.session.pop(VERIFICACION_EMAIL_SESSION_KEY, None)
                request.session.pop(PACIENTE_SESSION_KEY, None)
                logger.info(
                    'Correo verificado exitosamente email_hash=%s ip=%s',
                    enmascarar_identificador(email_norm),
                    ip,
                )
                messages.success(
                    request,
                    'Tu correo electrónico ha sido verificado correctamente. Ya puedes iniciar sesión.',
                )
                return redirect('login')

            registrar_intento_fallido(
                'verify_ip',
                ip,
                max_intentos=max_intentos * 2,
                ventana_segundos=ventana_segundos,
                bloqueo_segundos=ventana_segundos,
            )
            registrar_intento_fallido(
                'verify_email',
                email_norm,
                max_intentos=max_intentos,
                ventana_segundos=ventana_segundos,
                bloqueo_segundos=ventana_segundos,
            )
            logger.warning(
                'Intento fallido de verificación de correo motivo=%s email_hash=%s ip=%s',
                motivo,
                enmascarar_identificador(email_norm),
                ip,
            )
            form.add_error(
                None,
                'El código ingresado no es válido o ha expirado. Verifica tus datos o solicita un nuevo código.',
            )
            email_sesion = email_norm
        else:
            registrar_intento_fallido(
                'verify_ip',
                ip,
                max_intentos=max_intentos * 2,
                ventana_segundos=ventana_segundos,
                bloqueo_segundos=ventana_segundos,
            )
    else:
        form = VerificarCorreoForm(initial={'email': email_sesion})

    return render(
        request,
        'verificar_correo.html',
        {
            'form': form,
            'email_inicial': email_sesion,
            'minutos_expiracion': minutos_exp,
        },
    )


@require_POST
def reenviar_codigo(request):
    if request.user.is_authenticated:
        return redirect('panel')

    ip = obtener_ip_cliente(request)
    minutos_exp = getattr(settings, 'EMAIL_VERIFICATION_EXPIRY_MINUTES', 10)
    cooldown = getattr(settings, 'EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS', 60)
    max_reenvios = getattr(settings, 'EMAIL_VERIFICATION_MAX_RESENDS_PER_HOUR', 5)
    ventana_hora = 3600

    form = ReenviarCodigoForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Ingrese un correo electrónico válido para solicitar un nuevo código.')
        return redirect('verificar_correo')

    email_norm = form.cleaned_data['email']
    email_hash = enmascarar_identificador(email_norm)
    request.session[VERIFICACION_EMAIL_SESSION_KEY] = email_norm

    bloqueado_cooldown = esta_bloqueado('resend_cooldown', email_norm)
    bloqueado_email = esta_bloqueado('resend_email', email_norm)
    bloqueado_ip = esta_bloqueado('resend_ip', ip)
    if bloqueado_cooldown or bloqueado_email or bloqueado_ip:
        restante = max(
            obtener_bloqueo_segundos('resend_cooldown', email_norm),
            obtener_bloqueo_segundos('resend_email', email_norm),
            obtener_bloqueo_segundos('resend_ip', ip),
        )
        logger.warning(
            'Reenvío de código bloqueado email_hash=%s ip=%s retry_after=%s',
            email_hash,
            ip,
            restante,
        )
        messages.error(
            request,
            f'Debes esperar {restante} segundo(s) antes de solicitar un nuevo código.',
        )
        resp = render(
            request,
            'verificar_correo.html',
            {
                'form': VerificarCorreoForm(initial={'email': email_norm}),
                'email_inicial': email_norm,
                'minutos_expiracion': minutos_exp,
            },
            status=429,
        )
        resp['Retry-After'] = str(restante)
        return resp

    registrar_intento_fallido(
        'resend_cooldown',
        email_norm,
        max_intentos=1,
        ventana_segundos=cooldown,
        bloqueo_segundos=cooldown,
    )
    registrar_intento_fallido(
        'resend_email',
        email_norm,
        max_intentos=max_reenvios,
        ventana_segundos=ventana_hora,
        bloqueo_segundos=ventana_hora,
    )
    registrar_intento_fallido(
        'resend_ip',
        ip,
        max_intentos=max_reenvios * 2,
        ventana_segundos=ventana_hora,
        bloqueo_segundos=ventana_hora,
    )

    perfil = (
        PerfilPsicologo.objects.select_related('usuario')
        .filter(email__iexact=email_norm)
        .first()
    )
    if perfil is not None and not perfil.correo_verificado:
        if not excede_limite_reenvios_db(perfil.usuario):
            _, codigo_plano = emitir_codigo_verificacion(perfil.usuario)
            enviar_correo_verificacion(email_norm, codigo_plano, nombre_completo=perfil.nombre_completo)
            logger.info('Nuevo código de verificación emitido user_id=%s ip=%s', perfil.usuario_id, ip)
        else:
            make_password('psychotest-anti-enumeration-dummy-otp')
            logger.warning(
                'Límite horario en BD alcanzado para reenvío email_hash=%s ip=%s',
                email_hash,
                ip,
            )
    else:
        make_password('psychotest-anti-enumeration-dummy-otp')

    # Mensaje idéntico exista o no la cuenta para evitar enumeración.
    messages.info(
        request,
        f'Si el correo corresponde a una cuenta pendiente de verificación, '
        f'enviamos un nuevo código de 6 dígitos (válido por {minutos_exp} minutos).',
    )
    return redirect('verificar_correo')


# ---------------------------------------------------------------------------
# Portal del postulante y realizacion interactiva de evaluaciones
# ---------------------------------------------------------------------------

def paciente_acceso(request):
    if request.session.get(PACIENTE_SESSION_KEY):
        paciente_existente = Postulante.objects.filter(
            pk=request.session.get(PACIENTE_SESSION_KEY)
        ).first()
        if paciente_existente:
            return redirect('paciente_panel')

    ip = obtener_ip_cliente(request)
    next_url_raw = request.GET.get('next') or request.POST.get('next') or ''
    next_url = _url_redireccion_segura(request, next_url_raw) or ''
    bloqueado = esta_bloqueado('paciente_ip', ip)
    status_code = 200

    if request.method == 'POST':
        form = AccesoPacienteForm(request.POST)
        rut_raw = (request.POST.get('rut') or '').strip()
        rut_key = normalizar_rut(rut_raw)
        bloqueado_rut = bool(rut_key) and esta_bloqueado('paciente_rut', ip, rut_key)

        if bloqueado or bloqueado_rut:
            bloqueado = True
            restante = max(
                obtener_bloqueo_segundos('paciente_ip', ip),
                obtener_bloqueo_segundos('paciente_rut', ip, rut_key) if rut_key else 0,
            )
            minutos = max(1, (restante + 59) // 60)
            logger.warning('Acceso de postulante bloqueado temporalmente ip=%s', ip)
            messages.error(
                request,
                f'Demasiados intentos fallidos. Intente nuevamente en {minutos} minuto(s).',
            )
            status_code = 429
        elif form.is_valid():
            nombre = form.cleaned_data['nombre_completo']
            rut_norm = normalizar_rut(form.cleaned_data['rut'])
            codigo = form.cleaned_data['codigo_acceso']

            paciente = Postulante.objects.filter(rut_normalizado=rut_norm).first()
            if paciente is not None:
                codigo_valido = paciente.verificar_codigo_acceso(codigo)
                nombre_valido = normalizar_nombre(paciente.nombre_completo) == normalizar_nombre(nombre)
                valido = nombre_valido and codigo_valido
            else:
                # Mitigación de diferencias de tiempo (timing attack).
                check_password(codigo.strip().upper(), DUMMY_PASSWORD_HASH)
                valido = False

            if valido:
                limpiar_intentos('paciente_ip', ip)
                limpiar_intentos('paciente_rut', ip, rut_norm)
                # Prevenir fijación de sesión al autenticar al postulante.
                request.session.cycle_key()
                request.session[PACIENTE_SESSION_KEY] = paciente.pk
                logger.info('Acceso exitoso de postulante_id=%s ip=%s', paciente.pk, ip)
                if next_url:
                    return redirect(next_url)
                return redirect('paciente_panel')

            bloqueado_ip, _ = registrar_intento_fallido(
                'paciente_ip',
                ip,
                max_intentos=MAX_INTENTOS_PACIENTE * 2,
                ventana_segundos=SEGUNDOS_BLOQUEO_PACIENTE,
                bloqueo_segundos=SEGUNDOS_BLOQUEO_PACIENTE,
            )
            bloqueado_rut, _ = registrar_intento_fallido(
                'paciente_rut',
                ip,
                rut_norm,
                max_intentos=MAX_INTENTOS_PACIENTE,
                ventana_segundos=SEGUNDOS_BLOQUEO_PACIENTE,
                bloqueo_segundos=SEGUNDOS_BLOQUEO_PACIENTE,
            )
            if bloqueado_ip or bloqueado_rut:
                bloqueado = True
                status_code = 429
                logger.warning('Acceso de postulante bloqueado tras intentos fallidos ip=%s', ip)
                messages.error(
                    request,
                    'Se superó el límite de intentos fallidos. Acceso bloqueado temporalmente por 5 minutos.',
                )
            else:
                logger.warning('Intento fallido de acceso de postulante ip=%s', ip)
                messages.error(
                    request,
                    'Los datos ingresados o el código de acceso individual no son válidos.',
                )
    else:
        form = AccesoPacienteForm()

    return render(
        request,
        'paciente_acceso.html',
        {'form': form, 'next_url': next_url, 'bloqueado': bloqueado},
        status=status_code,
    )


@require_POST
def paciente_salir(request):
    paciente_id = request.session.pop(PACIENTE_SESSION_KEY, None)
    request.session.cycle_key()
    if paciente_id:
        logger.info('Cierre de sesión de postulante_id=%s', paciente_id)
    messages.info(request, 'Ha cerrado su sesión de postulante.')
    return redirect('paciente_acceso')


@paciente_requerido
def paciente_panel(request):
    paciente = request.paciente_actual
    _actualizar_vencidas(postulante=paciente)
    evaluaciones_asignadas = _con_progreso(
        paciente.evaluaciones.select_related('instrumento')
    ).order_by('fecha_creacion')

    tarjetas = [
        {
            'evaluacion': ev,
            'total_preguntas': ev.total_preguntas_count,
            'respondidas': ev.respondidas_count,
            'progreso': ev.progreso_porcentaje(),
        }
        for ev in evaluaciones_asignadas
    ]

    return render(
        request,
        'paciente_panel.html',
        {'paciente': paciente, 'tarjetas': tarjetas},
    )


def evaluacion_por_token(request, token):
    """El enlace secreto da acceso únicamente a la evaluación que identifica."""
    get_object_or_404(Evaluacion, token=token)
    return redirect('evaluacion_realizar', token=token)


def evaluacion_realizar(request, token):
    evaluacion = get_object_or_404(
        Evaluacion.objects.select_related('instrumento', 'postulante'),
        token=token,
    )
    evaluacion.actualizar_estado_si_vencida()

    if evaluacion.estado == 'completada':
        return render(
            request,
            'evaluacion_estado.html',
            {
                'titulo_estado': 'Evaluación finalizada',
                'mensaje_estado': 'Muchas gracias. El psicólogo evaluará tus respuestas.',
            },
        )
    if evaluacion.estado == 'vencida':
        return render(
            request,
            'evaluacion_estado.html',
            {
                'titulo_estado': 'Evaluación vencida',
                'mensaje_estado': 'Esta evaluación ya no está disponible. Contacta a tu psicólogo.',
            },
        )

    preguntas = list(
        evaluacion.instrumento.preguntas.prefetch_related('alternativas').order_by('orden', 'id')
    )
    total_preguntas = len(preguntas)
    if total_preguntas == 0:
        return render(
            request,
            'evaluacion_estado.html',
            {
                'titulo_estado': 'Evaluación no disponible',
                'mensaje_estado': 'Esta evaluación aún no está disponible. Contacta a tu psicólogo.',
            },
        )

    preguntas_por_orden = {p.orden: p for p in preguntas}
    ordenes = [p.orden for p in preguntas]
    respuestas_map = {
        r.pregunta_id: r.alternativa_id
        for r in evaluacion.respuestas.all()
    }

    if request.method == 'POST':
        try:
            orden_actual = int(request.POST.get('orden_actual', ordenes[0]))
        except (TypeError, ValueError):
            orden_actual = ordenes[0]
        pregunta_actual = preguntas_por_orden.get(orden_actual, preguntas[0])
        accion = (request.POST.get('accion') or 'siguiente').strip()

        alternativa_id_raw = request.POST.get('alternativa')
        if alternativa_id_raw:
            try:
                alternativa_id = int(alternativa_id_raw)
            except (TypeError, ValueError):
                messages.error(request, 'La alternativa seleccionada no es válida.')
                return redirect(
                    f"{reverse('evaluacion_realizar', kwargs={'token': token})}?q={pregunta_actual.orden}"
                )
            alternativa = get_object_or_404(
                Alternativa,
                pk=alternativa_id,
                pregunta=pregunta_actual,
            )
            Respuesta.objects.update_or_create(
                evaluacion=evaluacion,
                pregunta=pregunta_actual,
                defaults={'alternativa': alternativa},
            )
            respuestas_map[pregunta_actual.id] = alternativa.id
            if evaluacion.estado == 'pendiente':
                evaluacion.estado = 'en_proceso'
                evaluacion.save(update_fields=['estado'])

        idx_actual = ordenes.index(pregunta_actual.orden)

        if accion == 'anterior':
            nuevo_orden = ordenes[max(0, idx_actual - 1)]
            evaluacion.ultima_pregunta_orden = nuevo_orden
            evaluacion.save(update_fields=['ultima_pregunta_orden'])
            return redirect(f"{reverse('evaluacion_realizar', kwargs={'token': token})}?q={nuevo_orden}")

        if accion.startswith('ir_'):
            try:
                destino = int(accion.split('_', 1)[1])
            except (ValueError, IndexError):
                destino = pregunta_actual.orden
            if destino in preguntas_por_orden:
                evaluacion.ultima_pregunta_orden = destino
                evaluacion.save(update_fields=['ultima_pregunta_orden'])
                return redirect(f"{reverse('evaluacion_realizar', kwargs={'token': token})}?q={destino}")

        if accion == 'finalizar':
            faltantes = [p for p in preguntas if p.id not in respuestas_map]
            if faltantes:
                primera_faltante = faltantes[0].orden
                evaluacion.ultima_pregunta_orden = primera_faltante
                evaluacion.save(update_fields=['ultima_pregunta_orden'])
                messages.warning(
                    request,
                    f'Faltan {len(faltantes)} pregunta(s) por responder antes de finalizar la evaluación.',
                )
                return redirect(
                    f"{reverse('evaluacion_realizar', kwargs={'token': token})}?q={primera_faltante}"
                )

            with transaction.atomic():
                evaluacion_bloqueada = (
                    Evaluacion.objects.select_for_update()
                    .select_related('instrumento')
                    .get(pk=evaluacion.pk)
                )
                evaluacion_bloqueada.actualizar_estado_si_vencida()
                if evaluacion_bloqueada.estado == 'completada':
                    return render(
                        request,
                        'evaluacion_estado.html',
                        {
                            'titulo_estado': 'Evaluación finalizada',
                            'mensaje_estado': 'Muchas gracias. El psicólogo evaluará tus respuestas.',
                        },
                    )
                if evaluacion_bloqueada.estado == 'vencida':
                    return render(
                        request,
                        'evaluacion_estado.html',
                        {
                            'titulo_estado': 'Evaluación vencida',
                            'mensaje_estado': 'Esta evaluación ya no está disponible. Contacta a tu psicólogo.',
                        },
                    )

                puntaje_total, resumen = calcular_resultado_evaluacion(evaluacion_bloqueada)
                evaluacion_bloqueada.estado = 'completada'
                evaluacion_bloqueada.fecha_completada = timezone.now()
                evaluacion_bloqueada.puntaje_total = puntaje_total
                evaluacion_bloqueada.resultado_resumen = resumen
                evaluacion_bloqueada.save(
                    update_fields=[
                        'estado',
                        'fecha_completada',
                        'puntaje_total',
                        'resultado_resumen',
                    ]
                )
                evaluacion = evaluacion_bloqueada
            return redirect('evaluacion_realizar', token=token)

        # Accion por defecto: siguiente
        if pregunta_actual.id not in respuestas_map:
            messages.warning(request, 'Por favor seleccione una alternativa para continuar.')
            return redirect(
                f"{reverse('evaluacion_realizar', kwargs={'token': token})}?q={pregunta_actual.orden}"
            )

        nuevo_orden = ordenes[min(total_preguntas - 1, idx_actual + 1)]
        evaluacion.ultima_pregunta_orden = nuevo_orden
        evaluacion.save(update_fields=['ultima_pregunta_orden'])
        return redirect(f"{reverse('evaluacion_realizar', kwargs={'token': token})}?q={nuevo_orden}")

    # GET
    q_param = request.GET.get('q')
    if q_param and q_param.isdigit() and int(q_param) in preguntas_por_orden:
        orden_actual = int(q_param)
    elif evaluacion.ultima_pregunta_orden in preguntas_por_orden:
        orden_actual = evaluacion.ultima_pregunta_orden
    else:
        orden_actual = ordenes[0]

    pregunta_actual = preguntas_por_orden[orden_actual]
    idx_actual = ordenes.index(orden_actual)
    respondidas_count = len(respuestas_map)
    progreso_pct = min(100, int((respondidas_count * 100) / total_preguntas))
    mapa_preguntas = [
        {
            'orden': p.orden,
            'respondida': p.id in respuestas_map,
            'actual': p.orden == orden_actual,
        }
        for p in preguntas
    ]

    return render(
        request,
        'evaluacion_realizar.html',
        {
            'evaluacion': evaluacion,
            'instrumento': evaluacion.instrumento,
            'pregunta': pregunta_actual,
            'alternativas': pregunta_actual.alternativas.all(),
            'alternativa_seleccionada_id': respuestas_map.get(pregunta_actual.id),
            'indice_actual': idx_actual + 1,
            'total_preguntas': total_preguntas,
            'es_primera': idx_actual == 0,
            'es_ultima': idx_actual == total_preguntas - 1,
            'respondidas_count': respondidas_count,
            'progreso_pct': progreso_pct,
            'mapa_preguntas': mapa_preguntas,
        },
    )
