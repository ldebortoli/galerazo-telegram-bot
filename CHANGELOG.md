# Changelog

## [0.88] - 2027-01-02

- Ahora podés activar y desactivar los avisos de juegos gratis en tu chat privado con el bot desde `/juegosgratis` o `/config`. Tus filtros de Steam, Epic Games Store y GOG se guardan por separado de los grupos. Solo recibís ofertas que empiecen después de activar los avisos. Los permisos de los grupos se mantienen.

## [0.87] - 2027-01-02

- Se retiró YouTube de las descargas de redes sociales. El bot conserva la selección de Instagram, TikTok, Facebook y X de cada chat. Si compartís varios enlaces, usa el primero compatible que esté habilitado.

## [0.86.3] - 2027-01-01

- Correcciones y mejoras. El actualizador de dependencias y los comandos del VPS usan el Python del proyecto y verifican la versión exacta también en los directorios temporales de Git. Actualizadas las dependencias del bot.

## [0.86.2] - 2026-12-25

- Correcciones y mejoras. El Hisopo Dengue recupera su nombre en la colección, la tienda, los regalos y los comprobantes. Conservás todas tus unidades.

## [0.86.1] - 2026-12-20

- Correcciones y mejoras. Cambiar los permisos del bot o convertir el grupo en supergrupo conserva el acceso de quien lo agregó. Si el bot sale, al volver a entrar el acceso pasa a quien lo agregó en esa ocasión.

## [0.86] - 2026-12-20

- En `/juegosgratis`, cada grupo puede elegir las tiendas, el porcentaje mínimo de reseñas positivas de Steam, la cantidad mínima de reseñas y si acepta juegos con datos faltantes. Los ajustes de precio y texto se conservan.
- La opción de 70 % y 100 reseñas se aplica con un botón o escribiendo `/juegosgratis 70% 100`. Se pueden cambiar ambos valores sin activar los avisos.
- El bot comparte las consultas a Steam y completa precios faltantes de Epic con GamerPower cuando identifica la misma promoción.

## [0.85] - 2026-12-20

- Los administradores pueden activar los avisos de juegos gratis desde `/config` o `/juegosgratis`. Cada grupo empieza con los avisos apagados y puede incluir o excluir frases y elegir un precio habitual mínimo en dólares.
- El bot consulta una vez por hora las promociones de Steam, Epic Games Store y GOG en FreeSteamGames.now y reúne los juegos nuevos de cada grupo con sus enlaces y vencimientos.

## [0.84.4] - 2026-12-13

- Separar los registros y las copias de Galerazo Bot de los avisos de Bot Control Center en los temas de Telegram del equipo.

## [0.84.3] - 2026-12-11

- Compartir la caché entre enlaces normales, cortos y Shorts de YouTube con el mismo ID, conservando las entradas anteriores.

## [0.84.2] - 2026-12-11

- Admitir videos de hasta 2.000 MB en el envío pesado por MTProto, con temporales en disco y hasta 20 minutos por etapa de transferencia.

## [0.84.1] - 2026-12-11

- Procesar las descargas y envíos sociales de todos los chats en una cola compartida, de a uno y sin bloquear otros comandos.

## [0.84] - 2026-12-11

- Elegir en `/config` qué redes sociales pueden generar respuestas automáticas en cada chat.
- Reenviar publicaciones repetidas con el texto y los identificadores de Telegram guardados hasta siete días desde el último envío confirmado.

## [0.83.1] - 2026-12-09

- El bot reserva MTProto para subir cada video que supera los 50 MB de la Bot API. Entrega el álbum mediante la Bot API, conserva el orden y divide los lotes de archivos normales para limitar cada carga.

## [0.83] - 2026-12-09

- El modo opcional de archivos pesados usa disco y MTProto para enviar videos de hasta 200 MB y publicaciones de hasta 240 MB. Usa la misma cuenta del bot y elimina los archivos temporales al terminar.

## [0.82] - 2026-12-09

- `/config` permite activar las descargas de redes sociales por chat. El bot responde a publicaciones públicas compatibles de Instagram, TikTok, YouTube, Facebook y X (Twitter) con el texto original, fotos, videos o álbumes. Si recorta el texto o una red falla, lo indica en el idioma del chat.
- Correcciones y mejoras: actualiza Python y las dependencias, y reutiliza los botones Sí y No entre las opciones de configuración.

## [0.81] - 2026-10-28

