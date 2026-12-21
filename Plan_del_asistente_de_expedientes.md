# Plan del asistente de análisis de expedientes judiciales

**Documento de arquitectura y plan de implementación · 25 de noviembre de 2026**

El proyecto permitirá importar una carpeta completa, reconstruir la historia procesal en lenguaje sencillo y conversar con el expediente. Cada afirmación sobre el caso llevará una cita que permita pasar de la respuesta al archivo original, a la página y a las líneas que la respaldan. El primer entregable será ese recorrido funcionando con una sentencia real.

## 1. Preguntas que debe resolver

- ¿Qué pidió la Fiscalía, qué decidió el juzgado, qué se apeló y cuál es la última actuación documentada en los archivos revisados?
- ¿Quién hizo cada afirmación y cuándo? ¿El documento aporta la decisión original o la menciona al relatar antecedentes?
- ¿Qué matrícula, áreas, porciones y linderos aparecen en cada descripción del inmueble?
- Cuando se incorporen expedientes de pertenencia, ¿qué pasajes permiten comparar la porción reclamada por un tercero u otra parte con el bien descrito en extinción de dominio?

El cruce entre procesos conservará el radicado y la fuente de cada descripción. Compartir matrícula puede acreditar una referencia al mismo predio de mayor extensión. Una conclusión sobre la coincidencia de porciones exigirá pasajes que permitan identificarlas. El sistema mostrará las descripciones en paralelo cuando la evidencia solo permita una comparación parcial.

## 2. Punto de partida y alcance

Las capturas de OneDrive muestran 185 elementos dentro de los seis cuadernos de primera instancia, 21 en los dos de segunda instancia y 6 en las cinco carpetas de controles de legalidad. La suma visible es 212 elementos. El total de archivos únicos, páginas y anexos legibles se conocerá después del inventario recursivo. Las fechas de modificación de OneDrive se guardarán como metadatos de archivo, separadas de las fechas procesales.

La entrada inicial será una copia local de la carpeta raíz o un ZIP que conserve la jerarquía. Se inventariará todo el árbol. El piloto priorizará los 18 elementos de C08TribunalApelacionSentencia y la búsqueda de la sentencia de primera instancia en C02Juzgado, que muestra 153 elementos. La presencia de una decisión del Tribunal deberá comprobarse en los documentos. Los controles de legalidad conservarán sus radicados y los anexos de CD quedarán identificados por formato y ubicación.

## 3. Arquitectura y responsabilidades

**Python** gestionará inventario, lectura, OCR, validación de citas y ejecución del análisis. Se eligió para desarrollar experiencia práctica con Python aprovechando los conocimientos previos de backend en Express. **SQLite** conservará el índice y el avance entre sesiones. **FastAPI** expondrá los datos y las operaciones al cliente. **React y TypeScript** implementarán el chat, el inventario, la cronología y el visor.

Se utilizará inicialmente un modelo de lenguaje con tres roles. Python coordinará cuándo se ejecuta cada uno.

1. **Analista documental.** Lee cada pieza con su contexto, distingue las voces y devuelve actuaciones estructuradas con pasajes de respaldo. En documentos largos podrá procesar secciones y reconciliar los resultados dentro de la misma pieza.
2. **Cronista.** Relaciona actuaciones nuevas con las ya registradas, conserva discrepancias y genera un relato cronológico con citas. Se ejecuta al completar una carpeta y al consolidar el conjunto.
3. **Agente de consultas.** Ante una pregunta, recupera fragmentos del expediente, examina su contexto y redacta la respuesta con referencias verificables. Este es el flujo RAG, o generación aumentada por recuperación.

Los tres roles comparten un único sistema de referencias. Los originales se mantienen disponibles para el visor. El inventario puede ejecutarse localmente sin enviar documentos a un proveedor. La elección del modelo y de las condiciones para procesar contenido privado queda pendiente del piloto.

## 4. Ingesta, OCR y estructura de la evidencia

