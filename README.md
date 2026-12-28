# PsychoTest

## Base de datos

En desarrollo, el proyecto usa SQLite en `config/db.sqlite3` mientras no haya un `DB_HOST` configurado. Para conectarlo a TiDB Cloud localmente:

1. Copia `.env.example` a `.env` en la raíz del proyecto.
2. En `.env`, descomenta `DB_NAME`, `DB_USER`, `DB_PASSWORD` y `DB_HOST` y reemplaza los ejemplos por los datos de conexión de TiDB Cloud. `DB_PORT` normalmente es `4000`.
3. Para desarrollo local, cambia en `.env` `DJANGO_DEBUG=True`, `DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1` y deja `DJANGO_CSRF_TRUSTED_ORIGINS` vacío. La configuración requiere credenciales completas cuando `DB_ENGINE=django_tidb` o se establece `DB_HOST`; si falta alguna, Django indicará qué variable debes completar.

El proyecto carga `.env` automáticamente en desarrollo. No compartas ni subas ese archivo; ya está excluido por `.gitignore`. En Vercel, configura esas variables desde **Project Settings → Environment Variables** en lugar de subir `.env`.

Para comprobar la conexión y preparar la base, desde `config` ejecuta:

```powershell
..\.venv\Scripts\python.exe manage.py shell -c "from django.db import connection; connection.ensure_connection(); print('Conexión a la base de datos OK')"
..\.venv\Scripts\python.exe manage.py migrate
..\.venv\Scripts\python.exe manage.py runserver
```

No guardes contraseñas ni claves en el código fuente.

Psicólogos, postulantes, asignaciones, respuestas y resultados se almacenan en la base de datos configurada por Django. Los resultados incluyen el puntaje y el resumen calculado al completar una evaluación.
Los postulantes pueden identificarse con RUT chileno (con dígito verificador validado) o con documento extranjero, especificando tipo y país emisor. El nombre completo exige nombre(s) y ambos apellidos.

## Seguridad

El proyecto incluye medidas de endurecimiento listas para desarrollo y producción (ver [.env.example](.env.example)):

- **Configuración segura en producción (`DJANGO_DEBUG=False`)**: exige `DJANGO_SECRET_KEY` fuerte (>= 32 caracteres), activa HTTPS obligatorio, HSTS (1 año), cookies `Secure`/`HttpOnly`/`SameSite=Lax` y `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` por variables de entorno.
- **Control de acceso y aislamiento (anti-IDOR)**: todas las vistas de gestión (incluida la edición de preguntas) exigen autenticación y cada psicólogo solo accede a sus propios postulantes y evaluaciones (superusuarios ven todo).
- **Enlaces de evaluación**: cada enlace con token UUID permite responder solo la evaluación asignada, sin cuenta ni ingreso para el postulante. El enlace funciona como credencial privada: compártelo únicamente con la persona evaluada; los resultados permanecen en el panel del psicólogo.
- **Protección contra fuerza bruta en servidor**: bloqueo temporal por IP y usuario/RUT en caché de servidor para login de psicólogos, acceso de postulantes y registro.
- **CSRF y sesiones**: cierre de sesión solo por `POST` con token CSRF, rotación de clave de sesión (`cycle_key`) al autenticar postulantes, expiración al cerrar navegador y expiración de 2 horas.
- **Validación y redirecciones**: validación de dígito verificador de RUT chileno (módulo 11), protección contra *Open Redirect* en el parámetro `next`, código opcional de invitación (`DJANGO_REGISTRATION_CODE`) y mitigación de *double-submit* con `select_for_update`.
- **Cabeceras HTTP**: `Content-Security-Policy` con *nonce*, `Permissions-Policy`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin` y `Cache-Control: no-store` en vistas con datos clínicos.
- **Auditoría**: eventos de seguridad registrados en el logger `core.security` (sin almacenar contraseñas ni códigos en texto plano).
- **Nota para despliegue multi-proceso**: en producción con múltiples workers, reemplaza `LocMemCache` por Redis (`REDIS_URL`), Memcached o `DatabaseCache` (`DJANGO_CACHE_BACKEND`) para compartir los contadores de bloqueo entre procesos.
- **Operación, retención, respaldos y validación clínica**: consulta [docs/seguridad_y_operacion.md](docs/seguridad_y_operacion.md) para la configuración de correo SMTP, caché compartida, comando `purgar_datos_vencidos`, respaldos cifrados y la matriz de auditoría contra las fichas técnicas (`BIS-11`, `IDARE`, `PID-5-BF`, `KOSTICK`).

## Despliegue en Vercel

El proyecto ya está preparado para Vercel con [vercel.json](vercel.json), [api/index.py](api/index.py), `WhiteNoise` para archivos estáticos y `PyMySQL` como driver compatible con TiDB Cloud (sin dependencias C). La recolección de estáticos se ejecuta desde el hook de `pyproject.toml`, después de instalar las dependencias.

> **Importante**: Vercel no persiste archivos locales (`db.sqlite3`). Necesitas una base de datos externa como **TiDB Cloud**.

### 1. Sube el proyecto a GitHub

Desde la raíz del proyecto (`PsicoTest`):

```powershell
git init
git add .
git commit -m "Preparar PsychoTest para Vercel"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/TU_REPOSITORIO.git
git push -u origin main
```

(El archivo `.gitignore` ya evita subir `.env`, `db.sqlite3`, entornos virtuales, `staticfiles/` y `.ogg`.)

### 2. Importa el repositorio en Vercel

1. Entra a Vercel -> **Add New -> Project** y selecciona tu repositorio.
2. Deja **Root Directory** vacío (raíz del repo, donde está `vercel.json`).
3. En **Environment Variables**, agrega:
   - `DJANGO_DEBUG` = `False`
   - `DJANGO_SECRET_KEY` = clave aleatoria segura (ej. `python -c "import secrets; print(secrets.token_urlsafe(50))"`)
   - `DB_ENGINE` = `django_tidb`
   - `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` (`4000`) de tu clúster TiDB Cloud
   - *(Opcional)* `DJANGO_ALLOWED_HOSTS` y `DJANGO_CSRF_TRUSTED_ORIGINS` si usas dominio propio (los dominios `*.vercel.app` del despliegue se añaden automáticamente)
   - *(Opcional)* `DJANGO_REGISTRATION_CODE` para restringir el registro de nuevos psicólogos
   - *(Opcional)* `DJANGO_ADMIN_URL` para cambiar la ruta de `/admin/`
4. Haz clic en **Deploy**.

### 3. Inicializa la base de datos TiDB Cloud (una sola vez)

Con las variables `DB_*` configuradas en tu terminal local, ejecuta desde `config`:

```powershell
..\.venv\Scripts\python.exe manage.py migrate
..\.venv\Scripts\python.exe manage.py cargar_instrumentos
..\.venv\Scripts\python.exe manage.py createsuperuser
```

Si Vercel te asigna un dominio distinto o usas dominio propio, agrégalo a `DJANGO_ALLOWED_HOSTS` y `DJANGO_CSRF_TRUSTED_ORIGINS` y vuelve a desplegar.
