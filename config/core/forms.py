from datetime import timedelta
import unicodedata

from django import forms
from django.conf import settings
from django.contrib.auth.forms import PasswordChangeForm, UserCreationForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.forms import inlineformset_factory
from django.utils import timezone

from .models import Alternativa, Evaluacion, Instrumento, PerfilPsicologo, Postulante, Pregunta
from .security import (
    comparar_secreto,
    generar_token_formulario,
    validar_rut_chileno,
    validar_token_formulario,
)
from .utils import formatear_rut, hash_identificador, normalizar_rut
from .validators import (
    validar_email_registro,
    validar_nombre_completo,
    validar_password_sin_rut,
)


class RegistroForm(UserCreationForm):
    nombre_completo = forms.CharField(
        min_length=3,
        max_length=150,
        label='Nombre completo',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Ej. María José Pérez Soto',
            'autocomplete': 'name',
        }),
    )
    email = forms.EmailField(
        required=True,
        max_length=150,
        label='Correo electrónico',
        widget=forms.EmailInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'nombre@ejemplo.com',
            'autocomplete': 'email',
        }),
    )
    rut = forms.CharField(
        min_length=7,
        max_length=20,
        label='RUT',
        help_text='Incluya el dígito verificador. Puede usar puntos, espacios o escribirlo sin separadores.',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': '12.345.678-5',
            'autocomplete': 'off',
            'inputmode': 'text',
        }),
    )
    # Campo trampa anti-bot (debe permanecer vacío en envíos legítimos).
    website = forms.CharField(
        required=False,
        max_length=150,
        label='',
        widget=forms.TextInput(attrs={
            'tabindex': '-1',
            'autocomplete': 'off',
            'aria-hidden': 'true',
        }),
    )
    # Token firmado con marca de tiempo para detectar envíos automatizados o manipulados.
    form_token = forms.CharField(
        required=False,
        max_length=512,
        widget=forms.HiddenInput(),
    )

    class Meta:
        model = User
        fields = ('email', 'password1', 'password2')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.security_failure_reason = None
        orden = ['nombre_completo', 'email', 'rut']
        if getattr(settings, 'REGISTRATION_CODE', ''):
            self.fields['codigo_registro'] = forms.CharField(
                max_length=128,
                label='Código de autorización',
                widget=forms.PasswordInput(attrs={
                    'class': 'form-control form-control-lg',
                    'placeholder': 'Código entregado por la administración',
                    'autocomplete': 'off',
                }),
            )
            orden.append('codigo_registro')
        orden.extend(['password1', 'password2', 'website', 'form_token'])
        self.order_fields(orden)
        self.fields['password1'].max_length = 128
        self.fields['password1'].widget.attrs.update({
            'class': 'form-control form-control-lg',
            'autocomplete': 'new-password',
            'maxlength': '128',
        })
        self.fields['password2'].max_length = 128
        self.fields['password2'].widget.attrs.update({
            'class': 'form-control form-control-lg',
            'autocomplete': 'new-password',
            'maxlength': '128',
        })

    def _marcar_motivo_seguridad(self, motivo: str) -> None:
        if not self.security_failure_reason:
            self.security_failure_reason = motivo

    def clean_website(self):
        valor = (self.cleaned_data.get('website') or '').strip()
        if valor:
            self._marcar_motivo_seguridad('honeypot')
            raise forms.ValidationError('No se pudo procesar la solicitud de registro.')
        return ''

    def clean_form_token(self):
        token = (self.cleaned_data.get('form_token') or '').strip()
        requerido = getattr(settings, 'REGISTRATION_REQUIRE_FORM_TOKEN', False)
        if not token:
            if requerido:
                self._marcar_motivo_seguridad('form_token_missing')
                raise forms.ValidationError(
                    'El formulario ha expirado o no es válido. Recargue la página e intente nuevamente.'
                )
            return ''

        valido, razon = validar_token_formulario(
            token,
            min_segundos=getattr(settings, 'REGISTRATION_MIN_FORM_SECONDS', 2),
            max_segundos=getattr(settings, 'REGISTRATION_MAX_FORM_SECONDS', 3600),
        )
        if not valido:
            self._marcar_motivo_seguridad(f'form_token_{razon}')
            if razon == 'too_fast':
                raise forms.ValidationError(
                    'El formulario se envió demasiado rápido. Verifique sus datos e intente nuevamente.'
                )
            raise forms.ValidationError(
                'El formulario ha expirado o no es válido. Recargue la página e intente nuevamente.'
            )
        return token

    def clean_nombre_completo(self):
        nombre = self.cleaned_data.get('nombre_completo', '')
        try:
            return validar_nombre_completo(nombre)
        except ValidationError as exc:
            self._marcar_motivo_seguridad('invalid_name')
            raise forms.ValidationError(exc.messages)

    def clean_codigo_registro(self):
        esperado = getattr(settings, 'REGISTRATION_CODE', '')
        ingresado = (self.cleaned_data.get('codigo_registro') or '').strip()
        if esperado and not comparar_secreto(ingresado, esperado):
            self._marcar_motivo_seguridad('invalid_code')
            raise forms.ValidationError('Código de autorización inválido.')
        return ingresado

    def clean_email(self):
        raw_email = self.cleaned_data.get('email', '')
        try:
            email = validar_email_registro(raw_email)
        except ValidationError as exc:
            self._marcar_motivo_seguridad(exc.code or 'invalid_email')
            raise forms.ValidationError(exc.messages)
        # No se consulta unicidad aquí para evitar enumeración de usuarios;
        # la vista verifica unicidad dentro de transacción atómica + UNIQUE en BD.
        return email

    def clean_rut(self):
        rut = self.cleaned_data['rut'].strip().upper()
        if not validar_rut_chileno(rut):
            self._marcar_motivo_seguridad('invalid_rut')
            raise forms.ValidationError('Ingrese un RUT chileno válido (ej. 12.345.678-5).')
        return formatear_rut(rut)

    def _poblar_usuario(self, user: User) -> User:
        nombre_completo = self.cleaned_data.get('nombre_completo') or ''
        email = self.cleaned_data.get('email') or ''
        if nombre_completo:
            nombre, _, apellidos = nombre_completo.partition(' ')
            user.first_name = nombre[:150]
            user.last_name = apellidos[:150]
        if email:
            user.username = email
            user.email = email
        return user

    def _post_clean(self):
        # Poblar los atributos reales del usuario antes de ejecutar validate_password,
        # para que UserAttributeSimilarityValidator compare contra nombre, correo y usuario.
        self._poblar_usuario(self.instance)

        super()._post_clean()

        password2 = self.cleaned_data.get('password2')
        rut = self.cleaned_data.get('rut')
        if password2 and rut and 'password2' not in self.errors:
            try:
                validar_password_sin_rut(password2, normalizar_rut(rut))
            except ValidationError as exc:
                self._marcar_motivo_seguridad('password_contains_rut')
                self.add_error('password2', exc)

        if 'password2' in self.errors or 'password1' in self.errors:
            self._marcar_motivo_seguridad('weak_password')

    def save(self, commit=True):
        user = super().save(commit=False)
        nombre_completo = self.cleaned_data['nombre_completo']
        self._poblar_usuario(user)
        # Principio de mínimo privilegio y verificación obligatoria de correo antes de iniciar sesión.
        user.is_staff = False
        user.is_superuser = False
        user.is_active = False
        if commit:
            rut = self.cleaned_data['rut']
            with transaction.atomic():
                user.save()
                PerfilPsicologo.objects.create(
                    usuario=user,
                    nombre_completo=nombre_completo,
                    email=user.email,
                    rut=rut,
                    rut_normalizado=normalizar_rut(rut),
                    correo_verificado=False,
                )
        return user

    def renovar_token_formulario(self) -> None:
        """Asigna un token firmado fresco cuando el formulario debe re-renderizarse tras error."""
        data = self.data.copy() if self.is_bound else None
        if data is not None:
            data['form_token'] = generar_token_formulario()
            self.data = data
        else:
            self.initial['form_token'] = generar_token_formulario()


