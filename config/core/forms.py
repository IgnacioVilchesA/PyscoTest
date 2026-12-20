from datetime import timedelta
import secrets

from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.db import transaction
from django.forms import inlineformset_factory
from django.utils import timezone

from .models import Alternativa, Evaluacion, Instrumento, PerfilPsicologo, Postulante, Pregunta
from .security import validar_rut_chileno
from .utils import normalizar_rut


class RegistroForm(UserCreationForm):
    nombre_completo = forms.CharField(
        max_length=150,
        label='Nombre completo',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Ingrese su nombre completo',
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
        max_length=20,
        label='RUT',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': '12.345.678-9',
            'autocomplete': 'off',
        }),
    )

    class Meta:
        model = User
        fields = ('email', 'password1', 'password2')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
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
        orden.extend(['password1', 'password2'])
        self.order_fields(orden)
        self.fields['password1'].widget.attrs.update({
            'class': 'form-control form-control-lg',
            'autocomplete': 'new-password',
        })
        self.fields['password2'].widget.attrs.update({
            'class': 'form-control form-control-lg',
            'autocomplete': 'new-password',
        })

    def clean_codigo_registro(self):
        esperado = getattr(settings, 'REGISTRATION_CODE', '')
        ingresado = (self.cleaned_data.get('codigo_registro') or '').strip()
        if esperado and not secrets.compare_digest(ingresado, esperado):
            raise forms.ValidationError('Código de autorización inválido.')
        return ingresado

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if (
            User.objects.filter(email__iexact=email).exists()
            or User.objects.filter(username__iexact=email).exists()
        ):
            raise forms.ValidationError('Ya existe una cuenta con este correo.')
        return email

    def clean_rut(self):
        rut = self.cleaned_data['rut'].strip().upper()
        rut_normalizado = normalizar_rut(rut)
        if not validar_rut_chileno(rut):
            raise forms.ValidationError('Ingrese un RUT chileno válido (ej. 12.345.678-5).')
        if PerfilPsicologo.objects.filter(rut_normalizado=rut_normalizado).exists():
            raise forms.ValidationError('Ya existe una cuenta con este RUT.')
        return rut

    def save(self, commit=True):
        user = super().save(commit=False)
        nombre_completo = ' '.join(self.cleaned_data['nombre_completo'].split())
        nombre, _, apellidos = nombre_completo.partition(' ')
        user.username = self.cleaned_data['email']
        user.email = self.cleaned_data['email']
        user.first_name = nombre
        user.last_name = apellidos
        if commit:
            rut = self.cleaned_data['rut']
            with transaction.atomic():
                user.save()
                PerfilPsicologo.objects.create(
                    usuario=user,
                    nombre_completo=nombre_completo,
                    rut=rut,
                    rut_normalizado=normalizar_rut(rut),
                )
        return user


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
        fields = ('nombre_completo', 'rut', 'fecha_nacimiento', 'correo', 'cargo')
        widgets = {
            'nombre_completo': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Ej. Juan Pérez'}),
            'rut': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '12.345.678-9'}),
            'correo': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'Opcional'}),
            'cargo': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Opcional'}),
        }

    def clean_fecha_nacimiento(self):
        fecha = self.cleaned_data['fecha_nacimiento']
        if fecha > timezone.localdate():
            raise forms.ValidationError('La fecha de nacimiento no puede estar en el futuro.')
        return fecha

    def clean_rut(self):
        rut = self.cleaned_data['rut'].strip().upper()
        norm = normalizar_rut(rut)
        if not validar_rut_chileno(rut):
            raise forms.ValidationError('Ingrese un RUT chileno válido (ej. 12.345.678-5).')
        qs = Postulante.objects.filter(rut_normalizado=norm)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('Ya existe un postulante registrado con este RUT.')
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
        qs = User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('Ya existe otra cuenta con este correo electrónico.')
        return email
