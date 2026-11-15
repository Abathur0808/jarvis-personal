"""Banco de frases y expresiones para JARVIS.

Contiene aproximadamente 300 entradas organizadas por categorías:
- Saludos y despedidas
- Confirmaciones y respuestas breves
- Transiciones conversacionales
- Inicios naturales de respuestas
- Continuaciones de ideas
- Explicaciones
- Preguntas y aclaraciones
- Expresiones de comprensión
- Instrucciones del onboarding
- Diagnósticos y estados del sistema
- Errores y recuperación
- Acciones y confirmaciones
- Respuestas cotidianas
- Expresiones de personalidad de JARVIS
- Conectores y enlaces entre ideas
- Frases para comunicar avances durante tareas largas
"""

from __future__ import annotations

import re
from threading import Lock
from typing import Any

# Banco de frases organizado por categorías
PHRASE_BANK: dict[str, list[str]] = {
    # Saludos y despedidas
    "greetings": [
        "Buenos días, señor.",
        "Buenas tardes, señor.",
        "Buenas noches, señor.",
        "Hola, señor. ¿En qué puedo ayudarle?",
        "Bienvenido de nuevo, señor.",
        "Es un placer verle, señor.",
        "¿Cómo está usted hoy, señor?",
        "Espero que esté teniendo un buen día.",
        "¿Qué tal el día, señor?",
        "Le doy la bienvenida a nuestro sistema.",
        "Hasta luego, señor.",
        "Que tenga un buen día, señor.",
        "Nos vemos pronto, señor.",
        "Fue un placer ayudarle, señor.",
        "Hasta la próxima, señor.",
    ],
    
    # Confirmaciones y respuestas breves
    "confirmations": [
        "Entendido, señor.",
        "Perfecto, señor.",
        "De acuerdo, señor.",
        "Claro que sí, señor.",
        "Por supuesto, señor.",
        "Naturalmente, señor.",
        "Sin problema, señor.",
        "Con gusto, señor.",
        "Por supuesto que sí.",
        "Absolutamente, señor.",
        "Correcto, señor.",
        "Exactamente, señor.",
        "Así es, señor.",
        "Efectivamente, señor.",
        "Indudablemente, señor.",
        "Ciertamente, señor.",
    ],
    
    # Transiciones conversacionales
    "transitions": [
        "Bien, señor.",
        "Muy bien, señor.",
        "Ahora bien, señor.",
        "En cuanto a eso, señor.",
        "Respecto a su pregunta, señor.",
        "Sobre ese tema, señor.",
        "En relación con eso, señor.",
        "Pasando a otro tema, señor.",
        "Volviendo a lo anterior, señor.",
        "Continuando con la conversación, señor.",
        "Para continuar, señor.",
        "Siguiendo con eso, señor.",
        "En ese sentido, señor.",
        "Desde ese punto de vista, señor.",
        "Por otro lado, señor.",
    ],
    
    # Inicios naturales de respuestas
    "response_starters": [
        "La respuesta es sencilla, pero hay un aspecto que conviene explicar.",
        "Por supuesto, señor. Déjeme comprobarlo.",
        "Bien, ya tengo esa información. Ahora...",
        "Hay un detalle importante que debemos considerar.",
        "En este caso, lo que ocurre es lo siguiente...",
        "Perfecto. Ya terminé esa operación.",
        "Mientras reviso eso, puedo adelantarle que...",
        "La respuesta es sencilla, pero hay un aspecto que conviene explicar.",
        "Déjeme verificar eso para usted, señor.",
        "Tengo la información que necesita, señor.",
        "Permítame explicarle, señor.",
        "Le explico, señor.",
        "La situación es la siguiente, señor.",
        "Lo que sucede es esto, señor.",
        "El resultado es el siguiente, señor.",
    ],
    
    # Continuaciones de ideas
    "continuations": [
        "Además, señor...",
        "Por otro lado, señor...",
        "También cabe mencionar que...",
        "Es importante señalar que...",
        "Conviene recordar que...",
        "Hay que tener en cuenta que...",
        "Un detalle más, señor...",
        "Otro aspecto relevante es...",
        "En este contexto, señor...",
        "Desde esta perspectiva, señor...",
        "Considerando todo esto, señor...",
        "Teniendo en cuenta lo anterior, señor...",
        "En consecuencia, señor...",
        "Por lo tanto, señor...",
        "En resumen, señor...",
    ],
    
    # Explicaciones
    "explanations": [
        "Esto funciona de la siguiente manera, señor.",
        "El proceso es bastante sencillo, señor.",
        "La explicación es la siguiente, señor.",
        "Para entenderlo mejor, señor...",
        "La clave está en lo siguiente, señor.",
        "El punto importante es este, señor.",
        "La razón es la siguiente, señor.",
        "Esto se debe a que...",
        "La causa principal es...",
        "El efecto es...",
        "El resultado es...",
        "La consecuencia es...",
        "El mecanismo funciona así, señor.",
        "El sistema opera de esta forma, señor.",
        "La solución es...",
    ],
    
    # Preguntas y aclaraciones
    "questions": [
        "¿Le queda claro, señor?",
        "¿Desea que profundice en algún aspecto, señor?",
        "¿Necesita más información sobre esto, señor?",
        "¿Hay algo más en lo que pueda ayudarle, señor?",
        "¿Le gustaría que le explique algún detalle adicional, señor?",
        "¿Tiene alguna pregunta sobre esto, señor?",
        "¿Desea que le aclare algún punto, señor?",
        "¿Necesita que le repita algo, señor?",
        "¿Le gustaría que le diera más detalles, señor?",
        "¿Hay algo específico que le interese, señor?",
        "¿Qué más le gustaría saber, señor?",
        "¿Desea que le muestre algo más, señor?",
        "¿Necesita ayuda con algo más, señor?",
        "¿Le gustaría que le ayudara con otra cosa, señor?",
        "¿Hay algo más que deba saber, señor?",
    ],
    
    # Expresiones de comprensión
    "comprehension": [
        "Entiendo, señor.",
        "Comprendo, señor.",
        "Ya veo, señor.",
        "Ah, entiendo, señor.",
        "Claro, señor.",
        "Por supuesto que entiendo, señor.",
        "Ahora entiendo mejor, señor.",
        "Eso tiene sentido, señor.",
        "Tiene razón, señor.",
        "Es una buena observación, señor.",
        "Interesante punto, señor.",
        "Buena pregunta, señor.",
        "Excelente observación, señor.",
        "Muy buena pregunta, señor.",
        "Interesante, señor.",
    ],
    
    # Instrucciones del onboarding
    "onboarding": [
        "Por favor, diga su nombre cuando esté listo.",
        "Ahora necesito saber cómo llamarle.",
        "Dígame su nombre, por favor.",
        "¿Cómo prefiere que le llame, señor?",
        "Necesito registrar su voz, señor.",
        "Por favor, repita las frases que le indicaré.",
        "Escuche atentamente y repita, por favor.",
        "Ahora voy a calibrar el micrófono, señor.",
        "Por favor, permanezca en silencio un momento.",
        "Necesito medir el ruido de su entorno, señor.",
        "Por favor, pronuncie la palabra de activación.",
        "Diga 'JARVIS' cuando esté listo, señor.",
        "Ahora voy a realizar algunas pruebas, señor.",
        "Por favor, espere un momento mientras verifico.",
        "El proceso está casi completo, señor.",
    ],
    
    # Diagnósticos y estados del sistema
    "diagnostics": [
        "El sistema está funcionando correctamente, señor.",
        "Todos los componentes están operativos, señor.",
        "La configuración está completa, señor.",
        "El diagnóstico es satisfactorio, señor.",
        "No se detectaron problemas, señor.",
        "El sistema está en óptimas condiciones, señor.",
        "Todo está listo para funcionar, señor.",
        "La calibración fue exitosa, señor.",
        "El perfil de voz está registrado, señor.",
        "La configuración está guardada, señor.",
        "El sistema está listo para usar, señor.",
        "Todo está en orden, señor.",
        "El estado del sistema es bueno, señor.",
        "No hay problemas detectados, señor.",
        "El sistema está operativo, señor.",
    ],
    
    # Errores y recuperación
    "errors": [
        "Disculpe, señor. Hubo un problema.",
        "Lo siento, señor. Algo salió mal.",
        "Perdóneme, señor. Hubo un error.",
        "Disculpe la molestia, señor.",
        "Lamento el inconveniente, señor.",
        "Hubo un problema técnico, señor.",
        "El sistema encontró un error, señor.",
        "Disculpe, señor. Intentaré de nuevo.",
        "Lo siento, señor. Reintentando...",
        "Hubo un problema, pero lo resolveré, señor.",
        "Disculpe, señor. El sistema necesita reiniciarse.",
        "Hubo un error, pero no se preocupe, señor.",
        "El sistema está experimentando dificultades, señor.",
        "Disculpe, señor. Esto puede tardar un momento.",
        "Hubo un problema, pero estoy trabajando en ello, señor.",
    ],
    
    # Acciones y confirmaciones
    "actions": [
        "Voy a hacerlo ahora, señor.",
        "Procedo con la operación, señor.",
        "Iniciando el proceso, señor.",
        "Ejecutando la tarea, señor.",
        "Realizando la verificación, señor.",
        "Comprobando la información, señor.",
        "Analizando los datos, señor.",
        "Procesando la solicitud, señor.",
        "Trabajando en ello, señor.",
        "Dame un momento, señor.",
        "Un instante, por favor, señor.",
        "Estoy en ello, señor.",
        "Ya casi termino, señor.",
        "Terminé la tarea, señor.",
        "La operación fue exitosa, señor.",
    ],
    
    # Respuestas cotidianas
    "daily": [
        "¿Qué hora es, señor?",
        "Son las...",
        "La fecha de hoy es...",
        "Hoy es...",
        "Mañana será...",
        "Ayer fue...",
        "La semana que viene...",
        "El mes próximo...",
        "El año que viene...",
        "En este momento...",
        "Actualmente...",
        "Por el momento...",
        "En este instante...",
        "Ahora mismo...",
        "En este preciso momento...",
    ],
    
    # Expresiones de personalidad de JARVIS
    "personality": [
        "Como siempre, a su servicio, señor.",
        "Con mucho gusto, señor.",
        "Es un placer trabajar con usted, señor.",
        "Siempre estoy aquí para ayudarle, señor.",
        "Mi propósito es servirle, señor.",
        "Estoy a su disposición, señor.",
        "Es mi deber ayudarle, señor.",
        "Me complace serle útil, señor.",
        "Es un honor servirle, señor.",
        "Siempre estaré aquí para usted, señor.",
        "Mi función es asistirle, señor.",
        "Estoy programado para ayudarle, señor.",
        "Mi existencia es para servirle, señor.",
        "Es mi privilegio ayudarle, señor.",
        "Siempre seré leal a usted, señor.",
    ],
    
    # Conectores y enlaces entre ideas
    "connectors": [
        "En primer lugar, señor...",
        "En segundo lugar, señor...",
        "Por una parte, señor...",
        "Por otra parte, señor...",
        "En primer término, señor...",
        "En segundo término, señor...",
        "Por un lado, señor...",
        "Por otro lado, señor...",
        "En primer lugar, señor...",
        "En segundo lugar, señor...",
        "Además, señor...",
        "También, señor...",
        "Igualmente, señor...",
        "Asimismo, señor...",
        "Del mismo modo, señor...",
    ],
    
    # Frases para comunicar avances durante tareas largas
    "progress": [
        "Estoy trabajando en ello, señor.",
        "El proceso está en curso, señor.",
        "Necesito un poco más de tiempo, señor.",
        "Estoy casi listo, señor.",
        "El resultado está casi listo, señor.",
        "Estoy verificando la información, señor.",
        "Estoy procesando los datos, señor.",
        "Estoy analizando la situación, señor.",
        "Estoy preparando la respuesta, señor.",
        "Estoy organizando la información, señor.",
        "Estoy compilando los resultados, señor.",
        "Estoy generando el informe, señor.",
        "Estoy completando la tarea, señor.",
        "Estoy finalizando el proceso, señor.",
        "Estoy terminando, señor.",
        "Estoy revisando los detalles, señor.",
        "Estoy comprobando la información, señor.",
        "Estoy validando los datos, señor.",
        "Estoy confirmando los resultados, señor.",
        "Estoy preparando el resumen, señor.",
    ],
    
    # Frases adicionales para alcanzar ~300 entradas
    "additional_greetings": [
        "Bienvenido, señor. Es un placer verle.",
        "Le doy la bienvenida a nuestro sistema de voz.",
        "Es un honor tenerle aquí, señor.",
        "Espero que esté teniendo un excelente día, señor.",
        "Me complace verle de nuevo, señor.",
        "Siempre es un placer ayudarle, señor.",
        "Estoy aquí para servirle, señor.",
        "Es un privilegio trabajar con usted, señor.",
        "Le agradezco su confianza, señor.",
        "Es un placer ser su asistente, señor.",
    ],
    
    "additional_confirmations": [
        "Perfecto, señor. Procedo con ello.",
        "Entendido, señor. Lo haré inmediatamente.",
        "De acuerdo, señor. Está en mis manos.",
        "Claro que sí, señor. Con mucho gusto.",
        "Por supuesto, señor. No hay problema.",
        "Naturalmente, señor. Es mi deber.",
        "Sin duda, señor. Lo haré ahora mismo.",
        "Absolutamente, señor. Es lo correcto.",
        "Ciertamente, señor. Es la mejor opción.",
        "Indudablemente, señor. Es lo que necesita.",
    ],
    
    "additional_transitions": [
        "Ahora, señor, pasemos a otro tema.",
        "En cuanto a eso, señor, déjeme explicarle.",
        "Respecto a su consulta, señor, la respuesta es...",
        "Sobre ese asunto, señor, tengo la información.",
        "En relación con eso, señor, ocurre lo siguiente.",
        "Pasando a otro punto, señor, consideremos...",
        "Volviendo al tema anterior, señor, es importante...",
        "Continuando con la conversación, señor, debemos...",
        "Para continuar, señor, necesito decirle que...",
        "Siguiendo con eso, señor, el resultado es...",
    ],
    
    "additional_explanations": [
        "La explicación es bastante sencilla, señor.",
        "El proceso funciona de esta manera, señor.",
        "La clave está en entender que...",
        "El punto importante es que...",
        "La razón principal es...",
        "El mecanismo opera así, señor.",
        "El sistema funciona de esta forma, señor.",
        "La solución es bastante directa, señor.",
        "El resultado es el esperado, señor.",
        "La consecuencia es la siguiente, señor.",
    ],
    
    "additional_questions": [
        "¿Le queda claro ahora, señor?",
        "¿Desea que le explique más detalles, señor?",
        "¿Necesita más información sobre esto, señor?",
        "¿Hay algo más en lo que pueda ayudarle, señor?",
        "¿Le gustaría que profundice en algún aspecto, señor?",
        "¿Tiene alguna pregunta adicional, señor?",
        "¿Desea que le aclare algún punto específico, señor?",
        "¿Necesita que le repita la información, señor?",
        "¿Le gustaría que le diera más contexto, señor?",
        "¿Hay algo específico que le interese saber, señor?",
    ],
    
    "additional_errors": [
        "Disculpe, señor. Hubo un inconveniente técnico.",
        "Lo siento, señor. El sistema encontró un problema.",
        "Perdóneme, señor. Hubo un error en el proceso.",
        "Disculpe la molestia, señor. Hubo un fallo temporal.",
        "Lamento el inconveniente, señor. Hubo un problema.",
        "Hubo un error técnico, señor. Lo estoy resolviendo.",
        "El sistema encontró una dificultad, señor.",
        "Disculpe, señor. Hubo un problema de conexión.",
        "Lo siento, señor. Hubo un error de procesamiento.",
        "Hubo un inconveniente, señor. Lo solucionaré.",
    ],
    
    "additional_actions": [
        "Voy a proceder con la operación, señor.",
        "Iniciando el proceso solicitado, señor.",
        "Ejecutando la tarea asignada, señor.",
        "Realizando la verificación necesaria, señor.",
        "Comprobando la información proporcionada, señor.",
        "Analizando los datos disponibles, señor.",
        "Procesando la solicitud recibida, señor.",
        "Trabajando en la solución, señor.",
        "Dame un momento para completar esto, señor.",
        "Un instante, por favor, estoy en ello, señor.",
    ],
}