class VerificarCorreoForm(forms.Form):
    email = forms.EmailField(
        required=True,
        max_length=150,
        label='Correo electrónico',
        widget=forms.EmailInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'nombre@ejemplo.com',
            'autocomplete': 'email',
        }),
    )
    codigo = forms.RegexField(
        regex=r'^\d{6}$',
        max_length=6,
        min_length=6,
        label='Código de verificación (6 dígitos)',
        error_messages={
            'invalid': 'Ingrese un código numérico exacto de 6 dígitos.',
            'min_length': 'Ingrese un código numérico exacto de 6 dígitos.',
            'max_length': 'Ingrese un código numérico exacto de 6 dígitos.',
        },
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg text-center fw-bold',
            'placeholder': '000000',
            'autocomplete': 'one-time-code',
            'inputmode': 'numeric',
            'pattern': r'\d{6}',
            'maxlength': '6',
            'style': 'letter-spacing: 0.35em;',
        }),
    )

    def clean_email(self):
        return (self.cleaned_data.get('email') or '').strip().lower()

    def clean_codigo(self):
        return (self.cleaned_data.get('codigo') or '').strip()


class ReenviarCodigoForm(forms.Form):
    email = forms.EmailField(
        required=True,
        max_length=150,
        label='Correo electrónico',
    )

    def clean_email(self):
        return (self.cleaned_data.get('email') or '').strip().lower()

    def renovar_token_formulario(self) -> None:
        """Asigna un token firmado fresco cuando el formulario debe re-renderizarse tras error."""
        data = self.data.copy() if self.is_bound else None
        if data is not None:
            data['form_token'] = generar_token_formulario()
            self.data = data
        else:
            self.initial['form_token'] = generar_token_formulario()