1. Recorrer las subcarpetas. Registrar ruta relativa, nombre, formato, tamaño y huella del contenido. Una copia idéntica en dos cuadernos conservará ambas rutas y podrá reutilizar la extracción.
2. Extraer el texto página por página. Aplicar OCR a las páginas escaneadas que lo requieran, incluidas las de documentos mixtos. Conservar la imagen original para revisar nombres, cifras o palabras dudosas.
3. Fijar una versión de la transcripción con líneas numeradas desde 1 en cada página. Las líneas corresponden a esa versión y permanecen iguales aunque cambie el ancho de la pantalla. Registrar también el folio judicial cuando resulte visible.
4. Dividir el texto para búsqueda manteniendo el vínculo de cada fragmento con sus líneas de origen. Si una cita cruza una página, conservar un tramo por página.
5. Registrar por archivo y página lo procesado, lo pendiente de OCR, lo ilegible y cualquier fallo o formato pendiente de soporte. Una pieza parcialmente legible debe aparecer como parcial en el inventario.

**Modelo mínimo de datos propuesto.** Un expediente contiene ubicaciones de archivos. Cada ubicación identifica un original por su huella. Cada original tiene páginas y versiones de transcripción. Una cita identifica uno o más tramos dentro de esas versiones. Una actuación identifica el proceso, la fecha del hecho, la fecha del documento, el actor, lo que pidió, alegó o resolvió, el bien mencionado y sus citas. Una actuación puede tener varias fuentes, y un documento puede contener varias actuaciones. Los identificadores internos serán estables aunque dos carpetas contengan documentos con el mismo nombre.

## 5. Cómo se construye la historia

Después de cada documento, guardar juntos las actuaciones, sus citas y el estado del procesamiento. Una interrupción permitirá reanudar desde el último documento confirmado. Volver a ejecutar la importación de los mismos archivos deberá preservar las citas y evitar que se dupliquen las actuaciones.

Después de cada carpeta, regenerar historia_del_expediente.md a partir de la evidencia registrada. Su encabezado indicará la cobertura y los pendientes. El cuerpo presentará los hechos por fecha, identificará a los participantes y explicará la relación entre petición, decisión y recurso cuando exista respaldo. Las fechas inciertas conservarán esa incertidumbre. El cierre recogerá la última actuación documentada de cada asunto y las preguntas pendientes.

Por ejemplo, una sentencia puede mencionar una petición presentada años antes. La cronología situará la petición en su fecha y atribuirá la mención a la sentencia. Si luego aparece el escrito original, el cronista incorporará esa fuente a la actuación existente. Si las fechas discrepan, mostrará ambas con sus citas. Así, el orden en que se leen las carpetas puede cambiar sin alterar la lógica temporal del relato.

El Markdown podrá reconstruirse desde SQLite. Servirá para leer la historia y localizar episodios. Las respuestas del chat volverán al pasaje original aun cuando encuentren primero el episodio en el relato.

## 6. Cómo se responde y se valida una cita

Para una pregunta concreta, el backend delimita el expediente o los procesos solicitados y busca pasajes. Se empezará con búsqueda literal para radicados, matrículas, nombres y frases. Se evaluará añadir búsqueda semántica con preguntas que usen vocabulario distinto al del documento. El agente recibirá los candidatos con el contexto necesario para reconocer antecedentes, intervenciones de las partes y parte resolutiva.

Cada afirmación factual del chat y de la cronología deberá enlazar a una o más citas. El backend resolverá el identificador de cita a la ruta original, página física del PDF, folio si consta, líneas inicial y final, versión de transcripción y texto literal. El texto mostrado en la vista previa se tomará de los tramos almacenados. Una corrección del OCR creará una nueva versión y conservará la anterior para que sigan funcionando las referencias emitidas.

**Ejemplo ficticio de presentación**

> La defensa solicitó levantar la medida. [1]
>
> [1] 01PrimeraInstancia/C02Juzgado/Solicitud.pdf · página 8 · líneas 14–15 · transcripción v1  
> «La defensa solicita el levantamiento de la medida».