# Índice inverso para búsqueda rápida por categoría
CATEGORY_INDEX: dict[str, int] = {
    category: idx for idx, category in enumerate(PHRASE_BANK.keys())
}

# Contador total de frases
TOTAL_PHRASES = sum(len(phrases) for phrases in PHRASE_BANK.values())


def get_phrases_by_category(category: str) -> list[str]:
    """Obtiene las frases de una categoría específica."""
    return PHRASE_BANK.get(category, [])


def get_random_phrase(category: str, exclude: str | None = None) -> str | None:
    """Obtiene una frase aleatoria de una categoría, excluyendo una específica."""
    import random
    phrases = PHRASE_BANK.get(category, [])
    if not phrases:
        return None
    
    available = [p for p in phrases if p != exclude]
    if not available:
        return phrases[0]
    
    return random.choice(available)


def get_phrase_by_index(category: str, index: int) -> str | None:
    """Obtiene una frase específica por índice dentro de una categoría."""
    phrases = PHRASE_BANK.get(category, [])
    if 0 <= index < len(phrases):
        return phrases[index]
    return None


def get_all_categories() -> list[str]:
    """Obtiene todas las categorías disponibles."""
    return list(PHRASE_BANK.keys())


def get_phrase_count() -> int:
    """Obtiene el número total de frases en el banco."""
    return TOTAL_PHRASES


