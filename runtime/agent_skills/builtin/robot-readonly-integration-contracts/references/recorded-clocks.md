# A recording container does not confirm sensor time

For a recording adapter, declare the container and schema version, channel/topic identity,
serialisation, file digest, reading order and three different times: acquisition,
publication and record/receive. Include the clock domain of each time and the mapping between
clocks in the metadata. A missing acquisition timestamp remains unknown; the file reading time
does not restore it.

The [MCAP spec](https://mcap.dev/spec) defines `log_time` and `publish_time`; if the publish time
is unknown, it is filled with `log_time`. `sequence` is optional and may be zero.
So equal times do not prove physical synchrony, and a zero counter
does not confirm the absence of lost frames. CRC is optional; if it is absent, the bytes
are not verified. Always check an independent SHA-256 of the file as well.

The [rosbag2 SQLite 0.26.9](https://github.com/ros2/rosbag2/blob/0.26.9/rosbag2_storage_sqlite3/src/rosbag2_storage_sqlite3/sqlite_storage.cpp)
storage saves `recv_timestamp`; reading in publication-time order is not implemented.
If a message is too large (`SQLITE_TOOBIG`), the writer logs a warning and skips the message.
A complete file or EOF therefore does not prove a complete sensor stream. Require a separate
report of capture drops and the declared expected coverage; do not create "lost" timestamps
from the average FPS.

If timestamps are identical, keep the record identity and the original order as the tie-breaker.
If time goes backwards, do not sort silently: find out whether the cause is a clock reset,
several sources or a file split. Check monotonicity separately for each topic/channel.
TF and calibration must correspond to the acquisition time if it is known. A nearest or latest
match without a time budget is not a verified pairing.

This knowledge does not implement an MCAP/ROS transport and does not extend the current
read-only allowlist. For MCAP export, the Ground Robotics sources contain only a writer
interface and a placeholder that cannot serialize replay data.
