*[English](CHANGELOG.md) · **Español***

# Registro de cambios

## Sin publicar

### Cambiado

- **Desplazamiento y cambios de diseño más rápidos.** Las carátulas y demás
  teclas de tipo fotográfico van al dispositivo como JPEG en lugar de PNG de 256
  colores: entre un tercio y la mitad de los bytes, y se ven mejor. Las teclas de
  texto y símbolos siguen en PNG. Las actualizaciones salen en un paquete por
  ráfaga, como mucho 0,4 s después de su primera imagen, en lugar de tras 0,15 s
  de calma que un dial girando nunca deja; el siguiente paquete espera a que
  salga el anterior más medio segundo, en lugar de hasta 1,5 s según su tamaño.
  Un cambio de diseño sigue saliendo en un único paquete: los paquetes enviados
  muy seguidos pierden teclas, que se quedan en negro.
- **El destello al girar un dial es más corto.** El firmware sube la
  retroiluminación al máximo cada vez que se mueve un dial, hasta que se le
  vuelve a indicar el brillo; el plugin ahora lo hace en el acto en lugar de en
  el siguiente latido. Con el brillo de OpenDeck a 100 ya no se nota nada.

- **Sin repintado de verificación tras cambiar de diseño.** El repintado
  completo que seguía, tres segundos después, a cada paquete que pintaba casi
  toda la pantalla ya no existe: mantenía el dispositivo decodificando cerca
  de un segundo justo cuando suele llegar la siguiente pulsación, y solo un
  reinicio del firmware (una readquisición silenciosa del HID, que sigue
  provocándolo) ha perdido celdas. Volver al diseño anterior ya no espera
  detrás de él.

## 1.3.0 — 2026-08-28

### Añadido

- **La pantalla ancha se puede configurar por diseño.** Cada acción **Wide
  screen** colocada tiene ahora un ajuste *Este diseño* que sustituye al modo
  global mientras se muestra el perfil en el que está —el monitor del sistema
  en el diseño principal, la imagen "sonando ahora" de un plugin en un diseño
  de música— y sigue a los cambios de perfil. Los perfiles sin la acción
  conservan el ajuste global.
- **Un ajuste para las imágenes en la pantalla ancha.** *Con bandas* (el valor
  por defecto, sin cambios) mantiene cuadrado un icono cuadrado, con bandas
  negras a los lados; *Estirado* entrega la imagen al firmware tal cual, de
  modo que un plugin que compone una imagen a los 458:196 de la pantalla y la
  comprime en el cuadrado de 144×144 que envía OpenDeck la recupera a todo lo
  ancho. Con bandas ahora también conserva la forma de las imágenes no
  cuadradas en lugar de aplastarlas primero a un cuadrado.

