"""Catálogo único de expresiones de JARVIS, agrupadas por uso conversacional."""

from __future__ import annotations

PHRASE_BANK: dict[str, list[str]] = {
    "wake": [
        "Aquí estoy, señor.",
        "A sus órdenes, señor.",
        "Dígame, ¿qué necesita?",
        "Lo escucho, señor.",
        "Presente, señor.",
        "¿Sí, señor?",
        "Aquí estoy. Lo escucho.",
        "A su servicio.",
        "Le escucho.",
        "¿En qué puedo ayudarle, señor?"
    ],
    "progress": [
        "Un momento, señor.",
        "Permítame un instante, señor.",
        "Enseguida, señor.",
        "Un instante, por favor."
    ],
    "technical": [
        "Déjeme revisar ese detalle, señor.",
        "Un momento para revisar la parte técnica.",
        "Permítame revisar la pregunta, señor."
    ],
    "complex": [
        "Déjeme ordenar las ideas, señor.",
        "Un momento para comparar los detalles.",
        "Estoy preparando la explicación, señor."
    ],
    "task": [
        "Entendí la solicitud, señor.",
        "Permítame revisar lo que me pide.",
        "Recibí su petición, señor."
    ],
    "casual": [
        "Déjeme pensarlo, señor.",
        "Un segundo, señor.",
        "Permítame pensarlo un instante."
    ],
    "humor": [
        "Con gusto, señor. Déjeme elegir una buena.",
        "Un instante, señor. Estoy afinando el remate.",
        "Permítame una pausa dramática, señor."
    ],
    "dry_humor": [
        "Un momento, señor. Hasta la ironía requiere puntualidad.",
        "Permítame elegir mis palabras, señor. Y mi tono.",
        "Entendido, señor. Seré debidamente británico."
    ],
    "dark_humor": [
        "Déjeme elegir el tono, señor.",
        "Un momento, señor. Esta requiere tacto.",
        "Permítame preparar el remate, señor."
    ],
    "farewells": [
        "Hasta luego, señor.",
        "Que tenga un buen día, señor.",
        "Nos vemos pronto, señor.",
        "Fue un placer ayudarle, señor.",
        "Hasta la próxima, señor."
    ],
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
        "Le doy la bienvenida a nuestro sistema."
    ],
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
        "Ciertamente, señor."
    ],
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
        "Ahora, señor, pasemos a otro tema.",
        "En cuanto a eso, señor, déjeme explicarle.",
        "Respecto a su consulta, señor, la respuesta es...",
        "Sobre ese asunto, señor, tengo la información.",
        "En relación con eso, señor, ocurre lo siguiente.",
        "Pasando a otro punto, señor, consideremos...",
        "Volviendo al tema anterior, señor, es importante...",
        "Continuando con la conversación, señor, debemos...",
        "Para continuar, señor, necesito decirle que...",
        "Siguiendo con eso, señor, el resultado es..."
    ],
    "response_starters": [
        "La respuesta es sencilla, pero hay un aspecto que conviene explicar.",
        "Por supuesto, señor. Déjeme comprobarlo.",
        "Hay un detalle importante que debemos considerar.",
        "En este caso, lo que ocurre es lo siguiente...",
        "Déjeme verificar eso para usted, señor.",
        "Tengo la información que necesita, señor.",
        "Permítame explicarle, señor.",
        "Le explico, señor.",
        "La situación es la siguiente, señor.",
        "Lo que sucede es esto, señor.",
        "El resultado es el siguiente, señor."
    ],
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
        "En resumen, señor..."
    ],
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
        "La explicación es bastante sencilla, señor.",
        "El proceso funciona de esta manera, señor.",
        "La clave está en entender que...",
        "El punto importante es que...",
        "La razón principal es...",
        "El mecanismo opera así, señor.",
        "El sistema funciona de esta forma, señor.",
        "La solución es bastante directa, señor.",
        "El resultado es el esperado, señor.",
        "La consecuencia es la siguiente, señor."
    ],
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
        "¿Le queda claro ahora, señor?",
        "¿Desea que le explique más detalles, señor?",
        "¿Le gustaría que profundice en algún aspecto, señor?",
        "¿Tiene alguna pregunta adicional, señor?",
        "¿Desea que le aclare algún punto específico, señor?",
        "¿Necesita que le repita la información, señor?",
        "¿Le gustaría que le diera más contexto, señor?",
        "¿Hay algo específico que le interese saber, señor?"
    ],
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
        "Interesante, señor."
    ],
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
        "El proceso está casi completo, señor."
    ],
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
        "El sistema está operativo, señor."
    ],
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
        "Hubo un problema, pero estoy trabajando en ello, señor."
    ],
    "completed": [
        "Terminé la tarea, señor.",
        "La operación fue exitosa, señor.",
        "La tarea quedó completada, señor."
    ],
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
        "Deme un momento, señor.",
        "Un instante, por favor, señor.",
        "Estoy en ello, señor."
    ],
    "daily": [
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
        "En este preciso momento..."
    ],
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
        "Siempre seré leal a usted, señor."
    ],
    "connectors": [
        "En primer lugar, señor...",
        "En segundo lugar, señor...",
        "Por una parte, señor...",
        "Por otra parte, señor...",
        "En primer término, señor...",
        "En segundo término, señor...",
        "Por un lado, señor...",
        "También, señor...",
        "Igualmente, señor...",
        "Asimismo, señor...",
        "Del mismo modo, señor..."
    ],
    "interruption": [
        "Lo escucho. ¿Qué quería agregar?",
        "Dígame, señor.",
        "Adelante, lo escucho.",
    ],
    "memory_pending": [
        "¿Quiere que lo recuerde, señor?",
        "¿Desea guardar ese dato para otra conversación?",
        "¿Me confirma que puedo guardarlo?",
        "¿Le gustaría que recuerde esa preferencia?",
    ],
    "memory_saved": [
        "Ya quedó guardado, señor.",
        "He guardado esa preferencia.",
        "Su recuerdo quedó registrado, señor.",
        "La información quedó guardada para otra conversación.",
    ],
    "browser_active": [
        "Sí, señor. Hay una navegación en curso.",
        "El navegador está trabajando en su solicitud, señor.",
        "Sí, señor. La consulta sigue en curso."
    ],
    "browser_idle": [
        "En este momento no estoy navegando, señor.",
        "Ahora mismo no hay una búsqueda en curso.",
        "El navegador está en reposo, señor."
    ],
    "browser_unknown": [
        "Aún no tengo confirmado el estado del navegador, señor.",
        "No he podido comprobar si la navegación sigue activa.",
        "No puedo confirmar el estado de esa búsqueda, señor."
    ]
}

