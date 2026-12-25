"""PyTorch-Ignite lifecycle adapter used only inside isolated ML workers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math
from pathlib import Path
import random
from typing import Any

from ignite import __version__ as IGNITE_VERSION
from ignite.engine import Engine, Events
from ignite.handlers import Checkpoint, DiskSaver

from training_experiments.resume_checkpoint import (
    RESUME_CHECKPOINT_FORMAT,
    resume_checkpoint_paths,
    write_resume_checkpoint_metadata,
)


class IgniteTrainingError(RuntimeError):
    """The reusable training engine rejected a checkpoint or lifecycle state."""


@dataclass(frozen=True, slots=True)
class TrainingCheckpointIdentity:
    task_ref: str
    run_id: str
    experiment_spec_ref: str
    experiment_spec_digest: str
    architecture: str
    class_ids: tuple[str, ...]
    image_size: int
    seed: int
    total_epochs: int

    def to_document(self) -> dict[str, object]:
        return {
            "task_ref": self.task_ref,
            "run_id": self.run_id,
            "experiment_spec_ref": self.experiment_spec_ref,
            "experiment_spec_digest": self.experiment_spec_digest,
            "architecture": self.architecture,
            "class_ids": list(self.class_ids),
            "image_size": self.image_size,
            "seed": self.seed,
            "total_epochs": self.total_epochs,
        }


class _TrainingSessionState:
    """State not owned by Ignite's model/optimizer/trainer serializers."""

    _FIELDS = {
        "format",
        "identity",
        "engine_version",
        "data_generator_state",
        "torch_rng_state",
        "cuda_rng_state_all",
        "python_random_state",
        "best_metric",
        "best_state_dict",
        "best_metrics",
    }

    def __init__(
        self,
        *,
        torch_module: Any,
        data_generator: Any,
        device_type: str,
        identity: TrainingCheckpointIdentity,
    ) -> None:
        self._torch = torch_module
        self._engine_version = IGNITE_VERSION
        self._data_generator = data_generator
        self._device_type = str(device_type)
        self._identity = identity
        self.best_metric = -math.inf
        self.best_state_dict: dict[str, Any] | None = None
        self.best_metrics: dict[str, object] | None = None

    def consider(
        self,
        *,
        score: float,
        model: Any,
        metrics: Mapping[str, object],
    ) -> None:
        value = float(score)
        if not math.isfinite(value):
            raise IgniteTrainingError("Training selection metric is not finite")
        if value <= self.best_metric:
            return
        self.best_metric = value
        self.best_state_dict = {
            key: tensor.detach().cpu().clone()
            for key, tensor in model.state_dict().items()
        }
        self.best_metrics = dict(metrics)

    def state_dict(self) -> dict[str, object]:
        if self.best_state_dict is None or self.best_metrics is None:
            raise IgniteTrainingError("Training has no best model state to checkpoint")
        return {
            "format": RESUME_CHECKPOINT_FORMAT,
            "identity": self._identity.to_document(),
            "engine_version": self._engine_version,
            "data_generator_state": self._data_generator.get_state(),
            "torch_rng_state": self._torch.get_rng_state(),
            "cuda_rng_state_all": (
                self._torch.cuda.get_rng_state_all()
                if self._device_type == "cuda"
                else []
            ),
            "python_random_state": random.getstate(),
            "best_metric": self.best_metric,
            "best_state_dict": self.best_state_dict,
            "best_metrics": self.best_metrics,
        }

    def validate_state_dict(self, state: object) -> Mapping[str, object]:
        if not isinstance(state, Mapping) or set(state) != self._FIELDS:
            raise IgniteTrainingError("Resume checkpoint session state is incomplete")
        if state.get("format") != RESUME_CHECKPOINT_FORMAT:
            raise IgniteTrainingError("Resume checkpoint format is unsupported")
        if state.get("identity") != self._identity.to_document():
            raise IgniteTrainingError(
                "Resume checkpoint does not match the immutable experiment"
            )
        if state.get("engine_version") != self._engine_version:
            raise IgniteTrainingError(
                "Resume checkpoint was created by another Ignite runtime"
            )
        if not isinstance(state.get("best_state_dict"), Mapping) or not isinstance(
            state.get("best_metrics"), Mapping
        ):
            raise IgniteTrainingError("Resume checkpoint has no best model state")
        best_metric = state.get("best_metric")
        if isinstance(best_metric, bool) or not isinstance(best_metric, (int, float)):
            raise IgniteTrainingError("Resume checkpoint best metric is invalid")
        if not math.isfinite(float(best_metric)):
            raise IgniteTrainingError("Resume checkpoint best metric is not finite")
        return state

    def load_state_dict(self, state: Mapping[str, object]) -> None:
        checked = self.validate_state_dict(state)
        self._data_generator.set_state(checked["data_generator_state"])
        self._torch.set_rng_state(checked["torch_rng_state"])
        random.setstate(checked["python_random_state"])
        if self._device_type == "cuda":
            self._torch.cuda.set_rng_state_all(checked["cuda_rng_state_all"])
        self.best_metric = float(checked["best_metric"])
        self.best_state_dict = dict(checked["best_state_dict"])
        self.best_metrics = dict(checked["best_metrics"])