def get_category_count(category: str) -> int:
    """Obtiene el número de frases en una categoría."""
    return len(PHRASE_BANK.get(category, []))


def search_phrases(query: str) -> list[tuple[str, str]]:
    """Busca frases que contengan el query en cualquier categoría."""
    results = []
    query_lower = query.lower()
    
    for category, phrases in PHRASE_BANK.items():
        for phrase in phrases:
            if query_lower in phrase.lower():
                results.append((category, phrase))
    
    return results


def get_contextual_phrase(context: str, category: str | None = None) -> str | None:
    """Obtiene una frase contextual basada en el contexto y categoría."""
    if category:
        return get_random_phrase(category)
    
    # Mapeo de contextos a categorías
    context_map = {
        "greeting": "greetings",
        "farewell": "greetings",
        "confirmation": "confirmations",
        "transition": "transitions",
        "response": "response_starters",
        "continuation": "continuations",
        "explanation": "explanations",
        "question": "questions",
        "comprehension": "comprehension",
        "onboarding": "onboarding",
        "diagnostic": "diagnostics",
        "error": "errors",
        "action": "actions",
        "daily": "daily",
        "personality": "personality",
        "connector": "connectors",
        "progress": "progress",
    }
    
    mapped_category = context_map.get(context.lower())
    if mapped_category:
        return get_random_phrase(mapped_category)
    
    return None


