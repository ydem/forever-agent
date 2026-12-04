"""BLP2 decoder (DXT1/DXT3/DXT5 + paletted + raw BGRA), enough for AzerothGPS's MapZones art.

AzerothGPS Atlas/Media/Textures/MapZones/<i>_<j>.blp is BLP2, compression 2 (DXT),
alphaDepth 8 -> DXT5, 512x512, mip 0 at offset 1172 (header 148 + palette 1024).
"""
import struct

import numpy as np


def _rgb565(v):
    r = ((v >> 11) & 0x1F).astype(np.float32) * (255.0 / 31.0)
    g = ((v >> 5) & 0x3F).astype(np.float32) * (255.0 / 63.0)
    b = (v & 0x1F).astype(np.float32) * (255.0 / 31.0)
    return np.stack([r, g, b], axis=-1)


def _dxt_color(blk):
    """blk: (n, 8) uint8 -> (n, 4, 4, 3) -> (n*4*4, 3) float; returns (rgb per pixel, index per pixel)."""
    c0 = blk[:, 0].astype(np.int32) | (blk[:, 1].astype(np.int32) << 8)
    c1 = blk[:, 2].astype(np.int32) | (blk[:, 3].astype(np.int32) << 8)
    idx = (blk[:, 4].astype(np.uint32)
           | (blk[:, 5].astype(np.uint32) << 8)
           | (blk[:, 6].astype(np.uint32) << 16)
           | (blk[:, 7].astype(np.uint32) << 24))
    four = c0 > c1
    e0, e1 = _rgb565(c0), _rgb565(c1)
    e2 = np.where(four[:, None], (2 * e0 + e1) / 3.0, (e0 + e1) / 2.0)
    e3 = np.where(four[:, None], (e0 + 2 * e1) / 3.0, np.zeros_like(e0))
    table = np.stack([e0, e1, e2, e3], axis=1)              # (n, 4, 3)
    sel = np.stack([(idx >> (2 * k)) & 3 for k in range(16)], axis=1)  # (n,16)
    cols = table[np.arange(len(blk))[:, None], sel]          # (n,16,3)
    pixel = sel.reshape(-1, 4, 4).transpose(0, 2, 1).reshape(len(blk), 4, 4)  # (n,4,4)
    return cols.reshape(len(blk), 4, 4, 3), pixel


def _dxt5_alpha(blk):
    a0 = blk[:, 0].astype(np.float32)
    a1 = blk[:, 1].astype(np.float32)
    bits = np.zeros(len(blk), dtype=np.uint64)
    for k in range(6):
        bits |= blk[:, 2 + k].astype(np.uint64) << np.uint64(8 * k)
    hi = a0 > a1
    table = np.empty((len(blk), 8), dtype=np.float32)
    table[:, 0] = a0
    table[:, 1] = a1
    for i in range(2, 8):
        w0, w1 = (8 - i - 1), (i - 1)
        eight = (a0 * w0 + a1 * w1) / 7.0
        six = (a0 * w0 + a1 * w1) / 5.0
        table[:, i] = np.where(hi, eight, six)
    table[:, 6] = np.where(hi, table[:, 6], 0.0)
    table[:, 7] = np.where(hi, table[:, 7], 255.0)
    sel = np.stack([((bits >> np.uint64(3 * k)) & np.uint64(7)).astype(np.int64) for k in range(16)], axis=1)
    a = table[np.arange(len(blk))[:, None], sel]
    return a.reshape(len(blk), 4, 4)


