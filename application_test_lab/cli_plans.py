"""CLI selection syntax resolving to the same RunPlan edited in the panel."""

import json
from dataclasses import replace
from pathlib import Path

from .catalog import scenario_catalog
from .plans import PROFILE_IDS, RunPlan, profile_scenarios


def add_plan_arguments(parser) -> None:
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--plan", type=Path)
    source.add_argument("--profile", choices=PROFILE_IDS)
    source.add_argument("--scenario", action="append")
    parser.add_argument("--parameter", action="append", default=[], metavar="[SCENARIO:]NAME=VALUE")
    parser.add_argument("--repetitions", type=int)
    parser.add_argument("--timeout-multiplier", type=int)
    parser.add_argument("--stop-on-failure", action="store_true", default=None)
    parser.add_argument("--model-token-budget", type=int)
    model_enabled = parser.add_mutually_exclusive_group()
    model_enabled.add_argument("--disable-model-limits", dest="model_limits_enabled", action="store_false", default=None)
    model_enabled.add_argument("--enable-model-limits", dest="model_limits_enabled", action="store_true")
    parser.add_argument("--model-output-tokens", type=int)
    parser.add_argument("--model-requests", type=int)
    parser.add_argument("--model-request-seconds", type=int)
    parser.add_argument("--model-native-request-seconds", type=int)
    parser.add_argument("--model-window-tokens", type=int)
    parser.add_argument("--model-daily-tokens", type=int)
    parser.add_argument("--model-window-seconds", type=int)
    parser.add_argument("--model-audio-seconds", type=int)


def plan_from_arguments(args) -> RunPlan:
    plan = RunPlan.load(args.plan) if args.plan else RunPlan(
        tuple(args.scenario) if args.scenario else profile_scenarios(args.profile or "canvas")
    ).validated()
    parameters = {key: dict(value) for key, value in plan.parameters.items()}
    definitions = {item.scenario_id: item for item in scenario_catalog()}
    for expression in args.parameter:
        key, separator, raw = expression.partition("=")
        if not separator:
            raise ValueError("Parameter syntax: [scenario_id:]name=value")
        scope, colon, name = key.rpartition(":")
        name = name if colon else key
        ids = [scope] if colon else list(plan.scenario_ids)
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        matched = False
        for scenario_id in ids:
            if scenario_id not in parameters:
                raise ValueError(f"Parameter targets an unselected scenario: {scenario_id}")
            if name in {field.name for field in definitions[scenario_id].parameters}:
                parameters[scenario_id][name] = value
                matched = True
        if not matched:
            raise ValueError(f"No selected scenario accepts parameter {name}")
    limits = {key: getattr(args, option, None) for key, option in (
        ("enabled", "model_limits_enabled"),
        ("total_tokens", "model_token_budget"), ("output_tokens", "model_output_tokens"),
        ("requests", "model_requests"), ("request_seconds", "model_request_seconds"),
        ("native_request_seconds", "model_native_request_seconds"),
        ("window_tokens", "model_window_tokens"), ("window_seconds", "model_window_seconds"),
        ("daily_tokens", "model_daily_tokens"),
        ("audio_seconds", "model_audio_seconds"))}
    return RunPlan(plan.scenario_ids, parameters,
        args.repetitions if args.repetitions is not None else plan.repetitions,
        args.timeout_multiplier if args.timeout_multiplier is not None else plan.timeout_multiplier,
        args.stop_on_failure if args.stop_on_failure is not None else plan.stop_on_failure,
        replace(plan.model_limits, **{key: value for key, value in limits.items() if value is not None}),
    ).validated()
