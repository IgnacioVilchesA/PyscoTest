# Seguridad, Operación y Validación Clínica — PsychoTest

Este documento reúne los procedimientos operativos recomendados para operar PsychoTest en producción con datos personales y clínicos.

---

## 1. Correo de recuperación de contraseña (SMTP)

En desarrollo (`DJANGO_DEBUG=True`), Django usa `console.EmailBackend` e imprime los correos en consola. En producción (`DJANGO_DEBUG=False`), el proyecto selecciona automáticamente `smtp.EmailBackend` y `manage.py check --deploy` emite la advertencia `core.W001` si falta `EMAIL_HOST` o si sigue activo un backend no real.

Variables obligatorias en producción:

```env
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.tu-proveedor.cl
EMAIL_PORT=587
EMAIL_HOST_USER=usuario_smtp
EMAIL_HOST_PASSWORD=clave_smtp
EMAIL_USE_TLS=True
EMAIL_USE_SSL=False
DEFAULT_FROM_EMAIL=no-reply@tudominio.cl
```

### Prueba de extremo a extremo

1. Desde `config/`, envía un correo de prueba:
   ```powershell
   ..\.venv\Scripts\python.exe manage.py sendtestemail tu-correo@dominio.cl
   ```
2. Abre `/password-reset/` en la app desplegada, solicita el enlace con una cuenta de psicólogo real, verifica que llegue a la bandeja de entrada (revisando SPF/DKIM/DMARC del dominio), cambia la contraseña y comprueba que:
   - la nueva contraseña permite iniciar sesión;
   - la contraseña anterior deja de funcionar;
   - reutilizar el enlace muestra *"El enlace no es válido o ya fue utilizado"*.

---

## 2. Caché compartida en producción (múltiples procesos / serverless)

`LocMemCache` solo sirve para desarrollo local. En Vercel o con múltiples workers, los contadores de bloqueo por fuerza bruta no se comparten ni sobreviven *cold starts*. `manage.py check --deploy` emite la advertencia `core.W002` si `LocMemCache` sigue activo con `DJANGO_DEBUG=False`.

### Opción A (recomendada): Redis

1. Instala el cliente Python de Redis en `requirements.txt` y `pyproject.toml`: `redis>=5,<6`.
2. Configura la variable de entorno en producción:
   ```env
   REDIS_URL=rediss://:password@host:6379/0
   DJANGO_CACHE_KEY_PREFIX=psychotest
   ```

### Opción B: Memcached

1. Instala `pymemcache`.
2. Configura:
   ```env
   DJANGO_CACHE_BACKEND=django.core.cache.backends.memcached.PyMemcacheCache
   DJANGO_CACHE_LOCATION=host:11211
   DJANGO_CACHE_KEY_PREFIX=psychotest
   ```

### Opción C (sin infraestructura adicional): `DatabaseCache`

1. Ejecuta una sola vez:
   ```powershell
   ..\.venv\Scripts\python.exe manage.py createcachetable
   ```
2. Configura:
   ```env
   DJANGO_CACHE_BACKEND=django.core.cache.backends.db.DatabaseCache
   DJANGO_CACHE_LOCATION=django_cache
   ```

> **Nota**: el contador de intentos fallidos en `core/security.py` usa `cache.add()` antes de `cache.incr()` para reducir condiciones de carrera entre instancias concurrentes.

---

## 3. Política de retención, eliminación y respaldos cifrados

### Política sugerida (validar con asesoría legal / clínica)

- Define `DATA_RETENTION_DAYS` según el marco normativo aplicable (por ejemplo, `365` días para procesos de selección laboral o el plazo exigido para fichas clínicas).
- **Simulación (sin modificar datos)**:
  ```powershell
  ..\.venv\Scripts\python.exe manage.py purgar_datos_vencidos --dias-retencion 365
  ```
- **Anonimización** (conserva evaluaciones para estadística, elimina nombre, RUT, fecha de nacimiento, correo, cargo y hash de código):
  ```powershell
  ..\.venv\Scripts\python.exe manage.py purgar_datos_vencidos --dias-retencion 365 --modo anonimizar --confirmar
  ```
- **Eliminación definitiva** (borra evaluaciones vencidas y postulantes sin actividad reciente):
  ```powershell
  ..\.venv\Scripts\python.exe manage.py purgar_datos_vencidos --dias-retencion 365 --modo eliminar --confirmar
  ```
- Agrega `--incluir-postulantes-sin-evaluaciones` si deseas depurar postulantes antiguos que nunca tuvieron evaluaciones asignadas.
- Los eventos se registran en el logger `core.security` solo con conteos (sin nombres, RUT ni códigos).

### Respaldos cifrados

Nunca guardes dumps en texto plano ni dentro del repositorio Git.

1. **Exportar base de datos** (TiDB / MySQL con `mysqldump`, o portable con Django `dumpdata`):
   ```bash
   python config/manage.py dumpdata --natural-foreign --natural-primary \
     -e contenttypes -e auth.Permission -e sessions \
     | gzip \
     | age -r <CLAVE_PUBLICA_AGE> > backup-psychotest-$(date +%F).json.gz.age
   ```
   *(Alternativa a `age`: `gpg --symmetric --cipher-algo AES256`.)*
2. **Almacenamiento**: sube el archivo cifrado a almacenamiento privado con versionado y política de expiración (S3 / R2 / GCS), separado de la base de datos.
3. **Custodia de claves**: guarda la clave privada en un gestor de secretos/bóveda separada de los respaldos.

### Procedimiento de restauración y simulacro

Realiza una prueba de restauración al menos cada trimestre en una base **aislada**:

