import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from backend.brain.segmenter import semantic_fragments
from backend.voice.stt.whisper import FasterWhisperSTT


class ConversationLatencyTests(unittest.TestCase):
    def setUp(self):
        self.stt = FasterWhisperSTT()
        self.stt._model = Mock()
        self.audio = np.ones(32000, dtype=np.float32)

    @staticmethod
    def decoded(text, confidence):
        return iter([SimpleNamespace(text=text, avg_logprob=confidence, compression_ratio=1.0)]), None

    def test_clear_question_decodes_only_once(self):
        self.stt._model.transcribe.return_value = self.decoded("mi pregunta", -0.25)
        self.assertEqual(self.stt.transcribe_conversation(self.audio, sample_rate=16000, initial_prompt="es"),
                         "mi pregunta")
        call = self.stt._model.transcribe.call_args
        self.assertEqual(call.kwargs["beam_size"], 1)
        self.assertEqual(call.args[0].size, 32000)
        self.assertEqual(self.stt._model.transcribe.call_count, 1)

    def test_uncertain_question_repeats_with_configured_precision(self):
        self.stt._model.transcribe.side_effect = [self.decoded("duda", -1.4), self.decoded("con certeza", -0.2)]
        text = self.stt.transcribe_conversation(self.audio[:4000], sample_rate=16000, initial_prompt="es")
        self.assertEqual(text, "con certeza")
        self.assertEqual([c.kwargs["beam_size"] for c in self.stt._model.transcribe.call_args_list], [1, 5])
        self.assertGreater(self.stt._model.transcribe.call_args.args[0].size, 4000)

    def test_wake_keeps_precise_decoder(self):
        self.stt._model.transcribe.return_value = self.decoded("Yarbis", -0.25)
        self.stt.transcribe(self.audio[:4000], sample_rate=16000)
        self.assertEqual(self.stt._model.transcribe.call_args.kwargs["beam_size"], 5)

    def test_first_sentence_delivered_before_next_delta(self):
        async def check():
            resume = asyncio.Event()
            async def tokens():
                yield "Me alegra escucharlo, señor. El"
                await resume.wait()
                yield " cielo es azul."
            stream = semantic_fragments(tokens())
            first = await asyncio.wait_for(anext(stream), 1)
            self.assertEqual(first, "Me alegra escucharlo, señor.")
            resume.set()
            self.assertEqual([s async for s in stream], ["El cielo es azul."])
        asyncio.run(check())