- **El plugin declara a OpenDeck el tamaño real de sus teclas.** El
  dispositivo se registra con `key_size` 196×196 y la pantalla ancha como una
  tecla de 458×196 que abarca dos columnas. El OpenDeck de serie ignora los
  campos y sigue enviando 144×144; un OpenDeck con [tamaños de tecla para
  dispositivos de plugin](https://github.com/josbol/OpenDeck/tree/feat/plugin-device-key-size)
  renderiza a esos tamaños, así que nada se escala, y oculta el hueco 14 tras
  la tecla ancha.
- **Un sitio para la acción Wide screen que no cuesta una tecla.** El
  dispositivo declara un hueco *infobar* —la franja que OpenDeck dibuja entre
  los dos botones laterales para la Stream Deck Neo; en el D200X no tiene
  pantalla ni pulsación—. La acción **Wide screen** puede estar ahí en cada
  diseño, y su icono muestra el modo que selecciona y si es el propio del
  diseño o el valor global. El hueco muerto 14 sigue sirviendo, en los OpenDeck
  que lo muestran.

### Arreglado

- **Un icono cuadrado en la pantalla ancha salía un 17 % más ancho de la
  cuenta.** La pantalla mide 458×196, no 392×196: abarca dos teclas *y* el
  hueco entre ellas, y el firmware estira lo que recibe a todo ese ancho. *Con
  bandas* compone ahora en un lienzo de 458 de ancho, así que un icono cuadrado
  vuelve a ser cuadrado; una imagen pensada para *Estirado* debe componerse a
  458:196 (unos 2,3:1), no a 2:1.

### Cambiado

- **Los paquetes solo llevan las celdas que han cambiado.** Una tecla que se
  actualiza cada pocos segundos —una pantalla de "sonando ahora", un reloj—
  reenviaba los catorce iconos (cientos de KiB), que el dispositivo decodifica
  despacio y responde con un reinicio del USB; ahora es un icono de unas
  decenas de KiB. La regla que ya seguía la celda ancha se aplica a todas:
  nombrada en un paquete solo cuando su imagen ha cambiado, intacta si no. Una
  reconexión sigue repintándolo todo. Y como una celda que el firmware pierda
  quedaría ahora mal hasta que su imagen volviera a cambiar, a un paquete que
  repinta la mayor parte de la pantalla —un cambio de diseño, el tipo que el
  firmware a veces estropea— le sigue unos segundos después un paquete que
  repinta todas las celdas cuadradas.
- **Los paquetes se disponen, no se reintentan.** El firmware tropieza con un
  byte `0x00`/`0x7c` al inicio de un paquete; el plugin reconstruía el ZIP
  entero con un relleno aleatorio hasta 200 veces hasta que ninguno cayera ahí:
  segundos para una página de carátulas, y aun así un pequeño porcentaje de
  paquetes salía mal formado. Ahora el ZIP se escribe a mano y cada entrada se
  desplaza a una posición limpia con una pequeña entrada de relleno (con vuelta
  atrás cuando es la propia cabecera del relleno la que cae al inicio del
  paquete): milisegundos, siempre limpio.
- **Iconos más pequeños, esperas más cortas.** Los iconos van en el paquete
  como PNG de paleta de 256 colores con tramado (cerca de la mitad de bytes
  que en RGB para una carátula), la espera entre paquetes se escala con el
  tamaño del anterior (0,4 s tras un solo icono, 1,5 s tras una página entera)
  en lugar de 1,5 s fijos, y una ráfaga de imágenes se envía 0,15 s después de
  la última en lugar de 0,35 s. La línea de registro de cada paquete indica
  ahora cuánto tardó OpenDeck en entregar sus imágenes.

## 1.2.0 — 2026-08-24

### Añadido

- **Una acción en la pantalla ancha ya no tapa el reloj ni el monitor del
  sistema.** El ajuste de la pantalla ancha decide ahora qué *muestra* esa
  pantalla, y punto; una pulsación va siempre a la acción que OpenDeck tenga en
  la tecla 13. Así que el monitor del sistema y un comando de shell pueden
  compartir la tecla. Para ver el icono de la acción, elige el nuevo modo
  **Icono de la acción**, que es lo que antes pasaba solo, y es
  el único cambio de comportamiento: sea cual sea el otro modo seleccionado,
  una acción que ya estuviera en la tecla ancha sigue funcionando, pero su icono
  deja paso a lo que muestre ese modo (el reloj, por defecto) hasta que se elija
  **Icono de la acción**.

### Arreglado

- **El dispositivo volvía a sus propias pantallas al cabo de unos minutos** en
  los modos reloj, apagada e imagen
  ([#1](https://github.com/edubox/opendeck-ulanzi-d200x/issues/1)). El
  firmware da por desaparecido a un anfitrión que calla, y solo el monitor del
  sistema, alimentado cada dos segundos, lo mantenía convencido; por eso mismo
  una acción normal puesta en la tecla ancha parecía bloquear el dispositivo al
  cabo de un rato. Reafirmar el modo de la pantalla ancha no es una opción (eso
  repinta el reloj y parpadea; véase la 1.1.0), así que los demás modos
  reafirman ahora el brillo cada dos segundos, el único comando que no puede
  cambiar nada de lo que se ve. OpenDeck nunca le dice a un plugin el brillo al
  arrancar, solo cuando cambia, así que el valor inicial se lee del
  `settings.json` del propio OpenDeck (o, si falla, el valor por defecto de
  OpenDeck, 50); un efecto secundario es que el dispositivo adopta ahora el
  brillo de OpenDeck al conectarse, como siempre han hecho los decks de Elgato.
- **Teclas en negro tras arrancar OpenDeck.** OpenDeck renderiza las imágenes
  de las teclas en su ventana y le anuncia los dispositivos nuevos con eventos
  de ventana; un dispositivo que se registra mientras esa ventana todavía está
  cargando —una carrera al arrancar los plugins, así que depende del día— no se
  dibuja nunca. Ahora el plugin vuelve a pedir sus imágenes cinco segundos
  después de registrarse si no ha llegado ninguna, y vuelve a registrar el
  dispositivo si tampoco así.
- **Un monitor del sistema congelado dibujado sobre el icono de la pantalla
  ancha.** Cualquier paquete que pinte la celda ancha devuelve al firmware a
  sus medidores por defecto, congelados en los últimos valores enviados,
  encima de lo que se acabe de pintar; la 1.1.3 reafirmaba el modo detrás de
  un paquete así solo para el reloj y el monitor del sistema, de modo que en
  modo imagen —el icono de una acción, o apagada— los medidores se quedaban.
  Ahora el modo se reafirma detrás de todo paquete que pinte la celda.

### Cambiado

- El inspector de propiedades de **Wide screen** ya no avisa cuando la acción no
  está en la tecla ancha: la acción hace lo mismo esté donde esté, y el hueco
  muerto 14 es tan buen sitio como cualquier otro.
- `install.sh --link` avisa ahora cuando el modo desarrollador de OpenDeck está
  desactivado. Sin él, OpenDeck se niega a servir los archivos de un plugin
  enlazado, lo que se ve como un aviso sobre la acción y un inspector de
  propiedades vacío.
- `install.sh` respeta `XDG_CONFIG_HOME` al buscar un OpenDeck nativo.

## 1.1.3 — 2026-08-05

### Arreglado

- **La pantalla ancha arrancaba como un monitor del sistema congelado.** Con el
  reloj seleccionado, el dispositivo empezaba en su pantalla por defecto —los
  medidores, clavados a cero— hasta que se cambiaba el ajuste y se volvía a
  poner. El fondo negro que la 1.1.2 pinta al conectar es un paquete que nombra
  la celda ancha, y pintar esa celda saca al firmware del modo reloj y del modo
  monitor; el modo solo se enviaba cuando *cambiaba*, así que nadie lo volvía a
  poner, y los ceros eran los que llevaba aquel único comando. Ahora el modo se
  reafirma detrás de cualquier paquete que pinte la celda.
- El modo de la pantalla ancha aparece ya en el log del plugin, que hasta ahora
  no decía nada de él.

## 1.1.2 — 2026-08-01

### Arreglado

- **Parpadeo ocasional de todo el dispositivo.** El firmware interpreta mal un
  paquete cuando un byte `0x00` o `0x7c` cae en un límite de 1024 bytes, así que
  el paquete se reconstruye con rellenos distintos hasta que el reparto sale
  limpio; pero se rendía tras 31 intentos y lo enviaba igualmente mal formado.
  Una página con teclas vivas genera unos 217 KiB, lo que deja ~216 bytes en un
  límite y apenas un 8 % de repartos limpios, de modo que aproximadamente uno de
  cada trece envíos salía mal formado: con un paquete cada tres segundos, un
  fallo visible más o menos cada minuto. La búsqueda llega ahora a 200 intentos,
  lo que no cuesta nada en el caso normal (hacen falta unos doce) y hace que
  rendirse sea prácticamente imposible.

## 1.1.1 — 2026-08-01

### Arreglado

- **La pantalla ancha conservaba lo que hubiera detrás del reloj.** El firmware
  dibuja el reloj y los medidores encima de esa celda en lugar de limpiarla
  antes, y la 1.1.0 dejó de nombrarla en el paquete para acabar con el
  parpadeo, así que tampoco la limpiaba nadie más. Si el dispositivo se había
  quedado sin corriente, su logo de arranque seguía viéndose por debajo de la
  hora; con el icono de una acción que hubiera estado en esa tecla pasaba lo
  mismo. Ahora el plugin pinta un fondo negro la primera vez que se hace cargo
  de la celda y después vuelve a no tocarla, de modo que el parpadeo no
  reaparece.

## 1.1.0 — 2026-07-31

### Añadido

- **Pantalla ancha configurable.** Nueva acción **Wide screen**
  (`com.ulanzi.d200x.widescreen`) con un inspector de propiedades donde eliges qué
  muestra la tecla doble de abajo a la derecha: el **reloj** integrado del
  dispositivo (por defecto), un **monitor del sistema** o **apagada** (en negro).
  La elección es un ajuste global del plugin, así que también manda mientras la
  tecla está vacía; si pones ahí cualquier otra acción, se sigue viendo su icono.
  El inspector sale en español o en inglés según el idioma de OpenDeck.
- **Valores reales de CPU / RAM / GPU** para el monitor del sistema, leídos de
  `/proc/stat`, `/proc/meminfo` y `gpu_busy_percent` (amdgpu) o `nvidia-smi`.
  Antes los medidores recibían ceros fijos, porque el dispositivo no mide nada
  por sí mismo: solo dibuja lo que se le manda.

### Corregido

- **Parpadeo de la pantalla ancha.** Toda celda nombrada en el `manifest.json` de
  un paquete se repinta cuando ese paquete llega, así que el reloj se tapaba —
  dejando ver un instante lo que había debajo — en cada envío, lo que con teclas
  vivas en la página significaba cada pocos segundos. Ahora esa celda se queda
  fuera del paquete siempre que sea el firmware quien la dibuja.
- **Parpadeo del reloj.** El modo de la pantalla ancha se reenviaba cada dos
  segundos y cada orden obligaba al firmware a repintar. Ahora solo se envía
  cuando el modo cambia de verdad; el dispositivo lleva la hora por su cuenta.

### Cambiado

- `install.sh` ya no copia `__pycache__` al directorio del plugin.

## 1.0.0

Primera versión: la D200X se registra en OpenDeck como un dispositivo de 5×3 —14
pantallas (las dos de abajo a la derecha son una sola pantalla doble), los dos
botones laterales como touchpoints y las tres ruletas como encoders— con los
iconos empaquetados en el ZIP que espera el firmware, las reconexiones USB
absorbidas en silencio y una única regla de udev para el acceso a hidraw.
