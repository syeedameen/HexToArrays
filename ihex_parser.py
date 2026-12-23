"""
Intel HEX (.hex) file parser.

Parses an Intel HEX file into:
  - a flat, byte-addressable memory map (dict: address -> byte value)
  - contiguous "segments" (blocks of consecutive addresses), which is the
    form most microcontroller/EEPROM programmers actually want: a start
    address plus a contiguous array of data bytes for each block.

Supported Intel HEX record types:
  00  Data
  01  End Of File
  02  Extended Segment Address
  03  Start Segment Address   (informational only, stored but not needed for programming)
  04  Extended Linear Address
  05  Start Linear Address    (informational only, stored but not needed for programming)
"""

from dataclasses import dataclass, field
from typing import Dict, List, Tuple, Optional


class IntelHexError(ValueError):
    """Raised when the file is not a valid/parsable Intel HEX file."""
    pass


@dataclass
class HexSegment:
    """A contiguous block of memory: address -> bytes, address is the start."""
    address: int
    data: bytearray = field(default_factory=bytearray)

    @property
    def end_address(self) -> int:
        """Address of the last byte in this segment (inclusive)."""
        return self.address + len(self.data) - 1

    @property
    def length(self) -> int:
        return len(self.data)


@dataclass
class ParsedHex:
    segments: List[HexSegment]
    start_linear_address: Optional[int] = None
    start_segment_address: Optional[int] = None
    record_count: int = 0

    @property
    def total_bytes(self) -> int:
        return sum(seg.length for seg in self.segments)

    @property
    def min_address(self) -> Optional[int]:
        if not self.segments:
            return None
        return min(seg.address for seg in self.segments)

    @property
    def max_address(self) -> Optional[int]:
        if not self.segments:
            return None
        return max(seg.end_address for seg in self.segments)

    def to_flat_arrays(self) -> Tuple[List[int], List[int]]:
        """
        Returns (address_array, data_array) where both lists are the same
        length and address_array[i] is the address of data_array[i].
        This is the fully-expanded, per-byte form some simple programmers want.
        Note: if segments are non-contiguous, addresses will jump between them.
        """
        addresses: List[int] = []
        data: List[int] = []
        for seg in sorted(self.segments, key=lambda s: s.address):
            for offset, byte_val in enumerate(seg.data):
                addresses.append(seg.address + offset)
                data.append(byte_val)
        return addresses, data

    def to_memory_dict(self) -> Dict[int, int]:
        """Returns a dict mapping every programmed address to its byte value."""
        mem: Dict[int, int] = {}
        for seg in self.segments:
            for offset, byte_val in enumerate(seg.data):
                mem[seg.address + offset] = byte_val
        return mem


def _parse_line(line: str, line_no: int) -> Optional[Tuple[int, int, int, bytes]]:
    """Parse one Intel HEX record line. Returns (byte_count, address, record_type, data) or None for blank lines."""
    line = line.strip()
    if not line:
        return None
    if not line.startswith(":"):
        raise IntelHexError(f"Line {line_no}: record does not start with ':'")

    body = line[1:]
    if len(body) < 10:
        raise IntelHexError(f"Line {line_no}: record too short")

    try:
        raw = bytes.fromhex(body)
    except ValueError as exc:
        raise IntelHexError(f"Line {line_no}: invalid hex characters ({exc})")

    if len(raw) < 5:
        raise IntelHexError(f"Line {line_no}: record too short after decoding")

    byte_count = raw[0]
    address = (raw[1] << 8) | raw[2]
    record_type = raw[3]
    expected_len = 4 + byte_count + 1  # header(4) + data + checksum(1)
    if len(raw) != expected_len:
        raise IntelHexError(
            f"Line {line_no}: declared byte count {byte_count} doesn't match "
            f"actual data length"
        )

    data = raw[4:4 + byte_count]
    checksum = raw[-1]

    computed = (-(sum(raw[:-1]))) & 0xFF
    if computed != checksum:
        raise IntelHexError(
            f"Line {line_no}: checksum mismatch (expected {computed:02X}, got {checksum:02X})"
        )

    return byte_count, address, record_type, data


def parse_intel_hex(text: str) -> ParsedHex:
    """
    Parse the full contents of an Intel HEX file (as a string) and return a
    ParsedHex object with merged, contiguous segments.
    """
    extended_linear_base = 0      # from record type 04 (bits 16-31 of address)
    extended_segment_base = 0     # from record type 02 (segment * 16)
    start_linear_address: Optional[int] = None
    start_segment_address: Optional[int] = None

    # address -> byte, built up record by record, then compacted into segments
    memory: Dict[int, int] = {}
    saw_eof = False
    record_count = 0

    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        parsed = _parse_line(line, line_no)
        if parsed is None:
            continue
        byte_count, address, record_type, data = parsed
        record_count += 1

        if record_type == 0x00:  # Data
            base = extended_linear_base + extended_segment_base
            for i, b in enumerate(data):
                memory[base + address + i] = b

        elif record_type == 0x01:  # End Of File
            saw_eof = True
            break

        elif record_type == 0x02:  # Extended Segment Address
            if byte_count != 2:
                raise IntelHexError(f"Line {line_no}: type 02 record must have 2 data bytes")
            segment = (data[0] << 8) | data[1]
            extended_segment_base = segment * 16
            extended_linear_base = 0  # type 02 and 04 are mutually exclusive in practice

        elif record_type == 0x03:  # Start Segment Address (CS:IP) - informational
            if byte_count != 4:
                raise IntelHexError(f"Line {line_no}: type 03 record must have 4 data bytes")
            cs = (data[0] << 8) | data[1]
            ip = (data[2] << 8) | data[3]
            start_segment_address = (cs << 4) + ip

        elif record_type == 0x04:  # Extended Linear Address
            if byte_count != 2:
                raise IntelHexError(f"Line {line_no}: type 04 record must have 2 data bytes")
            upper = (data[0] << 8) | data[1]
            extended_linear_base = upper << 16
            extended_segment_base = 0

        elif record_type == 0x05:  # Start Linear Address - informational
            if byte_count != 4:
                raise IntelHexError(f"Line {line_no}: type 05 record must have 4 data bytes")
            start_linear_address = (data[0] << 24) | (data[1] << 16) | (data[2] << 8) | data[3]

        else:
            raise IntelHexError(f"Line {line_no}: unsupported record type {record_type:02X}")

    if not saw_eof:
        raise IntelHexError("No End-Of-File (:00000001FF) record found — file may be truncated")

    segments = _compact_to_segments(memory)
    return ParsedHex(
        segments=segments,
        start_linear_address=start_linear_address,
        start_segment_address=start_segment_address,
        record_count=record_count,
    )


def _compact_to_segments(memory: Dict[int, int]) -> List[HexSegment]:
    """Merge a sparse address->byte dict into a list of contiguous HexSegments."""
    if not memory:
        return []
    segments: List[HexSegment] = []
    current: Optional[HexSegment] = None
    for addr in sorted(memory.keys()):
        value = memory[addr]
        if current is not None and addr == current.address + len(current.data):
            current.data.append(value)
        else:
            current = HexSegment(address=addr, data=bytearray([value]))
            segments.append(current)
    return segments


def parse_intel_hex_file(path: str) -> ParsedHex:
    with open(path, "r", encoding="ascii", errors="replace") as f:
        return parse_intel_hex(f.read())
