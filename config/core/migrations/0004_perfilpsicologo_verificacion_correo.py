# Generated manually to safely backfill existing PerfilPsicologo rows before adding UNIQUE on email.

from datetime import datetime, timezone as dt_timezone

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def poblar_perfiles_existentes(apps, schema_editor):
    PerfilPsicologo = apps.get_model('core', 'PerfilPsicologo')
    ahora = datetime.now(dt_timezone.utc)
    usados = set()
    for perfil in PerfilPsicologo.objects.select_related('usuario').order_by('pk'):
        base_email = (perfil.email or perfil.usuario.email or perfil.usuario.username or '').strip().lower()
        if not base_email or '@' not in base_email:
            base_email = f'usuario-{perfil.usuario_id}@psychotest.local'
        email_final = base_email
        sufijo = 1
        while email_final in usados:
            local, dom = base_email.rsplit('@', 1)
            email_final = f'{local}+{sufijo}@{dom}'
            sufijo += 1
        usados.add(email_final)
        perfil.email = email_final
        if perfil.usuario.is_active:
            perfil.correo_verificado = True
            perfil.fecha_verificacion = ahora
        perfil.save(update_fields=['email', 'correo_verificado', 'fecha_verificacion'])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0003_perfilpsicologo'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='perfilpsicologo',
            name='email',
            field=models.EmailField(blank=True, max_length=150, null=True),
        ),
        migrations.AddField(
            model_name='perfilpsicologo',
            name='correo_verificado',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='perfilpsicologo',
            name='fecha_verificacion',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='CodigoVerificacionCorreo',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('codigo_hash', models.CharField(max_length=128)),
                ('creado_en', models.DateTimeField(auto_now_add=True)),
                ('expira_en', models.DateTimeField(db_index=True)),
                ('intentos', models.PositiveSmallIntegerField(default=0)),
                ('usado', models.BooleanField(default=False)),
                ('invalido', models.BooleanField(default=False)),
                ('usuario', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='codigos_verificacion', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-creado_en', '-id'),
                'indexes': [
                    models.Index(
                        fields=['usuario', 'usado', 'invalido', 'expira_en'],
                        name='core_codver_usr_estado_idx',
                    ),
                ],
            },
        ),
        migrations.RunPython(poblar_perfiles_existentes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='perfilpsicologo',
            name='email',
            field=models.EmailField(max_length=150, unique=True),
        ),
    ]
