import os
import logging
from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

logger = logging.getLogger(__name__)


class RecognitionWorker(QObject):
    recognition_finished = Signal(
        dict
    )  # Signal with the recognition result (dictionary from SpeechRecognizer)
    recognition_error = Signal(str)  # Error signal

    def __init__(self, recognizer, audio_file_path=None, audio_data_tuple=None):
        super().__init__()
        self.recognizer = recognizer
        self.audio_file_path = audio_file_path
        self.audio_data_tuple = (
            audio_data_tuple  # Tuple (raw_data, sample_rate, channels, sample_width)
        )

    @Slot()
    def run(self):
        try:
            logger.debug(
                f"RecognitionWorker.run: Starting work, recognizer={type(self.recognizer).__name__ if self.recognizer else None}"
            )

            if not self.recognizer:
                logger.error(
                    "RecognitionWorker.run: Speech recognizer is not initialized"
                )
                self.recognition_error.emit(QCoreApplication.translate(
                    "VoiceMessages",
                    "Распознаватель речи не инициализирован.",
                ))
                return

            result = None
            if self.audio_data_tuple and hasattr(
                self.recognizer, "recognize_audio_data"
            ):
                try:
                    recognizer_name = (
                        type(self.recognizer).__name__ if self.recognizer else "unknown"
                    )
                except Exception:
                    recognizer_name = "unknown"
                logger.info(
                    f"Worker: Recognizing audio data (recognizer={recognizer_name})..."
                )
                logger.debug(
                    f"RecognitionWorker.run: audio_data_tuple type: {type(self.audio_data_tuple)}, length: {len(self.audio_data_tuple) if hasattr(self.audio_data_tuple, '__len__') else 'N/A'}"
                )

                # Extract the data from the tuple (raw_data, sample_rate, channels, sample_width)
                raw_audio_data, sample_rate, channels, sample_width = (
                    self.audio_data_tuple
                )

                if raw_audio_data is None:
                    logger.error("RecognitionWorker.run: raw_audio_data is None")
                    self.recognition_error.emit(QCoreApplication.translate(
                        "VoiceMessages",
                        "Аудиоданные отсутствуют (None).",
                    ))
                    return
                elif hasattr(raw_audio_data, "__len__"):
                    data_size = len(raw_audio_data)
                    logger.info(
                        "RecognitionWorker.run: Passing audio data to "
                        "recognizer.recognize_audio_data"
                    )
                    if data_size == 0:
                        logger.error(
                            "RecognitionWorker.run: Audio data size is 0"
                        )
                        self.recognition_error.emit(QCoreApplication.translate(
                            "VoiceMessages",
                            "Аудиоданные пусты (размер 0).",
                        ))
                        return
                else:
                    logger.warning(
                        f"RecognitionWorker.run: raw_audio_data has an unexpected type: {type(raw_audio_data)}"
                    )

                result = self.recognizer.recognize_audio_data(
                    raw_audio_data, sample_rate, channels, sample_width
                )
            elif (
                self.audio_file_path
                and os.path.exists(self.audio_file_path)
                and hasattr(self.recognizer, "recognize_file")
            ):
                try:
                    recognizer_name = (
                        type(self.recognizer).__name__ if self.recognizer else "unknown"
                    )
                except Exception:
                    recognizer_name = "unknown"
                logger.info(
                    f"Worker: Recognizing file {self.audio_file_path} (recognizer={recognizer_name})..."
                )
                result = self.recognizer.recognize_file(self.audio_file_path)
            elif self.audio_file_path:
                self.recognition_error.emit(
                    QCoreApplication.translate(
                        "VoiceMessages",
                        "Аудиофайл не найден: {audio_file_path}",
                    ).format(audio_file_path=self.audio_file_path)
                )
                return
            else:
                self.recognition_error.emit(
                    QCoreApplication.translate(
                        "VoiceMessages",
                        "Не предоставлены ни аудиоданные, ни путь к файлу для "
                        "распознавания.",
                    )
                )
                return

            # Normalize the result to a single dictionary
            norm_result = None
            try:
                if isinstance(result, dict):
                    # Guarantee that the success key is present
                    if "success" not in result:
                        text_val = (
                            result.get("normalized_text") or result.get("text") or ""
                        ).strip()
                        result["success"] = bool(text_val) or bool(
                            result.get("results")
                        )
                    norm_result = result
                elif isinstance(result, list):
                    # List of alternatives: collect the text and wrap it in a dict
                    texts = []
                    try:
                        for item in result:
                            t = item.get("text") if isinstance(item, dict) else None
                            if t:
                                texts.append(t)
                    except Exception:
                        pass
                    full_text = " ".join(filter(None, texts)).strip()
                    norm_result = {
                        "success": bool(full_text) or bool(result),
                        "text": full_text,
                        "results": result,
                    }
                else:
                    norm_result = None
            except Exception as e:
                logger.warning(
                    f"RecognitionWorker.run: Error while normalizing the result: {e}"
                )
                norm_result = None

            if norm_result:
                self.recognition_finished.emit(norm_result)
            else:
                self.recognition_error.emit(QCoreApplication.translate(
                    "VoiceMessages",
                    "Результат распознавания отсутствует.",
                ))

        except Exception as e:
            logger.error(f"Error in the recognition thread: {e}", exc_info=True)
            error_message = str(e).strip() or QCoreApplication.translate(
                "VoiceMessages",
                "Внутренняя ошибка распознавания.",
            )
            self.recognition_error.emit(error_message)
