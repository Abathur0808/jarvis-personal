import pytest

from backend.voice.tts.fish_speech_text import fish_speech_text


@pytest.mark.parametrize(("raw", "expected"), [
    ("Señor, Cobreloa es un club chileno.", "Señor, Cobreloa es un club chileno."),
    ("**Identidad y símbolos**\n- **Colores:** naranja.", "Identidad y símbolos Colores: naranja."),
    ("2\u202f400 metros, 1977.", "2 400 metros, 1977."),
    ("- **Apodo:** Los Zorros.", "Apodo: Los Zorros."),
    ("Texto. - **Historia:** otra frase.", "Texto. Historia: otra frase."),
    ("[Cobreloa](https://example.com/) [1]", "Cobreloa"),
    ("Visite https://example.com. Gracias.", "Visite. Gracias."),
    ("<|speaker:1|> Señor, [en calma] continuemos.", "Señor, en calma continuemos."),
    ("** --- \u200b", ""),
    ("**Yarbis**, ¡aquí estoy!", "Yarbis, ¡aquí estoy!"),
    ("3,14 y 1.000 CLP", "3,14 y 1.000 CLP"),
    ("R-2, C++, 10 - 5.", "R-2, C++, 10 - 5."),
])
def test_speech_cleanup(raw, expected):
    actual = fish_speech_text(raw)
    assert actual == expected
    assert fish_speech_text(actual) == actual
