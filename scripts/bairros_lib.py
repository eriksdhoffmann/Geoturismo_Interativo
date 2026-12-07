"""Biblioteca de geracao dos mapas de ID/SDF e aneis UV dos bairros (mesmo formato dos arquivos js/bairros existentes)."""
import base64, io, json
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi


def rasterize_ids(polys_by_idx, W, H):
    """polys_by_idx: lista de (idx, [(exterior_uv, [holes_uv]), ...]) em coords UV (v para cima = linha crescente da imagem)."""
    img = Image.new("L", (W, H), 0)
    dr = ImageDraw.Draw(img)
    items = []
    for idx, parts in polys_by_idx:
        for ext, holes in parts:
            a = abs(sum(ext[i][0] * ext[(i + 1) % len(ext)][1] - ext[(i + 1) % len(ext)][0] * ext[i][1] for i in range(len(ext)))) / 2
            items.append((a, idx, ext, holes))
    items.sort(key=lambda t: -t[0])
    for a, idx, ext, holes in items:
        dr.polygon([(x * W - 0.5, y * H - 0.5) for x, y in ext], fill=idx)
        for h in holes:
            dr.polygon([(x * W - 0.5, y * H - 0.5) for x, y in h], fill=0)
    return np.array(img)


def sdf_from_ids(idm, max_dist_px=16, mode="region"):
    out = np.zeros(idm.shape, dtype=np.float32)
    for idx in np.unique(idm):
        if idx == 0:
            continue
        m = idm == idx
        d = ndi.distance_transform_edt(m)
        out[m] = d[m]
    return np.clip(out / max_dist_px, 0, 1)


def png_b64(arr):
    buf = io.BytesIO()
    Image.fromarray(arr.astype(np.uint8), mode="L").save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def decode_png(b64):
    return np.array(Image.open(io.BytesIO(base64.b64decode(b64))))