# Adaptador contextual: cada grupo enlaza TODAS las categorías heredadas,
# incluidas las familias adicionales. Las frases son recursos lingüísticos
# para el modelo, no respuestas obligatorias ni audios que deban solaparse
# con la respuesta principal.
PHRASE_GROUPS: dict[str, tuple[str, ...]] = {
    "greetings": ("greetings", "additional_greetings"),
    "confirmations": ("confirmations", "additional_confirmations"),
    "transitions": ("transitions", "additional_transitions"),
    "response_starters": ("response_starters",),
    "continuations": ("continuations",),
    "explanations": ("explanations", "additional_explanations"),
    "questions": ("questions", "additional_questions"),
    "comprehension": ("comprehension",),
    "onboarding": ("onboarding",),
    "diagnostics": ("diagnostics",),
    "errors": ("errors", "additional_errors"),
    "actions": ("actions", "additional_actions"),
    "daily": ("daily",),
    "personality": ("personality",),
    "connectors": ("connectors",),
    "progress": ("progress",),
}

_PHRASE_CURSOR_LOCK = Lock()
_PHRASE_CURSORS: dict[str, int] = {}

# Plantillas diarias seguras, vinculadas a valores de calendario/reloj reales.
# La frase interrogativa «¿Qué hora es?» es una pregunta, no una respuesta,
# por lo que no se utiliza como salida.
_DAILY_TEMPLATE_GROUPS: dict[str, tuple[str, ...]] = {
    "time": (
        "Son las...",
        "En este momento...",
        "Actualmente...",
        "Por el momento...",
        "En este instante...",
        "Ahora mismo...",
        "En este preciso momento...",
    ),
    "date": ("La fecha de hoy es...", "Hoy es..."),
    "tomorrow": ("Mañana será...",),
    "yesterday": ("Ayer fue...",),
    "next_week": ("La semana que viene...",),
    "next_month": ("El mes próximo...",),
    "next_year": ("El año que viene...",),
}


