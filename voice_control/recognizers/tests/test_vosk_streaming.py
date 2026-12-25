"""
Tests for VoskStreamingRecognizer.

Tests the Vosk streaming recognition functionality.
"""

import unittest
from unittest.mock import MagicMock, patch, PropertyMock
import sys
import queue
import json
import time

# Mock Vosk module BEFORE importing the recognizer
mock_vosk = MagicMock()
mock_model = MagicMock()
mock_recognizer = MagicMock()

mock_vosk.Model.return_value = mock_model
mock_vosk.KaldiRecognizer.return_value = mock_recognizer
mock_vosk.SetLogLevel = MagicMock()

previous_vosk_module = sys.modules.get("vosk")
sys.modules["vosk"] = mock_vosk
try:
    # Import with the optional dependency stubbed, then immediately restore the
    # process-wide module registry so collection cannot affect unrelated tests.
    from voice_control.recognizers.vosk_streaming_recognizer import (
        VoskStreamingRecognizer,
    )
finally:
    if previous_vosk_module is None:
        sys.modules.pop("vosk", None)
    else:
        sys.modules["vosk"] = previous_vosk_module


class TestVoskStreamingRecognizer(unittest.TestCase):
    """Tests for VoskStreamingRecognizer."""

    def setUp(self):
        """Preparing the test environment."""
        # Reset mocks
        mock_vosk.reset_mock()
        mock_model.reset_mock()
        mock_recognizer.reset_mock()

        # Setup mock return values
        mock_vosk.Model.return_value = mock_model
        mock_vosk.KaldiRecognizer.return_value = mock_recognizer

        # Mock os.path.exists to return True for model path
        self.patcher = patch("os.path.exists", return_value=True)
        self.mock_exists = self.patcher.start()
        self.vosk_available_patcher = patch(
            "voice_control.recognizers.vosk_streaming_recognizer.VOSK_AVAILABLE",
            True,
        )
        self.kaldi_patcher = patch(
            "voice_control.recognizers.vosk_streaming_recognizer.KaldiRecognizer",
            mock_vosk.KaldiRecognizer,
        )
        self.set_log_level_patcher = patch(
            "voice_control.recognizers.vosk_streaming_recognizer.SetLogLevel",
            mock_vosk.SetLogLevel,
        )
        self.vosk_available_patcher.start()
        self.kaldi_patcher.start()
        self.set_log_level_patcher.start()
        self.manager_patcher = patch(
            "voice_control.recognizers.vosk_streaming_recognizer.VoskModelManager"
        )
        self.mock_manager_cls = self.manager_patcher.start()
        self.mock_manager = MagicMock()
        self.mock_manager.current_model = mock_model
        self.mock_manager.load_model.return_value = True
        self.mock_manager_cls.return_value = self.mock_manager

        self.config = {
            "model_path": r"C:\path\to\vosk-model",
            "sample_rate": 16000,
            "language": "ru",
        }

        self.recognizer = VoskStreamingRecognizer(self.config)

    def tearDown(self):
        """Cleanup after the test."""
        self.manager_patcher.stop()
        self.set_log_level_patcher.stop()
        self.kaldi_patcher.stop()
        self.vosk_available_patcher.stop()
        self.patcher.stop()
        if hasattr(self, "recognizer"):
            try:
                self.recognizer.stop_streaming_session()
            except Exception:
                pass

    def test_init(self):
        """Test of recognizer initialization."""
        self.assertEqual(self.recognizer.model_path, r"C:\path\to\vosk-model")
        self.assertEqual(self.recognizer.sample_rate, 16000)
        self.assertTrue(self.recognizer.supports_streaming)
        self.assertIsNotNone(self.recognizer._chunk_queue)
        self.mock_manager.load_model.assert_called_once_with(
            r"C:\path\to\vosk-model",
            parent_widget=None,
            show_dialog=True,
        )
        mock_vosk.SetLogLevel.assert_called_with(-1)

    def test_init_requires_explicit_model_path(self):
        """Vosk model path must come from settings/dependency manager."""
        self.mock_manager.load_model.reset_mock()

        with self.assertRaises(ValueError):
            VoskStreamingRecognizer({"sample_rate": 16000})

        self.mock_manager.load_model.assert_not_called()

    def test_init_model_not_found(self):
        """Test of the error when the model directory is missing."""
        self.mock_exists.return_value = False
        with self.assertRaises(FileNotFoundError):
            VoskStreamingRecognizer({"model_path": "/nonexistent/path"})

    def test_supports_streaming(self):
        """Test of the supports_streaming property."""
        self.assertTrue(self.recognizer.supports_streaming)

    def test_submit_chunk(self):
        """Test of sending a chunk to the queue."""
        chunk = b"audio_data_chunk"
        self.recognizer.submit_chunk(chunk)
        self.assertEqual(self.recognizer._chunk_queue.get(), chunk)

    def test_submit_chunk_empty(self):
        """Test that empty chunks are ignored."""
        self.recognizer.submit_chunk(b"")
        self.assertTrue(self.recognizer._chunk_queue.empty())

        self.recognizer.submit_chunk(None)
        self.assertTrue(self.recognizer._chunk_queue.empty())

    def test_submit_chunk_overflow(self):
        """Test of queue overflow handling."""
        max_size = self.recognizer._chunk_queue.maxsize

        # Fill the queue
        for i in range(max_size):
            self.recognizer._chunk_queue.put(b"old")

        # Submit one more
        new_chunk = b"new_chunk"
        self.recognizer.submit_chunk(new_chunk)

        # The new chunk should be in the queue
        items = []
        while not self.recognizer._chunk_queue.empty():
            items.append(self.recognizer._chunk_queue.get())

        self.assertIn(new_chunk, items)

    @patch("threading.Thread")
    def test_start_streaming_session(self, mock_thread_cls):
        """Test of starting a streaming session."""
        mock_thread = MagicMock()
        mock_thread.is_alive.return_value = False
        mock_thread_cls.return_value = mock_thread

        self.recognizer.start_streaming_session()

        # Check that KaldiRecognizer was created
        mock_vosk.KaldiRecognizer.assert_called()

        # Check that thread was started
        mock_thread.start.assert_called_once()
        self.assertFalse(self.recognizer._stream_stop)

    @patch("threading.Thread")
    def test_start_streaming_session_idempotent(self, mock_thread_cls):
        """Test that a repeated start does not create a new thread."""
        mock_thread = MagicMock()
        mock_thread.is_alive.return_value = True
        mock_thread_cls.return_value = mock_thread

        self.recognizer._stream_thread = mock_thread

        self.recognizer.start_streaming_session()

        # Thread should not have been started again
        mock_thread.start.assert_not_called()

    def test_stop_streaming_session(self):
        """Test of stopping the streaming session."""
        # Setup: create a mock thread
        mock_thread = MagicMock()
        mock_thread.is_alive.return_value = False
        self.recognizer._stream_thread = mock_thread
        self.recognizer._stream_stop = False

        # Setup recognizer mock
        mock_recognizer.FinalResult.return_value = '{"text": "final text"}'
        self.recognizer._recognizer = mock_recognizer

        self.recognizer.stop_streaming_session()

        self.assertTrue(self.recognizer._stream_stop)
        mock_thread.join.assert_called()

        # Check that empty chunk was added to unblock queue
        # Queue might have the empty chunk
        try:
            chunk = self.recognizer._chunk_queue.get_nowait()
            self.assertEqual(chunk, b"")
        except queue.Empty:
            pass  # OK if queue was processed

    def test_callbacks_registration(self):
        """Test of callback registration."""
        partial_cb = MagicMock()
        final_cb = MagicMock()
        error_cb = MagicMock()

        self.recognizer.add_partial_callback(partial_cb)
        self.recognizer.add_final_callback(final_cb)
        self.recognizer.add_error_callback(error_cb)

        # Test emit methods
        self.recognizer._emit_partial(["partial text"])
        partial_cb.assert_called_once_with(["partial text"])

        self.recognizer._emit_final(["final text"])
        final_cb.assert_called_once_with(["final text"])

        self.recognizer._emit_error("error message")
        error_cb.assert_called_once_with("error message")

    def test_get_accumulated_text(self):
        """Test of final text accumulation."""
        self.recognizer._accumulated_text = ["Hello", "World"]
        self.assertEqual(self.recognizer.get_accumulated_text(), "Hello World")

        self.recognizer._accumulated_text = []
        self.assertEqual(self.recognizer.get_accumulated_text(), "")

    def test_extract_words(self):
        """Test of extracting word information."""
        result = {
            "text": "hello world",
            "result": [
                {"word": "hello", "start": 0.0, "end": 0.5, "conf": 0.95},
                {"word": "world", "start": 0.6, "end": 1.0, "conf": 0.98},
            ],
        }

        words = VoskStreamingRecognizer._extract_words(result)

        self.assertEqual(len(words), 2)
        self.assertEqual(words[0]["word"], "hello")
        self.assertEqual(words[0]["start_time"], 0.0)
        self.assertEqual(words[0]["end_time"], 0.5)
        self.assertEqual(words[0]["confidence"], 0.95)

    def test_extract_words_empty(self):
        """Test of extracting words from an empty result."""
        result = {"text": "hello"}
        words = VoskStreamingRecognizer._extract_words(result)
        self.assertEqual(words, [])

    def test_static_methods(self):
        """Test of static methods."""
        languages = VoskStreamingRecognizer.get_supported_languages()
        self.assertIsInstance(languages, list)
        self.assertTrue(any(l["code"] == "ru" for l in languages))

        models = VoskStreamingRecognizer.get_available_models()
        self.assertIsInstance(models, list)

        schema = VoskStreamingRecognizer.get_config_schema()
        self.assertIn("model_path", schema["properties"])
        self.assertIn("model_path", schema["required"])

        requirements = VoskStreamingRecognizer.get_audio_format_requirements()
        self.assertIn("formats", requirements)

    def test_cleanup(self):
        """Test of releasing resources."""
        self.recognizer._recognizer = mock_recognizer
        self.recognizer._model = mock_model

        self.recognizer.cleanup()

        self.assertIsNone(self.recognizer._model)


class TestVoskStreamingIntegration(unittest.TestCase):
    """Integration tests (require a real Vosk model)."""

    @unittest.skip("Требует реальную модель Vosk")
    def test_real_streaming(self):
        """Test of real streaming recognition."""
        # This test can be enabled when a real model is available
        config = {"model_path": "path/to/real/model", "sample_rate": 16000}
        recognizer = VoskStreamingRecognizer(config)

        partial_results = []
        final_results = []

        recognizer.add_partial_callback(lambda x: partial_results.extend(x))
        recognizer.add_final_callback(lambda x: final_results.extend(x))

        recognizer.start_streaming_session()

        # Submit some audio chunks...
        # recognizer.submit_chunk(audio_data)

        time.sleep(1)
        recognizer.stop_streaming_session()

        # Verify results
        self.assertTrue(len(final_results) > 0 or len(partial_results) > 0)


if __name__ == "__main__":
    unittest.main()