ALL_PHRASES = tuple(phrase for phrases in PHRASE_BANK.values() for phrase in phrases)
CATALOG_TEXT = frozenset(ALL_PHRASES)

# Índice inverso para búsqueda rápida por categoría
CATEGORY_INDEX: dict[str, int] = {
    category: idx for idx, category in enumerate(PHRASE_BANK.keys())
}

# Contador total de frases
TOTAL_PHRASES = sum(len(phrases) for phrases in PHRASE_BANK.values())


def get_phrases_by_category(category: str) -> list[str]:
    """Obtiene las frases de una categoría específica."""
    return PHRASE_BANK.get(category.removeprefix("additional_"), [])


def get_random_phrase(category: str, exclude: str | None = None) -> str | None:
    """Obtiene una frase aleatoria de una categoría, excluyendo una específica."""
    import random
    phrases = get_phrases_by_category(category)
    if not phrases:
        return None
    
    available = [p for p in phrases if p != exclude]
    if not available:
        return phrases[0]
    
    return random.choice(available)


def get_phrase_by_index(category: str, index: int) -> str | None:
    """Obtiene una frase específica por índice dentro de una categoría."""
    phrases = get_phrases_by_category(category)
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
    return len(get_phrases_by_category(category))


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
        "farewell": "farewells",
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
    
    mapped_category = context_map.get(context.lower(), context.lower())
    if mapped_category:
        return get_random_phrase(mapped_category)
    
    return None