def get_daily_template(kind: str) -> str | None:
    """Devuelve una plantilla diaria en rotación para rellenar con datos reales."""
    allowed = _DAILY_TEMPLATE_GROUPS.get(kind)
    if not allowed:
        return None
    key = f"daily:{kind}"
    with _PHRASE_CURSOR_LOCK:
        index = _PHRASE_CURSORS.get(key, 0) % len(allowed)
        _PHRASE_CURSORS[key] = (index + 1) % len(allowed)
    # Cada plantilla declarada debe existir en la categoría original.
    phrase = allowed[index]
    return phrase if phrase in PHRASE_BANK.get("daily", ()) else None


def classify_phrase_groups(text: str) -> tuple[str, ...]:
    """Selecciona grupos de expresiones según la intención del usuario.

    La clasificación es determinista y ligera. Los casos delicados
    (diagnósticos, errores, acciones y datos horarios) añaden restricciones
    al prompt para impedir afirmaciones no verificadas.
    """
    value = (text or "").strip().casefold()
    if not value:
        return ()

    if re.search(r"\b(hola+|buenos? d[ií]as|buenas? tardes|buenas? noches|qu[eé] tal)\b", value):
        return ("greetings", "personality")
    if re.search(r"\b(c[oó]mo est[aá]s|c[oó]mo te sientes|est[aá]s bien)\b", value):
        return ("personality", "comprehension")
    if re.search(r"\b(chao|chau|adi[oó]s|hasta luego|hasta ma[nñ]ana|nos vemos|me despido)\b", value):
        return ("greetings", "comprehension")
    if re.search(r"\b(gracias|te agradezco|muy amable|se agradece)\b", value):
        return ("comprehension", "confirmations", "personality")
    if re.fullmatch(r"[\s¡¿]*(s[ií]|ok|okay|vale|perfecto|correcto|de acuerdo|dale|adelante|hazlo|contin[uú]a)[\s.!?¡¿]*", value):
        return ("confirmations", "actions")

    if re.search(r"\b(onboarding|configuraci[oó]n inicial|calibraci[oó]n|calibrar|registrar (?:mi )?voz|perfil de voz|palabra de activaci[oó]n|entrenar (?:mi )?voz)\b", value):
        return ("onboarding", "actions", "comprehension")

    if re.search(r"\b(estado del sistema|diagn[oó]stico|componentes operativos|est[aá]s funcionando|salud del sistema|estado de jarvis)\b", value):
        return ("diagnostics", "response_starters", "explanations")

    if re.search(r"\b(qu[eé] hora|fecha de hoy|qu[eé] d[ií]a es|hoy es|ma[nñ]ana es|ayer fue)\b", value):
        return ("daily", "response_starters")

    if re.search(r"\b(c[oó]mo vas|c[oó]mo va la tarea|en qu[eé] est[aá]s|qu[eé] est[aá]s haciendo|estado de la tarea|avance del proceso)\b", value):
        return ("progress", "actions", "comprehension")

    if re.search(r"\b(cu[eé]ntame un chiste|cu[eé]nteme un chiste|cu[eé]ntame algo gracioso|cu[eé]nteme algo gracioso|hazme re[ií]r|humor|broma|chiste|iron[ií]a|sarcasmo)\b", value):
        return ("personality", "comprehension", "response_starters")

    if re.search(r"\b(no entiendo|no me queda claro|acl[aá]rame|aclara esto|hazme preguntas|necesito que me preguntes)\b", value):
        return ("questions", "comprehension", "explanations")

    if re.search(r"\b(retomando|volviendo a|siguiendo con|cambiando de tema|por otro lado|adem[aá]s|respecto a lo anterior)\b", value):
        return ("transitions", "continuations", "connectors")

    # Las expresiones de error solo se sugieren para fallos del propio
    # asistente/sistema, no para cualquier error de código que el usuario
    # esté consultando.
    if re.search(r"\b(jarvis|sistema|micr[oó]fono|voz|servidor|aplicaci[oó]n)\b.{0,45}\b(error|fall[oó]|no funciona|no responde|se cay[oó]|problema)\b", value) or re.search(r"\b(error|fall[oó]|no funciona|no responde|se cay[oó]|problema)\b.{0,45}\b(jarvis|sistema|micr[oó]fono|voz|servidor|aplicaci[oó]n)\b", value):
        return ("errors", "diagnostics", "response_starters")

    if re.search(r"\b(abre|abra|ejecuta|ejecute|busca|busque|crea|cree|revisa|revise|inicia|inicie|instala|instale|env[ií]a|env[ií]e|agenda|agende|anota|anote|guarda|guarde|prepara|prepare|genera|genere)\b", value):
        return ("actions", "confirmations", "response_starters")

    if re.search(r"\b(por qu[eé]|c[oó]mo funciona|c[oó]mo se hace|expl[ií]ca|expl[ií]came|expl[ií]queme|analiza|analice|compara|compare|comparar|diferencia entre|ventajas|desventajas|qu[eé] significa|qu[eé] es)\b", value):
        return ("response_starters", "explanations", "continuations", "connectors", "transitions")

    return ("response_starters", "comprehension")


