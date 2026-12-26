import json
from pathlib import Path
import sys
import unittest

ENGINE = Path(__file__).resolve().parents[1] / "ImageCollector/Resources/Engine"
sys.path.insert(0, str(ENGINE))
import image_download
import localization
from waiting_preview_states import states


class WaitingPreviewTests(unittest.TestCase):
    def test_localized_preview_events_arrive_fully_formatted(self):
        for language in ("ja", "en"):
            with self.subTest(language=language):
                strings = localization.load_strings(language)
                payload = states(strings, image_download.TIMEOUT_SECONDS, image_download.MAX_ATTEMPTS)
                decoded = [[json.loads(event) for event in stage] for stage in payload]
                self.assertEqual([stage[-1]["state"] for stage in decoded], ["downloading", "retrying", "downloading"])
                self.assertEqual(decoded[1][-1]["message"], strings["activity.retrying"])
                self.assertIn("slow.example.test", decoded[1][-1]["detail"])
                self.assertIn("2/2", decoded[1][-1]["detail"])
                self.assertEqual(decoded[2][0]["state"], "host_skipped")
                self.assertIn("slow.example.test", decoded[2][0]["detail"])
                self.assertIn("photos.example.test", decoded[2][-1]["detail"])
                for stage in decoded:
                    for event in stage:
                        self.assertIsInstance(event["message"], str)
                        self.assertNotIn("%s", event["detail"])
                        self.assertNotIn("%d", event["detail"])
