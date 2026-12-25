import unittest
from unittest.mock import MagicMock, patch

mock_grpc = MagicMock()
mock_stt_pb2 = MagicMock()
mock_stt_service_pb2_grpc = MagicMock()

# Patch only recognizer-owned SDK references during each test. Replacing
# global SDK modules at collection time corrupts unrelated provider tests.
from voice_control.recognizers.yandex_streaming_recognizer import (
    YandexStreamingRecognizer,
)


class TestYandexStreamingRecognizer(unittest.TestCase):
    def setUp(self):
        self.config = {
            "api_key": "test_key",  # pragma: allowlist secret
            "language_code": "ru-RU",
            "sample_rate_hertz": 16000,
        }
        # Reset mocks
        mock_grpc.reset_mock()
        mock_stt_pb2.reset_mock()
        mock_stt_service_pb2_grpc.reset_mock()
        self.grpc_patcher = patch(
            "voice_control.recognizers.yandex_streaming_recognizer.grpc",
            mock_grpc,
        )
        self.stt_pb2_patcher = patch(
            "voice_control.recognizers.yandex_streaming_recognizer.stt_pb2",
            mock_stt_pb2,
        )
        self.stt_service_patcher = patch(
            "voice_control.recognizers.yandex_streaming_recognizer.stt_service_pb2_grpc",
            mock_stt_service_pb2_grpc,
        )
        self.grpc_patcher.start()
        self.stt_pb2_patcher.start()
        self.stt_service_patcher.start()

        # Setup Stub mock
        self.mock_stub = MagicMock()
        mock_stt_service_pb2_grpc.RecognizerStub.return_value = self.mock_stub

        self.recognizer = YandexStreamingRecognizer(self.config)

    def tearDown(self):
        self.stt_service_patcher.stop()
        self.stt_pb2_patcher.stop()
        self.grpc_patcher.stop()

    def test_init(self):
        """Test initialization and inheritance."""
        self.assertEqual(self.recognizer.api_key, "test_key")
        self.assertTrue(self.recognizer.supports_streaming)
        self.assertIsNotNone(self.recognizer._chunk_queue)
        mock_stt_service_pb2_grpc.RecognizerStub.assert_called_once()

    def test_submit_chunk(self):
        """Test submitting chunks to the queue."""
        chunk = b"audio_data"
        self.recognizer.submit_chunk(chunk)
        self.assertEqual(self.recognizer._chunk_queue.get(), chunk)

    def test_submit_chunk_overflow(self):
        """Test queue overflow handling."""
        # Fill the queue
        max_size = self.recognizer._chunk_queue.maxsize
        for i in range(max_size):
            self.recognizer._chunk_queue.put(b"old")

        # Submit one more
        new_chunk = b"new"
        self.recognizer.submit_chunk(new_chunk)

        # Check that we can get items and eventually get the new one
        items = []
        while not self.recognizer._chunk_queue.empty():
            items.append(self.recognizer._chunk_queue.get())

        self.assertIn(new_chunk, items)
        self.assertEqual(items[-1], new_chunk)

    @patch("threading.Thread")
    def test_start_streaming_session(self, mock_thread_cls):
        """Test starting the streaming thread."""
        mock_thread = MagicMock()
        mock_thread_cls.return_value = mock_thread

        self.recognizer.start_streaming_session()

        mock_thread_cls.assert_called_once()
        mock_thread.start.assert_called_once()
        self.assertFalse(self.recognizer._stream_stop)

        # Test idempotency
        self.recognizer._stream_thread = mock_thread
        mock_thread.is_alive.return_value = True
        self.recognizer.start_streaming_session()
        # Should not call start again
        mock_thread.start.assert_called_once()

    def test_stop_streaming_session(self):
        """Test stopping the streaming session."""
        # Mock the thread
        mock_thread = MagicMock()
        self.recognizer._stream_thread = mock_thread
        self.recognizer._stream_stop = False

        self.recognizer.stop_streaming_session()

        self.assertTrue(self.recognizer._stream_stop)
        mock_thread.join.assert_called()

        # Verify that it tries to unblock the queue
        self.assertFalse(self.recognizer._chunk_queue.empty())
        self.assertEqual(self.recognizer._chunk_queue.get(), b"")

    def test_streaming_logic_flow(self):
        """Test the generator and processing logic (simulated)."""
        # 1. Test _gen_requests_live
        self.recognizer._stream_stop = False
        self.recognizer._chunk_queue.put(b"chunk1")
        self.recognizer._chunk_queue.put(b"chunk2")

        gen = self.recognizer._gen_requests_live()

        # First item: Session options
        req1 = next(gen)
        # Check that StreamingRequest was called with session_options
        # We can check the mock call arguments
        self.assertTrue(mock_stt_pb2.StreamingRequest.called)
        args, kwargs = mock_stt_pb2.StreamingRequest.call_args_list[0]
        self.assertIn("session_options", kwargs)

        # Second item: chunk1
        req2 = next(gen)
        # Check call args for chunk
        args, kwargs = mock_stt_pb2.StreamingRequest.call_args_list[1]
        self.assertIn("chunk", kwargs)
        # kwargs['chunk'] is a mock returned by stt_pb2.AudioChunk(data=...)
        # We need to verify AudioChunk was called with correct data
        mock_stt_pb2.AudioChunk.assert_any_call(data=b"chunk1")

        # Third item: chunk2
        req3 = next(gen)
        mock_stt_pb2.AudioChunk.assert_any_call(data=b"chunk2")

        # Now stop
        self.recognizer._stream_stop = True
        self.recognizer._chunk_queue.put(b"")

        try:
            next(gen)
        except StopIteration:
            pass


if __name__ == "__main__":
    unittest.main()