def decode(path):
    raw = open(path, "rb").read()
    if raw[:4] != b"BLP2":
        raise ValueError("not BLP2: %s" % path)
    comp, alpha_depth = raw[8], raw[9]
    w, h = struct.unpack("<II", raw[12:20])
    off0, size0 = struct.unpack("<I", raw[20:24])[0], struct.unpack("<I", raw[84:88])[0]
    if comp == 2:
        data = np.frombuffer(raw, dtype=np.uint8, count=size0, offset=off0)
        nb_w, nb_h = w // 4, h // 4
        nblocks = nb_w * nb_h
        if size0 == nblocks * 8:
            # DXT1: 8-byte blocks. alpha_depth 1 = punch-through (sel 3 with c0<=c1)
            flat = data.reshape(-1, 8)
            rgb, _ = _dxt_color(flat)
            if alpha_depth == 1:
                c0 = flat[:, 0].astype(np.int32) | (flat[:, 1].astype(np.int32) << 8)
                c1 = flat[:, 2].astype(np.int32) | (flat[:, 3].astype(np.int32) << 8)
                idx = (flat[:, 4].astype(np.uint32) | (flat[:, 5].astype(np.uint32) << 8)
                       | (flat[:, 6].astype(np.uint32) << 16) | (flat[:, 7].astype(np.uint32) << 24))
                sel = np.stack([((idx >> (2 * k)) & 3) for k in range(16)], axis=1)
                alpha = np.where(((c0 <= c1)[:, None] & (sel == 3)).reshape(-1, 4, 4),
                                 0.0, 255.0).astype(np.float32)
            else:
                alpha = np.full((len(flat), 4, 4), 255.0, dtype=np.float32)
        else:
            blocks = data.reshape(nb_h, nb_w, 16)
            flat = blocks.reshape(-1, 16)
            rgb, _ = _dxt_color(flat[:, 8:16])
            if alpha_depth == 8:
                alpha = _dxt5_alpha(flat)
            elif alpha_depth == 4:
                a = np.stack([(((flat[:, 2:8] >> (4 * (k // 2))) & 0xF) if k % 2 == 0
                               else (flat[:, 2:8] >> (4 * (k // 2))) & 0xF) for k in range(8)], axis=1)
                sel = np.stack([(a[:, k // 8] >> (0,)) * 0 for k in range(16)], axis=1) if False else None
                alpha = np.zeros((len(flat), 4, 4), dtype=np.float32)
                bits = np.zeros(len(flat), dtype=np.uint64)
                for k in range(6):
                    bits |= flat[:, 2 + k].astype(np.uint64) << np.uint64(8 * k)
                for p in range(16):
                    v = ((bits >> np.uint64(4 * p)) & np.uint64(0xF)).astype(np.float32) * 17.0
                    alpha[:, p // 4, p % 4] = v
            else:
                alpha = np.full((len(flat), 4, 4), 255.0, dtype=np.float32)
        img = np.concatenate([rgb, alpha[..., None]], axis=-1)
        img = img.reshape(nb_h, nb_w, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(h, w, 4)
        return np.clip(img, 0, 255).astype(np.uint8), w, h
    if comp == 1:
        pal = np.frombuffer(raw, dtype=np.uint8, count=1024, offset=148).reshape(256, 4)[:, [2, 1, 0, 3]]
        idx = np.frombuffer(raw, dtype=np.uint8, count=w * h, offset=off0 + 1024 * 0).reshape(h, w)
        img = pal[idx]
        if alpha_depth == 8:
            a = np.frombuffer(raw, dtype=np.uint8, count=w * h, offset=off0 + w * h).reshape(h, w)
            img = img.copy()
            img[..., 3] = a
        return img.astype(np.uint8), w, h
    if comp == 3:
        img = np.frombuffer(raw, dtype=np.uint8, count=w * h * 4, offset=off0).reshape(h, w, 4)[:, :, [2, 1, 0, 3]]
        return img.astype(np.uint8), w, h
    raise ValueError("unsupported BLP compression %d in %s" % (comp, path))


if __name__ == "__main__":
    import sys
    from PIL import Image
    for p in sys.argv[1:]:
        img, w, h = decode(p)
        out = p.rsplit(".", 1)[0] + ".png"
        Image.fromarray(img, "RGBA").save(out)
        print(out, w, h)
