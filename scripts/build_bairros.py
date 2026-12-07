"""Gera bairros/localidades (poligonos + ID/SDF) dos municipios de SC que ainda nao tem bairros no GeoSC.

Fontes (todas oficiais/abertas):
  - Setores Censitarios IBGE 2022 (poligonos e situacao urbana/rural)      -> dados_fonte/ibge2022/setores
  - CNEFE IBGE 2022 (cada endereco traz a localidade/bairro DSC_LOCALIDADE e o setor) -> dados_fonte/cnefe
  - OpenStreetMap (nomes com grafia/acentuacao de mapa, para validar)       -> dados_fonte/osm

Metodo: cada setor censitario recebe o nome da localidade dominante dos seus enderecos; setores mistos sao divididos
por Voronoi dos proprios enderecos (sempre recortados no limite do setor). Setores sem endereco herdam a localidade mais
proxima (ou 'Area Rural'). Poligonos = uniao dos pedacos de mesmo nome. Saida no mesmo formato de js/bairros/*.
"""
import collections, csv, glob, json, math, os, re, sys, unicodedata
import numpy as np
import geopandas as gpd
from pyproj import Geod
from scipy.spatial import cKDTree
from shapely.ops import voronoi_diagram
from shapely.algorithms.polylabel import polylabel
from shapely.geometry import MultiPoint, Point, Polygon, MultiPolygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

sys.path.insert(0, os.path.dirname(__file__))
from bairros_lib import rasterize_ids, png_b64
from scipy import ndimage as ndi

GEOD = Geod(ellps="WGS84")
PALETTE = ["#f59e0b", "#fb7185", "#2dd4bf", "#38bdf8", "#a78bfa"]
RURAL_GENERIC = re.compile(r"^(ZONA RURAL|AREA RURAL|RURAL|INTERIOR|ZONA|S/?N|SN|SEM NOME|SEM DENOMINACAO|NAO INFORMADO|-+|\d+)$")
PARTICLES = {"DE", "DA", "DO", "DAS", "DOS", "E", "EM", "NA", "NO", "NAS", "NOS"}
ABBR = {"STA": "SANTA", "STO": "SANTO", "SRA": "SENHORA", "SR": "SENHOR", "SAO": "SAO", "CEL": "CORONEL", "PROF": "PROFESSOR", "DR": "DOUTOR"}
MAX_LABELS = 60
MIN_ADDR = 12


def norm(s):
    s = unicodedata.normalize("NFD", str(s))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s.upper().strip())


def load_js(path):
    txt = open(path, encoding="utf-8").read()
    i = txt.find("]={") + 2
    return json.loads(txt[i:].rstrip(";\n "))


# --------------------------------------------------------------------------------------
# Dicionario de acentuacao (palavra -> forma acentuada) a partir de nomes IBGE/OSM
# --------------------------------------------------------------------------------------
class Accents:
    def __init__(self):
        self.word = collections.defaultdict(collections.Counter)
        self.full = collections.defaultdict(collections.Counter)

    def add(self, name, weight=1):
        if not name or not isinstance(name, str):
            return
        name = re.sub(r"\s+", " ", name.strip())
        if len(name) < 2:
            return
        self.full[norm(name)][name] += weight
        for w in re.split(r"[\s/]+", name):
            if w:
                self.word[norm(w)][w] += weight

    def fix_word(self, w):
        c = self.word.get(w)
        if not c:
            return None
        # so aceita formas com acento (diferentes do plano) ou capitalizadas
        cands = [(n, f) for f, n in c.items() if f.lower() == f.lower()]
        accented = [(n, f) for n, f in cands if norm(f) == w and f.upper() != f and any(ord(ch) > 127 for ch in f)]
        if accented:
            return max(accented)[1].lower()
        return None

    def display(self, raw, muni_full=None):
        n = norm(raw)
        if muni_full and n in muni_full:
            return muni_full[n].most_common(1)[0][0]
        if n in self.full:
            return self.full[n].most_common(1)[0][0]
        words = []
        for i, w in enumerate(n.split(" ")):
            w = ABBR.get(w, w)
            if w in PARTICLES and i > 0:
                words.append(w.lower())
                continue
            if re.fullmatch(r"[IVXLC]{2,6}", w):
                words.append(w)
                continue
            fixed = self.fix_word(w)
            if fixed:
                words.append(fixed[:1].upper() + fixed[1:])
            elif "-" in w or "'" in w:
                words.append("-".join(p.capitalize() for p in w.split("-")))
            else:
                words.append(w.capitalize())
        return " ".join(words)


