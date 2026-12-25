#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Module with a ring buffer for audio data.
Provides efficient storage and processing of a real-time audio stream.
"""

import logging
from collections import deque
import numpy as np
from typing import Optional, Union, Deque

# Set up the logger
logger = logging.getLogger(__name__)


class CircularAudioBuffer:
    """
    Ring buffer for efficient storage and processing of audio data.

    Uses a deque with a fixed maximum size to remove old data automatically
    when new data is added, without extra copying.
    """

    def __init__(
        self,
        max_seconds: float = 60.0,
        sample_rate: int = 16000,
        channels: int = 1,
        sample_width: int = 2,
    ):
        """
        Initialization of the audio data ring buffer.

        Args:
            max_seconds (float): Maximum audio duration in seconds.
            sample_rate (int): Sample rate in Hz.
            channels (int): Number of audio channels.
            sample_width (int): Sample width in bytes (1, 2, 4, etc.).
        """
        self.sample_rate = sample_rate
        self.channels = channels
        self.sample_width = sample_width

        # Calculate the maximum buffer size in bytes
        bytes_per_second = sample_rate * channels * sample_width
        max_size = int(max_seconds * bytes_per_second)

        # Create a fixed-size ring buffer
        # Use Union[bytes, int] to support different data types
        self.buffer: Deque[Union[bytes, bytearray, int]] = deque(maxlen=max_size)

        # Total number of bytes added (for tracking the position)
        self.total_bytes_added = 0

        logger.debug(
            "Created a ring audio buffer "
            f"({max_seconds:.1f} s, {sample_rate} Hz, {channels} channel(s))"
        )

    def add_bytes(self, audio_data: bytes) -> int:
        """
        Adds binary audio data to the buffer.

        Args:
            audio_data (bytes): Binary audio data to add.

        Returns:
            int: Number of bytes added.
        """
        # Counter for grouping logs (static variable)
        if not hasattr(self, "_add_bytes_call_count"):
            self._add_bytes_call_count = 0
            self._add_bytes_total_size = 0

        self._add_bytes_call_count += 1
        data_size = len(audio_data) if audio_data else 0
        self._add_bytes_total_size += data_size

        # Log only every 50 calls or on empty data
        if not audio_data or self._add_bytes_call_count % 50 == 0:
            if not audio_data:
                logger.debug(
                    f"CircularAudioBuffer.add_bytes: received empty data (call #{self._add_bytes_call_count})"
                )
            else:
                logger.debug(
                    "CircularAudioBuffer.add_bytes: processed "
                    f"{self._add_bytes_call_count} calls"
                )

        if not audio_data:
            return 0

        # Add the data as a single block of bytes
        if isinstance(audio_data, (bytes, bytearray)):
            # Add a whole block of bytes (to prevent conversion to int)
            self.buffer.append(audio_data)
            data_len = len(audio_data)
        else:
            # For backward compatibility with the old method
            try:
                # Convert to bytes and add as a block
                audio_bytes = bytes(audio_data)
                self.buffer.append(audio_bytes)
                data_len = len(audio_bytes)
            except Exception as e:
                logger.warning(f"Error while converting audio data: {e}")
                return 0

        # Update the byte counter
        self.total_bytes_added += data_len

        # Check that the maximum deque size is not exceeded
        while len(self.buffer) > 0 and self.total_bytes_added > self.buffer.maxlen:
            # Remove old data blocks
            removed = self.buffer.popleft()
            self.total_bytes_added -= len(removed)

        # Log the buffer state only every 50 calls
        if self._add_bytes_call_count % 50 == 0:
            logger.debug(
                "CircularAudioBuffer.add_bytes: audio data added, "
                f"blocks in buffer: {len(self.buffer)}"
            )

        return data_len

    def add_numpy_array(self, audio_array: np.ndarray) -> int:
        """
        Adds audio data from a numpy array to the buffer.

        Args:
            audio_array (np.ndarray): Array of audio data to add.

        Returns:
            int: Number of bytes added.
        """
        if audio_array is None or audio_array.size == 0:
            return 0

        # Convert the numpy array to bytes and add it
        audio_bytes = audio_array.tobytes()
        return self.add_bytes(audio_bytes)

    def get_all_bytes(self) -> bytes:
        """
        Gets all data from the buffer as bytes.

        Returns:
            bytes: All audio data from the buffer.
        """
        logger.debug(
            f"CircularAudioBuffer.get_all_bytes: data requested, buffer contains {len(self.buffer)} blocks"
        )

        try:
            # In the new implementation the buffer contains only byte blocks
            # Join all blocks into one large byte array
            if len(self.buffer) == 0:
                logger.debug(
                    "CircularAudioBuffer.get_all_bytes: buffer is empty, returning empty bytes"
                )
                return b""

            # If the buffer holds only one element, return it directly
            if len(self.buffer) == 1:
                # If it is already bytes/bytearray, return it as is
                if isinstance(self.buffer[0], (bytes, bytearray)):
                    result_bytes = bytes(self.buffer[0])
                    logger.debug(
                        "CircularAudioBuffer.get_all_bytes: returning audio data "
                        "(single block)"
                    )
                    return result_bytes

            # Collect all blocks into one sequence
            try:
                # Try the fast joining method
                result_bytes = b"".join(self.buffer)
                logger.debug(
                    "CircularAudioBuffer.get_all_bytes: returning audio data "
                    "(fast method)"
                )
                return result_bytes
            except TypeError as e:
                logger.warning(
                    f"Error during fast buffer joining: {e}. Using the alternative method..."
                )

                # Use bytearray to append data efficiently
                result = bytearray()

                # Copy the buffer to avoid the 'deque mutated during iteration' error
                buffer_copy = list(self.buffer)

                # Process the buffer elements one at a time
                for item in buffer_copy:
                    # Check the element type
                    if isinstance(item, (bytes, bytearray)):
                        # If it is bytes, add as is
                        result.extend(item)
                    else:
                        # Try to convert to bytes
                        try:
                            result.extend(bytes(item))
                        except Exception as convert_error:
                            logger.warning(
                                f"Failed to convert element {type(item)} to bytes: {convert_error}"
                            )

                # Return the result as bytes
                result_bytes = bytes(result)
                logger.debug(
                    "CircularAudioBuffer.get_all_bytes: returning audio data "
                    "(alternative method)"
                )
                return result_bytes

        except Exception as e:
            # On any error, log it and return an empty array
            logger.error(f"Critical error while getting data from the buffer: {e}")
            return b""

    def get_all_numpy(self, dtype=np.int16) -> np.ndarray:
        """
        Gets all data from the buffer as a numpy array.

        Args:
            dtype: Data type for the numpy array.

        Returns:
            np.ndarray: All audio data from the buffer as a numpy array.
        """
        # Get the bytes and convert them to a numpy array
        audio_bytes = self.get_all_bytes()
        if not audio_bytes:
            return np.array([], dtype=dtype)

        # Convert taking the audio parameters into account
        audio_array = np.frombuffer(audio_bytes, dtype=dtype)

        # If the audio is multichannel, convert it to the correct shape
        if self.channels > 1:
            audio_array = audio_array.reshape(-1, self.channels)

        return audio_array

    def get_last_seconds(self, seconds: float) -> bytes:
        """
        Gets the last N seconds of audio from the buffer.

        Args:
            seconds (float): Number of seconds to get.

        Returns:
            bytes: Audio data for the given period.
        """
        if seconds <= 0:
            return b""

        # Calculate the size of N seconds in bytes
        bytes_per_second = self.sample_rate * self.channels * self.sample_width
        bytes_needed = int(seconds * bytes_per_second)

        # Get all bytes and take only the required amount from the end
        all_bytes = self.get_all_bytes()
        if len(all_bytes) <= bytes_needed:
            return all_bytes

        return all_bytes[-bytes_needed:]

    def get_tail_bytes(self, max_bytes: int) -> bytes:
        """
        Returns the last max_bytes bytes without joining the whole buffer.

        Args:
            max_bytes (int): Maximum number of bytes to return.

        Returns:
            bytes: The last max_bytes bytes from the buffer.
        """
        if max_bytes <= 0:
            return b""
        try:
            # Copy the block references for stable iteration
            blocks = list(self.buffer)
            if not blocks:
                return b""
            remaining = max_bytes
            tail_parts = []
            # Go from the end to the start until the required amount is collected
            for block in reversed(blocks):
                if remaining <= 0:
                    break
                if not isinstance(block, (bytes, bytearray)):
                    try:
                        block = bytes(block)
                    except Exception:
                        continue
                blen = len(block)
                if blen <= remaining:
                    tail_parts.append(block)
                    remaining -= blen
                else:
                    tail_parts.append(block[-remaining:])
                    remaining = 0
                    break
            # Restore the correct order (from old to new)
            tail_parts.reverse()
            result = b"".join(tail_parts)
            return result
        except Exception as e:
            logger.error(f"Error in get_tail_bytes: {e}")
            return b""

    def clear(self) -> None:
        """Clear the buffer"""
        self.buffer.clear()
        self.total_bytes_added = 0

    def get_duration_seconds(self) -> float:
        """
        Gets the current duration of the audio in the buffer in seconds.

        Returns:
            float: Audio duration in seconds.
        """
        bytes_per_second = self.sample_rate * self.channels * self.sample_width
        return (
            len(self.get_all_bytes()) / bytes_per_second if bytes_per_second > 0 else 0
        )

    def __len__(self) -> int:
        """
        Returns the current buffer size in bytes.

        Returns:
            int: Buffer size in bytes.
        """
        return len(self.get_all_bytes())
