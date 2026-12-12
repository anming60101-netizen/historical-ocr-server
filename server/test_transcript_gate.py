"""Unit tests for the source-audio 16-video completion gate."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile
from verify_16_transcript_completion import EXPECTED, analyze, lex

class GateTests(unittest.TestCase):
    def test_known_ids_are_unique_and_complete(self):
        self.assertEqual(len(EXPECTED), 16)
        self.assertEqual(len(set(EXPECTED)), 16)

    def test_punctuation_preserves_lexical_contents(self):
        self.assertEqual(lex("胡锦涛，1989年。"), lex("胡锦涛 1989年"))

    def make_zip(self, folder, video_id, end=30.0, duration=30.0):
        path=Path(folder)/"sample.zip"
        segments=[
            {"start":0.0,"end":10.0,"text":"历史与发展"},
            {"start":10.0,"end":20.0,"text":"历史与发展"},
            {"start":20.0,"end":end,"text":"历史与发展"}]
        data={"metadata":{"video_id":video_id},"segments":segments}
        audit={"source_duration":duration,"last_segment_end":end,"segments":3,"audio_bytes":1024}
        with zipfile.ZipFile(path,"w") as z:
            z.writestr("audit.json",json.dumps(audit))
            z.writestr("segments.json",json.dumps(data,ensure_ascii=False))
            z.writestr("transcript.txt","历史与发展\n历史与发展\n历史与发展\n")
            z.writestr("transcript.md","# 自动识别历史与发展")
            z.writestr("transcript.srt","1\n00:00:00,000 --> 00:00:10,000\n历史与发展\n")
        return path

    def test_fake_audio_archive_is_parsed_but_repetition_is_flagged(self):
        with TemporaryDirectory() as t:
            vid=EXPECTED[0]
            got,details=analyze(self.make_zip(t,vid))
            self.assertEqual(got,vid)
            self.assertEqual(len(details["asr_repeat_loops"]),1)

    def test_audio_end_gap_is_rejected(self):
        with TemporaryDirectory() as t:
            with self.assertRaisesRegex(ValueError,"audio ends"):
                analyze(self.make_zip(t,EXPECTED[0],end=10.0,duration=50.0))

    def test_wrong_video_id_is_rejected(self):
        with TemporaryDirectory() as t:
            with self.assertRaisesRegex(ValueError,"unexpected video_id"):
                analyze(self.make_zip(t,"not-real-id"))

if __name__=="__main__":
    unittest.main()
