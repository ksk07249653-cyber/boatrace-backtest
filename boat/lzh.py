"""LHA（.lzh / -lh5-）の展開。Python 標準ライブラリだけで動くように自前で実装しています。

ボートレース公式のデータ（番組表・競走成績）は -lh5- 形式の lzh で配布されています。
"""

import struct

DICBIT = 13
NC = 510          # 文字(256) + 一致長(3〜256)
NT = 19
NP = 14
CBIT = 9
TBIT = 5
PBIT = 4


class _Bits:
    def __init__(self, data):
        self.d = data + b"\x00\x00\x00\x00"
        self.pos = 0  # ビット位置

    def peek(self, n):
        if n == 0:
            return 0
        p = self.pos
        b = p >> 3
        v = (self.d[b] << 16) | (self.d[b + 1] << 8) | self.d[b + 2]
        return (v >> (24 - (p & 7) - n)) & ((1 << n) - 1)

    def skip(self, n):
        self.pos += n

    def get(self, n):
        v = self.peek(n)
        self.pos += n
        return v


class _Table:
    """正準ハフマン符号の復号表。"""

    def __init__(self, lengths, single=None):
        self.single = single
        if single is not None:
            return
        self.maxlen = max(lengths) if any(lengths) else 0
        size = 1 << self.maxlen
        self.sym = [0] * size
        self.ln = [0] * size
        code = 0
        for L in range(1, self.maxlen + 1):
            for s, l in enumerate(lengths):
                if l == L:
                    shift = self.maxlen - L
                    start = code << shift
                    for k in range(start, start + (1 << shift)):
                        self.sym[k] = s
                        self.ln[k] = L
                    code += 1
            code <<= 1

    def decode(self, bits):
        if self.single is not None:
            return self.single
        k = bits.peek(self.maxlen)
        bits.skip(self.ln[k])
        return self.sym[k]


def _read_pt(bits, nn, nbit, special):
    n = bits.get(nbit)
    if n == 0:
        return _Table(None, single=bits.get(nbit))
    lens = [0] * nn
    i = 0
    while i < n:
        c = bits.peek(3)
        if c == 7:
            bits.skip(3)
            while bits.get(1):
                c += 1
        else:
            bits.skip(3)
        lens[i] = c
        i += 1
        if i == special:
            z = bits.get(2)
            for _ in range(z):
                lens[i] = 0
                i += 1
    return _Table(lens)


def _read_c(bits, pt):
    n = bits.get(CBIT)
    if n == 0:
        return _Table(None, single=bits.get(CBIT))
    lens = [0] * NC
    i = 0
    while i < n:
        c = pt.decode(bits)
        if c <= 2:
            if c == 0:
                c = 1
            elif c == 1:
                c = bits.get(4) + 3
            else:
                c = bits.get(CBIT) + 20
            i += c
        else:
            lens[i] = c - 2
            i += 1
    return _Table(lens)


def decode_lh5(data, size):
    bits = _Bits(data)
    out = bytearray()
    remain = 0
    ct = pt = None
    while len(out) < size:
        if remain == 0:
            remain = bits.get(16)
            t = _read_pt(bits, NT, TBIT, 3)
            ct = _read_c(bits, t)
            pt = _read_pt(bits, NP, PBIT, -1)
        remain -= 1
        c = ct.decode(bits)
        if c < 256:
            out.append(c)
        else:
            length = c - 253
            j = pt.decode(bits)
            if j > 1:
                j = (1 << (j - 1)) + bits.get(j - 1)
            start = len(out) - j - 1
            if start + length <= len(out):
                out += out[start:start + length]
            else:
                for k in range(length):
                    out.append(out[start + k])
    return bytes(out[:size])


def extract(blob):
    """lzh アーカイブ内のファイルを {名前: 中身(bytes)} で返す（-lh0- / -lh5-、ヘッダーレベル0〜2）。"""
    files = {}
    p = 0
    while p < len(blob) and blob[p] != 0:
        level = blob[p + 20]
        method = blob[p + 2:p + 7]
        if level in (0, 1):
            hsize = blob[p] + 2
            comp, orig = struct.unpack_from("<II", blob, p + 7)
            nlen = blob[p + 21]
            name = blob[p + 22:p + 22 + nlen].decode("cp932", "replace")
            q = p + hsize
            if level == 1:
                nxt = struct.unpack_from("<H", blob, p + hsize - 2)[0]
                while nxt:
                    ext = blob[q:q + nxt]
                    comp -= nxt
                    if ext[0] == 1:
                        name = ext[1:-2].decode("cp932", "replace")
                    q += nxt
                    nxt = struct.unpack_from("<H", ext, len(ext) - 2)[0]
        elif level == 2:
            hsize = struct.unpack_from("<H", blob, p)[0]
            comp, orig = struct.unpack_from("<II", blob, p + 7)
            name = ""
            r = p + 24
            nxt = struct.unpack_from("<H", blob, r)[0]
            r += 2
            while nxt:
                ext = blob[r:r + nxt]
                if ext[0] == 1:
                    name = ext[1:-2].decode("cp932", "replace")
                r += nxt
                nxt = struct.unpack_from("<H", ext, len(ext) - 2)[0]
            q = p + hsize
        else:
            raise ValueError(f"未対応のLHAヘッダーレベル: {level}")
        body = blob[q:q + comp]
        if method == b"-lh0-":
            files[name] = bytes(body)
        elif method == b"-lh5-":
            files[name] = decode_lh5(body, orig)
        else:
            raise ValueError(f"未対応の圧縮方式: {method!r}")
        p = q + comp
    return files