Hay dos comprobaciones distintas. Python verificará que la referencia existe y que las palabras citadas corresponden al tramo indicado. El análisis de contenido deberá verificar quién habla, qué acción describe y si el pasaje sustenta la conclusión. En el ejemplo, afirmar que el juzgado concedió la solicitud exigiría localizar la decisión correspondiente. Si solo aparece la solicitud, la respuesta indicará qué se localizó y en qué parte del expediente se buscó la decisión. Si dos fuentes discrepan, presentará las dos.

## 7. Experiencia del usuario y API

La pantalla principal será un chat estilo Perplexity. Las referencias numeradas aparecerán junto a la afirmación concreta. Un clic abrirá una vista previa con ruta, página, líneas y texto literal. Un doble clic abrirá el original en un visor lateral, directamente en la página citada, con las líneas resaltadas en la transcripción. La conversación permanecerá visible. En móvil, la vista previa ofrecerá el botón **Abrir original**. El marcador visible [1] se resolverá dentro de su respuesta mediante un identificador de cita persistente.

La vista **Inventario** permitirá inspeccionar carpetas, formatos y pendientes. La vista **Cronología** permitirá leer el relato y abrir sus fuentes con la misma interacción que el chat. Para dar soporte a las tres vistas, FastAPI expondrá operaciones de importación y seguimiento, consulta de inventario, lectura de cronología, preguntas, resolución de citas y acceso al original correspondiente. Los nombres de rutas HTTP se decidirán durante la implementación.

## 8. Hitos y pruebas de aceptación

1. **Inventario local.** Importar la raíz y obtener archivos únicos, ubicaciones, páginas conocidas, formatos, duplicados y pendientes. Comparar el resultado con una carpeta inspeccionada manualmente. Esta medición permitirá estimar volumen de OCR y costo de análisis.
2. **Lector y citas.** Extraer una sentencia real y recuperar una frase conocida. Resolver su ruta, página y líneas y cotejarlas con el original. Repetir con una página escaneada y comprobar que una corrección de OCR preserve la referencia previa.
3. **Primer recorrido de extremo a extremo.** Incorporar el analista y una consulta mediante FastAPI. Elegir una sentencia que reproduzca una petición y contenga una decisión. Preguntar qué se pidió y qué se resolvió. Cada respuesta debe atribuir la acción correcta, citar su propio pasaje y permitir abrirlo desde React.
4. **Cronología incremental.** Incorporar la sentencia de primera instancia y el material pertinente de apelación. Leer un antecedente después de una pieza posterior, interrumpir y reanudar una importación, y reimportar un duplicado. Comprobar orden cronológico, conservación de las fuentes, ausencia de hechos repetidos y cobertura visible.
5. **Expediente completo.** Extender la revisión al resto de cuadernos, controles y anexos. Contrastar respuestas con preguntas de referencia revisadas en el original. Incluir una pregunta cuya respuesta falte y otra con versiones contradictorias. Revisar los fallos para decidir dónde hacen falta OCR adicional, contexto más amplio o búsqueda semántica.
6. **Cruce entre procesos.** Cuando estén disponibles las piezas de pertenencia, comparar las descripciones del inmueble con las de extinción. La respuesta deberá abrir ambos originales, identificar a qué proceso pertenece cada descripción y explicar hasta dónde permiten establecer coincidencias.

**Criterio de aceptación principal.** Desde cualquier afirmación sobre el expediente, el lector debe poder llegar al pasaje citado, leer quién dijo o resolvió qué y comprobar por sí mismo si respalda la respuesta. El inventario debe permitirle conocer qué documentación quedó fuera de esa conclusión.

## 9. Decisiones abiertas para el piloto

Quedan por medir el número real de archivos y páginas, los formatos de los anexos, la calidad de los escaneos y las necesidades de OCR. Con esa muestra se elegirán el extractor, el motor OCR y el modelo de lenguaje, se definirán las condiciones de privacidad del procesamiento y se estimarán tiempo y costo. La incorporación de búsqueda semántica dependerá de las consultas que la búsqueda literal deje sin resolver.

El insumo para comenzar la implementación será la copia del expediente con su estructura original. Las capturas permiten planear el recorrido. El contenido de las piezas permitirá verificar el caso y construir su historia.