def build_accents(setores, bairros_gdf, osm_dir):
    acc = Accents()
    for col in ("NM_MUN", "NM_DIST", "NM_AGLOM", "NM_NU", "NM_FCU", "NM_SUBDIST"):
        for v in setores[col].dropna().unique():
            acc.add(v, 3)
    for v in bairros_gdf["NM_BAIRRO"].dropna():
        acc.add(v, 3)
    for p in glob.glob("js/bairros/*-data.js"):
        for b in load_js(p)["bairros"]:
            acc.add(b["nome"], 2)
    for p in glob.glob(f"{osm_dir}/*.json"):
        try:
            for e in json.load(open(p, encoding="utf-8"))["elements"]:
                acc.add(e.get("tags", {}).get("name"), 4)
        except Exception:
            pass
    return acc


# --------------------------------------------------------------------------------------
# CNEFE
# --------------------------------------------------------------------------------------
def read_cnefe(code, sec=None):
    """Le os enderecos do CNEFE. Se 'sec' (GeoDataFrame de setores) for dado, o setor de cada endereco e obtido
    por posicao (ponto dentro do poligono) - evita divergencias de codigo entre CNEFE e malha de setores."""
    path = f"dados_fonte/cnefe/{code}.csv"
    rows = []
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            try:
                lat = float(r["LATITUDE"]); lon = float(r["LONGITUDE"])
            except Exception:
                continue
            rows.append([r["COD_SETOR"][:15], norm(r["DSC_LOCALIDADE"] or ""), lon, lat])
    if sec is not None and rows:
        import shapely
        geoms = list(sec.geometry)
        codes = list(sec["CD_SETOR"].astype(str))
        tree = STRtree(geoms)
        pts = shapely.points([(r[2], r[3]) for r in rows])
        hit_pts, hit_geo = tree.query(pts, predicate="within")
        assigned = np.full(len(rows), -1)
        assigned[hit_pts] = hit_geo
        miss = np.where(assigned < 0)[0]
        for i in miss:
            assigned[i] = int(tree.nearest(pts[i]))
        mism = 0
        for i, r in enumerate(rows):
            new = codes[assigned[i]]
            if new != r[0]:
                mism += 1
            r[0] = new
        read_cnefe.last_mismatch = mism / len(rows)
    return [tuple(r) for r in rows]


