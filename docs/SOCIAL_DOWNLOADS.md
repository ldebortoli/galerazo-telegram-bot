# Descargas de redes sociales

Activa **Descargas de redes sociales** en `/config` en un chat privado o como administrador de un grupo o supergrupo. La opción empieza en **No** en cada chat, incluidos los chats existentes. En grupos, Telegram tiene que entregarle al bot los mensajes normales. Esto ocurre si el bot es administrador o si tiene desactivado el modo de privacidad para grupos.

Cuando el bot recibe un mensaje nuevo con enlaces, toma la primera publicación compatible y responde al mensaje en su mismo tema. Admite Reels y publicaciones de Instagram, videos y fotos de TikTok, Shorts y videos individuales de YouTube, Reels, videos y publicaciones de Facebook, y posts de `x.com` o `twitter.com`. Las cuentas privadas, el contenido con DRM y las publicaciones que requieren una sesión quedan fuera. Las redes pueden aplicar restricciones regionales o de acceso automatizado.

Incluye el texto que provee la publicación. Cuando hay archivos, el primer elemento lleva el pie. Un post que solo tiene texto, como un tuit sin archivos, recibe una respuesta de texto. Si el texto supera el límite, el bot conserva el inicio y agrega un aviso al final.

| Límite | Valor |
| --- | --- |
| Por video MP4 | 48 MB |
| Por foto | 8 MB |
| Por publicación | 20 archivos y 80 MB |
| Por álbum de Telegram | 2 a 10 fotos o videos |
| Texto al pie de un archivo o álbum | 1024 caracteres, incluido el aviso si se recorta |
| Respuesta que solo contiene texto | 4096 caracteres, incluido el aviso si se recorta |
| Tiempo de descarga | 75 segundos |
| Descargas simultáneas | Una por chat, dos para el bot |

Telegram representa los álbumes en el chat y controla la navegación al abrirlos. Si una publicación supera diez archivos, el bot divide la entrega manteniendo el orden. Los videos se buscan en MP4 progresivo y la resolución depende del formato disponible. Los enlaces a perfiles y listas de reproducción no se procesan.

Los errores aparecen como respuesta en el idioma del chat. Si Telegram interrumpe un envío, el bot avisa que no tiene confirmación y deja que el usuario compruebe qué llegó. El bot elimina los archivos temporales al finalizar. El descargador trabaja con HTTPS, destinos públicos permitidos y sin las credenciales de Telegram.

En Windows, YouTube requiere Node.js 22 o posterior accesible en `PATH`; Docker incluye Node.js y el lock instala EJS. El intercambio híbrido TLS `X25519MLKEM768` depende del OpenSSL del runtime y de que el servidor remoto lo negocie. Los chats y servidores de Telegram conservan sus propios protocolos de cifrado.

- [Telegram Bot API y álbumes](https://core.telegram.org/bots/api#sendmediagroup)
- [Modo de privacidad de Telegram](https://core.telegram.org/bots/features#privacy-mode)
- [Runtime de JavaScript para YouTube](https://github.com/yt-dlp/yt-dlp/wiki/EJS)