- La Mini App permite regalar un cosmético de la colección propia mediante alias o user ID, con confirmación y sin comprar otra unidad. La tienda conserva la compra para regalo.
- Correcciones y mejoras: los regalos actualizan las colecciones de ambas personas y los reintentos no duplican la entrega.
- Los regalos de la colección rechazan bots y cuentas cuyo tipo todavía no se pudo verificar, sin descontar unidades.

## [0.80.3] - 2026-10-26

- Correcciones y mejoras: actualiza el contenedor independiente de Cloudflare Tunnel a cloudflared 2026.10.3, como indica el aviso para Docker, y permite 35 segundos para completar su apagado gradual. Conserva la verificación TLS, el origen privado y los límites de recursos.
- El mantenimiento del túnel usa una réplica temporal antes de reemplazar el conector. La imagen del bot, la base de datos y el frontend se conservan; esta entrada no autoriza publicar una nueva imagen del bot ni enviar anuncios.
- Conserva Python 3.14.9 al integrar las dependencias actualizadas automáticamente y evita que un intérprete más antiguo del runner rebaje el pin en futuras actualizaciones.

## [0.80.2] - 2026-10-22

- Correcciones y mejoras: actualiza Python a 3.14.9, certifi a 2026.10.19 y pip a 26.2.2 con su bundle certifi 2026.10.19 para incorporar las correcciones de confianza de certificados eMudhra/emSign. La imagen renueva las CA del sistema mediante el paquete oficial de la distribución.
- Incluye la limpieza 0.80.1 en el despliegue del VPS. Se omite el anuncio de esta entrega por pedido explícito del usuario; no cambia comandos, catálogos, credenciales ni controles TLS.

## [0.80.1] - 2026-10-21

- Correcciones y mejoras: retira el reporte de Google Cloud Billing y las herramientas, dependencias y guías de la infraestructura reemplazada. Conserva el control del VPS, el túnel Cloudflare y el soporte de configuración de Google Sheets; el puente de frontend exige el transporte SSH vigente.
- Actualiza las rutas y pruebas de operación, y elimina las referencias a otras apps del README. Esta limpieza de fuentes no modifica recursos externos, credenciales, permisos ni despliegues.

## [0.80] - 2026-10-20

- Evalúa los 250 idiomas de Linterna/Gemidos y habilita 27 catálogos completos nuevos para el bot: 139 en total. Cada candidato queda registrado por separado para bot y Mini App, con campos y causas precisas de exclusión.
- Correcciones y mejoras: repara textos, variables, reglas, artículos y pagos; corrige nombres de compra turcos y mantiene NKo en su escritura; conserva selección, códigos, dirección de escritura y nombres de idiomas. Las opciones incompletas siguen fuera del selector, sin relleno español/inglés. La Mini App hermana amplía su inventario a 192 opciones.

## [0.79] - 2026-10-20

- Correcciones y mejoras: completa textos de ayuda, donaciones, pagos, roles y regalos en los 112 idiomas habilitados; corrige fragmentos sin traducir y nombres de idiomas. Los menús por chat siguen el idioma elegido.
- La Mini App recibe metadatos para traducir nombres generados de usuarios y grupos sin modificar nombres reales ni revelar identidades anónimas. Los cuatro idiomas con facturas legadas en español pasan a su catálogo propio.

## [0.78] - 2026-10-20

- Correcciones y mejoras: reduce el límite agregado de Galerazobot y el túnel de la Mini App a 1 GiB, con 768 MiB para el bot, 128 MiB para el túnel y margen para la comprobación previa del deploy. Mantiene swap deshabilitado y los límites persistentes para futuras actualizaciones.

## [0.77] - 2026-10-20

- Migra el despliegue a VPS con transferencia de imágenes por SSH, validación de salud, respaldo previo y recuperación de la imagen y SQLite ante un arranque fallido. El límite agregado de Galerazo es de 2 GiB, incluido el túnel de la Mini App.
- Agrega backups diarios consistentes de SQLite y entrega de archivos grandes a Codex - Logs mediante Codex Bot, con recibos persistentes, descarga de comprobación, SHA-256 e integridad de la copia restaurada.
- Correcciones y mejoras: el flujo habitual de Bot Control Center comprueba el backend del VPS y mantiene las verificaciones de compatibilidad del frontend; los adaptadores históricos de publicación GCP quedan inactivos para esta producción.

## [0.76] - 2026-10-17

