"""Ray Job entrypoint for CPU frozen-weight classification qualification."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from training_experiments.ray_classification_qualification import (
    decode_ray_qualification_request,
    ray_frozen_evaluation_loop,
    read_frozen_evaluation_observation,
)


def run(request_token: str) -> int:
    request = decode_ray_qualification_request(request_token)
    output_path = Path(request.output_path).expanduser().resolve(strict=False)
    if output_path.exists():
        raise FileExistsError(str(output_path))
    if not output_path.parent.resolve(strict=True).is_dir():
        raise NotADirectoryError(str(output_path.parent))

    os.environ["RAY_TRAIN_V2_ENABLED"] = "1"
    import ray
    from ray.train import FailureConfig, RunConfig, ScalingConfig
    from ray.train.torch import TorchTrainer

    ray.init(address="auto")
    try:
        trainer = TorchTrainer(
            train_loop_per_worker=ray_frozen_evaluation_loop,
            train_loop_config={
                "evaluation": request.evaluation.to_document(),
                "output_path": str(output_path),
                "world_size": request.num_workers,
                "submission_id": request.submission_id,
            },
            scaling_config=ScalingConfig(
                num_workers=request.num_workers,
                use_gpu=False,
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

    observation = read_frozen_evaluation_observation(output_path)
    if (
        observation.execution.executor != "ray"
        or observation.execution.world_size != request.num_workers
        or observation.dataset_version_ref
        != request.evaluation.dataset_version_ref
        or observation.dataset_version_digest
        != request.evaluation.dataset_version_digest
        or observation.candidate_ref != request.evaluation.candidate_ref
        or observation.candidate_digest != request.evaluation.candidate_digest
        or observation.qualification_plan_digest
        != request.evaluation.qualification_plan_digest
        or observation.submission_id != request.submission_id
    ):
        raise RuntimeError("Ray qualification output differs from its exact request")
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
