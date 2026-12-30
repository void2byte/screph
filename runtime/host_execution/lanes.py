"""Open three independent lanes to a fixed endpoint. Never resend a command on reconnect."""

from contextlib import ExitStack

from runtime.host_capture.protocol import CaptureError
from runtime.host_capture.session import HostCaptureSession

from .protocol import LIMIT, invoke, reply_limit, require
from .session import ExecutionSession, opening_lane


def open_lanes(target, run_id, *, slot, release, approval, validate, encoding="zstd", optional=None,
               image_pool_bytes=None):
    with ExitStack() as opening:
        def abandon(channel):
            try:
                channel.close()
            except CaptureError:
                # The worker never acquired this channel. Preserve the actual refusal to open.
                pass

        def open_lane(name):
            limit = reply_limit("open") if name == "commands" else LIMIT
            options = {} if name == "frames" else {"response_limit": limit}
            if name == "frames" and image_pool_bytes is not None:
                options["image_pool_bytes"] = image_pool_bytes
            with opening_lane(name):
                channel = target.channel(name, **options)
                opening.callback(abandon, channel)
                return channel

        commands, control, pictures = (open_lane(name) for name in ("commands", "control", "frames"))
        if optional:
            approval = {**approval, **{k: v for k, v in optional.items() if k in pictures.prepare_fields}}
        with opening_lane("commands"):
            command_offer = invoke(commands, "prepare", timeout=25)
        with opening_lane("control"):
            control_offer = invoke(control, "prepare", timeout=25)
        prepared = invoke(pictures, "prepare", run=run_id, **approval,
                          node=target.profile, driver=target.driver, timeout=25,
                          commands=command_offer, control=control_offer)
        require(prepared == "ready", "execution.not_ready")
        frames = HostCaptureSession(pictures, node=target.profile, slot=slot,
                                    kind="window", encoding=encoding, timeout=110)
        opening.pop_all()
    link = ExecutionSession(frames, commands, control, run_id=run_id, release=release)
    try:
        require(link.binding.clock == "windows.qpc" and link.binding.timestamp_origin == "wgc.system_relative_time",
                "execution.clock")
        validate(link.binding, link.executor.grant)
    except BaseException:
        link.close()
        raise
    return link