- Agrega 94 catálogos locales completos de mensajes, ayuda, juegos, errores y pagos (112 opciones en total); 64 variantes incompletas se excluyen con un recibo preciso, sin catálogos de relleno ni traducción remota de usuarios.
- Selector bilingüe de idiomas paginado, con 12 opciones por página, flechas localizadas e indicador de página. Navegar conserva la selección; los callbacks obsoletos, índices inválidos y opciones ajenas a la página no modifican preferencias.
- Correcciones y mejoras: dirección de lectura, aviso de traducción automática y nombres de cosméticos localizados. Facturas, confirmaciones y reembolsos usan catálogos locales y una preferencia de pago independiente, conservando SKU, cantidades, permisos y firmas.
- Las notificaciones de reembolso sin remitente visible usan el contexto del chat para elegir el idioma y confirmar la operación.

## [0.75] - 2026-10-15

- Correcciones y mejoras: retención automática del registro Docker con protección de producción, rollback y contenedores existentes. Cada deploy protege primero la imagen candidata y, al confirmarse saludable, actualiza las referencias conservadas; las versiones obsoletas se eliminan mediante la política diaria de Google después de 24 horas.
- Reintentar el deploy de la misma imagen conserva la verdadera versión anterior para rollback. Una lectura incompleta o un cambio concurrente bloquea la actualización; una verificación final fallida pausa las eliminaciones.
- El contexto Docker excluye también el bytecode y las cachés de Python de carpetas anidadas para evitar empaquetar archivos generados en otra plataforma.

## [0.74] - 2026-10-15

- Correcciones y mejoras: Hisopo Mosquito usa mayúscula también en la Mini App. Al responder con /coleccionhisopos se muestra la colección del autor válido; las publicaciones sin usuario propio muestran la del solicitante.
- La colección de Galerazo Bot muestra todos los Hisopos y cosméticos con 9223372036854775807 unidades de cada uno en cualquier grupo. El álbum compartido conserva las cantidades y totales exactos, sin alterar inventarios, pagos ni puntajes.

## [0.73] - 2026-10-07

- El Jefe Final aparece siempre visible y nunca dentro de un Misterioso. Su vencimiento automático se programa al aparecer; el control de recuperación se detiene cuando no quedan Jefes ni resultados pendientes. Los demás Hisopos conservan sus reglas de vencimiento.
- El Jefe Final muestra una imagen victoriosa cuando el grupo pierde, incluso si el tiempo vence antes de la primera ayuda. La imagen derrotada se reserva para las victorias del grupo.
- Correcciones y mejoras: las seis imágenes del Jefe Final se configuran con sus `file_id` de Telegram y se reutilizan en cada aparición y fase, sin subir archivos de nuevo. El Jefe solo puede aparecer cuando están configuradas todas sus imágenes.

## [0.72] - 2026-10-07

- Nuevo Hisopo Jefe Final: cuatro fases cooperativas, imágenes propias, plazos de 60/30/30/10 minutos, acertijo final y colección compartida al ganar. Los premios se calculan por participación y se acreditan juntos únicamente tras completar las cuatro fases; las derrotas aplican las penalizaciones o premios consuelo de cada fase.
- El mensaje del Jefe se conserva al ganar, perder o vencer. Un mensaje posterior explica el resultado y el reparto; al perder en la fase final también revela la solución del acertijo. El avance y la acreditación sobreviven a reinicios y rechazan callbacks duplicados.
- Correcciones y mejoras: Gigante sube al 1 % y Plateado baja al 13,25 %; Jefe Final tiene 0,01 % y Común baja al 29,64 %. Reglas y colección actualizadas en los 18 idiomas.

## [0.71] - 2026-10-07

- Correcciones y mejoras para la integración de los álbumes compartidos con la web.

## [0.70] - 2026-10-02

- Correcciones y mejoras: el Hisopo gigante dura una hora desde su aparición, también si está oculto dentro de un Misterioso. Revelarlo no reinicia el plazo.

## [0.69] - 2026-10-02

- Correcciones y mejoras: el Hisopo gigante calcula su meta con las cuentas humanas no eliminadas del grupo, entre 1 y 15 participantes. Los bots y las cuentas eliminadas no cuentan. Si no puede confirmar la meta, no aparece con una cantidad incierta.

## [0.68] - 2026-09-21

- Correcciones y mejoras: el bot recupera automáticamente la recepción de mensajes tras un conflicto temporal con Telegram, sin reiniciarse por el primer intento fallido.

## [0.67] - 2026-09-21

- Correcciones y mejoras: se reparó la configuración del contenedor de producción tras retirar la integración con Google Sheets.

## [0.66] - 2026-09-21

- Correcciones y mejoras: los triggers multimedia se agregan sin analisis automatico de contenido ni requisitos de una clave de moderacion.

## [0.65] - 2026-09-07

