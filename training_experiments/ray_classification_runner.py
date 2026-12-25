"""Ray Job entrypoint for distributed Screph classification."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from training_experiments.portable_training import (
    materialize_training_job,
    publish_training_result_manifest,
    read_training_job_bundle,
)
from training_experiments.ray_runner_protocol import (
    decode_ray_runner_request,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.result_publication import publish_training_result
from training_experiments.training_output_verification import (
    TRAINING_OUTPUT_VERIFICATION_NAME,
)


def run(request_token: str) -> int:
    request = decode_ray_runner_request(request_token)
    job = read_training_job_bundle(request.bundle_path)
    if job.bundle_id != request.bundle_id:
        raise RuntimeError("Ray runner received a different training bundle")
    execution = TrainingExecutionEvidence(
        executor="ray",
        world_size=request.num_workers,
        batch_size_semantics="per_worker",
        per_worker_batch_size=job.publication.batch_size,
        effective_global_batch_size=(request.num_workers * job.publication.batch_size),
    )
    try:
        materialized = materialize_training_job(
            job.root,
            request.execution_root,
            execution=execution,
        )
        # Ray remains an executor dependency. Importing portable/local training
        # modules never imports it and never changes the base ML runtime.
        os.environ["RAY_TRAIN_V2_ENABLED"] = "1"
        import ray
        from ray.train import FailureConfig, RunConfig, ScalingConfig
        from ray.train.torch import TorchTrainer

        from training_experiments.distributed_classification import (
            ray_classification_train_loop,
        )

        ray.init(address="auto")
        try:
            trainer = TorchTrainer(
                train_loop_per_worker=ray_classification_train_loop,
                train_loop_config={
                    "worker_spec_path": str(materialized.worker_spec_path),
                    "world_size": request.num_workers,
                    "use_gpu": request.use_gpu,
                },
                scaling_config=ScalingConfig(
                    num_workers=request.num_workers,
                    use_gpu=request.use_gpu,
                ),
                run_config=RunConfig(
                    name=request.submission_id,
                    storage_path=request.storage_path,
                    failure_config=FailureConfig(
                        max_failures=0,
                        controller_failure_limit=0,
                    ),
                ),
            )
            trainer.fit()
        finally:
            ray.shutdown()
        work_dir = Path(materialized.publication.work_dir).resolve(strict=True)
        if (
            not (work_dir / "best-model.pt").is_file()
            or not (work_dir / "metrics.json").is_file()
            or not (work_dir / TRAINING_OUTPUT_VERIFICATION_NAME).is_file()
        ):
            raise RuntimeError("Ray workers did not publish terminal rank-zero outputs")
        published = publish_training_result(materialized.publication)
        publish_training_result_manifest(
            job=job,
            destination=request.result_path,
            execution=execution,
            status="completed",
            artifact_root=materialized.publication.artifact_root,
            published=published,
        )
    except BaseException as error:
        result_path = Path(request.result_path).expanduser()
        if not result_path.exists() and result_path.parent.is_dir():
            try:
                publish_training_result_manifest(
                    job=job,
                    destination=result_path,
                    execution=execution,
                    status="failed",
                    diagnostic=str(error) or type(error).__name__,
                )
            except Exception:
                pass
        raise
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    args = parser.parse_args(argv)
    try:
        return run(args.request)
    except BaseException as error:
        print(str(error) or type(error).__name__, file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main", "run"]
