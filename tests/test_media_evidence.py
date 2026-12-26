import unittest
from scripts.media_evidence import extract_semantic_trade_evidence, normalize_text

class MediaEvidenceVocabularyTests(unittest.TestCase):
    def test_persian_variants_and_digits(self):
        result = extract_semantic_trade_evidence("فروش شکر کارتنی، هر باکس ۱۲ عدد، بار تریلی")
        self.assertIn("carton", result["concepts"])
        self.assertIn("box", result["concepts"])
        self.assertIn("truckload", result["concepts"])
        self.assertEqual(normalize_text("كارتنی ۱۲"), "کارتنی 12")

    def test_finglish_and_bulk_terms(self):
        result = extract_semantic_trade_evidence("pakhsh sugar wholesale 20 ton")
        self.assertIn("distribution", result["concepts"])
        self.assertIn("wholesale_intent", result["concepts"])
        self.assertIn("tonnage", result["concepts"])

    def test_provenance_survives(self):
        result = extract_semantic_trade_evidence(
            "تناژ بالا", modality="video_audio_transcript",
            source_ref="https://example.test/clip.mp4",
            timestamp_start=12.5, timestamp_end=15.0,
            extractor="asr:test", extractor_confidence=0.81
        )
        item = result["evidence"][0]
        self.assertEqual(item["modality"], "video_audio_transcript")
        self.assertEqual(item["timestamp_start"], 12.5)
        self.assertTrue(item["claim_only"])

    def test_no_invented_quantity_from_truck_word(self):
        result = extract_semantic_trade_evidence("بار تریلی")
        self.assertIn("truckload", result["concepts"])
        self.assertNotIn("tonnage", result["concepts"])

if __name__ == "__main__":
    unittest.main()
