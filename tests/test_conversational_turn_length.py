"""La captura de una explicación conserva una pausa y la pregunta final."""
import unittest

import numpy as np
from backend.voice.vad.detector import VoiceActivityDetector


class ConversationTurns(unittest.TestCase):
    def events(self, spans, conversational):
        vad = VoiceActivityDetector()
        ends = []
        for frames, level in spans:
            block = np.full(160, level, dtype=np.float32)
            for _ in range(frames):
                event, audio = vad.process(block, conversational=conversational)
                if event == "speech_end":
                    ends.append(audio)
        return ends

    def test_background_pause_and_final_question_form_one_turn(self):
        ends = self.events([(2200, 0.1), (100, 0), (400, 0.2), (160, 0)], True)
        self.assertEqual(len(ends), 1)
        self.assertEqual(np.count_nonzero(ends[0] > 0.15), 400 * 160)
        self.assertEqual(np.count_nonzero(ends[0]), 2600 * 160)

    def test_short_question_keeps_original_endpoint(self):
        self.assertEqual(len(self.events([(100, 0.1), (95, 0)], True)), 1)

    def test_standby_keeps_original_cap(self):
        self.assertEqual(len(self.events([(2100, 0.1)], False)), 1)
