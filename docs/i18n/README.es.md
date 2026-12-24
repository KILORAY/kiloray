<p align="center"><img src="../../desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <a href="../../README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <strong>Español</strong> ·
  <a href="README.pt-BR.md">Português (Brasil)</a>
</p>

<p align="center">Aloja teléfonos Android en tus propios servidores Linux. Desde macOS o Windows puedes gestionar varios servidores, ver las pantallas en directo y sincronizar los gestos táctiles.</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">Sitio web</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">Descargas</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">Mercado de plugins</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">Mercado de imágenes</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**[KILORAY 1.0.4](https://github.com/KILORAY/kiloray/releases/tag/v1.0.4)** · Android es la plataforma principal. El soporte para iOS es experimental.

Ahora puedes alternar entre las pestañas de Android y de iOS y seguir el progreso de la creación de dispositivos Android en el Centro de tareas. Para sincronizar los gestos en varios dispositivos Android, basta con abrir la pantalla del dispositivo principal.

**Consultas comerciales** · Contacta con [@KilorayQAQ](https://t.me/KilorayQAQ) en Telegram.

| ¿Qué quieres hacer? | Empieza aquí |
| --- | --- |
| Configurar tu primer dispositivo Android | [Inicio rápido](#inicio-rápido) · [Requisitos del host y opciones de instalación](../../deploy/linux/README.md) |
| Repetir las mismas acciones en varios dispositivos sin programar | [Ejecutar tu primer flujo de trabajo](#ejecutar-tu-primer-flujo-de-trabajo) · [Guía de la aplicación de escritorio](../../desktop/README.md) |
| Inicia sesión en la tienda y ejecuta un plugin en varios dispositivos | [Plugins alojados](#ejecutar-plugins-alojados-en-la-aplicación-de-escritorio) · [Cuenta de la tienda](https://o0o0o0o0o0o0.xyz/creator) |
| Crear dispositivos con las mismas aplicaciones, pantalla de inicio y configuración | [Importar una receta de imagen](#importar-una-receta-de-imagen) · [Personalizar una imagen](../../desktop/docs/images.md) · [Imágenes base de Android](../../resources/redroid-images.json) |
| Crear un plugin que puedas instalar y distribuir | [Ejemplo sin conexión](#desarrollar-e-instalar-un-plugin) · [SDK](../../plugin-sdk/README.md) · [Especificación de plugins](../../plugin-standard/README.md) |
| Compilar y depurar el proyecto | [Compilar desde el código fuente](#compilar-desde-el-código-fuente) · [Pruebas y publicación de versiones](#pruebas-y-publicación-de-versiones) |

## Plataformas compatibles

| Característica | Android | iOS (experimental) |
| --- | --- | --- |
| Host | Linux x86_64 o ARM64 con Docker y Binder. Algunas imágenes también requieren ashmem. | Linux ARM64 con soporte para LSE, kernel 5.13 o posterior, imagen de contenedor y firmware compatibles. |
| Dispositivos y vídeo | ReDroid, imágenes personalizadas, clonación, copias de seguridad, transmisión de pantalla y control remoto. | Contenedores iDroid, transmisión de pantalla, instantáneas de dispositivos apagados y clonación. Las instantáneas excluyen el contenido de la memoria RAM. La transmisión en H.264 requiere FFmpeg con libx264. |
| Automatización | Flujos de trabajo visuales, selector de elementos de la interfaz, JavaScript y plugins firmados. | Los scripts y plugins compatibles permiten pulsar en coordenadas concretas, deslizar el dedo, enviar determinadas pulsaciones de teclas del sistema y detectar cambios en pantalla. Los árboles de elementos de la interfaz y los flujos visuales no están disponibles. |

El instalador prepara Android 16 de forma predeterminada. En hosts x86_64 puedes probar la traducción de instrucciones para ejecutar aplicaciones ARM64 en Android 16. La compatibilidad depende de la aplicación y de la imagen. La traducción solo se aplica a las aplicaciones de Android. Para iOS, consulta primero los [requisitos del host](../../deploy/linux/README.md#ios-实验性容器). El modo experimental de almacenamiento compartido de iOS no admite instantáneas ni clonación.

## Inicio rápido

### 1. Prepara un host Linux y un equipo de escritorio

Recomendamos un host dedicado con Ubuntu 24.04. Necesitas acceso de root, systemd, Docker y los módulos del kernel correspondientes. Los contenedores de Android se ejecutan en modo privilegiado. El instalador puede instalar dependencias, cargar módulos y reiniciar Docker. Si el host ya ejecuta otros servicios, haz primero una copia de seguridad y programa un periodo de mantenimiento.

Obtén los archivos necesarios en [GitHub Release](https://github.com/KILORAY/kiloray/releases/latest).

| Archivo | Uso |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | Aplicación de escritorio para Mac con chip de Apple. La aplicación tiene una firma ad hoc y aún no ha pasado por el proceso de notarización de Apple. |
| `KILORAY-1.0.4-win-x64-setup.exe` | Instalador para Windows x64. El instalador no está firmado. Verifica el hash SHA-256 antes de abrirlo. |
| `kiloray-linux.run` | Instalador para Linux x86_64 y ARM64. Puedes instalarlo en línea o copiar el paquete al host para instalarlo manualmente. |
| `KILORAY-source.tar.gz` | Código fuente y SDK para desarrollo local. Consulta las [instrucciones de compilación para Windows](../../desktop/README.md#可选的-windows-构建). |

La aplicación de escritorio usa por defecto el idioma del sistema. En **Ajustes → Valores por defecto → Idioma de la aplicación** puedes elegir entre chino simplificado, chino tradicional, inglés, japonés, coreano, español y portugués de Brasil. El cambio se aplica también a las ventanas de dispositivos que estén abiertas. Cada dispositivo conserva su propio idioma.

### 2. Instala KILORAY en Linux

Ejecuta este comando en el servidor de destino. Descarga el script y el paquete desde GitHub Releases y verifica el SHA-256 de la versión antes de instalar. La primera vez, elige una dirección IPv4 de la red local accesible desde la aplicación de escritorio. Las actualizaciones conservan los emparejamientos.

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

Si usas root, omite `sudo`. Para comprobar el entorno sin instalar, añade `--check` al final. Para la instalación manual, descarga [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run) y [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run.sha256) desde GitHub.

<details>
<summary>Verificar e instalar el paquete manualmente</summary>

Coloca el instalador y el archivo de verificación en el mismo directorio y ejecuta allí este comando. Continúa solo si la verificación se completa correctamente.

```sh
sha256sum -c kiloray-linux.run.sha256
```

Si los valores coinciden, ejecuta el instalador. En la primera instalación, introduce una dirección del host accesible desde tu equipo. Para que la aplicación detecte el host automáticamente, usa la dirección IPv4 de la red local asignada a su interfaz de red. Deja el campo en blanco para permitir solo el acceso local.

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

Tras la instalación, ejecuta `sudo kiloray status` para comprobar el estado del servicio y la dirección HTTPS. Ejecuta `sudo kiloray pair` para ver el código de emparejamiento. **El código de emparejamiento completo que muestra `pair` concede acceso de administrador al host.** Evita que aparezca en capturas de pantalla, registros, solicitudes de asistencia o repositorios Git. Para instalaciones desatendidas, consulta las [opciones del instalador y el despliegue por SSH](../../deploy/linux/README.md#安装选项).

### 3. Empareja el host y comprueba el primer dispositivo

1. Abre **Hosts → Buscar** y pulsa **Vincular** junto al host que quieras usar (主机管理 → 扫描 → 配对). Para conectarte desde otra subred o mediante un nombre de dominio, elige **Añadir host → Vía Internet** (添加主机 → 公网配对). Pega el código de emparejamiento completo y comprueba que el host aparezca en línea.
2. Abre **Teléfonos → Nuevo** (云机管理 → 新建). Selecciona el host y una imagen de Android ya preparada, indica 1 en el campo de cantidad y espera a que se inicie el dispositivo.
3. Abre el dispositivo en una ventana independiente. Entra en los ajustes de Android, desplázate por la lista y vuelve a la pantalla de inicio. Cierra la ventana y ábrela de nuevo. Antes de añadir más dispositivos, comprueba que se reanude la transmisión y que la pantalla responda al tacto.

De forma predeterminada, la gestión y la transmisión de pantalla usan el puerto TCP 17443. El puerto UDP 7678 se usa exclusivamente para detectar hosts en la misma subred. No hace falta exponer a Internet los puertos de las API internas ni los de ADB. Consulta [Emparejamiento y red](../../deploy/linux/README.md#配对与网络).

## Ejecutar plugins alojados en la aplicación de escritorio

Compradores y desarrolladores usan la misma cuenta. El registro requiere un código de invitación vigente. Puedes explorar la tienda sin emparejar un host e instalar la aplicación y el host sin invitación.

1. Regístrate en el [Centro de desarrollo](https://o0o0o0o0o0o0.xyz/creator). En la aplicación de escritorio, abre **Plugins → Plugins alojados** y pulsa **Iniciar sesión en la tienda** en la esquina superior derecha.
2. Revisa el editor, la versión y los permisos. Para los plugins gratuitos, pulsa **Obtener gratis**. Para los demás, pulsa **Ver licencia** para ir al sitio web. Cuando obtengas la licencia, vuelve a la aplicación, pulsa **Actualizar tienda** y comprueba que aparezca **Con licencia**.
3. Si el plugin controla dispositivos, elige los que estén encendidos en un host emparejado y en línea y marca **Permitir una vez**. Si funciona sin dispositivos, selecciona el sistema operativo cuando se solicite. Configura los parámetros y pulsa **Ejecutar ahora**. No necesitas un código de ejecución. La aplicación procesa lotes de hasta cuatro dispositivos a la vez, según tu licencia.
4. Consulta el progreso, el tiempo transcurrido y el resultado de cada dispositivo. El servicio recibe los parámetros y los resultados de las acciones autorizadas en los dispositivos. No introduzcas contraseñas ni claves privadas. Al terminar, puedes cerrar la sesión de la tienda. Al salir de la aplicación también se borra la sesión local.

Puedes instalar y ejecutar los plugins sin conexión firmados en **Plugins → Plugins locales**.

## Importar una receta de imagen

Descarga `kiloray.json` desde la [guía de desarrollo](https://o0o0o0o0o0o0.xyz/developers). Selecciona el host de destino y abre el archivo en **Imágenes → Personalizar → Abrir receta**. Si la receta incluye archivos APK o fondos de pantalla, pulsa **Abrir kit** y selecciona la carpeta completa.

Si falta la imagen base requerida, pulsa **Descargar e importar**. La aplicación comprueba el hash, la versión de Android y la arquitectura. Si las arquitecturas no coinciden, cambia de host o de receta. Revisa la etiqueta de la nueva imagen y pulsa **Compilar e importar**.

## Ejecutar tu primer flujo de trabajo

Abre **Automatización → Flujo → Plantillas** (自动化 → 工作流 → 模板) y selecciona **Comprobar cámara** (相机启动检查). Revisa los pasos y crea una copia. Selecciona un dispositivo de prueba, abre la vista **En vivo** y haz una prueba. Para que el flujo responda a un cambio en pantalla, selecciona un elemento en la vista en directo y define qué acción se ejecutará si aparece y cuál si se agota el tiempo de espera. Prueba ambas ramas antes de seleccionar varios dispositivos.

Puedes seguir editando el archivo `.flow.json` exportado. El archivo excluye los dispositivos de destino, pero conserva los textos introducidos, los mensajes de registro y las condiciones. Revisa su contenido antes de compartirlo. La importación admite hasta 128 KiB, 64 nodos y 6 niveles de anidamiento.

**Para programar tu propia lógica**, abre **Automatización → Scripts** (自动化 → 脚本编辑) y selecciona un dispositivo Android de prueba. Este script lee el nivel de batería sin instalar aplicaciones.

```js
const level = await step("Read battery level", () => battery().level)
check(Number.isInteger(level), "Could not read a valid battery level")
return { level, low: level < (params.min ?? 30) }
```

Configura `{"min":30}` en un dispositivo y `{"min":90}` en otro. Si ambos tienen un 82 % de batería, el primero devuelve `low: false` y el segundo, `low: true`. Puedes consultar por separado el historial de pasos y el resultado de cada dispositivo. Escribe `openApp` para seleccionar una aplicación instalada por su nombre en chino. Consulta la guía de [scripts, parámetros por dispositivo y recuperación ante errores](../../desktop/docs/automation.md).

## Desarrollar e instalar un plugin

Ejecuta estos comandos desde la raíz del código fuente. Solo necesitas Node.js y Python 3 para probar el plugin de comprobación de batería en un dispositivo simulado. Usa la clave privada del directorio temporal exclusivamente para esta prueba.

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

El ejemplo sin conexión fija el nivel de batería en el 82 %. El campo `result` debe contener `{"level":82,"ok":false}`. Esto significa que el script se ejecutó correctamente y que el nivel de batería está por debajo del umbral.

Antes de ejecutar el plugin en un dispositivo real, pide a un administrador que [verifique al editor y lo marque como de confianza](../../docs/plugins.md#2-目标主机信任发布者) en el host de destino. En **Plugins → Plugins locales**, selecciona el host y pulsa **Instalar plugin** (安装插件). Elige el paquete firmado y pega la huella SHA-256 de la clave pública del editor, verificada a través de un canal de confianza. Pulsa **Verificar e instalar**. Revisa la versión, los dispositivos, los parámetros y los permisos de esta ejecución. La firma permite comprobar la integridad del paquete con la clave pública del editor. Prueba por separado el comportamiento del plugin. Nunca distribuyas la clave privada.

## Compilar desde el código fuente

Recomendamos usar Node.js 22, npm y Python 3.10 o posterior en un equipo de desarrollo con macOS o Linux. Extrae el archivo de código fuente y abre el directorio raíz del proyecto, donde está `package.json`.

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
npm --prefix desktop start
```

En macOS, ejecuta `npm --prefix desktop run package:mac` para generar `desktop/artifacts/KILORAY.app`. Para generar el instalador de Linux por separado en `desktop/artifacts/linux/`, ejecuta `python3 -B deploy/linux/package.py`. El cuadro de emparejamiento descarga el instalador de Linux desde GitHub Releases. Las compilaciones estándar usan los componentes nativos incluidos. Para volver a compilarlos necesitas las herramientas de desarrollo de Android correspondientes.

Puedes empezar por el [cliente de escritorio](../../desktop/), los [servicios del host](../../server/), las [herramientas](../../tools/) o las [pruebas](../../tests/). Conserva intactos los directorios `state/` y `outputs/`.

## Pruebas y publicación de versiones

Ejecuta las comprobaciones sin conexión desde la raíz del proyecto. Verifica por separado el arranque de los dispositivos, la vista previa de las cámaras, la codificación por GPU y la capacidad para ejecutar varios dispositivos simultáneamente en el hardware de destino.

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- Si has extraído el archivo de código fuente, ejecuta `python3 -B tools/export-source.py` para generar `artifacts/KILORAY-source.tar.gz` y su archivo SHA-256 a partir del [manifiesto del paquete](../../tools/source-files.txt).
- Si vas a publicar una versión desde una copia de trabajo de Git, revisa los cambios preparados y ejecuta `python3 -B tools/export-source.py --check-index`. La comprobación se detiene si hay discrepancias en la lista de archivos, las rutas del índice, el contenido o los permisos de ejecución. Revisa manualmente los cambios en la lista de archivos.

## Operación y resolución de problemas

| Síntoma | Qué comprobar primero |
| --- | --- |
| La búsqueda no encuentra el host | Comprueba la subred, el aislamiento de clientes Wi-Fi y el puerto UDP 7678. Si los equipos están en subredes distintas, empareja el host manualmente. |
| El host está en línea, pero la creación del dispositivo sigue en cola | Ejecuta `sudo kiloray status` y `sudo kiloray logs`. Revisa la memoria disponible, la arquitectura de la imagen, Binder y la cola de arranque. |
| Se ven capturas, pero la imagen permanece estática | Comprueba si la cuadrícula de dispositivos está en pausa o en modo de capturas. Abre la ventana del dispositivo para ver la tasa de fotogramas en directo. Consulta [Densidad de dispositivos y codificación](../../desktop/docs/density.md). |
| No aparece ningún host en Plugins locales | Confirma que el host esté emparejado, en línea y sea compatible con los plugins v1. Después comprueba si el host confía en el editor. |
| Un lote indica que hay una operación sin confirmar | Antes de reintentar, revisa el lote original y el estado del dispositivo para evitar repetir una acción que ya se haya aplicado. |
| Se ha divulgado un código de emparejamiento | Ejecuta `sudo kiloray rotate` y vuelve a emparejar los clientes de confianza. |

Antes de actualizar, haz una copia de seguridad de `/var/lib/kiloray`, `/etc/kiloray`, los volúmenes de Docker y las imágenes personalizadas. Conserva el instalador anterior y los directorios de versiones que los contenedores aún tengan montados. Puedes seleccionar una versión anterior de un plugin mediante su hash. Revisa y revierte por separado los cambios que el plugin ya haya realizado en cada dispositivo. Consulta [Actualización y recuperación del host](../../deploy/linux/README.md#运维与升级) y [Volver a una versión anterior de un plugin](../../docs/plugins.md#7-回退移除和撤销信任).

## Licencia y consultas comerciales

La [KILORAY Source License 1.0](../../LICENSE) (`LicenseRef-KILORAY-1.0`) rige el material original de KILORAY incluido en esta versión. La sección 3 prohíbe que Anthropic y sus modelos lean, escriban o modifiquen el material cubierto por la licencia. También prohíbe que cualquier persona permita que esos modelos procesen dicho material mediante Claude, Claude Code u otras herramientas. Al distribuir el material cubierto o partes sustanciales de este, conserva el aviso de derechos de autor y el texto íntegro de la licencia.

Los componentes de terceros y los materiales con licencias independientes conservan sus propias condiciones. Consulta [NOTICE](../../NOTICE) y [THIRD_PARTY.md](../../THIRD_PARTY.md).

Para despliegues empresariales, colaboraciones en el desarrollo de plugins o ayuda con la adaptación de imágenes, contacta con [@KilorayQAQ](https://t.me/KilorayQAQ) en Telegram.