1. Descifra el respaldo a un entorno seguro:
   ```bash
   age -d -i <CLAVE_PRIVADA_AGE> backup-psychotest-YYYY-MM-DD.json.gz.age \
     | gunzip > restore.json
   ```
2. Crea una base temporal vacía y aplica migraciones (`python config/manage.py migrate`).
3. Carga los datos (`python config/manage.py loaddata restore.json`).
4. Verifica conteos (`Postulante`, `Evaluacion`, `Respuesta`), aislamiento entre psicólogos y una evaluación completada.
5. Elimina `restore.json` de forma segura al terminar.

---

## 4. Control de acceso por rol y decisiones pendientes

Comportamiento verificado actualmente por pruebas automatizadas (`core.tests.SecurityTests` y `RoleAndRetentionTests`):

- **Anónimo**: bloqueado en todas las vistas de gestión y del portal de postulantes.
- **Postulante**: aislado por `PACIENTE_SESSION_KEY`; no puede acceder al panel de psicólogos ni a evaluaciones de otros postulantes; si el registro es eliminado por retención, la sesión se invalida.
- **Psicólogo**: solo accede a sus propios postulantes y evaluaciones (incluye bloqueo en búsqueda por RUT y en asignación vía `/enlaces/`).
- **Superusuario**: ve todos los postulantes y evaluaciones para administración.

**Decisión pendiente de rol sobre el catálogo `Instrumento`**: actualmente cualquier psicólogo autenticado puede editar pruebas, agregar preguntas o eliminar pruebas sin evaluaciones. Conviene definir si los instrumentos oficiales (`codigo` definido) deben quedar en solo lectura para psicólogos normales (editables solo por `staff`/superusuario) o si cada psicólogo tendrá sus propios instrumentos privados.

---

## 5. Auditoría técnica contra las fichas en `config/core/test psicologo/`

> **Importante**: las pruebas automatizadas verifican que el código implementa exactamente las reglas programadas, pero **no certifican la validez clínica ni normativa de los baremos**. Cada discrepancia siguiente debe ser revisada y firmada por el/la psicólogo/a responsable antes de emitir dictámenes reales.

| Instrumento | Hallazgo al contrastar `scoring.py` con la ficha técnica | Estado en código | Acción requerida del profesional |
| --- | --- | --- | --- |
| **BIS-11** (`Escala de Impulsividad de Barratt BIS-11- Ficha Tcnica.pdf`) | 1) La ficha **no** indica la clave de ítems inversos aunque varios ítems (ej. 1, 5, 6, 7, 8, 10, 11, 13, 17, 19, 22, 30) están redactados en sentido de autocontrol/planificación.<br>2) El texto dice *"igual o mayor a 75"*, pero la tabla muestra `> 75` y `30 - 74`.<br>3) La ficha indica puntos de corte para 3 subdimensiones (cognitiva ≥ 20, motora ≥ 25, no planeada ≥ 30) sin detallar qué ítems componen cada una. | Suma directa de los 30 ítems con corte `>= 75` y nota de advertencia. | Confirmar clave oficial de ítems inversos (ej. Patton et al., 1995 / validación local), asignación de subdimensiones y tratamiento exacto del puntaje `75`. |
| **IDARE** (`Inventario de Ansiedad Rasgo-Estado IDARE - Ficha Tcnica.pdf`) | 1) **Error tipográfico en la ficha PDF** (Ansiedad-Rasgo): en `A` falta el ítem `32` (*"Me falta confianza en mí mismo"*) y en `B` aparece `35` (*"Me siento melancólico"*) en vez de `36` (*"Estoy satisfecho"*).<br>2) La ficha dice *"va de 0 a 4"*, pero el cuestionario tiene 4 opciones (escala estándar **1 a 4**).<br>3) La tabla solapa el valor `30` entre `30 - 44 Medio` y `≤ 30 Bajo`.<br>4) En `Evaluacion.puntaje_total` hoy se almacena solo Ansiedad-Estado. | Usa la clave corregida (A incluye `32` y `35`, B incluye `36`), valores `1..4`, y clasifica `30` como `Medio`. | Confirmar por escrito la corrección del ítem `32`/`35`/`36`, la escala `1..4`, el corte exacto en `30` y si `puntaje_total` debe quedar vacío (`None`). |
| **PID-5-BF** (`Inventario de Personalidad del DSM-5 Versin Breve (PID-5-BF)- Ficha Tcnica.pdf`) | 1) Los 5 dominios y la regla de validez (`>= 7` faltantes totales o `>= 2` en un dominio) coinciden con la ficha.<br>2) La ficha describe una métrica de `0 a 3` (`75/25 = 3.0`), pero la tabla de baremos incluye una fila `Promedio 4` inalcanzable.<br>3) Python `round()` aplica redondeo *half-to-even* (ej. `round(2.5) == 2`) en lugar de *half-up*. | Coincide con dominios y regla de validez; usa `round()` estándar de Python. | Confirmar regla de redondeo clínico (*half-up* vs *half-to-even*), vigencia del dictamen ocupacional (*Apto con reservas / No apto\**) y alcance del nivel `Promedio 4`. |
| **KOSTICK** (`cuadernillo KOSTICK.doc`) | El archivo no incluye plantilla de corrección ni baremos. | Solo registra conteo informativo de opciones `(A)` y `(B)`. | Entregar plantilla/clave oficial de los 20 factores o mantener explícitamente el uso descriptivo sin puntaje automático. |

### Registro de aprobación clínica

| Instrumento | Revisado por (Nombre / Registro) | Fecha | Observaciones / Firma |
| --- | --- | --- | --- |
| BIS-11 | _Pendiente_ | — | — |
| IDARE | _Pendiente_ | — | — |
| PID-5-BF | _Pendiente_ | — | — |
| KOSTICK | _Pendiente_ | — | — |
