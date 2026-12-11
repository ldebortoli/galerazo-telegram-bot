# Descargas de redes sociales

Activa **Descargas de redes sociales** en `/config` en un chat privado o como administrador de un grupo o supergrupo. La opción empieza en **No** en cada chat, incluidos los chats existentes. En grupos, Telegram tiene que entregarle al bot los mensajes normales. Esto ocurre si el bot es administrador o si tiene desactivado el modo de privacidad para grupos.

Al activar las descargas, puedes elegir Instagram, YouTube, TikTok, Facebook y X (Twitter). **Todas** activa las cinco. Al desmarcar **Todas**, las selecciones individuales se conservan. Desmarcar una red también desmarca **Todas**. Apagar las descargas conserva la selección para cuando las vuelvas a activar.

Cuando el bot recibe un mensaje nuevo con enlaces, toma la primera publicación compatible de una red habilitada y responde al mensaje en su mismo tema. Admite Reels y publicaciones de Instagram, videos y fotos de TikTok, Shorts y videos individuales de YouTube, Reels, videos y publicaciones de Facebook, y posts de `x.com` o `twitter.com`. Las cuentas privadas, el contenido con DRM y las publicaciones que requieren una sesión quedan fuera de las nuevas descargas. Las redes pueden aplicar restricciones regionales o de acceso automatizado.

Incluye el texto que provee la publicación. Cuando hay archivos, el primer elemento lleva el pie. Un post que solo tiene texto, como un tuit sin archivos, recibe una respuesta de texto. Si el texto supera el límite, el bot conserva el inicio y agrega un aviso al final.

| Límite | Valor |
| --- | --- |
| Por video MP4 | 50 MB |
| Por foto | 8 MB |
| Por publicación | 20 archivos y 80 MB |
| Por álbum de Telegram | 2 a 10 fotos o videos |
| Texto al pie de un archivo o álbum | 1024 caracteres, incluido el aviso si se recorta |
| Respuesta que solo contiene texto | 4096 caracteres, incluido el aviso si se recorta |
| Tiempo de descarga | 75 segundos |
| Trabajos sociales simultáneos | Uno para todo el bot |
| Cola de espera | Hasta veinte pedidos de cualquier chat |

Telegram representa los álbumes en el chat y controla la navegación al abrirlos. El bot mantiene el orden al dividir un álbum de más de diez archivos o una carga de más de 80 MB. Los videos se buscan en MP4 progresivo y la resolución depende del formato disponible. Los enlaces a perfiles y listas de reproducción no se procesan.

Los errores aparecen como respuesta en el idioma del chat. Si Telegram interrumpe un envío, el bot avisa que no tiene confirmación y deja que el usuario compruebe qué llegó. El bot elimina los archivos temporales al finalizar. El descargador trabaja con HTTPS, destinos públicos permitidos y sin las credenciales de Telegram.

Para enlaces repetidos, el bot guarda en SQLite el texto y los identificadores de archivos que devuelve Telegram, con vencimiento de siete días desde el último envío confirmado. Ignora las entradas vencidas y las borra después del siguiente envío completo. La configuración del chat también se aplica a las publicaciones que están en caché. Si Telegram rechaza un identificador antes de que llegue cualquier parte, el bot intenta obtener la publicación de nuevo.

En YouTube, los enlaces de `youtu.be`, `watch?v=` y `/shorts/` comparten caché cuando tienen el mismo ID de video. Las entradas vigentes guardadas con enlaces anteriores siguen disponibles. Si hay varias para el mismo video, se usa la confirmada más recientemente.

Los pedidos de todos los chats se procesan por orden de llegada. La espera en la cola no cuenta para el tiempo de descarga ni de envío y el bot puede atender otros comandos mientras trabaja. Si la cola está completa, el bot avisa. Al reiniciar se descartan los pedidos que seguían esperando.

## Archivos pesados

`compose.vps.yaml` habilita los archivos pesados mediante `SOCIAL_HEAVY_UPLOADS=1`. Las credenciales de la aplicación `TELEGRAM_API_ID` y `TELEGRAM_API_HASH` se leen del entorno privado. El chat sigue requiriendo activar las descargas desde `/config`. Una descarga que supera el presupuesto normal se intenta una vez más con archivos temporales en disco. El bot abre MTProto únicamente para subir los videos individuales de más de 50 MB. Luego envía la publicación mediante la Bot API con los identificadores de esos videos y los archivos normales. Las fotos se preparan como JPEG de hasta 8 MB y se adjuntan por la Bot API. El tamaño total del álbum puede requerir disco o más de un lote de carga.

| Límite de archivos pesados | Valor |
| --- | --- |
| Por video MP4 | 2.000 MB |
| Por foto de origen | 24 MB, reducida a JPEG apto para Telegram de hasta 8 MB |
| Por publicación | 20 archivos y 2.040 MB |
| Tiempo de descarga y de subida por MTProto | Hasta 20 minutos por etapa |
| Trabajos pesados simultáneos | 1 para el bot |

Los trabajos pesados usan `.social-media-spool` en el directorio de la base de datos. En el VPS, ese directorio está en el volumen de disco de Galerazo. La transferencia lee el video por bloques. El bot exige al menos 4.080 MB libres como margen y elimina los archivos cuando termina el intento. Al iniciar, elimina los directorios de trabajos propios que quedaron después de un cierre inesperado. El límite de RAM de 1 GiB del conjunto sigue vigente.

En Windows, YouTube requiere Node.js 22 o posterior accesible en `PATH`; Docker incluye Node.js y el lock instala EJS. El intercambio híbrido TLS `X25519MLKEM768` depende del OpenSSL del runtime y de que el servidor remoto lo negocie. Los chats y servidores de Telegram conservan sus propios protocolos de cifrado.

- [Telegram Bot API y álbumes](https://core.telegram.org/bots/api#sendmediagroup)
- [Modo de privacidad de Telegram](https://core.telegram.org/bots/features#privacy-mode)
- [Runtime de JavaScript para YouTube](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
