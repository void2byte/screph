"""Portable ZIP directory admission before central-directory allocation."""
from __future__ import annotations

import struct


class ArchiveBoundsError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def check_zip_bounds(stream, *, max_archive_bytes: int, max_members: int,
                     max_central_directory_bytes: int) -> None:
    """Check little-endian ZIP/ZIP64 records; restore the borrowed stream to 0."""
    if any(type(value) is not int or not 0 < value <= 2**63 - 1
           for value in (max_archive_bytes, max_members, max_central_directory_bytes)):
        raise ArchiveBoundsError("archive_bounds_invalid")
    try:
        stream.seek(0, 2)
        size = stream.tell()
        if size > max_archive_bytes:
            raise ArchiveBoundsError("archive_budget_exceeded")
        tail_size = min(size, 22 + 65535)
        stream.seek(size - tail_size)
        tail = stream.read(tail_size)
        offset = tail.rfind(b"PK\x05\x06")
        if offset < 0 or offset + 22 > len(tail):
            raise ArchiveBoundsError("archive_invalid")
        end = struct.unpack("<4s4H2IH", tail[offset:offset + 22])
        if offset + 22 + end[7] != len(tail) or end[1] != 0 or end[2] != 0:
            raise ArchiveBoundsError("archive_invalid")
        boundary = size - tail_size + offset
        count, directory_size, directory_offset = end[4:7]
        if boundary >= 20:
            stream.seek(boundary - 20)
            locator = stream.read(20)
            if locator.startswith(b"PK\x06\x07"):
                _signature, disk, record_offset, disks = struct.unpack("<4sIQI", locator)
                if disk != 0 or disks != 1 or record_offset != boundary - 20 - 56:
                    raise ArchiveBoundsError("archive_invalid")
                stream.seek(record_offset)
                record = stream.read(56)
                if len(record) != 56:
                    raise ArchiveBoundsError("archive_invalid")
                expanded = struct.unpack("<4sQ2H2I4Q", record)
                if (expanded[0] != b"PK\x06\x06" or expanded[1] != 44 or expanded[4:6] != (0, 0)
                        or expanded[6] != expanded[7]):
                    raise ArchiveBoundsError("archive_invalid")
                count, directory_size, directory_offset = expanded[7:10]
                if (end[3] not in {65535, count} or end[4] not in {65535, count}
                        or end[5] not in {0xffffffff, directory_size} or end[6] not in {0xffffffff, directory_offset}):
                    raise ArchiveBoundsError("archive_invalid")
                boundary = record_offset
        if count > max_members or directory_size > max_central_directory_bytes:
            raise ArchiveBoundsError("archive_budget_exceeded")
        if end[3] != end[4] or directory_offset + directory_size != boundary:
            raise ArchiveBoundsError("archive_invalid")
        # EOCD counts are untrusted. ZipFile allocates from actual records, so
        # walk their fixed headers and bounded lengths before allowing parsing.
        position = directory_offset
        actual_count = 0
        while position < boundary:
            if actual_count >= max_members:
                raise ArchiveBoundsError("archive_budget_exceeded")
            if boundary - position < 46:
                raise ArchiveBoundsError("archive_invalid")
            stream.seek(position)
            header = stream.read(46)
            if len(header) != 46:
                raise ArchiveBoundsError("archive_invalid")
            entry = struct.unpack("<4s6H3I5H2I", header)
            if entry[0] != b"PK\x01\x02" or entry[10] == 0 or entry[13] != 0:
                raise ArchiveBoundsError("archive_invalid")
            position += 46 + entry[10] + entry[11] + entry[12]
            if position > boundary:
                raise ArchiveBoundsError("archive_invalid")
            actual_count += 1
        if actual_count != count:
            raise ArchiveBoundsError("archive_invalid")
    except (OSError, ValueError, struct.error) as error:
        if isinstance(error, ArchiveBoundsError):
            raise
        raise ArchiveBoundsError("archive_invalid") from error
    finally:
        stream.seek(0)


__all__ = ["ArchiveBoundsError", "check_zip_bounds"]
