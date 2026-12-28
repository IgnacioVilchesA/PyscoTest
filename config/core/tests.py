from datetime import timedelta
from io import StringIO
import os
import re
import subprocess
import sys
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .apps import check_production_email_and_cache

from .forms import CuentaForm, PostulanteForm, RegistroForm
from .models import (
    Alternativa,
    CodigoVerificacionCorreo,
    Evaluacion,
    Instrumento,
    PerfilPsicologo,
    Postulante,
    Pregunta,
    Respuesta,
)
from .scoring import calcular_resultado_evaluacion
from .security import (
    generar_token_formulario,
    obtener_bloqueo_segundos,
    registrar_intento_fallido,
    validar_rut_chileno,
)
from .utils import hash_identificador
from .views import PACIENTE_SESSION_KEY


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

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_registro_crea_usuario_pendiente_y_activa_tras_verificar_correo(self):
        mail.outbox.clear()
        response = self.client.post(reverse('registro'), {
            'nombre_completo': 'María José Pérez Soto',
            'email': 'psicologa@example.com',
            'rut': '12.345.678-5',
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        })
        self.assertRedirects(response, reverse('verificar_correo'))
        self.assertFalse(response.wsgi_request.user.is_authenticated)

        user = User.objects.get(email='psicologa@example.com')
        perfil = PerfilPsicologo.objects.get(usuario=user)
        self.assertFalse(user.is_active)
        self.assertFalse(perfil.correo_verificado)
        self.assertEqual(user.username, 'psicologa@example.com')
        self.assertEqual(perfil.email, 'psicologa@example.com')
        self.assertEqual(perfil.nombre_completo, 'María José Pérez Soto')
        self.assertEqual(perfil.rut_normalizado, '12345678-5')
        self.assertEqual(len(mail.outbox), 1)
        codigo_match = re.search(r'\b(\d{6})\b', mail.outbox[0].body)
        self.assertIsNotNone(codigo_match)
        codigo = codigo_match.group(1)

        # No puede iniciar sesión antes de verificar correo
        self.assertFalse(self.client.login(username='psicologa@example.com', password='ClaveSegura-2026'))

        # Verificar con el código de 6 dígitos
        resp_ver = self.client.post(reverse('verificar_correo'), {
            'email': 'psicologa@example.com',
            'codigo': codigo,
        })
        self.assertRedirects(resp_ver, reverse('login'))
        user.refresh_from_db()
        perfil.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(perfil.correo_verificado)
        self.assertIsNotNone(perfil.fecha_verificacion)

        # Ahora sí puede iniciar sesión
        self.assertTrue(self.client.login(username='psicologa@example.com', password='ClaveSegura-2026'))
        respuesta_panel = self.client.get(reverse('panel'))
        self.assertEqual(respuesta_panel.status_code, 200)

    def test_registro_no_crea_duplicado_por_rut_y_evita_enumeracion(self):
        user = User.objects.create_user(
            username='otra@example.com',
            email='otra@example.com',
            password='ClaveSegura-2026',
        )
        PerfilPsicologo.objects.create(
            usuario=user,
            nombre_completo='Otra Psicóloga',
            email='otra@example.com',
            rut='12.345.678-5',
            rut_normalizado='12345678-5',
            correo_verificado=True,
        )

        response = self.client.post(reverse('registro'), {
            'nombre_completo': 'María Pérez',
            'email': 'psicologa@example.com',
            'rut': '12345678-5',
            'password1': 'ClaveSegura-2026',
            'password2': 'ClaveSegura-2026',
        }, follow=True)

        self.assertRedirects(response, reverse('verificar_correo'))
        self.assertNotContains(response, 'Ya existe una cuenta con este RUT.')
        self.assertContains(response, 'Si los datos son válidos')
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

    def test_ficha_muestra_el_enlace_privado_de_cada_evaluacion(self):
        self.client.force_login(self.psicologo)
        ev = Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=Instrumento.objects.get(codigo='pid-5-bf'),
            fecha_vencimiento=timezone.now() + timedelta(days=3),
        )

        response = self.client.get(reverse('paciente_detalle', args=[self.paciente.pk]))

        self.assertContains(response, f'http://testserver/evaluacion/{ev.token}/')
        self.assertContains(response, 'Enlace para compartir')
        self.assertNotContains(response, 'código de acceso individual')

    def test_lista_de_enlaces_muestra_urls_completas_para_compartir(self):
        self.client.force_login(self.psicologo)
        ev = Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=Instrumento.objects.get(codigo='pid-5-bf'),
            fecha_vencimiento=timezone.now() + timedelta(days=3),
        )

        response = self.client.get(reverse('enlaces'))

        self.assertContains(response, f'http://testserver/evaluacion/{ev.token}/')
        self.assertContains(response, 'Copiar')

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

    def test_acceso_paciente_filtra_evaluaciones_y_el_enlace_token_es_autorizacion(self):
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

        # Un token compartido permite abrir únicamente la evaluación que identifica.
        resp_ajena = self.client.get(reverse('evaluacion_realizar', args=[ev_otro.token]))
        self.assertEqual(resp_ajena.status_code, 200)
        self.assertContains(resp_ajena, kostick.nombre)
        self.assertNotContains(resp_ajena, 'Ingreso psicólogo')

    def test_postulante_acepta_rut_con_espacios_y_lo_normaliza(self):
        form = PostulanteForm(data={
            'nombre_completo': 'Pedro Antonio Espaciado Rojas',
            'rut': '11 111 111–1',
            'fecha_nacimiento': '1990-05-15',
            'correo': '',
            'cargo': '',
            'tipo_documento': 'rut_chileno',
            'pais_documento': 'Chile',
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['rut'], '11.111.111-1')
        self.assertEqual(form.cleaned_data['pais_documento'], 'Chile')

        rut_invalido = PostulanteForm(data={
            'nombre_completo': 'Pedro Antonio Espaciado Rojas',
            'rut': '12.345.678-9',
            'fecha_nacimiento': '1990-05-15',
            'correo': '',
            'cargo': '',
            'tipo_documento': 'rut_chileno',
            'pais_documento': 'Chile',
        })
        self.assertFalse(rut_invalido.is_valid())
        self.assertIn('RUT chileno válido', str(rut_invalido.errors['rut']))

    def test_formulario_postulante_muestra_tipo_y_pais_del_documento(self):
        self.client.force_login(self.psicologo)
        response = self.client.get(reverse('paciente_nuevo'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Tipo de documento')
        self.assertContains(response, 'País emisor')
        self.assertContains(response, 'RUT chileno')
        self.assertContains(response, 'Pasaporte')

    def test_postulante_acepta_documento_extranjero(self):
        form = PostulanteForm(data={
            'nombre_completo': 'Pedro Antonio Espaciado Rojas',
            'tipo_documento': 'pasaporte',
            'pais_documento': 'Perú',
            'rut': 'P123 4567',
            'fecha_nacimiento': '1990-05-15',
            'correo': '',
            'cargo': '',
        })

        self.assertTrue(form.is_valid(), form.errors)
        postulante = form.save()
        self.assertEqual(postulante.tipo_documento, 'pasaporte')
        self.assertEqual(postulante.pais_documento, 'Perú')
        self.assertIsNone(postulante.rut_normalizado)
        self.assertEqual(len(postulante.identificador_hash), 64)

        repetido = PostulanteForm(data={
            'nombre_completo': 'Ana María Pérez Soto',
            'tipo_documento': 'pasaporte',
            'pais_documento': 'Perú',
            'rut': 'P123 4567',
            'fecha_nacimiento': '1991-04-10',
            'correo': '',
            'cargo': '',
        })
        self.assertFalse(repetido.is_valid())
        self.assertIn('documento, tipo y país', str(repetido.errors['rut']))

        otro_pais = PostulanteForm(data={
            'nombre_completo': 'Ana María Pérez Soto',
            'tipo_documento': 'pasaporte',
            'pais_documento': 'Argentina',
            'rut': 'P123 4567',
            'fecha_nacimiento': '1991-04-10',
            'correo': '',
            'cargo': '',
        })
        self.assertTrue(otro_pais.is_valid(), otro_pais.errors)

    def test_postulante_exige_apellido_paterno_y_materno(self):
        form = PostulanteForm(data={
            'nombre_completo': 'Pedro Espaciado',
            'tipo_documento': 'rut_chileno',
            'pais_documento': 'Chile',
            'rut': '11.111.111-1',
            'fecha_nacimiento': '1990-05-15',
            'correo': '',
            'cargo': '',
        })

        self.assertFalse(form.is_valid())
        self.assertIn('Falta uno o ambos apellidos', str(form.errors['nombre_completo']))

    def test_enlace_directo_abre_solo_la_evaluacion_sin_login(self):
        ev = Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=Instrumento.objects.get(codigo='pid-5-bf'),
            fecha_vencimiento=timezone.now() + timedelta(days=3),
        )

        response = self.client.get(
            reverse('evaluacion_por_token', args=[ev.token]),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ev.instrumento.nombre)
        self.assertContains(response, 'Pregunta 1')
        self.assertNotContains(response, 'Ingreso psicólogo')
        self.assertNotContains(response, 'Acceso postulantes')
        self.assertNotContains(response, 'Volver a mis evaluaciones')
        self.assertNotIn('paciente_autenticado_id', self.client.session)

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
            follow=True,
        )
        self.assertRedirects(resp_fin, url)
        self.assertContains(resp_fin, 'Muchas gracias. El psicólogo evaluará tus respuestas.')
        self.assertNotContains(resp_fin, 'Ingreso psicólogo')

        ev.refresh_from_db()
        self.assertEqual(ev.estado, 'completada')
        self.assertIsNotNone(ev.fecha_completada)
        self.assertEqual(Respuesta.objects.filter(evaluacion=ev).count(), 25)
        self.assertEqual(ev.puntaje_total, 25.0)
        self.assertEqual(ev.resultado_resumen['dictamen_global'], 'Apto')

        # No permite volver a modificar una evaluacion completada
        resp_reabrir = self.client.get(url)
        self.assertEqual(resp_reabrir.status_code, 200)
        self.assertContains(resp_reabrir, 'Muchas gracias. El psicólogo evaluará tus respuestas.')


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
        self.assertRedirects(resp_ok, reverse('verificar_correo'))
        self.assertTrue(User.objects.filter(email='invitado@example.com', is_active=False).exists())

    def test_cabeceras_de_seguridad_y_no_cache_en_vistas_sensibles(self):
        self.client.force_login(self.psicologo_a)
        response = self.client.get(reverse('paciente_detalle', args=[self.paciente_a.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Content-Security-Policy', response)
        self.assertIn('Permissions-Policy', response)
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response['X-Frame-Options'], 'DENY')
        self.assertIn('no-store', response['Cache-Control'])


@override_settings(
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher']
)
class PrioritizedImprovementsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('cargar_instrumentos')

    def setUp(self):
        cache.clear()
        self.psicologo = User.objects.create_user(
            username='mejoras@example.com',
            email='mejoras@example.com',
            password='ClaveSegura-2026',
        )
        self.otro_user = User.objects.create_user(
            username='otro_login@example.com',
            email='diferente@example.com',
            password='ClaveSegura-2026',
        )
        self.paciente = Postulante.objects.create(
            nombre_completo='Ana Prueba',
            rut='12.345.678-5',
            fecha_nacimiento='1991-04-10',
            creado_por=self.psicologo,
        )
        self.codigo = self.paciente.generar_codigo_acceso()
        self.pid = Instrumento.objects.get(codigo='pid-5-bf')
        self.bis = Instrumento.objects.get(codigo='bis-11')

    def test_inicio_tiene_titulo_principal_accesible(self):
        response = self.client.get(reverse('inicio'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="home-title"')
        self.assertContains(response, '<h1')

    def test_settings_vercel_sin_debug_exige_secret_key(self):
        env = os.environ.copy()
        env['VERCEL'] = '1'
        env.pop('DJANGO_DEBUG', None)
        env.pop('DJANGO_SECRET_KEY', None)
        resultado = subprocess.run(
            [sys.executable, '-c', 'import config.settings'],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY', resultado.stderr)

    def test_bloqueo_segundos_refleja_tiempo_restante_real(self):
        with patch('core.security.time.time', return_value=1000.0):
            bloqueado, _ = registrar_intento_fallido(
                'login_user', '127.0.0.1', 'u@example.com',
                max_intentos=1, ventana_segundos=300, bloqueo_segundos=300,
            )
            self.assertTrue(bloqueado)
        with patch('core.security.time.time', return_value=1275.0):
            self.assertEqual(
                obtener_bloqueo_segundos('login_user', '127.0.0.1', 'u@example.com'),
                25,
            )

    def test_ficha_preserva_checkboxes_si_falla_validacion(self):
        self.client.force_login(self.psicologo)
        fecha_pasada = (timezone.now() - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
        response = self.client.post(
            reverse('paciente_detalle', args=[self.paciente.pk]),
            {
                'instrumentos': [str(self.pid.pk)],
                'fecha_vencimiento': fecha_pasada,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(str(self.pid.pk), response.context['instrumentos_seleccionados'])
        self.assertContains(response, f'value="{self.pid.pk}"', html=False)
        self.assertContains(response, 'checked', html=False)

    def test_evaluacion_realizar_alternativa_no_numerica_no_da_500(self):
        ev = Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=self.pid,
            asignado_por=self.psicologo,
            fecha_vencimiento=timezone.now() + timedelta(days=2),
        )
        self.client.post(reverse('paciente_acceso'), {
            'nombre_completo': self.paciente.nombre_completo,
            'rut': self.paciente.rut,
            'codigo_acceso': self.codigo,
        })
        url = reverse('evaluacion_realizar', args=[ev.token])
        response = self.client.post(
            url,
            {'orden_actual': '1', 'alternativa': 'no-es-numero', 'accion': 'siguiente'},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'no es válida')

    def test_agregar_pregunta_actualiza_cantidad_preguntas(self):
        self.client.force_login(self.psicologo)
        url = reverse('instrumento_preguntas', args=[self.pid.pk])
        self.client.post(url, {
            'texto': 'Pregunta extra',
            'orden': '26',
            'alternativas-TOTAL_FORMS': '2',
            'alternativas-INITIAL_FORMS': '0',
            'alternativas-MIN_NUM_FORMS': '2',
            'alternativas-MAX_NUM_FORMS': '1000',
            'alternativas-0-texto': 'Sí',
            'alternativas-0-valor': '1',
            'alternativas-1-texto': 'No',
            'alternativas-1-valor': '0',
        })
        self.pid.refresh_from_db()
        self.assertEqual(self.pid.cantidad_preguntas, 26)

    def test_cuenta_form_sincroniza_username_y_valida_colision(self):
        form_colision = CuentaForm(
            data={
                'first_name': 'Ana',
                'last_name': 'Psico',
                'email': 'otro_login@example.com',
            },
            instance=self.psicologo,
        )
        self.assertFalse(form_colision.is_valid())
        self.assertIn('email', form_colision.errors)

        form_ok = CuentaForm(
            data={
                'first_name': 'Ana',
                'last_name': 'Psico',
                'email': 'nuevo_correo@example.com',
            },
            instance=self.psicologo,
        )
        self.assertTrue(form_ok.is_valid())
        user_actualizado = form_ok.save()
        self.assertEqual(user_actualizado.email, 'nuevo_correo@example.com')
        self.assertEqual(user_actualizado.username, 'nuevo_correo@example.com')

    def test_paciente_panel_y_resultados_progreso_anotado(self):
        ev = Evaluacion.objects.create(
            postulante=self.paciente,
            instrumento=self.pid,
            asignado_por=self.psicologo,
            fecha_vencimiento=timezone.now() + timedelta(days=2),
        )
        preguntas = list(self.pid.preguntas.prefetch_related('alternativas').order_by('orden')[:5])
        Respuesta.objects.bulk_create([
            Respuesta(evaluacion=ev, pregunta=p, alternativa=p.alternativas.first())
            for p in preguntas
        ])
        self.client.force_login(self.psicologo)
        resp_res = self.client.get(reverse('resultados'))
        self.assertEqual(resp_res.status_code, 200)
        self.assertContains(resp_res, '20%')

        self.client.post(reverse('paciente_acceso'), {
            'nombre_completo': self.paciente.nombre_completo,
            'rut': self.paciente.rut,
            'codigo_acceso': self.codigo,
        })
        resp_panel = self.client.get(reverse('paciente_panel'))
        self.assertEqual(resp_panel.status_code, 200)
        self.assertContains(resp_panel, '5 de 25 preguntas')
        self.assertContains(resp_panel, '20%')


@override_settings(
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher']
)
class RoleAndRetentionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('cargar_instrumentos')

    def setUp(self):
        cache.clear()
        self.superuser = User.objects.create_superuser(
            username='admin@example.com',
            email='admin@example.com',
            password='ClaveAdmin-2026',
        )
        self.psico_a = User.objects.create_user(
            username='psico_a@example.com',
            email='psico_a@example.com',
            password='ClaveSegura-2026',
        )
        self.psico_b = User.objects.create_user(
            username='psico_b@example.com',
            email='psico_b@example.com',
            password='ClaveSegura-2026',
        )
        self.paciente_a = Postulante.objects.create(
            nombre_completo='Carlos Alfa',
            rut='12.345.678-5',
            fecha_nacimiento='1989-02-14',
            correo='carlos@example.com',
            cargo='Analista',
            creado_por=self.psico_a,
        )
        self.codigo_a = self.paciente_a.generar_codigo_acceso()
        self.paciente_b = Postulante.objects.create(
            nombre_completo='Daniela Beta',
            rut='11.111.111-1',
            fecha_nacimiento='1993-07-21',
            creado_por=self.psico_b,
        )
        self.pid = Instrumento.objects.get(codigo='pid-5-bf')
        self.eval_a = Evaluacion.objects.create(
            postulante=self.paciente_a,
            instrumento=self.pid,
            asignado_por=self.psico_a,
            fecha_vencimiento=timezone.now() + timedelta(days=5),
        )

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_flujo_completo_recuperacion_contrasena(self):
        mail.outbox.clear()
        resp_req = self.client.post(
            reverse('password_reset'),
            {'email': self.psico_a.email},
        )
        self.assertRedirects(resp_req, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.psico_a.email])

        cuerpo = mail.outbox[0].body
        match = re.search(r'/password-reset/[^/\s]+/[^/\s]+/', cuerpo)
        self.assertIsNotNone(match, f'Enlace no encontrado en: {cuerpo}')
        confirm_url = match.group(0)

        # GET sigue el redirect interno de Django a set-password
        resp_get = self.client.get(confirm_url, follow=True)
        self.assertEqual(resp_get.status_code, 200)
        set_password_url = resp_get.request['PATH_INFO']

        resp_post = self.client.post(
            set_password_url,
            {
                'new_password1': 'NuevaClaveSegura-2027',
                'new_password2': 'NuevaClaveSegura-2027',
            },
        )
        self.assertRedirects(resp_post, reverse('password_reset_complete'))

        # Nueva contraseña funciona, la antigua no
        self.assertFalse(
            self.client.login(username=self.psico_a.username, password='ClaveSegura-2026')
        )
        self.assertTrue(
            self.client.login(username=self.psico_a.username, password='NuevaClaveSegura-2027')
        )

        # Reutilizar el enlace ya no es válido
        resp_reuso = self.client.get(confirm_url, follow=True)
        self.assertContains(resp_reuso, 'El enlace no es válido')

    def test_aislamiento_por_rol_y_busqueda_entre_psicologos(self):
        # Psicólogo B no puede buscar ni asignar postulantes de A vía /enlaces/ o /pacientes/
        self.client.force_login(self.psico_b)
        vence = (timezone.now() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M')
        resp_enlaces = self.client.post(reverse('enlaces'), {
            'postulante': self.paciente_a.pk,
            'instrumento': self.pid.pk,
            'fecha_vencimiento': vence,
        })
        self.assertEqual(resp_enlaces.status_code, 200)
        self.assertEqual(self.paciente_a.evaluaciones.count(), 1)

        resp_buscar = self.client.get(reverse('pacientes'), {'q': '12.345.678-5'})
        self.assertNotContains(resp_buscar, self.paciente_a.nombre_completo)

        resp_panel_b = self.client.get(reverse('panel'))
        self.assertNotContains(resp_panel_b, self.paciente_a.nombre_completo)
        self.assertEqual(resp_panel_b.context['total_postulantes'], 1)

        # Superusuario sí ve ambos postulantes y la evaluación de A
        self.client.force_login(self.superuser)
        resp_admin_panel = self.client.get(reverse('panel'))
        self.assertEqual(resp_admin_panel.context['total_postulantes'], 2)
        self.assertEqual(resp_admin_panel.context['total_evaluaciones'], 1)

        # Postulante autenticado no puede ingresar a vistas de psicólogo
        self.client.logout()
        self.client.post(reverse('paciente_acceso'), {
            'nombre_completo': self.paciente_a.nombre_completo,
            'rut': self.paciente_a.rut,
            'codigo_acceso': self.codigo_a,
        })
        for nombre_vista in ('panel', 'pacientes', 'resultados', 'enlaces'):
            resp = self.client.get(reverse(nombre_vista))
            self.assertRedirects(
                resp,
                f"{reverse('login')}?next={reverse(nombre_vista)}",
            )

    def test_system_checks_produccion_email_y_cache(self):
        with override_settings(
            DEBUG=False,
            EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend',
            CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
        ):
            ids = {w.id for w in check_production_email_and_cache(None)}
            self.assertIn('core.W001', ids)
            self.assertIn('core.W002', ids)

        with override_settings(
            DEBUG=False,
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp.ejemplo.cl',
            CACHES={'default': {'BACKEND': 'django.core.cache.backends.db.DatabaseCache', 'LOCATION': 'c'}},
        ):
            self.assertEqual(check_production_email_and_cache(None), [])

    def test_settings_configura_redis_cuando_existe_redis_url(self):
        env = os.environ.copy()
        env['REDIS_URL'] = 'redis://localhost:6379/0'
        env.pop('DJANGO_CACHE_BACKEND', None)
        resultado = subprocess.run(
            [
                sys.executable,
                '-c',
                'import config.settings as s; print(s.CACHES["default"]["BACKEND"], s.CACHES["default"]["LOCATION"])',
            ],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn('django.core.cache.backends.redis.RedisCache', resultado.stdout)
        self.assertIn('redis://localhost:6379/0', resultado.stdout)

    def test_purgar_datos_vencidos_dry_run_y_anonimizar(self):
        fecha_antigua = timezone.now() - timedelta(days=400)
        Evaluacion.objects.filter(pk=self.eval_a.pk).update(fecha_creacion=fecha_antigua)
        Postulante.objects.filter(pk=self.paciente_a.pk).update(fecha_registro=fecha_antigua)

        # Dry-run no altera registros
        out_sim = StringIO()
        call_command('purgar_datos_vencidos', '--dias-retencion', '365', stdout=out_sim)
        self.assertIn('SIMULACIÓN', out_sim.getvalue())
        self.paciente_a.refresh_from_db()
        self.assertEqual(self.paciente_a.nombre_completo, 'Carlos Alfa')
        self.assertTrue(Evaluacion.objects.filter(pk=self.eval_a.pk).exists())

        # Anonimizar borra datos identificables pero conserva evaluación
        out_anon = StringIO()
        call_command(
            'purgar_datos_vencidos',
            '--dias-retencion', '365',
            '--modo', 'anonimizar',
            '--confirmar',
            stdout=out_anon,
        )
        self.paciente_a.refresh_from_db()
        self.assertTrue(self.paciente_a.nombre_completo.startswith('Postulante anonimizado'))
        self.assertEqual(self.paciente_a.rut, f'X{self.paciente_a.pk}')
        self.assertIsNone(self.paciente_a.rut_normalizado)
        self.assertEqual(self.paciente_a.tipo_documento, 'otro')
        self.assertEqual(
            self.paciente_a.identificador_hash,
            hash_identificador('otro', 'Chile', f'X{self.paciente_a.pk}'),
        )
        self.assertEqual(self.paciente_a.correo, '')
        self.assertEqual(self.paciente_a.codigo_acceso_hash, '')
        self.assertTrue(Evaluacion.objects.filter(pk=self.eval_a.pk).exists())
        # Postulante reciente no se toca
        self.paciente_b.refresh_from_db()
        self.assertEqual(self.paciente_b.nombre_completo, 'Daniela Beta')

    def test_purgar_datos_vencidos_eliminar_e_invalidar_sesion_paciente(self):
        fecha_antigua = timezone.now() - timedelta(days=400)
        Evaluacion.objects.filter(pk=self.eval_a.pk).update(fecha_creacion=fecha_antigua)
        Postulante.objects.filter(pk=self.paciente_a.pk).update(fecha_registro=fecha_antigua)

        # Autenticar paciente_a antes de eliminarlo
        self.client.post(reverse('paciente_acceso'), {
            'nombre_completo': self.paciente_a.nombre_completo,
            'rut': self.paciente_a.rut,
            'codigo_acceso': self.codigo_a,
        })

        call_command(
            'purgar_datos_vencidos',
            '--dias-retencion', '365',
            '--modo', 'eliminar',
            '--confirmar',
            stdout=StringIO(),
        )
        self.assertFalse(Postulante.objects.filter(pk=self.paciente_a.pk).exists())
        self.assertFalse(Evaluacion.objects.filter(pk=self.eval_a.pk).exists())
        self.assertTrue(Postulante.objects.filter(pk=self.paciente_b.pk).exists())

        # Sesión del postulante eliminado se invalida en el siguiente acceso
        resp = self.client.get(reverse('paciente_panel'))
        self.assertRedirects(resp, reverse('paciente_acceso'))
        self.assertNotIn('paciente_autenticado_id', self.client.session)


@override_settings(
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class RegistrationSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.url = reverse('registro')
        self.verify_url = reverse('verificar_correo')
        self.resend_url = reverse('reenviar_codigo')

    def _extraer_codigo_correo(self, indice: int = -1) -> str:
        cuerpo = mail.outbox[indice].body
        match = re.search(r'\b(\d{6})\b', cuerpo)
        self.assertIsNotNone(match, f'No se encontró código de 6 dígitos en: {cuerpo}')
        return match.group(1)

    def _datos_validos(self, **overrides):
        datos = {
            'nombre_completo': 'María José Pérez Soto',
            'email': 'maria.perez@example.com',
            'rut': '12.345.678-5',
            'password1': 'ClaveSegura!2026',
            'password2': 'ClaveSegura!2026',
        }
        datos.update(overrides)
        return datos

    def test_solo_permite_get_y_post_y_envia_cabeceras_seguridad(self):
        self.assertEqual(self.client.put(self.url).status_code, 405)
        self.assertEqual(self.client.delete(self.url).status_code, 405)
        self.assertEqual(self.client.get(self.resend_url).status_code, 405)

        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Content-Security-Policy', resp)
        self.assertIn('no-store', resp['Cache-Control'])
        self.assertEqual(resp['X-Frame-Options'], 'DENY')
        self.assertContains(resp, 'name="form_token"')
        self.assertContains(resp, 'name="website"')

        resp_ver = self.client.get(self.verify_url)
        self.assertEqual(resp_ver.status_code, 200)
        self.assertIn('no-store', resp_ver['Cache-Control'])

    def test_csrf_obligatorio_en_registro_verificacion_y_reenvio(self):
        csrf_client = Client(enforce_csrf_checks=True)
        for endpoint in (self.url, self.verify_url, self.resend_url):
            with self.subTest(endpoint=endpoint):
                resp = csrf_client.post(endpoint, self._datos_validos())
                self.assertEqual(resp.status_code, 403)

    def test_registro_valida_complejidad_y_longitud_maxima_password(self):
        casos_invalidos = [
            ('clavesegura!2026', 'una letra mayúscula'),
            ('CLAVESEGURA!2026', 'una letra minúscula'),
            ('ClaveSegura!abcd', 'un número'),
            ('ClaveSegura2026', 'un símbolo especial'),
            (' ClaveSegura!2026', 'espacios'),
            ('ClaveSegura!2026\x07', 'no permitidos'),
            ('ClaveSegura!2026\x00', 'nulos no están permitidos'),
            ('Aa1!' * 40, 'como máximo'),
        ]
        for pwd, texto_esperado in casos_invalidos:
            with self.subTest(password=pwd[:20]):
                resp = self.client.post(
                    self.url,
                    self._datos_validos(password1=pwd, password2=pwd),
                )
                self.assertEqual(resp.status_code, 200)
                self.assertFalse(User.objects.filter(email='maria.perez@example.com').exists())
                if len(pwd) <= 128:
                    self.assertContains(resp, texto_esperado)

    def test_password_no_puede_parecerse_al_usuario_ni_contener_rut(self):
        resp_email = self.client.post(
            self.url,
            self._datos_validos(
                email='psicologia.clinica@example.com',
                password1='Psicologia!2026',
                password2='Psicologia!2026',
            ),
        )
        self.assertEqual(resp_email.status_code, 200)
        self.assertFalse(User.objects.filter(email='psicologia.clinica@example.com').exists())

        resp_rut = self.client.post(
            self.url,
            self._datos_validos(
                password1='Segura-12345678!',
                password2='Segura-12345678!',
            ),
        )
        self.assertEqual(resp_rut.status_code, 200)
        self.assertContains(resp_rut, 'RUT')
        self.assertFalse(User.objects.filter(email='maria.perez@example.com').exists())

    def test_validacion_estricta_de_rut_y_restriccion_unique_bd(self):
        self.assertFalse(validar_rut_chileno('12!@#$%345678-5'))
        self.assertFalse(validar_rut_chileno('12.345.678-5<script>'))
        self.assertFalse(validar_rut_chileno('12.345.678--5'))
        self.assertFalse(validar_rut_chileno('12.345.678-9'))
        self.assertTrue(validar_rut_chileno('12.345.678-5'))
        self.assertTrue(validar_rut_chileno('12345678-5'))
        self.assertTrue(validar_rut_chileno('123456785'))
        self.assertTrue(validar_rut_chileno('12 345 678-5'))
        self.assertTrue(validar_rut_chileno('12.345.678 – 5'))
        self.assertTrue(validar_rut_chileno('11.111.111-1'))

        resp = self.client.post(
            self.url,
            self._datos_validos(rut='12!@#345.678-5'),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'RUT chileno válido')
        self.assertFalse(User.objects.exists())

        # Restricción UNIQUE real en BD para email y rut_normalizado
        u1 = User.objects.create_user(username='u1@example.com', email='u1@example.com', password='ClaveSegura!2026')
        u2 = User.objects.create_user(username='u2@example.com', email='u2@example.com', password='ClaveSegura!2026')
        u3 = User.objects.create_user(username='u3@example.com', email='u3@example.com', password='ClaveSegura!2026')
        PerfilPsicologo.objects.create(
            usuario=u1, nombre_completo='Uno Prueba', email='u1@example.com', rut='12.345.678-5'
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PerfilPsicologo.objects.create(
                    usuario=u2, nombre_completo='Dos Prueba', email='u2@example.com', rut='12345678-5'
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PerfilPsicologo.objects.create(
                    usuario=u3, nombre_completo='Tres Prueba', email='U1@EXAMPLE.COM', rut='11.111.111-1'
                )

    def test_validacion_nombre_completo_rechaza_valores_inseguros(self):
        for nombre in ('<script>alert(1)</script>', 'Juan123 Perez', 'SoloNombre', 'Ana\u202ePerez', 'A B'):
            with self.subTest(nombre=nombre):
                resp = self.client.post(
                    self.url,
                    self._datos_validos(nombre_completo=nombre),
                )
                self.assertEqual(resp.status_code, 200)
                self.assertFalse(User.objects.exists())

    def test_validacion_correo_bloquea_dominios_temporales_y_normaliza_y_hashea_clave(self):
        resp_disp = self.client.post(self.url, self._datos_validos(email='bot@mailinator.com'))
        self.assertEqual(resp_disp.status_code, 200)
        self.assertContains(resp_disp, 'temporales o desechables')
        self.assertFalse(User.objects.exists())

        resp_sub = self.client.post(self.url, self._datos_validos(email='bot@sub.yopmail.com'))
        self.assertEqual(resp_sub.status_code, 200)
        self.assertContains(resp_sub, 'temporales o desechables')

        resp_ok = self.client.post(
            self.url,
            self._datos_validos(email='  MARIA.Perez@Example.COM  '),
        )
        self.assertRedirects(resp_ok, self.verify_url)
        user = User.objects.get(email='maria.perez@example.com')
        self.assertEqual(user.username, 'maria.perez@example.com')
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_active)
        self.assertNotEqual(user.password, 'ClaveSegura!2026')
        self.assertTrue(user.check_password('ClaveSegura!2026'))
        self.assertEqual(user.perfil_psicologo.email, 'maria.perez@example.com')
        self.assertEqual(user.perfil_psicologo.rut, '12.345.678-5')
        self.assertEqual(user.perfil_psicologo.rut_normalizado, '12345678-5')
        self.assertFalse(user.perfil_psicologo.correo_verificado)

    def test_verificacion_correo_codigo_hasheado_expiracion_reuso_e_intentos(self):
        self.client.post(self.url, self._datos_validos())
        codigo = self._extraer_codigo_correo()
        registro_otp = CodigoVerificacionCorreo.objects.get()
        # El código NO se guarda en texto plano
        self.assertNotEqual(registro_otp.codigo_hash, codigo)
        self.assertNotIn(codigo, registro_otp.codigo_hash)

        # No permite iniciar sesión mientras no verifique correo
        resp_login = self.client.post(reverse('login'), {
            'username': 'maria.perez@example.com',
            'password': 'ClaveSegura!2026',
        })
        self.assertEqual(resp_login.status_code, 200)
        self.assertContains(resp_login, 'Usuario o contraseña incorrectos.')

        # Código expirado (>10 minutos) es rechazado
        CodigoVerificacionCorreo.objects.filter(pk=registro_otp.pk).update(
            expira_en=timezone.now() - timedelta(minutes=1)
        )
        resp_exp = self.client.post(self.verify_url, {
            'email': 'maria.perez@example.com',
            'codigo': codigo,
        })
        self.assertEqual(resp_exp.status_code, 200)
        self.assertContains(resp_exp, 'no es válido o ha expirado')

        # Solicitar nuevo código (respetando cooldown vencido)
        cache.clear()
        resp_resend = self.client.post(self.resend_url, {'email': 'maria.perez@example.com'}, follow=True)
        self.assertRedirects(resp_resend, self.verify_url)
        self.assertEqual(len(mail.outbox), 2)
        nuevo_codigo = self._extraer_codigo_correo(-1)

        # Código anterior queda inválido; el nuevo activa la cuenta
        resp_old = self.client.post(self.verify_url, {
            'email': 'maria.perez@example.com',
            'codigo': codigo,
        })
        self.assertContains(resp_old, 'no es válido o ha expirado')

        resp_ok = self.client.post(self.verify_url, {
            'email': 'maria.perez@example.com',
            'codigo': nuevo_codigo,
        })
        self.assertRedirects(resp_ok, reverse('login'))

        user = User.objects.get(email='maria.perez@example.com')
        self.assertTrue(user.is_active)
        self.assertTrue(user.perfil_psicologo.correo_verificado)

        # No permite reutilizar código ya usado
        resp_reuso = self.client.post(self.verify_url, {
            'email': 'maria.perez@example.com',
            'codigo': nuevo_codigo,
        })
        self.assertContains(resp_reuso, 'no es válido o ha expirado')

    @override_settings(EMAIL_VERIFICATION_MAX_ATTEMPTS=3)
    def test_verificacion_invalida_codigo_tras_exceder_intentos_y_bloquea_429(self):
        self.client.post(self.url, self._datos_validos())
        codigo_real = self._extraer_codigo_correo()
        codigo_malo = '000000' if codigo_real != '000000' else '999999'

        for _ in range(3):
            resp = self.client.post(self.verify_url, {
                'email': 'maria.perez@example.com',
                'codigo': codigo_malo,
            })
            self.assertEqual(resp.status_code, 200)

        registro_otp = CodigoVerificacionCorreo.objects.get()
        self.assertTrue(registro_otp.invalido)

        resp_429 = self.client.post(self.verify_url, {
            'email': 'maria.perez@example.com',
            'codigo': codigo_real,
        })
        self.assertEqual(resp_429.status_code, 429)
        self.assertIn('Retry-After', resp_429)
        self.assertFalse(User.objects.get(email='maria.perez@example.com').is_active)

    def test_reenvio_respeta_cooldown_y_evita_enumeracion(self):
        self.client.post(self.url, self._datos_validos())
        # Inmediatamente después del registro, cooldown activo -> 429
        resp_cd = self.client.post(self.resend_url, {'email': 'maria.perez@example.com'})
        self.assertEqual(resp_cd.status_code, 429)
        self.assertIn('Retry-After', resp_cd)

        # Correo inexistente entrega el mismo mensaje neutro sin revelar nada
        resp_inexistente = self.client.post(
            self.resend_url,
            {'email': 'noexiste@example.com'},
            follow=True,
        )
        self.assertRedirects(resp_inexistente, self.verify_url)
        self.assertContains(resp_inexistente, 'Si el correo corresponde a una cuenta pendiente')
        self.assertEqual(len(mail.outbox), 1)

    def test_registro_duplicado_y_error_concurrente_no_revelan_usuarios_ni_dan_500(self):
        self.client.post(self.url, self._datos_validos())
        self.assertEqual(User.objects.count(), 1)

        # Segundo registro con el mismo correo
        resp_dup = self.client.post(self.url, self._datos_validos(rut='11.111.111-1'), follow=True)
        self.assertRedirects(resp_dup, self.verify_url)
        self.assertContains(resp_dup, 'Si los datos son válidos')
        self.assertEqual(User.objects.count(), 1)

        # Carrera concurrente (IntegrityError)
        with patch.object(RegistroForm, 'save', side_effect=IntegrityError('duplicate')):
            resp_race = self.client.post(
                self.url,
                self._datos_validos(email='otro@example.com', rut='11.111.111-1'),
                follow=True,
            )
        self.assertRedirects(resp_race, self.verify_url)
        self.assertContains(resp_race, 'Si los datos son válidos')

    @override_settings(REGISTRATION_CODE='CLAVE-INVITE-2026')
    def test_codigo_registro_unicode_no_provoca_error_500(self):
        resp = self.client.post(
            self.url,
            self._datos_validos(codigo_registro='código-inválido-áéíóú'),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Código de autorización inválido')
        self.assertFalse(User.objects.exists())

    def test_honeypot_y_token_formulario_anti_bot(self):
        resp_bot = self.client.post(
            self.url,
            self._datos_validos(website='https://spam.example.com'),
        )
        self.assertEqual(resp_bot.status_code, 200)
        self.assertFalse(User.objects.exists())

        resp_tamper = self.client.post(
            self.url,
            self._datos_validos(form_token='token-falso-manipulado'),
        )
        self.assertEqual(resp_tamper.status_code, 200)
        self.assertContains(resp_tamper, 'expirado o no es válido')
        self.assertFalse(User.objects.exists())

        with patch('core.security.time.time', return_value=1000.0):
            token = generar_token_formulario()
        with patch('core.security.time.time', return_value=1000.5):
            resp_fast = self.client.post(self.url, self._datos_validos(form_token=token))
        self.assertEqual(resp_fast.status_code, 200)
        self.assertContains(resp_fast, 'demasiado rápido')
        self.assertFalse(User.objects.exists())

        with patch('core.security.time.time', return_value=1010.0):
            resp_ok = self.client.post(self.url, self._datos_validos(form_token=token))
        self.assertRedirects(resp_ok, self.verify_url)

    @override_settings(REGISTRATION_REQUIRE_FORM_TOKEN=True)
    def test_token_formulario_obligatorio_cuando_esta_configurado(self):
        resp = self.client.post(self.url, self._datos_validos())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'expirado o no es válido')
        self.assertFalse(User.objects.exists())

    @override_settings(
        REGISTRATION_MAX_FAILED_ATTEMPTS=3,
        REGISTRATION_RATE_WINDOW_SECONDS=300,
    )
    def test_rate_limit_fallos_bloquea_con_429_y_retry_after(self):
        for _ in range(3):
            resp = self.client.post(self.url, self._datos_validos(rut='12.345.678-9'))
            self.assertEqual(resp.status_code, 200)

        blocked = self.client.post(self.url, self._datos_validos())
        self.assertEqual(blocked.status_code, 429)
        self.assertIn('Retry-After', blocked)
        self.assertTrue(int(blocked['Retry-After']) > 0)
        self.assertFalse(User.objects.exists())

    @override_settings(
        REGISTRATION_MAX_ACCOUNTS_PER_IP=2,
        REGISTRATION_QUOTA_WINDOW_SECONDS=3600,
    )
    def test_cuota_exitosa_por_ip_impide_creacion_masiva(self):
        ruts = ['12.345.678-5', '11.111.111-1', '22.222.222-2']
        for i in range(2):
            resp = self.client.post(
                self.url,
                self._datos_validos(email=f'psico{i}@example.com', rut=ruts[i]),
            )
            self.assertRedirects(resp, self.verify_url)

        blocked = self.client.post(
            self.url,
            self._datos_validos(email='psico2@example.com', rut=ruts[2]),
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn('Retry-After', blocked)
        self.assertEqual(User.objects.count(), 2)

    @override_settings(REGISTRATION_CODE='SECRETO-SUPER-2026')
    def test_logs_de_auditoria_no_exponen_secretos_ni_correo_plano(self):
        with self.assertLogs('core.security', level='WARNING') as cm:
            self.client.post(
                self.url,
                self._datos_validos(
                    email='confidencial@example.com',
                    codigo_registro='INTENTO-EQUIVOCADO-XYZ',
                    password1='MiClaveSuperSecreta!99',
                    password2='MiClaveSuperSecreta!99',
                ),
            )
        salida = '\n'.join(cm.output)
        self.assertNotIn('confidencial@example.com', salida)
        self.assertNotIn('INTENTO-EQUIVOCADO-XYZ', salida)
        self.assertNotIn('SECRETO-SUPER-2026', salida)
        self.assertNotIn('MiClaveSuperSecreta!99', salida)
        self.assertIn('invalid_code', salida)