- Los nuevos botones de álbum de `/coleccionhisopos` en grupos permiten visitar la colección de la persona que aparece en la respuesta. Comparten sus cosméticos globales y solo los Hisopos del grupo del enlace, con cantidades actuales, también al reenviarlo. La vista indica el titular e incluye «Ver mi álbum».
- Correcciones y mejoras: el visitante no recibe otros grupos, totales naturales globales ni datos de membresía o aportes del titular. Los enlaces personales anteriores conservan su acceso restringido y los pagos y ajustes siguen vinculados a la cuenta autenticada.

## [0.64] - 2026-09-07

- `/coleccionhisopos` también funciona en privado: muestra únicamente los cosméticos globales del solicitante y abre la Mini App. En grupos conserva la colección del chat y los cosméticos. Los menús de comandos privados incluyen este acceso.
- El Club del Hisopo entrega un Estelar permanente al completar cada 90 días consecutivos pagos. El primero llega al terminar tres períodos de 30 días, nunca al pagar la tercera cuota por adelantado. Una interrupción reinicia el progreso incompleto; cancelar conserva el tiempo ya pagado y los premios ganados. El precio sigue en 100 Stars cada 30 días, sin puntos ni ventajas.
- Correcciones y mejoras: acreditación automática y persistente, recuperación tras reinicios, protección ante pagos repetidos o superpuestos y ajustes por reembolsos sin afectar regalos ni recompensas de otras compras. La Mini App y los términos explican la nueva regla.

## [0.63] - 2026-09-07

- `/coleccionhisopos` muestra primero los coleccionables del chat y luego el inventario cosmetico global del usuario, con sus cantidades, incluidos los tipos todavia no adquiridos. Conserva el acceso a la Mini App y la consulta respondiendo a otra persona.
- Correcciones y mejoras: el corte de la Mini App sube a 950 MB por mes calendario, con avisos a 700 y 850 MB. El monitor permite incorporar una base mensual auditada sin arrastrar meses anteriores ni perder el trafico posterior a la medicion; los avisos explicitan el mes y el horario de reinicio. El bot de Telegram continua funcionando al pausar la Mini App.

## [0.62] - 2026-09-07

- Supervisor de transferencia preparado para la Mini App: avisos a 700 y 850 MB y pausa del tunel a 925 MB por mes, manteniendo el bot de Telegram en funcionamiento. Conserva el consumo entre reinicios y bloquea la Mini App cuando no hay historial fiable. Su activacion acompana la configuracion y el release de la Mini App.

## [0.61] - 2026-09-07

- Correcciones y mejoras: las facturas y confirmaciones muestran Hisopo mosquito, en sintonia con la tienda.

## [0.60] - 2026-09-07

- Preparacion de la Mini App en galerazo.com para consultar albumes, tienda y apoyo desde Telegram. Su activacion se realiza al completar la configuracion.
- Correcciones y mejoras: el selector permite cambiar entre albumes propios despues de abrir un enlace de grupo; las facturas y confirmaciones del especial 67 usan su nombre publico.

## [0.59] - 2026-09-01

- Correcciones y mejoras: los envios y ediciones ahora reintentan automaticamente los timeouts transitorios de Telegram, y los reportes de error incluyen el nombre del grupo o chat cuando la update lo permite.

## [0.58] - 2026-09-01

- Correcciones y mejoras: cuando se acumulan varias versiones, el anuncio agrupa las novedades por tema en un resumen breve y evita repetir cada cambio individual.
- Los releases programados validan el resumen desde su worktree aislado y, si fallan, informan en el canal de logs una causa útil, acotada y sin credenciales.

## [0.57] - 2026-09-01

- Si el anuncio automático de novedades no puede completarse, el motivo queda informado en el canal de logs y la versión permanece pendiente para un reintento seguro.

## [0.56] - 2026-09-01

- Correcciones y mejoras del release: la configuración opcional vacía vuelve a usar valores seguros y cada imagen se valida de forma aislada antes de reemplazar el contenedor activo.
- Bot Control Center puede avisar en el canal de logs cuándo comienza y cómo termina un release programado.

## [0.55] - 2026-08-31

- `/debug` ahora está disponible para cualquier usuario y aparece entre los comandos generales; devuelve únicamente el update que Telegram entregó para ese mensaje.

## [0.54] - 2026-08-28

- Nuevo Hisopo Usado: aparece camuflado, revela su arte con cera al capturarlo, resta 2 puntos y ocupa un 5 % tomado íntegramente del Hisopo Común. También se incorpora a la colección, las reglas y la Mini App.

## [0.53] - 2026-08-28

