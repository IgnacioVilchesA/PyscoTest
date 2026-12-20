from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Alternativa, Evaluacion, Instrumento, PerfilPsicologo, Postulante, Pregunta, Respuesta
from .scoring import calcular_resultado_evaluacion


class CoreViewsTests(TestCase):
    def test_inicio_is_public(self):
        response = self.client.get(reverse('inicio'))
        self.assertEqual(response.status_code, 200)

    def test_panel_requires_login(self):
        response = self.client.get(reverse('panel'))
        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('panel')}",
        )

    def test_logout_redirects_to_login(self):
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)
        response = self.client.post(reverse('logout'))
        self.assertRedirects(response, reverse('login'))

    def test_registro_crea_usuario_y_redirige_al_panel(self):
        response = self.client.post(reverse('registro'), {
            'nombre_completo': 'María José Pérez Soto',
            'email': 'psicologa@example.com',
            'rut': '12.345.678-5',
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        })
        self.assertRedirects(response, reverse('panel'))
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        user = User.objects.get(email='psicologa@example.com')
        perfil = PerfilPsicologo.objects.get(usuario=user)
        self.assertEqual(user.username, 'psicologa@example.com')
        self.assertEqual(perfil.nombre_completo, 'María José Pérez Soto')
        self.assertEqual(perfil.rut_normalizado, '12345678-5')

    def test_registro_rechaza_un_rut_ya_usado(self):
        user = User.objects.create_user(
            username='otra@example.com',
            email='otra@example.com',
            password='ClaveSegura-2026',
        )
        PerfilPsicologo.objects.create(
            usuario=user,
            nombre_completo='Otra Psicóloga',
            rut='12.345.678-5',
            rut_normalizado='12345678-5',
        )

        response = self.client.post(reverse('registro'), {
            'nombre_completo': 'María Pérez',
            'email': 'psicologa@example.com',
            'rut': '12345678-5',
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ya existe una cuenta con este RUT.')
        self.assertFalse(User.objects.filter(email='psicologa@example.com').exists())

    def test_password_reset_page_is_public(self):
        response = self.client.get(reverse('password_reset'))
        self.assertEqual(response.status_code, 200)

    def test_login_preserva_la_pagina_solicitada(self):
        response = self.client.get(reverse('login'), {'next': reverse('pacientes')})
        self.assertContains(response, f'value="{reverse("pacientes")}"')


class EvaluacionesWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('cargar_instrumentos')

    def setUp(self):
        self.psicologo = User.objects.create_user(
            username='dr_lopez',
            email='lopez@example.com',
            password='ClaveSegura-2026',
        )
        self.paciente = Postulante.objects.create(
            nombre_completo='Juan Pérez',
            rut='12.345.678-9',
            fecha_nacimiento='1990-05-15',
            creado_por=self.psicologo,
        )
        self.codigo = self.paciente.generar_codigo_acceso()

        self.otro_paciente = Postulante.objects.create(
            nombre_completo='María González',
            rut='98.765.432-1',
            fecha_nacimiento='1992-08-20',
            creado_por=self.psicologo,
        )
        self.otro_codigo = self.otro_paciente.generar_codigo_acceso()

    def test_catalogo_carga_cuatro_instrumentos_fieles(self):
        self.assertEqual(Instrumento.objects.count(), 4)
        self.assertEqual(Instrumento.objects.get(codigo='bis-11').preguntas.count(), 30)
        self.assertEqual(Instrumento.objects.get(codigo='idare').preguntas.count(), 40)
        self.assertEqual(Instrumento.objects.get(codigo='pid-5-bf').preguntas.count(), 25)
        self.assertEqual(Instrumento.objects.get(codigo='kostick').preguntas.count(), 90)

    def test_pregunta_se_crea_con_al_menos_dos_alternativas(self):
        self.client.force_login(self.psicologo)
        instrumento = Instrumento.objects.get(codigo='pid-5-bf')
        url = reverse('instrumento_preguntas', args=[instrumento.pk])

        response = self.client.post(url, {
            'texto': 'Pregunta personalizada',
            'orden': '26',
            'alternativas-TOTAL_FORMS': '2',
            'alternativas-INITIAL_FORMS': '0',
            'alternativas-MIN_NUM_FORMS': '2',
            'alternativas-MAX_NUM_FORMS': '1000',
            'alternativas-0-texto': 'Opción A',
            'alternativas-0-valor': '1',
            'alternativas-1-texto': 'Opción B',
            'alternativas-1-valor': '0',
        })

        self.assertRedirects(response, url)
        pregunta = Pregunta.objects.get(instrumento=instrumento, orden=26)
        self.assertEqual(
            list(pregunta.alternativas.order_by('orden').values_list('texto', 'valor')),
            [('Opción A', 1), ('Opción B', 0)],
        )

    def test_pregunta_no_se_crea_si_falta_una_alternativa(self):
        self.client.force_login(self.psicologo)
        instrumento = Instrumento.objects.get(codigo='pid-5-bf')
        url = reverse('instrumento_preguntas', args=[instrumento.pk])

        response = self.client.post(url, {
            'texto': 'Pregunta incompleta',
            'orden': '26',
            'alternativas-TOTAL_FORMS': '2',
            'alternativas-INITIAL_FORMS': '0',
            'alternativas-MIN_NUM_FORMS': '2',
            'alternativas-MAX_NUM_FORMS': '1000',
            'alternativas-0-texto': 'Única opción',
            'alternativas-0-valor': '1',
            'alternativas-1-texto': '',
            'alternativas-1-valor': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Pregunta.objects.filter(instrumento=instrumento, orden=26).exists()
        )
        self.assertFalse(Alternativa.objects.filter(pregunta__texto='Pregunta incompleta').exists())

    def test_prueba_se_puede_editar_desde_el_catalogo(self):
        self.client.force_login(self.psicologo)
        instrumento = Instrumento.objects.get(codigo='pid-5-bf')

        response = self.client.get(reverse('evaluaciones'))

        self.assertContains(
            response,
            reverse('instrumento_editar', args=[instrumento.pk]),
        )

    def test_prueba_sin_asignaciones_se_elimina_con_sus_preguntas(self):
        self.client.force_login(self.psicologo)
        instrumento = Instrumento.objects.get(codigo='pid-5-bf')
        self.assertTrue(instrumento.preguntas.exists())

        response = self.client.post(
            reverse('instrumento_eliminar', args=[instrumento.pk])
        )

        self.assertRedirects(response, reverse('evaluaciones'))
        self.assertFalse(Instrumento.objects.filter(pk=instrumento.pk).exists())
        self.assertFalse(Pregunta.objects.filter(instrumento_id=instrumento.pk).exists())

    def test_prueba_con_asignaciones_no_se_puede_eliminar(self):
        self.client.force_login(self.psicologo)
        instrumento = Instrumento.objects.get(codigo='pid-5-bf')
        Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=instrumento,
            fecha_vencimiento=timezone.now() + timedelta(days=1),
        )

        response = self.client.post(
            reverse('instrumento_eliminar', args=[instrumento.pk]),
            follow=True,
        )

        self.assertTrue(Instrumento.objects.filter(pk=instrumento.pk).exists())
        self.assertContains(response, 'tiene evaluaciones asignadas')

    def test_ficha_muestra_enlace_compartible_del_portal(self):
        self.client.force_login(self.psicologo)

        response = self.client.get(reverse('paciente_detalle', args=[self.paciente.pk]))

        self.assertContains(response, 'http://testserver/paciente/acceso/')
        self.assertContains(response, 'Enlace para compartir con el postulante')

    def test_psicologo_asigna_multiples_sin_duplicar(self):
        self.client.force_login(self.psicologo)
        bis = Instrumento.objects.get(codigo='bis-11')
        pid = Instrumento.objects.get(codigo='pid-5-bf')
        vence = (timezone.now() + timedelta(days=5)).strftime('%Y-%m-%dT%H:%M')

        # Asignar 2 test
        resp = self.client.post(
            reverse('paciente_detalle', args=[self.paciente.pk]),
            {
                'instrumentos': [bis.pk, pid.pk],
                'fecha_vencimiento': vence,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.paciente.evaluaciones.count(), 2)

        # Intentar asignar nuevamente BIS-11 sin marcar reaplicacion -> no duplica
        self.client.post(
            reverse('paciente_detalle', args=[self.paciente.pk]),
            {
                'instrumentos': [bis.pk],
                'fecha_vencimiento': vence,
            },
        )
        self.assertEqual(self.paciente.evaluaciones.filter(instrumento=bis).count(), 1)

        # Permitir nueva aplicacion expresamente -> si crea
        self.client.post(
            reverse('paciente_detalle', args=[self.paciente.pk]),
            {
                'instrumentos': [bis.pk],
                'fecha_vencimiento': vence,
                'permitir_reaplicacion': 'on',
            },
        )
        self.assertEqual(self.paciente.evaluaciones.filter(instrumento=bis).count(), 2)

    def test_acceso_paciente_requiere_codigo_valido_y_filtra_evaluaciones(self):
        pid = Instrumento.objects.get(codigo='pid-5-bf')
        kostick = Instrumento.objects.get(codigo='kostick')
        vence = timezone.now() + timedelta(days=3)

        Evaluacion.objects.create(postulante=self.paciente, instrumento=pid, fecha_vencimiento=vence)
        ev_otro = Evaluacion.objects.create(
            postulante=self.otro_paciente, instrumento=kostick, fecha_vencimiento=vence
        )

        # Codigo incorrecto falla
        resp_bad = self.client.post(
            reverse('paciente_acceso'),
            {
                'nombre_completo': 'Juan Pérez',
                'rut': '123456789',
                'codigo_acceso': 'INCORRECTO',
            },
        )
        self.assertEqual(resp_bad.status_code, 200)
        self.assertNotIn('paciente_autenticado_id', self.client.session)

        # Ingreso valido (normalizando RUT y tildes/mayusculas)
        resp_ok = self.client.post(
            reverse('paciente_acceso'),
            {
                'nombre_completo': 'juan perez',
                'rut': '12345678-9',
                'codigo_acceso': self.codigo,
            },
        )
        self.assertRedirects(resp_ok, reverse('paciente_panel'))

        panel_resp = self.client.get(reverse('paciente_panel'))
        self.assertContains(panel_resp, 'Postulante: Juan Pérez')
        self.assertContains(panel_resp, pid.nombre)
        self.assertNotContains(panel_resp, kostick.nombre)

        # No puede abrir evaluaciones de otro postulante.
        resp_ajena = self.client.get(reverse('evaluacion_realizar', args=[ev_otro.token]))
        self.assertEqual(resp_ajena.status_code, 404)

    def test_paciente_responde_avanza_retrocede_y_finaliza_pid5(self):
        pid = Instrumento.objects.get(codigo='pid-5-bf')
        ev = Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=pid,
            fecha_vencimiento=timezone.now() + timedelta(days=3),
        )

        self.client.post(
            reverse('paciente_acceso'),
            {
                'nombre_completo': 'Juan Pérez',
                'rut': '12.345.678-9',
                'codigo_acceso': self.codigo,
            },
        )

        url = reverse('evaluacion_realizar', args=[ev.token])
        preguntas = list(pid.preguntas.prefetch_related('alternativas').order_by('orden'))

        # Responder pregunta 1 y avanzar -> estado pasa a en_proceso
        alt_p1 = preguntas[0].alternativas.get(valor=2)
        resp1 = self.client.post(url, {'orden_actual': 1, 'alternativa': alt_p1.pk, 'accion': 'siguiente'})
        self.assertEqual(resp1.status_code, 302)
        ev.refresh_from_db()
        self.assertEqual(ev.estado, 'en_proceso')
        self.assertEqual(ev.ultima_pregunta_orden, 2)

        # Retroceder a pregunta 1
        resp_prev = self.client.post(url, {'orden_actual': 2, 'accion': 'anterior'})
        self.assertIn('q=1', resp_prev.url)

        # Intentar finalizar con preguntas faltantes -> no finaliza
        resp_inc = self.client.post(url, {'orden_actual': 1, 'accion': 'finalizar'})
        self.assertEqual(resp_inc.status_code, 302)
        ev.refresh_from_db()
        self.assertEqual(ev.estado, 'en_proceso')

        # Responder todas las preguntas (valor=1) y finalizar en la ultima
        for pregunta in preguntas[:-1]:
            alt = pregunta.alternativas.get(valor=1)
            self.client.post(url, {'orden_actual': pregunta.orden, 'alternativa': alt.pk, 'accion': 'siguiente'})

        ultima = preguntas[-1]
        alt_ult = ultima.alternativas.get(valor=1)
        resp_fin = self.client.post(
            url,
            {'orden_actual': ultima.orden, 'alternativa': alt_ult.pk, 'accion': 'finalizar'},
        )
        self.assertRedirects(resp_fin, reverse('paciente_panel'))

        ev.refresh_from_db()
        self.assertEqual(ev.estado, 'completada')
        self.assertIsNotNone(ev.fecha_completada)
        self.assertEqual(Respuesta.objects.filter(evaluacion=ev).count(), 25)
        self.assertEqual(ev.puntaje_total, 25.0)
        self.assertEqual(ev.resultado_resumen['dictamen_global'], 'Apto')

        # No permite volver a modificar una evaluacion completada
        resp_reabrir = self.client.get(url)
        self.assertRedirects(resp_reabrir, reverse('paciente_panel'))


class ScoringTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('cargar_instrumentos')

    def setUp(self):
        self.postulante = Postulante.objects.create(
            nombre_completo='Caso de prueba',
            rut='11.111.111-1',
        )

    def crear_evaluacion(self, codigo):
        return Evaluacion.objects.create(
            postulante=self.postulante,
            instrumento=Instrumento.objects.get(codigo=codigo),
            fecha_vencimiento=timezone.now() + timedelta(days=1),
        )

    def responder(self, evaluacion, omitidos=(), valores=None):
        valores = valores or {}
        respuestas = []
        for pregunta in evaluacion.instrumento.preguntas.prefetch_related('alternativas'):
            if pregunta.orden in omitidos:
                continue
            valor = valores.get(pregunta.orden, 1)
            alternativa = pregunta.alternativas.get(valor=valor)
            respuestas.append(
                Respuesta(
                    evaluacion=evaluacion,
                    pregunta=pregunta,
                    alternativa=alternativa,
                )
            )
        Respuesta.objects.bulk_create(respuestas)

    def test_idare_usa_claves_correctas_para_ansiedad_rasgo(self):
        evaluacion = self.crear_evaluacion('idare')
        self.responder(evaluacion, valores={32: 4, 35: 4, 36: 1})

        puntaje, resumen = calcular_resultado_evaluacion(evaluacion)

        self.assertEqual(puntaje, 50.0)
        estado, rasgo = resumen['subescalas']
        self.assertEqual(estado['bruta'], 50)
        self.assertEqual(rasgo['bruta'], 47)
        self.assertEqual(rasgo['dictamen'], 'Alto')

    def test_idare_invalida_solo_la_subescala_con_faltantes(self):
        evaluacion = self.crear_evaluacion('idare')
        self.responder(evaluacion, omitidos={1})

        puntaje, resumen = calcular_resultado_evaluacion(evaluacion)

        self.assertIsNone(puntaje)
        estado, rasgo = resumen['subescalas']
        self.assertIsNone(estado['bruta'])
        self.assertIn('Inválido', estado['dictamen'])
        self.assertEqual(rasgo['bruta'], 41)

    def test_bis11_no_calcula_puntaje_con_items_faltantes(self):
        evaluacion = self.crear_evaluacion('bis-11')
        self.responder(evaluacion, omitidos={30})

        puntaje, resumen = calcular_resultado_evaluacion(evaluacion)

        self.assertIsNone(puntaje)
        self.assertIsNone(resumen['puntaje_total_bruto'])
        self.assertEqual(resumen['dictamen_global'], 'Inválido (faltan 1 reactivo)')

    def test_pid5_invalida_global_si_un_dominio_no_se_puede_calcular(self):
        evaluacion = self.crear_evaluacion('pid-5-bf')
        self.responder(evaluacion, omitidos={8, 9})

        puntaje, resumen = calcular_resultado_evaluacion(evaluacion)

        self.assertIsNone(puntaje)
        self.assertIsNone(resumen['promedio_global'])
        self.assertIsNone(resumen['puntaje_total_bruto'])
        afecto_negativo = next(
            escala for escala in resumen['subescalas']
            if escala['nombre'] == 'Afecto Negativo'
        )
        self.assertIsNone(afecto_negativo['bruta'])
        self.assertIn('Afecto Negativo', resumen['dictamen_global'])


class SecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('cargar_instrumentos')

    def setUp(self):
        cache.clear()
        self.psicologo_a = User.objects.create_user(
            username='psico_a@example.com',
            email='psico_a@example.com',
            password='ClaveSegura-2026',
        )
        self.psicologo_b = User.objects.create_user(
            username='psico_b@example.com',
            email='psico_b@example.com',
            password='ClaveSegura-2026',
        )
        self.paciente_a = Postulante.objects.create(
            nombre_completo='Paciente Uno',
            rut='12.345.678-5',
            fecha_nacimiento='1990-05-15',
            creado_por=self.psicologo_a,
        )
        self.codigo_a = self.paciente_a.generar_codigo_acceso()
        self.instrumento = Instrumento.objects.get(codigo='pid-5-bf')
        self.eval_a = Evaluacion.objects.create(
            postulante=self.paciente_a,
            instrumento=self.instrumento,
            asignado_por=self.psicologo_a,
            fecha_vencimiento=timezone.now() + timedelta(days=3),
        )

    def test_instrumento_preguntas_requiere_login(self):
        url = reverse('instrumento_preguntas', args=[self.instrumento.pk])
        response = self.client.get(url)
        self.assertRedirects(response, f"{reverse('login')}?next={url}")

    def test_aislamiento_entre_psicologos_previene_idor(self):
        self.client.force_login(self.psicologo_b)

        # No puede ver ficha, editar, regenerar código ni ver resultado de paciente ajeno.
        self.assertEqual(
            self.client.get(reverse('paciente_detalle', args=[self.paciente_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('paciente_editar', args=[self.paciente_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse('paciente_regenerar_codigo', args=[self.paciente_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse('resultado_detalle', args=[self.eval_a.pk])).status_code,
            404,
        )

        # No aparece en listados.
        self.assertNotContains(self.client.get(reverse('pacientes')), self.paciente_a.nombre_completo)
        self.assertNotContains(self.client.get(reverse('resultados')), self.paciente_a.nombre_completo)

    def test_paciente_salir_requiere_post(self):
        self.assertEqual(self.client.get(reverse('paciente_salir')).status_code, 405)
        response = self.client.post(reverse('paciente_salir'))
        self.assertRedirects(response, reverse('paciente_acceso'))

    def test_open_redirect_bloqueado_en_paciente_acceso(self):
        response = self.client.post(
            reverse('paciente_acceso'),
            {
                'nombre_completo': 'Paciente Uno',
                'rut': '12.345.678-5',
                'codigo_acceso': self.codigo_a,
                'next': '//evil.example.com/phishing',
            },
        )
        self.assertRedirects(response, reverse('paciente_panel'))

    def test_rate_limit_paciente_no_se_evade_borrando_cookies(self):
        for _ in range(5):
            # Simula un atacante que borra su cookie de sesión en cada intento.
            self.client.cookies.clear()
            self.client.post(
                reverse('paciente_acceso'),
                {
                    'nombre_completo': 'Paciente Uno',
                    'rut': '12.345.678-5',
                    'codigo_acceso': 'ERRONEO1',
                },
            )

        self.client.cookies.clear()
        blocked = self.client.post(
            reverse('paciente_acceso'),
            {
                'nombre_completo': 'Paciente Uno',
                'rut': '12.345.678-5',
                'codigo_acceso': self.codigo_a,
            },
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertNotIn('paciente_autenticado_id', self.client.session)

    def test_rate_limit_login_psicologo(self):
        for _ in range(5):
            self.client.post(
                reverse('login'),
                {
                    'username': 'psico_a@example.com',
                    'password': 'clave-incorrecta',
                },
            )

        blocked = self.client.post(
            reverse('login'),
            {
                'username': 'psico_a@example.com',
                'password': 'ClaveSegura-2026',
            },
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertFalse(blocked.wsgi_request.user.is_authenticated)

    def test_session_fixation_mitigada_en_acceso_paciente(self):
        self.client.get(reverse('paciente_acceso'))
        session = self.client.session
        session['marcador'] = 'previo'
        session.save()
        clave_inicial = session.session_key

        resp = self.client.post(
            reverse('paciente_acceso'),
            {
                'nombre_completo': 'Paciente Uno',
                'rut': '12.345.678-5',
                'codigo_acceso': self.codigo_a,
            },
        )
        self.assertRedirects(resp, reverse('paciente_panel'))
        self.assertNotEqual(self.client.session.session_key, clave_inicial)

    def test_registro_valida_dv_rut_chileno(self):
        response = self.client.post(reverse('registro'), {
            'nombre_completo': 'Test Psicólogo',
            'email': 'nuevo_dv@example.com',
            'rut': '12.345.678-9',  # DV inválido (el real es 5)
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'RUT chileno válido')
        self.assertFalse(User.objects.filter(email='nuevo_dv@example.com').exists())

    @override_settings(REGISTRATION_CODE='INVITE-2026')
    def test_registro_exige_codigo_si_esta_configurado(self):
        resp_bad = self.client.post(reverse('registro'), {
            'nombre_completo': 'Test Psicólogo',
            'email': 'invitado@example.com',
            'rut': '11.111.111-1',
            'codigo_registro': 'MALO',
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        })
        self.assertEqual(resp_bad.status_code, 200)
        self.assertContains(resp_bad, 'Código de autorización inválido')

        resp_ok = self.client.post(reverse('registro'), {
            'nombre_completo': 'Test Psicólogo',
            'email': 'invitado@example.com',
            'rut': '11.111.111-1',
            'codigo_registro': 'INVITE-2026',
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        })
        self.assertRedirects(resp_ok, reverse('panel'))

    def test_cabeceras_de_seguridad_y_no_cache_en_vistas_sensibles(self):
        self.client.force_login(self.psicologo_a)
        response = self.client.get(reverse('paciente_detalle', args=[self.paciente_a.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Content-Security-Policy', response)
        self.assertIn('Permissions-Policy', response)
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response['X-Frame-Options'], 'DENY')
        self.assertIn('no-store', response['Cache-Control'])