class EpochCheckpointManager:
    """Bind Ignite's engine/checkpoint machinery to Screph attempt artifacts."""

    _CHECKPOINT_KEYS = {"trainer", "model", "optimizer", "scaler", "session"}

    def __init__(
        self,
        *,
        trainer: Engine,
        model: Any,
        optimizer: Any,
        scaler: Any,
        torch_module: Any,
        data_generator: Any,
        device_type: str,
        output_dir: str | Path,
        attempt_id: str,
        identity: TrainingCheckpointIdentity,
        max_output_bytes: int,
    ) -> None:
        self.trainer = trainer
        self.identity = identity
        self.attempt_id = str(attempt_id)
        self.output_dir = Path(output_dir).resolve(strict=True)
        self.max_output_bytes = int(max_output_bytes)
        self.checkpoint_path, _metadata_path = resume_checkpoint_paths(
            self.output_dir,
            self.attempt_id,
        )
        self.session = _TrainingSessionState(
            torch_module=torch_module,
            data_generator=data_generator,
            device_type=device_type,
            identity=identity,
        )
        self._torch = torch_module
        self._objects = {
            "trainer": trainer,
            "model": model,
            "optimizer": optimizer,
            "scaler": scaler,
            "session": self.session,
        }
        disk_saver = DiskSaver(
            self.output_dir,
            atomic=True,
            create_dir=False,
            require_empty=False,
        )

        # Checkpoint normally removes a colliding filename before saving. Keeping
        # DiskSaver behind a callable preserves the previous complete checkpoint
        # until its atomic os.replace succeeds.
        def save_fixed(
            checkpoint: Mapping[str, object],
            _filename: str,
            metadata: Mapping[str, object] | None = None,
        ) -> None:
            disk_saver(checkpoint, self.checkpoint_path.name, metadata)

        self._checkpointer = Checkpoint(
            self._objects,
            save_fixed,
            n_saved=1,
            filename_pattern=self.checkpoint_path.name,
        )

    @property
    def completed_epoch(self) -> int:
        return int(self.trainer.state.epoch)

    @property
    def start_epoch(self) -> int:
        return self.completed_epoch + 1

    @property
    def best_state_dict(self) -> dict[str, Any]:
        if self.session.best_state_dict is None:
            raise IgniteTrainingError("Training produced no best model state")
        return self.session.best_state_dict

    @property
    def best_metrics(self) -> dict[str, object]:
        if self.session.best_metrics is None:
            raise IgniteTrainingError("Training produced no best metrics")
        return self.session.best_metrics

    def consider_best(
        self,
        *,
        score: float,
        model: Any,
        metrics: Mapping[str, object],
    ) -> None:
        self.session.consider(score=score, model=model, metrics=metrics)

    def attach(
        self,
        *,
        on_checkpoint_saved: Callable[[int], None],
    ) -> None:
        def save_epoch(engine: Engine) -> None:
            self._checkpointer(engine)
            if self.checkpoint_path.stat().st_size > self.max_output_bytes:
                raise IgniteTrainingError(
                    "Resume checkpoint exceeds the ExperimentSpec disk limit"
                )
            write_resume_checkpoint_metadata(
                output_dir=self.output_dir,
                task_ref=self.identity.task_ref,
                run_id=self.identity.run_id,
                attempt_id=self.attempt_id,
                experiment_spec_ref=self.identity.experiment_spec_ref,
                experiment_spec_digest=self.identity.experiment_spec_digest,
                completed_epoch=int(engine.state.epoch),
                total_epochs=self.identity.total_epochs,
            )
            on_checkpoint_saved(int(engine.state.epoch))

        self.trainer.add_event_handler(Events.EPOCH_COMPLETED, save_epoch)

    def restore(self, checkpoint_path: str | Path) -> int:
        payload = self._torch.load(
            Path(checkpoint_path).resolve(strict=True),
            map_location="cpu",
            weights_only=True,
        )
        if not isinstance(payload, Mapping) or set(payload) != self._CHECKPOINT_KEYS:
            raise IgniteTrainingError("Resume checkpoint is incomplete")
        self.session.validate_state_dict(payload.get("session"))
        try:
            Checkpoint.load_objects(to_load=self._objects, checkpoint=payload)
        except (KeyError, TypeError, ValueError, RuntimeError) as error:
            raise IgniteTrainingError("Resume checkpoint state is incomplete") from error
        completed_epoch = self.completed_epoch
        if (
            not 1 <= completed_epoch <= self.identity.total_epochs
            or self.trainer.state.max_epochs != self.identity.total_epochs
        ):
            raise IgniteTrainingError("Resume checkpoint epoch is invalid")
        return completed_epoch


__all__ = [
    "Engine",
    "EpochCheckpointManager",
    "Events",
    "IgniteTrainingError",
    "TrainingCheckpointIdentity",
]