- Correcciones y mejoras del registro de errores: el canal muestra solo la excepción y recibe el traceback junto con la update completa en un TXT adjunto; los callbacks que Telegram ya considera vencidos se descartan silenciosamente.

## [0.52] - 2026-08-28

- Se suman seis Hisopos especiales a la tienda y al álbum unificado: Mini, Pico, Pala, Gota, Rosáceo y Alfiler. Pueden comprarse repetidamente o regalarse mediante una compra como los demás coleccionables.

## [0.49] - 2026-08-28

- `/donar` presenta una invitación más breve para aportar con Telegram Stars, sumarse al Club del Hisopo o donar la jubilación de la abuela; se retiran las aclaraciones adicionales y el acceso externo queda identificado simplemente como `Cafecito`.

## [0.48] - 2026-08-28

- Cada donación, compra, regalo o cuota del Club confirmada mediante Telegram Stars ahora genera un aviso en el canal de logging con la persona, el concepto, el destinatario cuando corresponde y el importe. Las reentregas del mismo cobro no duplican el aviso y Cafecito queda fuera porque no envía esos eventos al bot.

## [0.47] - 2026-08-28

- Nuevo Hisopo Galerazo, una edición especial de galera, conejo y oro en honor al Galerazo y a su creador. Se incorpora a la tienda por 6000 Stars, apenas por encima de Dengue, y puede comprarse más de una vez o regalarse como los demás Hisopos especiales.

## [0.46] - 2026-08-28

- Correcciones y mejoras: el Club del Hisopo queda como una membresía mensual de apoyo y ya no acredita Estelares, Hisopos, puntos ni ventajas; los Estelares obtenidos anteriormente se conservan. La Mini App aclara este alcance, corrige `Invitale` y simplifica la opción para aparecer con nombre o de forma anónima en el Top colaboradores.

## [0.45] - 2026-08-28

- La tienda permite comprar más de una unidad del mismo Hisopo o regalarlo a otra persona mediante su `@alias` conocido por el bot o su `user_id`; el destinatario queda firmado en la factura y recibe la unidad tras el pago confirmado.
- La Mini App reúne los Hisopos encontrados y especiales en una sola colección, elimina la sección separada y suma la vista `Todos los grupos` con los totales acumulados de cada tipo y de capturas históricas.

## [0.44] - 2026-08-28

- Los catorce Hisopos cosméticos ahora también pueden recibirse como regalo: aparecen en la colección global del destinatario sin generar una compra, una donación ni un período del Club.

## [0.43] - 2026-08-28

- Nueva tienda de Hisopos cosméticos con trece coleccionables permanentes en Telegram Stars: de Caca, Sereno, Carmesí, Colosal, Masivo, Bacteriófago, Mundial, Invisible, Isótopo, Infinito, Cuásar, Big Bang y Dengue. Son globales y no dan puntos ni modifican probabilidades; Dengue es la pieza máxima a 5000 Stars.
- `/donar` incorpora aportes de 25, 100 y 500 Stars y el Club del Hisopo renovable cada 30 días por 100 Stars, con un Hisopo Estelar por cada período confirmado. Los pagos y reembolsos son idempotentes y retiran el beneficio correspondiente al devolverse.
- Nuevos `/donantes`, `/paysupport` y `/terminos`: el ranking cuenta únicamente donaciones confirmadas, descuenta reembolsos y mantiene anónimo el nombre salvo autorización expresa.
- Nueva Mini App móvil con álbumes por grupo, colección cosmética, tienda, Club y aportes. Valida la firma y antigüedad de `initData`; desde un grupo abre el álbum propio de ese chat y desde el privado permite elegir solo entre grupos con colección conocida.
- Se incorpora `aiohttp==3.14.3`, se actualizan el lock reproducible y la imagen Docker, y se agregan catorce artes originales para los cosméticos y el Club.

## [0.42] - 2026-08-27

- Correcciones y mejoras: cuando un Hisopo se vence, tanto la leyenda como el aviso emergente indican de forma breve cuál era su tipo y que se perdió por haber vencido, sin agregar detalles de puntos ni de colección.

## [0.41] - 2026-08-21

- Correcciones y mejoras: Frenético y Agujero negro ya no publican ni refrescan la mejor marca de la carrera. Cada participante mantiene su contador individual hasta 20 y ve su propio progreso solamente en la notificación privada de cada pulsación; el mensaje se edita al revelar un Misterioso y al mostrar el desenlace.

## [0.40] - 2026-08-21

- Correcciones y mejoras: `/reglashisopo` ahora presenta una versión resumida y más legible, organizada en bloques con títulos, negritas, comandos monoespaciados y mayor separación visual mediante HTML seguro de Telegram. Conserva probabilidades, premios, vencimientos y excepciones esenciales en los 18 idiomas.