class PostulanteForm(forms.ModelForm):
    fecha_nacimiento = forms.DateField(
        required=True,
        label='Fecha de nacimiento',
        widget=forms.DateInput(
            format='%Y-%m-%d',
            attrs={'class': 'form-control', 'type': 'date'},
        ),
    )

    class Meta:
        model = Postulante
        fields = (
            'nombre_completo',
            'tipo_documento',
            'pais_documento',
            'rut',
            'fecha_nacimiento',
            'correo',
            'cargo',
        )
        widgets = {
            'nombre_completo': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej. Juan Pérez González'}),
            'tipo_documento': forms.Select(attrs={'class': 'form-select'}),
            'pais_documento': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Chile'}),
            'rut': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '12.345.678-5 o número de documento'}),
            'correo': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'Opcional'}),
            'cargo': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Opcional'}),
        }
        labels = {
            'tipo_documento': 'Tipo de documento',
            'pais_documento': 'País emisor',
            'rut': 'Número de documento',
        }
        help_texts = {
            'rut': 'Para RUT chileno, incluya el dígito verificador. Para documentos extranjeros, ingrese el número tal como aparece en el documento.',
            'pais_documento': 'Para RUT chileno se registra Chile automáticamente.',
        }

    def clean_fecha_nacimiento(self):
        fecha = self.cleaned_data['fecha_nacimiento']
        if fecha > timezone.localdate():
            raise forms.ValidationError('La fecha de nacimiento no puede estar en el futuro.')
        return fecha

    def clean_pais_documento(self):
        if self.cleaned_data.get('tipo_documento') == 'rut_chileno':
            return 'Chile'
        pais = ' '.join((self.cleaned_data.get('pais_documento') or '').split())
        if len(pais) < 2 or any(
            not (
                unicodedata.category(caracter)[0] in ('L', 'M')
                or caracter in " -'’"
            )
            for caracter in pais
        ):
            raise forms.ValidationError(
                'Ingrese un país emisor válido (solo letras, espacios o guiones).'
            )
        return pais

    def clean_nombre_completo(self):
        nombre = self.cleaned_data.get('nombre_completo', '')
        try:
            nombre = validar_nombre_completo(nombre)
        except ValidationError as exc:
            if exc.code == 'incomplete_name':
                raise forms.ValidationError(
                    'Ingrese nombre(s), apellido paterno y apellido materno. Falta uno o ambos apellidos.'
                )
            raise forms.ValidationError(exc.messages)
        if len(nombre.split()) < 3:
            raise forms.ValidationError(
                'Ingrese nombre(s), apellido paterno y apellido materno. Falta uno o ambos apellidos.'
            )
        return nombre

    def clean_rut(self):
        rut = ' '.join(self.cleaned_data['rut'].strip().upper().split())
        tipo_documento = self.cleaned_data.get('tipo_documento')
        pais_documento = self.cleaned_data.get('pais_documento', '').strip()
        if tipo_documento == 'rut_chileno':
            if not validar_rut_chileno(rut):
                raise forms.ValidationError('Ingrese un RUT chileno válido (ej. 12.345.678-5).')
            rut = formatear_rut(rut)
            pais_documento = 'Chile'
        else:
            if len(rut) < 2 or any(
                not (
                    unicodedata.category(caracter)[0] in ('L', 'N')
                    or caracter in " ./'’-"
                )
                for caracter in rut
            ):
                raise forms.ValidationError(
                    'Ingrese un número de documento extranjero válido (letras, números, espacios o guiones).'
                )
        self.cleaned_data['pais_documento'] = pais_documento
        identificador_hash = hash_identificador(tipo_documento, pais_documento, rut)
        qs = Postulante.objects.filter(identificador_hash=identificador_hash)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('Ya existe un postulante con este documento, tipo y país.')
        return rut