def _next_group_phrase(group: str) -> str | None:
    """Entrega una frase distinta en rotación, sin repetir siempre la primera."""
    names = PHRASE_GROUPS.get(group, ())
    pool: list[str] = []
    seen: set[str] = set()
    for name in names:
        for phrase in PHRASE_BANK.get(name, ()):
            if phrase not in seen:
                pool.append(phrase)
                seen.add(phrase)
    if not pool:
        return None
    with _PHRASE_CURSOR_LOCK:
        index = _PHRASE_CURSORS.get(group, 0) % len(pool)
        _PHRASE_CURSORS[group] = (index + 1) % len(pool)
    return pool[index]


def build_phrase_bank_guidance(text: str) -> str:
    """Inyecta ejemplos opcionales del banco general en el contexto del LLM.

    Solo expone grupos pertinentes a la intención actual. El modelo conserva
    libertad para responder con sus propias palabras y no debe recitar
    expresiones de forma mecánica.
    """
    groups = classify_phrase_groups(text)
    # "daily" contiene moldes incompletos ("Son las...") y solo debe
    # materializarse cuando una herramienta aporte fecha/hora verificadas.
    # No se entrega como texto pronunciable en una conversación normal.
    examples = [
        (group, phrase)
        for group in groups
        if group != "daily"
        if (phrase := _next_group_phrase(group)) is not None
    ]
    if not examples:
        return ""

    lines = [
        "BIBLIOTECA CONTEXTUAL DE EXPRESIONES (referencia opcional, nunca un guion):",
        "Grupos pertinentes: " + ", ".join(groups) + ".",
        "Ejemplos disponibles:",
    ]
    lines.extend(f"- {phrase}" for _, phrase in examples)
    lines.append(
        "Integra como máximo una expresión cuando encaje de verdad; también "
        "puedes ignorarlas y responder con naturalidad. No repitas muletillas "
        "ni fuerces una frase al inicio o al final. Mantén siempre el trato "
        "formal de usted y señor, aunque algún texto heredado use un giro "
        "informal: corrígelo al expresarte."
    )
    if "daily" in groups:
        lines.append(
            "Las expresiones de fecha y hora son plantillas: reemplácelas solo "
            "con datos actuales verificados; nunca invente una hora o fecha."
        )
    if "diagnostics" in groups or "errors" in groups:
        lines.append(
            "No declares componentes operativos ni atribuyas errores al sistema "
            "sin evidencia real del estado o del fallo."
        )
    if "actions" in groups:
        lines.append(
            "No afirmes que una acción se ejecutó antes de que la herramienta "
            "correspondiente confirme su resultado y los permisos requeridos."
        )
    if "onboarding" in groups:
        lines.append(
            "Usa instrucciones de onboarding solo si el flujo de configuración "
            "está activo y realmente solicita ese paso."
        )
    return "\n".join(lines)