## [0.39] - 2026-08-21

- Correcciones y mejoras: `/reglashisopo` ahora dice correctamente que una aparición no capturada se vence, no que se pudre. La terminología se alineó en los 18 idiomas sin cambiar la rareza Putrefacto.

## [0.38] - 2026-08-21

- Correcciones y mejoras: `/coleccionhisopos` ya no agrega al final la explicación extensa sobre Misterioso, Gigante, carreras y vencimientos; esa información queda centralizada en `/reglashisopo`.

## [0.37] - 2026-08-21

- Correcciones y mejoras: el premio individual del Hisopo Milagroso mantiene un mínimo de 15 puntos y la mitad redondeada hacia arriba del puntaje líder, pero ahora queda limitado a un máximo de 1000 puntos para evitar su crecimiento exponencial indefinido.
- El parche seguro de configuración remota ignora correctamente entradas vacías de la lista de variables a eliminar.

## [0.36] - 2026-08-21

- Nuevos Hisopos Frenético y Agujero negro, ambos con 4 % de aparición y carreras persistentes/atómicas a 20 pulsaciones. El Frenético entrega 3 puntos; el Agujero negro entrega 10 si se juega en soledad o transfiere hasta 10 puntos desde los rivales según sus pulsaciones.
- Nuevo coleccionable Vencido: el primer toque tardío revela el tipo, no altera puntajes y cambia la foto; las apariciones no Misteriosas entregan Vencido, mientras que un Misterioso solo revela su tipo real.
- La colección pasa a 16 categorías, las pulsaciones y sus callbacks sobreviven migraciones de grupo, y se agregan tres artes y variables de `file_id` independientes para Frenético, Agujero negro y Vencido.

## [0.35] - 2026-08-21

- Nuevo Hisopo bomba (4 %): tablero persistente de 16 casillas con una desactivación por +10 puntos, una explosión por -10 y catorce intentos neutros. Los clics se resuelven atómicamente, sobreviven migraciones y cambian la foto al desenlace.
- La colección incorpora el Bomba como decimotercer tipo, muestra `hisopo gigante` sin el calificativo cooperativo y, si un Misterioso ocultaba un Bomba o un Gigante, entrega el Misterioso solamente a quien revela el tipo real.
- Se agregaron los tres artes del Bomba y variables separadas para la aparición, la desactivación y la explosión.

## [0.34] - 2026-08-21

- La colección ahora incluye Misterioso: cada captura nueva suma uno al Misterioso y uno al tipo revelado. Si contenía un Fugaz vencido, suma solamente el Misterioso. Los tipos no descubiertos se muestran con `❓` en vez de un cuadro blanco.
- El ranking conserva y muestra con cero puntos a quien obtiene un Falso como primera captura.

## [0.33] - 2026-08-21

- Correcciones y mejoras: al revelar un Hisopo falso, el mensaje ahora cuenta que la captura resultó ser falsa y aclara que no suma ningún punto.

## [0.32] - 2026-08-21

- Correcciones y mejoras: todos los envíos a Telegram ahora respetan preventivamente los límites generales y por chat. Si Telegram responde con control de frecuencia, el bot espera el plazo indicado y realiza hasta tres intentos totales también para fotos, multimedia, ediciones, borrados y demás operaciones.

## [0.31] - 2026-08-21

- Correcciones y mejoras: los reportes de excepciones ahora muestran el tipo y el detalle del error al comienzo, antes del contexto y del traceback completo.

## [0.30] - 2026-08-21

- Antes de publicar un nuevo Hisopo, el bot intenta eliminar en ese grupo las apariciones con más de 24 horas. Los fallos se registran y nunca impiden enviar la aparición nueva.

## [0.29] - 2026-08-20

- Nuevo comando `/coleccionhisopos`: muestra la colección histórica por usuario y grupo, con cantidades y progreso sobre los 11 tipos reales. Recupera capturas anteriores, combina datos al migrar a supergrupo y no usa temporadas.
- Los fallos al enviar la foto de una aparición de Hisopo ahora llegan al manejador y al canal de errores con el contexto de la aparición; las agendas fallidas quedan cerradas como fallidas.

## [0.28] - 2026-08-20

- Cada grupo ahora puede acumular como máximo 10 apariciones de Hisopos con horario aleatorio para una misma fecha del día siguiente. Al llenar el cupo, las capturas conservan sus puntos y efectos; las apariciones activadas por mensajes y la aparición inmediata del Gemelo no consumen ese límite.
- Los envíos de mensajes que Telegram frena temporalmente por control de frecuencia ahora respetan la espera indicada y reintentan hasta el mismo máximo de tres intentos, en vez de terminar como error no manejado.