class AsignarEvaluacionesForm(forms.Form):
    instrumentos = forms.ModelMultipleChoiceField(
        queryset=Instrumento.objects.filter(activo=True).order_by('nombre'),
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'}),
        label='Evaluaciones disponibles',
        error_messages={'required': 'Debe seleccionar al menos una evaluación.'},
    )
    fecha_vencimiento = forms.DateTimeField(
        label='Fecha de vencimiento',
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'class': 'form-control', 'type': 'datetime-local'},
        ),
    )
    permitir_reaplicacion = forms.BooleanField(
        required=False,
        label='Permitir nueva aplicación si el postulante ya tiene la evaluación asignada',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            por_defecto = (timezone.now() + timedelta(days=7)).strftime('%Y-%m-%dT%H:%M')
            self.fields['fecha_vencimiento'].initial = por_defecto

    def clean_fecha_vencimiento(self):
        fecha = self.cleaned_data['fecha_vencimiento']
        if fecha <= timezone.now():
            raise forms.ValidationError('La fecha de vencimiento debe ser posterior al momento actual.')
        return fecha


class AccesoPacienteForm(forms.Form):
    nombre_completo = forms.CharField(
        max_length=150,
        label='Nombre completo',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-lg',
                'placeholder': 'Ingrese su nombre completo',
                'autocomplete': 'name',
            }
        ),
    )
    rut = forms.CharField(
        max_length=20,
        label='RUT',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-lg',
                'placeholder': '12.345.678-9',
            }
        ),
    )
    codigo_acceso = forms.CharField(
        max_length=32,
        label='Código de acceso individual',
        widget=forms.PasswordInput(
            attrs={
                'class': 'form-control form-control-lg',
                'placeholder': 'Ingrese el código entregado por su psicólogo',
                'autocomplete': 'one-time-code',
            }
        ),
    )


class InstrumentoForm(forms.ModelForm):
    class Meta:
        model = Instrumento
        fields = ('nombre', 'cantidad_preguntas', 'descripcion', 'instrucciones', 'activo')
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'form-control'}),
            'cantidad_preguntas': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'descripcion': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'instrucciones': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class PreguntaForm(forms.ModelForm):
    class Meta:
        model = Pregunta
        fields = ('texto', 'orden')
        widgets = {
            'texto': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'orden': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
        }


class AlternativaForm(forms.ModelForm):
    class Meta:
        model = Alternativa
        fields = ('texto', 'valor')
        labels = {
            'texto': 'Texto de la alternativa',
            'valor': 'Puntaje',
        }
        widgets = {
            'texto': forms.TextInput(attrs={'class': 'form-control'}),
            'valor': forms.NumberInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound and not self.instance.pk:
            self.fields['valor'].initial = 0


AlternativaFormSet = inlineformset_factory(
    Pregunta,
    Alternativa,
    form=AlternativaForm,
    extra=2,
    min_num=2,
    validate_min=True,
)


class EvaluacionForm(forms.ModelForm):
    class Meta:
        model = Evaluacion
        fields = ('postulante', 'instrumento', 'fecha_vencimiento')
        widgets = {
            'postulante': forms.Select(attrs={'class': 'form-select'}),
            'instrumento': forms.Select(attrs={'class': 'form-select'}),
            'fecha_vencimiento': forms.DateTimeInput(
                attrs={'class': 'form-control', 'type': 'datetime-local'}
            ),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['instrumento'].queryset = Instrumento.objects.filter(activo=True).order_by('nombre')
        if user is not None and not user.is_superuser:
            self.fields['postulante'].queryset = Postulante.objects.filter(
                creado_por=user
            ).order_by('nombre_completo')
        else:
            self.fields['postulante'].queryset = Postulante.objects.order_by('nombre_completo')

    def clean_fecha_vencimiento(self):
        fecha = self.cleaned_data['fecha_vencimiento']
        if fecha <= timezone.now():
            raise forms.ValidationError('La fecha de vencimiento debe ser posterior al momento actual.')
        return fecha


class CuentaForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'email')
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if not email:
            raise forms.ValidationError('El correo electrónico es obligatorio.')
        qs = (
            User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email))
            .exclude(pk=self.instance.pk)
        )
        perfil_qs = PerfilPsicologo.objects.filter(email__iexact=email).exclude(usuario_id=self.instance.pk)
        if qs.exists() or perfil_qs.exists():
            raise forms.ValidationError('Ya existe otra cuenta con este correo electrónico.')
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        old_email = (
            User.objects.filter(pk=user.pk)
            .values_list('email', flat=True)
            .first()
        )
        if old_email and user.username.lower() == old_email.lower():
            user.username = user.email
        if commit:
            with transaction.atomic():
                user.save()
                PerfilPsicologo.objects.filter(usuario=user).update(email=user.email.strip().lower())
        return user


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({'class': 'form-control'})
