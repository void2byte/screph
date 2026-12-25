"""Present inert recorded text in the real Code chat, without dispatching a turn."""
from PySide6.QtCore import QCoreApplication


def prepared_reply_label(model):
    return QCoreApplication.translate("RecordedAgentDialog", "Заранее подготовленный ответ модели · {model}").format(model=model)


def present_code_reply(widget, *, prompt, answer, model):
    label = prepared_reply_label(model)
    widget._chat.add(role="user", content=prompt)
    widget._chat.append_to_view(widget.chat_view, label="User", text=prompt)
    widget._chat.add(role="assistant", content=answer)
    widget._chat.append_to_view(widget.chat_view, label="assistant", text=answer, kind="final_answer",
                               meta={"prepared_model": model})
    if not widget.chat_history_controller.save():
        raise RuntimeError("Не удалось сохранить показанный записанный ответ в истории Code")
    return label