## [0.27] - 2026-08-20

- Las reglas del Hisopo gigante ahora aclaran cómo se calcula su objetivo: el total de miembros informado por Telegram menos Galerazo, con un máximo de 15, incluyendo otros bots que formen parte de chats pequeños.

## [0.26] - 2026-08-20

- El Hisopo milagroso ahora entrega el mayor valor entre 15 puntos y la mitad, redondeada hacia arriba, del puntaje del líder del grupo al momento de capturarlo.

## [0.25] - 2026-08-20

- El Recolector suma el Hisopo gigante cooperativo: pide hasta 15 ayudas únicas, muestra el progreso y entrega 4 puntos a cada participante solo si el grupo lo completa dentro de 20 minutos.
- Nuevo Hisopo milagroso ultrarraro, con un premio especial calculado al capturarlo.
- Las probabilidades incorporan al gigante con 0,25 % y al milagroso con 0,10 %, mientras el común queda en 46,65 %.

## [0.24] - 2026-08-20

- Nuevo comando `/reglashisopo` con las reglas completas, probabilidades, vencimientos y efectos del Recolector de Hisopos en los 18 idiomas del bot.

## [0.23] - 2026-08-20

- El Hisopo misterioso conserva sus 20 minutos aunque contenga un fugaz, pero el premio fugaz vence al minuto: después se revela sin sumar puntos ni programar otra aparición.

## [0.22] - 2026-08-20

- Los Hisopos falso y putrefacto ahora aparecen disfrazados de común, plateado, dorado o diamante y revelan su identidad al capturarlos.
- El Hisopo radiactivo cambia de valor durante sus 20 minutos: permanece negativo durante la primera mitad y aumenta hasta 6 puntos cerca del vencimiento, mostrando el resultado recién al capturarlo.

## [0.21] - 2026-08-20

- El Hisopo falso ahora se disfraza de común hasta la captura, y el misterioso contiene y revela uno de los otros tipos respetando sus probabilidades relativas.
- El Hisopo gemelo lanza una nueva aparición inmediatamente al capturarlo y conserva una sola aparición programada para el día siguiente.
- El tipo real, la apariencia inicial y los valores aleatorios quedan persistidos y migran correctamente entre grupos y supergrupos.

## [0.20] - 2026-08-20

- Ajustamos las probabilidades del Recolector: el Hisopo diamante ahora es el más raro, mientras que el gemelo, falso, radiactivo y putrefacto aparecen con mayor frecuencia.

## [0.19] - 2026-08-20

- El Recolector suma siete Hisopos especiales: diamante, fugaz, misterioso, putrefacto, radiactivo, falso y gemelo, con premios, penalizaciones y comportamientos propios.
- La Tabla de Hisopos ahora admite puntajes negativos.

## [0.18] - 2026-08-20

- El Recolector de Hisopos ahora viene habilitado por defecto en grupos y supergrupos. Los chats que lo hayan desactivado desde `/config` conservan su eleccion.

## [0.17] - 2026-08-20

- Nuevo juego configurable `Recolector de Hisopos` para grupos y supergrupos, con apariciones aleatorias en cinco intensidades, hisopos comunes, plateados y dorados, captura por botonera y tabla `/hisopos`.
- Los hisopos vencen a los 20 minutos y cada captura programa una aparicion persistente para un horario aleatorio del dia siguiente.
- El juego, sus mensajes y su configuracion estan disponibles en los 18 idiomas del bot y todos sus datos migran al convertir un grupo en supergrupo.

## [0.16] - 2026-08-17

- Correcciones y mejoras: los envios de texto con una demora transitoria de Telegram realizan hasta tres intentos para priorizar la entrega, aunque el aviso pueda repetirse. La Galeraza conserva el punto ganado y registra el resultado si los tres intentos fallan.

## [0.15] - 2026-08-09

- `/config` incorpora Runa Simi, usando Quechua sureño para todos los textos del bot.

## [0.14] - 2026-08-09

- Correcciones y mejoras: los textos en guaraní ya no muestran el prefijo incorrecto `rehegua` al comienzo de cada mensaje.

## [0.13] - 2026-08-08

- Correcciones y mejoras: el selector de idioma de `/config` agrupa cuatro opciones por fila para ocupar menos espacio.

## [0.12] - 2026-08-08

- Los anuncios y novedades ahora incluyen el enlace al repositorio oficial del bot.

