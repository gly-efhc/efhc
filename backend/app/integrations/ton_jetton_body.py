(
    'Bounded TEP-74 payment-body decoder; no network, financial key or '
    'settlement.\n\nOnly complete ordinary generic BoC, standard '
    'internal addresses without\nanycast, and empty or UTF-8 text '
    'forward payloads are supported. Unsupported\nbodies remain '
    'unqualified; CRC is integrity, not a proof of chain inclusion.\n'
)

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from hashlib import sha256

MAX_BOC_BYTES = 8192
MAX_CELLS = 64


def _crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


@dataclass(frozen=True)
class _Cell:
    bits: str
    refs: tuple[int, ...]
    exotic: bool = False
    level_mask: int = 0


# Official USDT library pin from TON Core docs
# 83a5d575511e62424a7b21b5c6270492fc5255bd,
# content/contracts/techniques/using-on-chain-libraries.mdx.
_USDT_WALLET_LIBRARY = bytes.fromhex(
    "8f452d7a4dfd74066b682365177259ed05734435be76b5fd4bd5d8af2b7c3d68"
)
_USDT_WALLET_LIBRARY_COMMITMENT = sha256(
    b"\x08\x42\x02" + _USDT_WALLET_LIBRARY
).hexdigest()


def _is_pinned_usdt_library(cell: _Cell) -> bool:
    return (
        cell.exotic
        and not cell.refs
        and cell.level_mask == 0
        and len(cell.bits) == 264
        and int(cell.bits, 2).to_bytes(33, "big")
        == b"\x02" + _USDT_WALLET_LIBRARY
    )


def _cells(raw: bytes) -> list[_Cell]:
    cells, _ = _read_boc(
        raw, max_bytes=MAX_BOC_BYTES, max_cells=MAX_CELLS
    )
    return cells


