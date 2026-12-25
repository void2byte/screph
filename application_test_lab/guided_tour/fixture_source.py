"""Fixture pixels enter Canvas with the Capture owner's real file identity."""
from .recording import image_digest


def import_fixture_image(tour, image, path, *, capture_scope=None):
    if not image.save(str(path), 'PNG'):
        raise OSError('Не записан собственный учебный источник')
    tour.selector.ensure_capture_ui(show=True)
    capture = tour.selector.screen_capture_widget.controller
    if capture_scope is not None:
        if capture_scope.widget is not tour.selector.screen_capture_widget:
            raise RuntimeError('Контекст учебной фотографии принадлежит другому Capture')
        accepted = capture_scope.replace_photo(path)
    else:
        accepted = capture.source_controller.replace_media_sources([str(path)])
    if not accepted:
        raise RuntimeError('Capture отклонил учебный источник')
    yield tour._wait(lambda: capture.model.get_frame_count() == 1
                     and not capture.source_controller.is_media_update_pending,
                     'Capture не закончил импорт учебного источника', 35)
    tour.selector.screen_capture_widget.go_to_frame(0)
    expected = image_digest(image)

    def ready():
        source = tour.scene.canvas.image_source
        return (source is not None and bool(source.source_ref) and bool(source.frame_ref)
                and bool(source.context.source_image_sha256)
                and image_digest(source.image) == expected)

    yield tour._wait(ready, 'Canvas не получил пиксели и идентичность учебного источника', 30)
