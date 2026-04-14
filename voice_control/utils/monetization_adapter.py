class MonetizationAdapter:
    """Адаптер списания минут при успешном распознавании."""

    @staticmethod
    def consume_on_success(monetization_service, audio_capture) -> None:
        try:
            if (
                not monetization_service
                or not monetization_service.is_monetization_enabled()
            ):
                return
            duration_sec = audio_capture.get_last_recording_duration()
            if duration_sec > 0:
                minutes_to_consume = int(duration_sec / 60) + 1
                monetization_service.consume_minutes(minutes_to_consume)
        except Exception:
            pass