def _read_boc(
    raw: bytes,
    *,
    max_bytes: int,
    max_cells: int,
    root_count: int = 1,
    allow_proof_cells: bool = False,
) -> tuple[list[_Cell], tuple[int, ...]]:
    (
        'Read bounded generic BoC framing. Ordinary payment decoders '
        'keep their stricter limits.'
    )
    if not 11 <= len(raw) <= max_bytes or raw[:4] != bytes.fromhex(
        "b5ee9c72"
    ):
        raise ValueError("unsupported BoC")
    flags, offset_size = raw[4:6]
    size = flags & 7
    if flags & 0x38 or not 1 <= size <= 4 or not 1 <= offset_size <= 8:
        raise ValueError("unsupported BoC flags")
    has_index, has_crc = bool(flags & 128), bool(flags & 64)
    if has_crc:
        if _crc32c(raw[:-4]) != int.from_bytes(raw[-4:], "little"):
            raise ValueError("invalid BoC CRC")
        raw = raw[:-4]
    pos = 6

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(raw):
            raise ValueError("truncated BoC")
        part = raw[pos : pos + n]
        pos += n
        return part

    def number(n: int) -> int:
        return int.from_bytes(take(n), "big")

    count, roots, absent = number(size), number(size), number(size)
    total = number(offset_size)
    if (
        not root_count <= count <= max_cells
        or roots != root_count
        or absent
    ):
        raise ValueError("unsupported BoC root/cell count")
    root_indices = tuple(number(size) for _ in range(roots))
    if len(set(root_indices)) != roots or any(
        r >= count for r in root_indices
    ):
        raise ValueError("invalid BoC roots")
    if not allow_proof_cells and root_indices != (0,):
        raise ValueError("unsupported ordinary BoC root")
    index = (
        [number(offset_size) for _ in range(count)]
        if has_index
        else None
    )
    start = pos
    if total != len(raw) - start:
        raise ValueError("incorrect BoC length")
    cells = []
    for i in range(count):
        d1, d2 = take(2)
        ref_count, exotic = d1 & 7, bool(d1 & 8)
        if (
            ref_count > 4
            or d1 & 16
            or (not allow_proof_cells and d1 > 4)
        ):
            raise ValueError("unsupported nonordinary BoC cell")
        data = take((d2 + 1) // 2)
        bits = "".join(f"{b:08b}" for b in data)
        if d2 & 1:
            if not data or data[-1] == 0 or data[-1] == 128:
                raise ValueError("invalid cell top-up")
            bits = bits[: bits.rindex("1")]
        refs = tuple(number(size) for _ in range(ref_count))
        if len(bits) > 1023 or any(not i < r < count for r in refs):
            raise ValueError("invalid cell references")
        if index is not None and index[i] != pos - start:
            raise ValueError("invalid BoC index")
        cells.append(_Cell(bits, refs, exotic, d1 >> 5))
    if pos != len(raw):
        raise ValueError("trailing BoC bytes")
    reachable = set(root_indices)
    for i, cell in enumerate(cells):
        if i in reachable:
            reachable.update(cell.refs)
    if len(reachable) != count:
        raise ValueError("unreachable BoC cells")
    return cells, root_indices


def _body_bytes(provider: str, message: dict) -> bytes:
    if provider == "tonapi":
        value = message.get("raw_body")
        if (
            not isinstance(value, str)
            or len(value) > 2 * MAX_BOC_BYTES
            or not re.fullmatch(r"(?:[0-9a-fA-F]{2})+", value)
        ):
            raise ValueError("invalid TonAPI hex body")
        return bytes.fromhex(value)
    if provider == "toncenter":
        content = message.get("message_content")
        value = (
            content.get("body") if isinstance(content, dict) else None
        )
        if not isinstance(value, str) or len(value) > 4 * (
            (MAX_BOC_BYTES + 2) // 3
        ):
            raise ValueError("invalid TON Center body")
        try:
            raw = base64.b64decode(value, validate=True)
        except ValueError as exc:
            raise ValueError("invalid TON Center base64 body") from exc
        if base64.b64encode(raw).decode("ascii") != value:
            raise ValueError("noncanonical TON Center body encoding")
        return raw
    raise ValueError("unsupported provider")


class _Slice:
    def __init__(self, cells: list[_Cell], index: int = 0):
        self.cells = cells
        self.bits = cells[index].bits
        self.refs = list(cells[index].refs)

    def uint(self, n: int) -> int:
        if n < 0 or n > len(self.bits):
            raise ValueError("truncated TL-B")
        part, self.bits = self.bits[:n], self.bits[n:]
        return int(part, 2) if n else 0

    def coins(self) -> int:
        return self.uint(8 * self.uint(4))

    def address(self, *, optional: bool = False) -> str | None:
        tag = self.uint(2)
        if tag == 0 and optional:
            return None
        if tag != 2 or self.uint(1) != 0:
            raise ValueError("unsupported TL-B address")
        wc = self.uint(8)
        return f"{wc - 256 if wc >= 128 else wc}:{self.uint(256):064x}"

    def payload(self) -> tuple[str, str | None]:
        if self.uint(1):
            if self.bits or len(self.refs) != 1:
                raise ValueError("invalid referenced forward payload")
            part = _Slice(self.cells, self.refs[0])
        else:
            part = self
        if not part.bits and not part.refs:
            return "empty", None
        if part.uint(32) != 0:
            raise ValueError("unsupported nontext forward payload")
        data = bytearray()
        while True:
            if len(part.bits) % 8 or len(part.refs) > 1:
                raise ValueError("invalid text snake")
            while part.bits:
                data.append(part.uint(8))
            if not part.refs:
                break
            part = _Slice(self.cells, part.refs[0])
        if data[:1] == b"\xff":
            raise ValueError("binary comment is not MEMO")
        try:
            return "text", data.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid UTF-8 MEMO") from exc


@dataclass(frozen=True)
class JettonBody:
    query_id: int
    atomic: int
    sender: str
    forward_ton_atomic: int | None
    payload_kind: str
    memo: str | None


def decode_jetton_body(
    provider: str, message: dict, *, opcode: int
) -> JettonBody:
    part = _Slice(_cells(_body_bytes(provider, message)))
    if (
        opcode not in (0x178D4519, 0x7362D09C)
        or part.uint(32) != opcode
    ):
        raise ValueError("Jetton body opcode mismatch")
    query_id, atomic, sender = (
        part.uint(64),
        part.coins(),
        part.address(),
    )
    if not atomic or sender is None:
        raise ValueError("invalid Jetton body amount/sender")
    forward_ton = None
    if opcode == 0x178D4519:
        part.address(optional=True)
        forward_ton = part.coins()
    kind, memo = part.payload()
    return JettonBody(query_id, atomic, sender, forward_ton, kind, memo)


def _ordinary_commitment(
    bits: str, refs: tuple[tuple[bytes, int], ...]
) -> tuple[bytes, int]:
    length = len(bits)
    if length % 8:
        bits += "1" + "0" * (7 - length % 8)
    data = int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""
    representation = (
        bytes((len(refs), length // 8 + (length + 7) // 8))
        + data
        + b"".join(depth.to_bytes(2, "big") for _, depth in refs)
        + b"".join(digest for digest, _ in refs)
    )
    return sha256(representation).digest(), max(
        (depth + 1 for _, depth in refs), default=0
    )


def _ordinary_commitments(
    cells: list[_Cell],
    *,
    root: int = 0,
    allow_library_cells: bool = False,
) -> dict[int, tuple[bytes, int]]:
    reachable = {root}
    for i in range(root, len(cells)):
        if i in reachable:
            reachable.update(cells[i].refs)
    commitments: dict[int, tuple[bytes, int]] = {}
    for i in sorted(reachable, reverse=True):
        cell = cells[i]
        if (
            allow_library_cells
            and cell.exotic
            and not cell.refs
            and not cell.level_mask
            and len(cell.bits) == 264
            and cell.bits.startswith("00000010")
        ):
            # A library reference commits to its typed hash payload,
            # without resolving the library.
            payload = int(cell.bits, 2).to_bytes(33, "big")
            commitments[i] = (
                sha256(bytes((8, 66)) + payload).digest(),
                0,
            )
            continue
        if cell.exotic or cell.level_mask:
            raise ValueError(
                "exotic or levelled cell in ordinary commitment"
            )
        commitments[i] = _ordinary_commitment(
            cell.bits, tuple(commitments[r] for r in cell.refs)
        )
    return commitments


def _transaction_cells(
    raw_hex: str, *, usdt_library: bool = False
) -> list[_Cell]:
    if (
        not isinstance(raw_hex, str)
        or len(raw_hex) > 2 * MAX_BOC_BYTES
        or not re.fullmatch(r"(?:[0-9a-fA-F]{2})+", raw_hex)
    ):
        raise ValueError("invalid raw transaction BoC")
    raw = bytes.fromhex(raw_hex)
    if not usdt_library:
        return _cells(raw)
    cells, roots = _read_boc(
        raw, max_bytes=MAX_BOC_BYTES, max_cells=MAX_CELLS,
        allow_proof_cells=True,
    )
    if roots != (0,) or any(
        (c.exotic or c.level_mask) and not _is_pinned_usdt_library(c)
        for c in cells
    ):
        raise ValueError("unsupported USDT transaction cell")
    return cells


def _transaction_header(
    root: _Slice, root_hash: bytes
) -> tuple[bytes, str, int, bytes, int, int]:
    if root.uint(4) != 7:
        raise ValueError("invalid Transaction TL-B tag")
    account = f"{root.uint(256):064x}"
    lt = root.uint(64)
    prev_hash = root.uint(256).to_bytes(32, "big")
    prev_lt = root.uint(64)
    now = root.uint(32)
    return root_hash, account, lt, prev_hash, prev_lt, now


def decode_transaction_header(
    raw_hex: str,
) -> tuple[bytes, str, int, bytes, int, int]:
    """Read ordinary Transaction header and hash; reject exotic cells."""
    cells = _transaction_cells(raw_hex)
    root_hash, _ = _ordinary_commitments(cells)[0]
    return _transaction_header(_Slice(cells), root_hash)


def decode_usdt_transaction_header(
    raw_hex: str,
) -> tuple[bytes, str, int, bytes, int, int, str, str]:
    """Read exact pinned-USDT transaction including authenticated statuses.

    Only the official typed library cell is additionally permitted; all
    other exotic or levelled cells remain prohibited. The caller must
    have an independently qualified official USDT account binding.
    """
    cells = _transaction_cells(raw_hex, usdt_library=True)
    root_hash, _ = _ordinary_commitments(cells, allow_library_cells=True)[0]
    root = _Slice(cells)
    header = _transaction_header(root, root_hash)
    root.uint(15)  # outmsg_cnt
    statuses = ("uninit", "frozen", "active", "nonexist")
    return (*header, statuses[root.uint(2)], statuses[root.uint(2)])
