"""Small exact PCM peak-page cache; one instance per serialized waveform worker."""
from array import array
from collections import OrderedDict
import struct
from sys import getsizeof

from studio import require
from studio_audio import SAMPLE_BYTES

BLOCK_SAMPLES = 64
BLOCK_BYTES = BLOCK_SAMPLES * SAMPLE_BYTES
BLOCKS_PER_PAGE = 128
MAX_PAGES = 256
PCM_FRAME = struct.Struct("<hh")
PCM_BLOCK = struct.Struct(f"<{BLOCK_SAMPLES*2}h")
MAX_MISS_READ = 64 * 1024


def pcm_extrema(raw, expected):
    require(len(raw) == expected and expected > 0 and expected % SAMPLE_BYTES == 0,
            "PCM waveform window is truncated")
    lo_l, hi_l, lo_r, hi_r = 32767, -32768, 32767, -32768
    for left, right in PCM_FRAME.iter_unpack(raw):
        if left < lo_l: lo_l = left
        if left > hi_l: hi_l = left
        if right < lo_r: lo_r = right
        if right > hi_r: hi_r = right
    return lo_l, hi_l, lo_r, hi_r


def merge(a, b):
    return min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3])


class _PeakPage:
    __slots__ = ("values", "present")

    def __init__(self):
        # Four int16 extrema per block. No cached raw PCM or per-bin JSON.
        self.values = array("h", [0]) * (BLOCKS_PER_PAGE * 4)
        self.present = 0


class WaveformCache:
    def __init__(self, max_pages=MAX_PAGES):
        require(type(max_pages) is int and 1 <= max_pages <= MAX_PAGES, "invalid waveform page budget")
        self.max_pages = max_pages
        self.pages = OrderedDict()
        self.generation = None

    def begin(self, scope, revision):
        generation = (scope, revision)
        if generation != self.generation:
            self.pages.clear()
            self.generation = generation

    def observe(self, identity, signature):
        # A missing sidecar also invalidates previously cached extrema.
        for key in list(self.pages):
            if key[0] == identity and key[1] != signature:
                del self.pages[key]

    def _lookup(self, identity, signature, block, *, touch):
        page, slot = divmod(block, BLOCKS_PER_PAGE)
        key = (identity, signature, page)
        item = self.pages.get(key)
        if item is None or not item.present & (1 << slot):
            return None
        if touch:
            self.pages.move_to_end(key)
        values, i = item.values, slot * 4
        return values[i], values[i+1], values[i+2], values[i+3]

    def _store(self, identity, signature, block, values):
        page, slot = divmod(block, BLOCKS_PER_PAGE)
        key = (identity, signature, page)
        if key not in self.pages:
            if len(self.pages) == self.max_pages:
                self.pages.popitem(last=False)
            self.pages[key] = _PeakPage()
        item = self.pages[key]
        i = slot * 4
        item.values[i], item.values[i+1], item.values[i+2], item.values[i+3] = values
        item.present |= 1 << slot
        self.pages.move_to_end(key)

    def extrema(self, identity, signature, start, size, read, guard, stats):
        """Read only [start,start+size). Reuse full blocks; read all partial edges."""
        require(self.generation is not None, "waveform cache generation not set")
        require(start >= 0 and start % SAMPLE_BYTES == 0 and 0 < size <= MAX_MISS_READ
                and size % SAMPLE_BYTES == 0, "invalid PCM range")
        result = (32767, -32768, 32767, -32768)
        end = start + size
        guard()
        first_full = min(end, ((start + BLOCK_BYTES - 1) // BLOCK_BYTES) * BLOCK_BYTES)
        if first_full > start:
            count = first_full - start
            result = pcm_extrema(read(count, start), count)
        at = first_full
        while at + BLOCK_BYTES <= end:
            guard()
            block = at // BLOCK_BYTES
            hit = self._lookup(identity, signature, block, touch=True)
            if hit is not None:
                result = merge(result, hit)
                stats["hit_blocks"] += 1
                at += BLOCK_BYTES
                continue
            # Coalesce neighbouring misses without crossing a hit or the
            # caller's exact interval.
            run_end = at + BLOCK_BYTES
            while run_end + BLOCK_BYTES <= end and self._lookup(
                    identity, signature, run_end // BLOCK_BYTES, touch=False) is None:
                run_end += BLOCK_BYTES
            count = run_end - at
            raw = read(count, at)
            require(len(raw) == count, "PCM waveform window is truncated")
            for relative in range(0, count, BLOCK_BYTES):
                guard()
                interleaved = PCM_BLOCK.unpack_from(raw, relative)
                left, right = interleaved[::2], interleaved[1::2]
                value = (min(left), max(left), min(right), max(right))
                result = merge(result, value)
                self._store(identity, signature, (at+relative)//BLOCK_BYTES, value)
                stats["miss_blocks"] += 1
            at = run_end
        if at < end:
            guard()
            result = merge(result, pcm_extrema(read(end-at, at), end-at))
        return result

    def report(self, stats):
        # Count retained shallow allocations and shared references once.
        # This is Python-owned cache memory, not process RSS or the OS cache.
        seen = set()
        def retained(obj):
            if id(obj) in seen:
                return 0
            seen.add(id(obj))
            size = getsizeof(obj)
            if isinstance(obj, tuple):
                size += sum(retained(x) for x in obj)
            elif isinstance(obj, _PeakPage):
                size += retained(obj.values) + retained(obj.present)
            return size
        size = getsizeof(self) + getsizeof(self.__dict__) + getsizeof(self.pages)
        size += retained(self.generation) + retained(self.max_pages)
        for key, page in self.pages.items():
            size += retained(key) + retained(page)
        return {**stats, "block_samples": BLOCK_SAMPLES, "pages": len(self.pages),
                "payload_bytes": len(self.pages) * BLOCKS_PER_PAGE * 8,
                "retained_bytes_estimate": size}
