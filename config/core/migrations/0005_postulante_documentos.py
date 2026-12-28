import hashlib
import unicodedata

from django.db import migrations, models


def poblar_identificadores(apps, schema_editor):
    Postulante = apps.get_model('core', 'Postulante')
    for postulante in Postulante.objects.all().iterator():
        numero = ' '.join(unicodedata.normalize('NFKC', postulante.rut or '').strip().upper().split())
        pais = ' '.join(
            unicodedata.normalize('NFKC', postulante.pais_documento or '').split()
        ).casefold()
        partes = ('rut_chileno', pais, numero.casefold())
        postulante.identificador_hash = hashlib.sha256(
            '\0'.join(partes).encode('utf-8')
        ).hexdigest()
        postulante.save(update_fields=['identificador_hash'])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0004_perfilpsicologo_verificacion_correo'),
    ]

    operations = [
        migrations.AddField(
            model_name='postulante',
            name='tipo_documento',
            field=models.CharField(
                choices=[
                    ('rut_chileno', 'RUT chileno'),
                    ('cedula_extranjera', 'Cédula de identidad extranjera'),
                    ('pasaporte', 'Pasaporte'),
                    ('otro', 'Otro documento'),
                ],
                default='rut_chileno',
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name='postulante',
            name='pais_documento',
            field=models.CharField(default='Chile', max_length=80),
        ),
        migrations.AlterField(
            model_name='postulante',
            name='rut',
            field=models.CharField(max_length=100),
        ),
        migrations.AddField(
            model_name='postulante',
            name='identificador_hash',
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=64,
                null=True,
                unique=True,
            ),
        ),
        migrations.RunPython(poblar_identificadores, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='postulante',
            name='identificador_hash',
            field=models.CharField(editable=False, max_length=64, unique=True),
        ),
    ]
