"""Teaching controls for the real, separately executed exported ROS/CV code."""
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QObject
from runtime.qt_jobs import QtJobController


class ExternalCodeRun(QObject):
    def __init__(self, navigation):
        super().__init__(navigation.ex.selector)
        self.nav, self.ex, self.view = navigation, navigation.ex, navigation.consumer
        from experiments.ros_film.external_code.client import ExternalCodeSession
        exported = self.ex.final_evidence["ros_export"]
        root = Path(exported["workspace"])
        self.session = ExternalCodeSession(self.ex.parameters["ros_python"], root,
            exported["package_receipt_sha256"],
            self.ex.output / "external-code", domain_id=self.ex.parameters["domain_id"])
        self.frames = json.loads(Path(navigation.peer.snapshot["input_manifest"]).read_text(encoding="utf-8"))["frames"]
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)
        self.error, self.stop_command = "", None
        self.view.start_code.clicked.connect(self._start)
        self.view.stop_code.clicked.connect(self._stop)
        self.view.prepare_external()

    def _start(self):
        self.view.start_code.setEnabled(False)
        self.view.result.setText(self.tr("Запускаем код в отдельной среде ROS…"))
        def start(_request, token):
            token.checkpoint()
            return self.session.start()
        self.jobs.start("start_external_ros_code", start)

    def _finished(self, result):
        if not result.ok:
            self.error = result.error.message if result.error else str(result.status)

    def _stop(self):
        try:
            self.stop_command = self.session.request_stop()
            self.view.stop_code.setEnabled(False)
        except Exception as error:
            self.error = str(error)

    def state(self):
        state = self.session.poll()
        if self.error or state["error"]:
            raise RuntimeError(self.error or state["error"])
        if state["ready"] and self.stop_command is None:
            self.view.stop_code.setEnabled(True)
        return state

    def expect_frame(self, index):
        header = self.nav.state()["header"]
        if not header:
            raise ValueError("External CV needs an acknowledged current ROS image")
        self.session.expect_frame(header, self.frames[index]["frame_sha256"], index)

    def start(self):
        self.expect_frame(0)
        yield from self.nav.show(self.view)
        yield from self.nav.actions.click(self.view.start_code)
        from .action_speech import ActionSpeech
        with (ActionSpeech(self.ex, "06x") if self.nav.presenting else nullcontext()) as speech:
            yield self.ex.wait(lambda: self.state()["ready"] and not self.jobs.is_running,
                               "Отдельный ROS-узел и независимый получатель готовы", 120)
            if speech is not None:
                yield from speech.finish()
        state = self.state()
        if not all(state[role]["runtime"].get("standalone") for role in ("executor", "consumer")):
            raise AssertionError("External ROS processes did not attest independent execution")
        runtime = state["executor"]["runtime"]
        configured = self.ex.final_evidence["ros_export"]["verified_node_input"]
        if (runtime.get("authored_input_verified") is not True
                or runtime.get("source_cli_overrides") is not False
                or int(runtime["domain_id"]) != configured["domain_id"]
                or runtime["effective_input"]["input_sha256"] != configured["sha256"]):
            raise AssertionError("External runtime did not preserve the saved node input and domain")
        self.ex.final_evidence["external_code_runtime"] = {
            role: state[role]["runtime"] for role in ("executor", "consumer")}
        self.view.result.setText(self.tr("Отдельный ROS-узел выполняет подготовленный код"))
        self.view.detail.setText(self.tr("Вход: ROS Image → функция обработки → выходной топик\n"
                                        "Функция: {0}\nИсполнитель: {1} · Получатель: {2}").format(
            state["identity"]["entrypoint"], state["executor"]["pid"], state["consumer"]["pid"]))
        return [self.ex.final_evidence["external_code_runtime"]]

    def wait_receipt(self, index, expected_count=None):
        def received():
            receipt = self.state()["verified_receipt"]
            return receipt is not None and receipt["frame_index"] == index
        yield self.ex.wait(received, "Независимый DDS-получатель принял результат внешнего кода", 60)
        receipt = self.state()["verified_receipt"]
        if expected_count is not None and len(receipt["geometries"]) != expected_count:
            raise AssertionError("Independent consumer geometry count differs")
        self.nav.receipts.append(receipt)
        self.ex.final_evidence["external_code_receipts"] = list(self.nav.receipts)
        self.view.received_external(receipt, self.nav.parts.inputs[index].path)
        return receipt

    def stats(self):
        commands = self.session.request_stats()
        yield self.ex.wait(lambda: all(command in self.state()[role]["acks"]
                                      for role, command in commands.items()),
                           "Получены счётчики исполнителя и DDS-получателя", 10)
        state = self.state()
        return {role: state[role]["acks"][command]["counts"] for role, command in commands.items()}

    def stop(self):
        yield from self.nav.show(self.view)
        yield from self.nav.actions.click(self.view.stop_code)
        yield self.ex.wait(lambda: self.stop_command in self.state()["executor"]["acks"],
                           "Внешний узел подтвердил остановку обработки", 15)
        if self.nav.presenting:
            yield self.ex.settle(.6)
        else:
            yield from self._input_progress(3)
        before = yield from self.stats()
        publisher_before = yield from self.nav.stats()
        if self.nav.presenting:
            yield self.ex.settle(1.2)
        else:
            yield from self._input_progress(6)
        after = yield from self.stats()
        publisher_after = yield from self.nav.stats()
        if (after["executor"]["enabled"]
                or before["executor"]["published"] != after["executor"]["published"]
                or before["consumer"]["receipts"] != after["consumer"]["receipts"]
                or before["executor"]["execution"] != after["executor"]["execution"]
                or publisher_after["counts"]["published"] <= publisher_before["counts"]["published"]):
            raise AssertionError("Stop failed: input must continue while CV/results remain stopped")
        row = dict(before=before, after=after, no_new_results=True, publisher_continued=True)
        self.ex.final_evidence["external_code_stop"] = row
        self.view.stopped()
        return [row]

    def _input_progress(self, count):
        """Observe real input after Stop, with no presentation duration."""
        initial = yield from self.nav.stats()
        target = initial["counts"]["published"] + count
        deadline = monotonic() + 10
        while monotonic() < deadline:
            self.state()  # Drain DDS messages already sent before the Stop acknowledgement.
            current = yield from self.nav.stats()
            if current["counts"]["published"] >= target:
                return
        raise TimeoutError("ROS input stopped during the Stop observation")

    def request_close(self):
        self.jobs.cancel("Film cleanup")
        self.session.request_close()

    def close(self):
        return self.session.close()
