import os
import logging
from PySide6.QtCore import QObject, Signal, Slot

logger = logging.getLogger(__name__)


class RecognitionWorker(QObject):
    recognition_finished = Signal(
        dict
    )  # Сигнал с результатом распознавания (словарь от SpeechRecognizer)
    recognition_error = Signal(str)  # Сигнал об ошибке

    def __init__(self, recognizer, audio_file_path=None, audio_data_tuple=None):
        super().__init__()
        self.recognizer = recognizer
        self.audio_file_path = audio_file_path
        self.audio_data_tuple = (
            audio_data_tuple  # Кортеж (raw_data, sample_rate, channels, sample_width)
        )

    @Slot()
    def run(self):
        try:
            logger.debug(
                f"RecognitionWorker.run: Начало работы, recognizer={type(self.recognizer).__name__ if self.recognizer else None}"
            )

            if not self.recognizer:
                logger.error(
                    "RecognitionWorker.run: Распознаватель речи не инициализирован"
                )
                self.recognition_error.emit("Распознаватель речи не инициализирован.")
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
                    f"Worker: Распознавание аудиоданных (recognizer={recognizer_name})..."
                )
                logger.debug(
                    f"RecognitionWorker.run: audio_data_tuple тип: {type(self.audio_data_tuple)}, длина: {len(self.audio_data_tuple) if hasattr(self.audio_data_tuple, '__len__') else 'N/A'}"
                )

                # Извлекаем данные из кортежа (raw_data, sample_rate, channels, sample_width)
                raw_audio_data, sample_rate, channels, sample_width = (
                    self.audio_data_tuple
                )

                if raw_audio_data is None:
                    logger.error("RecognitionWorker.run: raw_audio_data равно None")
                    self.recognition_error.emit("Аудиоданные отсутствуют (None).")
                    return
                elif hasattr(raw_audio_data, "__len__"):
                    data_size = len(raw_audio_data)
                    logger.info(
                        f"RecognitionWorker.run: Передаем в recognizer.recognize_audio_data данные размером {data_size} байт"
                    )
                    if data_size == 0:
                        logger.error(
                            "RecognitionWorker.run: Размер аудиоданных равен 0"
                        )
                        self.recognition_error.emit("Аудиоданные пусты (размер 0).")
                        return
                else:
                    logger.warning(
                        f"RecognitionWorker.run: raw_audio_data неожиданного типа: {type(raw_audio_data)}"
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
                    f"Worker: Распознавание файла {self.audio_file_path} (recognizer={recognizer_name})..."
                )
                result = self.recognizer.recognize_file(self.audio_file_path)
            elif self.audio_file_path:
                self.recognition_error.emit(
                    f"Аудиофайл не найден: {self.audio_file_path}"
                )
                return
            else:
                self.recognition_error.emit(
                    "Не предоставлены ни аудиоданные, ни путь к файлу для распознавания."
                )
                return

            # Нормализуем результат к единому словарю
            norm_result = None
            try:
                if isinstance(result, dict):
                    # Гарантируем наличие ключа success
                    if "success" not in result:
                        text_val = (
                            result.get("normalized_text") or result.get("text") or ""
                        ).strip()
                        result["success"] = bool(text_val) or bool(
                            result.get("results")
                        )
                    norm_result = result
                elif isinstance(result, list):
                    # Список альтернатив: собираем текст и оборачиваем в dict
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
                    f"RecognitionWorker.run: Ошибка нормализации результата: {e}"
                )
                norm_result = None

            if norm_result:
                self.recognition_finished.emit(norm_result)
            else:
                self.recognition_error.emit("Результат распознавания отсутствует.")

        except Exception as e:
            logger.error(f"Ошибка в потоке распознавания: {e}", exc_info=True)
            error_message = str(e).strip() or "Внутренняя ошибка распознавания."
            self.recognition_error.emit(error_message)