## [0.11] - 2026-08-08

- Correcciones y mejoras: el selector de idioma de `/config` agrupa opciones en filas compactas y los empates de `/galerazas` usan un guion alineado para distinguir las posiciones compartidas.

## [0.10] - 2026-08-08

- `/config` incorpora Español de España, ruso, latín, japonés, italiano, francés, alemán, holandés, chino simplificado y tradicional, portugués de Brasil y Portugal, catalán, vasco y guaraní para todos los textos del bot. Los nombres de comandos se mantienen iguales en todos los idiomas.

## [0.9] - 2026-08-08

- Correcciones y mejoras: todos los comandos ahora requieren un prefijo de ejecucion, para que los mensajes comunes no activen acciones del bot accidentalmente.

## [0.8] - 2026-08-01

- La tabla de `/galerazas` ahora muestra posiciones compartidas ante empates y mantiene alineados los usuarios que comparten puesto, incluso al pasar entre paginas.
- `/galerazas` informa cuando todavia no hay puntajes en el chat.

## [0.7] - 2026-07-29

- Nuevo comando exclusivo de desarrollo `/apagar`, con la misma confirmacion privada y expiracion de cinco minutos que `/reiniciarbot`.
- Correcciones y mejoras: reinicios y apagados dejan de aceptar polling, drenan las updates ya aceptadas y fuerzan el cierre tras 60 segundos si un handler queda bloqueado.
- Correcciones y mejoras: los deploys Docker dan 65 segundos de cierre ordenado antes de forzar el contenedor, conservando las updates que Telegram mantiene pendientes.
- Correcciones y mejoras: SQLite aplica migraciones versionadas sobre la base remota existente. Cada deploy crea un backup previo; la primera migracion elimina la tabla legacy ya reemplazada de botoneras de Galeraza.

## [0.6] - 2026-07-29

- Nuevo comando publico `/donar` y texto de Cafecito incluido en todos los anuncios distribuidos a chats.
- Nuevo comando exclusivo de desarrollo `/reiniciarbot`, con confirmacion privada, expiracion de cinco minutos y reinicio ordenado despues de procesar las updates ya recibidas.
- Correcciones y mejoras: al confirmar un reinicio, el polling se detiene antes de drenar las updates aceptadas, evitando que trafico continuo posponga el reinicio indefinidamente.
- Correcciones y mejoras: los anuncios y broadcasts deshabilitan las previews de enlaces de Telegram.
- Correcciones y mejoras: el panel local conserva el estado correcto del bot despues de `/reiniciarbot` en Windows.
- Correcciones y mejoras: el runtime Docker incluye `CHANGELOG.md` y los fallos al leer novedades se reportan tambien al canal de logs.
- Correcciones y mejoras: el panel muestra el estado de reinicio y evita perder el PID nuevo durante el relevo de procesos en Windows.
- Correcciones y mejoras: todos los anuncios incluyen el enlace al canal de anuncios antes de la donacion, con etiqueta localizada.
- Correcciones y mejoras: los anuncios dejan el aviso de `/config` inmediatamente debajo del texto de donacion.
- Correcciones y mejoras: las novedades distribuidas eliminan los delimitadores Markdown de comandos y valores para no mostrarlos como comillas literales en Telegram.
- Correcciones y mejoras: se corrigieron textos con codificacion UTF-8 dañada y se agrego una prueba global para impedir mojibake en traducciones.
- Correcciones y mejoras: el resumen de `/anuncio` ahora muestra cada resultado en su propia línea.

## [0.5] - 2026-07-27

- Nuevo comando de desarrollo `/anuncio` para enviar anuncios a todos los chats activos y al canal de anuncios.
- Cada chat puede habilitar o deshabilitar anuncios desde `/config`; la preferencia empieza habilitada e incluye chats privados y canales.
- Las novedades de versiones desplegadas ahora se distribuyen con el mismo sistema de anuncios y actualizan chats eliminados, bloqueados o expulsados al detectarlos.

## [0.2] - 2026-07-26

- Comando `/version` para consultar la version actual del bot.
- Anuncio automatico de novedades al canal de anuncios una sola vez por version desplegada.
- Menus de BotFather diferenciados para usuarios comunes y administradores de grupos.

## [0.1] - 2026-07-26

- Galeraza diaria sincronizada por chat con tabla de puntajes y paginacion.
- Triggers configurables con soporte de texto y multimedia.
- Permisos por nivel, configuracion por grupo, bloqueo y restricciones por chat.
- Reportes, anuncios, backups SQLite, panel local de control y diagnostico.
- Moderacion opcional de media al crear triggers.