def pick_geoms(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if g.geom_type in ("MultiPolygon", "GeometryCollection"):
        out = []
        for p in g.geoms:
            out += pick_geoms(p)
        return out
    return []


def split_sector(poly, pts, labels):
    """Divide o poligono do setor entre os rotulos dos enderecos (Voronoi), sempre dentro do setor."""
    uniq = {}
    for (x, y), lab in zip(pts, labels):
        uniq[(round(x, 6), round(y, 6))] = lab
    keys = list(uniq.keys())
    if len(keys) < 2 or len(set(uniq.values())) < 2:
        return {labels[0]: poly}
    try:
        cells = voronoi_diagram(MultiPoint(keys), envelope=poly.buffer(0.01))
    except Exception:
        return {collections.Counter(labels).most_common(1)[0][0]: poly}
    by = collections.defaultdict(list)
    for cell in cells.geoms:
        # associa a celula ao ponto que ela contem
        for k in keys:
            if cell.contains(Point(k)):
                by[uniq[k]].append(cell)
                break
    out = {}
    for lab, cs in by.items():
        g = unary_union(cs).intersection(poly)
        if not g.is_empty:
            out[lab] = g
    covered = unary_union(list(out.values())) if out else None
    if covered is None:
        return {collections.Counter(labels).most_common(1)[0][0]: poly}
    rest = poly.difference(covered)
    if not rest.is_empty and rest.area > 1e-12:
        dom = collections.Counter(labels).most_common(1)[0][0]
        out[dom] = unary_union([out[dom], rest]) if dom in out else rest
    return out


def build_municipality(code, mun, sec, cnefe, acc, osm_names, frame, tb):
    sec = sec.copy()
    sec["cod"] = sec["CD_SETOR"].astype(str)
    total_addr = len(cnefe)
    if total_addr == 0:
        raise RuntimeError("CNEFE vazio")
    # --- normaliza rotulos de endereco
    rural_secs = set(sec.loc[sec["SITUACAO"] == "Rural", "cod"])
    muni_norm = norm(mun["name"])
    labs = [r[1] for r in cnefe]
    def generic(l):
        return (not l) or bool(RURAL_GENERIC.match(l))
    cnt = collections.Counter(l for l in labs if not generic(l))
    # absorve rotulos pequenos no vizinho mais proximo (por enderecos)
    big = {l for l, n in cnt.items() if n >= MIN_ADDR}
    while len(big) > MAX_LABELS:
        big.remove(min(big, key=lambda l: cnt[l]))
    pts = np.array([(r[2] * math.cos(math.radians(-27.5)), r[3]) for r in cnefe])
    lab_arr = np.array(labs, dtype=object)
    is_big = np.array([l in big for l in labs])
    if is_big.any():
        tree = cKDTree(pts[is_big])
        big_idx = np.where(is_big)[0]
        for i in np.where(~is_big)[0]:
            if generic(labs[i]):
                lab_arr[i] = ""   # generico: decide pela situacao do setor
                continue
            d, j = tree.query(pts[i])
            lab_arr[i] = labs[big_idx[j]]
    else:
        lab_arr[:] = ""
    # CENTRO em setor rural vira Area Rural
    by_sec = collections.defaultdict(list)
    for r, lab in zip(cnefe, lab_arr):
        if lab in ("CENTRO", muni_norm, "SEDE") and r[0] in rural_secs:
            lab = ""
        by_sec[r[0]].append(((r[2], r[3]), lab))
    # arvore dos enderecos com rotulo valido (para setores vazios)
    valid = [(p, l) for sid, lst in by_sec.items() for p, l in lst if l]
    vtree = cKDTree(np.array([(p[0] * math.cos(math.radians(-27.5)), p[1]) for p, _ in valid])) if valid else None
    vlabs = [l for _, l in valid]
    pieces = collections.defaultdict(list)    # rotulo -> [geom]
    addr_urban = collections.Counter(); addr_total = collections.Counter()
    for _, row in sec.iterrows():
        poly = row.geometry
        if poly is None or poly.is_empty:
            continue
        lst = by_sec.get(row["cod"], [])
        urban = row["SITUACAO"] == "Urbana"
        lbl_list = [l for _, l in lst]
        named = [(p, l) for p, l in lst if l]
        if named:
            cl = collections.Counter(l for _, l in named)
            dom, n = cl.most_common(1)[0]
            if n / len(named) >= 0.85 or len(cl) == 1:
                pieces[dom].append(poly)
                addr_total[dom] += len(named); addr_urban[dom] += len(named) if urban else 0
            else:
                parts = split_sector(poly, [p for p, _ in named], [l for _, l in named])
                for lab, g in parts.items():
                    pieces[lab].append(g)
                for _, l in named:
                    addr_total[l] += 1; addr_urban[l] += 1 if urban else 0
        else:
            lab = "AREA RURAL"
            if vtree is not None:
                c = poly.representative_point()
                d, j = vtree.query((c.x * math.cos(math.radians(-27.5)), c.y))
                # ~ distancia em graus; 0.045 deg ~ 5 km
                if (urban and d < 0.12) or d < 0.045:
                    lab = vlabs[j]
            pieces[lab].append(poly)
            if lab != "AREA RURAL":
                addr_total[lab] += 0
    # --- une pedacos por rotulo
    P = unary_union(list(sec.geometry))
    names_osm = osm_names
    out = []
    muni_full = collections.defaultdict(collections.Counter)
    for k, v in names_osm.items():
        muni_full[k].update(v)
    for lab, gs in pieces.items():
        g = unary_union(gs).intersection(P)
        if g.is_empty:
            continue
        out.append([lab, g])
    return out, addr_total, addr_urban, muni_full


def to_uv(frame, tb):
    lon0, lat0, lon1, lat1 = frame
    def f(c):
        return [(round(tb[0] + (x - lon0) / (lon1 - lon0) * (tb[2] - tb[0]), 5), round(tb[1] + (y - lat0) / (lat1 - lat0) * (tb[3] - tb[1]), 5)) for x, y in c]
    return f


def geom_area_km2(g):
    a = 0.0
    for p in pick_geoms(g):
        a += abs(GEOD.geometry_area_perimeter(p)[0])
        for h in p.interiors:
            a -= abs(GEOD.geometry_area_perimeter(Polygon(h))[0])
    return a / 1e6


def slug(s):
    s = norm(s).lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s or "x"


def color_graph(items):
    """Coloracao gulosa: vizinhos (que se tocam) recebem cores diferentes."""
    geoms = [it["geom"].buffer(0.00002) for it in items]
    tree = STRtree(geoms)
    nbrs = [set() for _ in items]
    for i, g in enumerate(geoms):
        for j in tree.query(g):
            j = int(j)
            if j != i and geoms[i].intersects(geoms[j]):
                nbrs[i].add(j)
    order = sorted(range(len(items)), key=lambda i: -len(nbrs[i]))
    col = {}
    usage = collections.Counter()
    for i in order:
        used = {col[j] for j in nbrs[i] if j in col}
        free = [c for c in range(len(PALETTE)) if c not in used]
        pick = min(free, key=lambda c: usage[c]) if free else min(range(len(PALETTE)), key=lambda c: usage[c])
        col[i] = pick; usage[pick] += 1
    for i, it in enumerate(items):
        it["color"] = PALETTE[col[i]]


def process(code, mun, setores, bairros_unused, acc, osm_dir):
    sec = setores[setores["CD_MUN"] == code]
    cnefe = read_cnefe(code, sec)
    frame = sec.geometry.union_all().bounds
    tb = mun["texBounds"]
    # nomes OSM do municipio
    osm_names = collections.defaultdict(collections.Counter)
    osm_places = {}
    op = f"{osm_dir}/{code}.json"
    if os.path.exists(op):
        for e in json.load(open(op, encoding="utf-8"))["elements"]:
            nm = e.get("tags", {}).get("name")
            if nm:
                osm_names[norm(nm)][nm] += 1
                osm_places[norm(nm)] = e.get("tags", {}).get("place") or "admin"
    pieces, addr_total, addr_urban, muni_full = build_municipality(code, mun, sec, cnefe, acc, osm_names, frame, tb)
    P = unary_union(list(sec.geometry))
    lon0, lat0, lon1, lat1 = frame
    ay = mun["uvAffine"]["ay"]
    items = []
    for lab, g in pieces:
        if lab == "AREA RURAL":
            nome = "Ãrea Rural"; tipo = "Ãrea Rural (complemento IBGE)"; src = "setores"
        else:
            nome = acc.display(lab, muni_full)
            urb_share = addr_urban[lab] / max(1, addr_total[lab])
            tipo = ("Bairro (CNEFE + Setores IBGE 2022)" if urb_share >= 0.5 else "Comunidade Rural (CNEFE + Setores IBGE 2022)")
            src = "osm+cnefe" if lab in osm_names else "cnefe"
        items.append({"lab": lab, "nome": nome, "tipo": tipo, "src": src, "geom": g, "addr": addr_total.get(lab, 0)})
    # fixa ordem: alfabetica, Area Rural por ultimo
    items.sort(key=lambda it: (it["nome"] == "Ãrea Rural", norm(it["nome"])))
    if len(items) > 250:
        raise RuntimeError("rotulos demais")
    n = len(items)
    L = 1024 if n >= 25 else 768
    if ay >= 1:
        W, H = L, max(1, round(L / ay))
    else:
        W, H = max(1, round(L * ay)), L
    tol = 0.5 * (lon1 - lon0) / W
    for it in items:
        it["geom"] = it["geom"].simplify(tol, preserve_topology=True)
    color_graph(items)
    f_uv = to_uv(frame, tb)
    total_area = sum(geom_area_km2(it["geom"]) for it in items) or 1.0
    seen = collections.Counter()
    bairros = []
    raster_input = []
    for idx, it in enumerate(items, start=1):
        parts = sorted(pick_geoms(it["geom"]), key=lambda p: -p.area)
        main_area = parts[0].area
        keep = [p for p in parts if p.area >= max(main_area * 0.002, 0.0)]
        keep = keep[:40]
        rings = [f_uv(p.exterior.coords) for p in keep]
        raster_input.append((idx, [(f_uv(p.exterior.coords), [f_uv(h.coords) for h in p.interiors]) for p in keep]))
        lbl = polylabel(parts[0], tolerance=(lon1 - lon0) / 400)
        lab_uv = f_uv([(lbl.x, lbl.y)])[0]
        allx = [pt[0] for r in rings for pt in r]; ally = [pt[1] for r in rings for pt in r]
        area = geom_area_km2(it["geom"])
        sg = slug(it["nome"]); seen[sg] += 1
        bid = sg if seen[sg] == 1 else f"{sg}_{seen[sg]}"
        rp = parts[0].representative_point()
        bairros.append({
            "id": bid, "idx": idx, "nome": it["nome"], "tipo": it["tipo"],
            "areaKm2": round(area, 2), "areaPct": round(100 * area / total_area, 1), "color": it["color"],
            "lon": round(rp.x, 6), "lat": round(rp.y, 6), "labelUV": list(lab_uv),
            "bboxUV": [min(allx), min(ally), max(allx), max(ally)], "rings": [[list(pt) for pt in r] for r in rings],
            "photo360": {"ready": False, "url": None},
        })
    ids = rasterize_ids(raster_input, W, H)
    sdf = np.zeros(ids.shape, dtype=np.float32)
    for idx in range(1, n + 1):
        m = ids == idx
        if m.any():
            d = ndi.distance_transform_edt(m)
            sdf[m] = np.maximum(d[m] - 0.5, 0)
    outside = ids == 0
    if outside.any():
        d = ndi.distance_transform_edt(outside)
        sdf[outside] = d[outside]
    sdf_png = np.clip(sdf / 16.0, 0, 1) * 255
    data = {"meta": {"ibge": code, "totalBairros": n, "areaTotalKm2": round(total_area, 2), "uvAffine": mun["uvAffine"]}, "bairros": bairros}
    sdfobj = {"width": W, "height": H, "maxDistPx": 16, "idPngB64": png_b64(ids), "sdfPngB64": png_b64(sdf_png.round())}
    stats = [{"nome": it["nome"], "tipo": it["tipo"], "fonte": it["src"], "enderecos": it["addr"], "areaKm2": b["areaKm2"]} for it, b in zip(items, bairros)]
    return data, sdfobj, stats


def write_js(code, data, sdfobj):
    d = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    s = json.dumps(sdfobj, ensure_ascii=False, separators=(",", ":"))
    open(f"js/bairros/{code}-data.js", "w", encoding="utf-8", newline="").write(
        f"window.SC_BAIRROS_DATA=window.SC_BAIRROS_DATA||{{}};window.SC_BAIRROS_DATA['{code}']={d};\n")
    open(f"js/bairros/{code}-sdf.js", "w", encoding="utf-8", newline="").write(
        f"window.SC_BAIRROS_SDF=window.SC_BAIRROS_SDF||{{}};window.SC_BAIRROS_SDF['{code}']={s};\n")


def load_muns():
    muns = {}
    for p in glob.glob("js/igrs/*-data.js"):
        for m in load_js(p)["municipios"]:
            muns[m["ibge"]] = m
    return muns


def main(codes, dry=False):
    muns = load_muns()
    setores = gpd.read_file("dados_fonte/ibge2022/setores/SC_setores_CD2022.shp")
    bairros_gdf = gpd.read_file("dados_fonte/ibge2022/bairros/SC_bairros_CD2022.shp")
    acc = build_accents(setores, bairros_gdf, "dados_fonte/osm")
    report = {}
    for code in codes:
        mun = muns[code]
        try:
            data, sdfobj, stats = process(code, mun, setores, None, acc, "dados_fonte/osm")
        except Exception as e:
            print(code, mun["name"], "ERRO:", repr(e)[:200], flush=True)
            continue
        if not dry:
            write_js(code, data, sdfobj)
        report[code] = {"nome": mun["name"], "n": len(stats), "bairros": stats}
        print(code, mun["name"], len(stats), "|", ", ".join(s["nome"] for s in stats[:8]), flush=True)
    os.makedirs("dados_fonte/relatorio", exist_ok=True)
    out = "dados_fonte/relatorio/build_%s.json" % ("dry" if dry else "final")
    json.dump(report, open(out, "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(args, dry="--dry" in sys.argv)

