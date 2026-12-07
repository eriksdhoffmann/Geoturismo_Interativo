"""Aplica poligonos oficiais de prefeitura (Balneario Picarras KML CigaGEO) e corrige Ibiam/Tigrinhos (setores rurais INTERIOR via OSM + Voronoi)."""
import collections, glob, json, math, os, re, sys, xml.etree.ElementTree as ET
import numpy as np
import geopandas as gpd
from shapely.geometry import MultiPoint, Point, Polygon
from shapely.algorithms.polylabel import polylabel
from shapely.ops import unary_union, voronoi_diagram
from scipy import ndimage as ndi

sys.path.insert(0, os.path.dirname(__file__))
from bairros_lib import rasterize_ids, png_b64
from build_bairros import (
    Accents, build_accents, color_graph, geom_area_km2, load_js, load_muns,
    norm, pick_geoms, read_cnefe, slug, to_uv, write_js,
)

KML_NS = {"k": "http://www.opengis.net/kml/2.2"}


def emit_municipality(code, mun, items, frame):
    """Converte lista de {'nome','tipo','geom'} em -data.js e -sdf.js exatamente no padrao do GeoSC."""
    lon0, lat0, lon1, lat1 = frame
    ay = mun["uvAffine"]["ay"]
    items.sort(key=lambda it: (it["nome"] == "Área Rural", norm(it["nome"])))
    n = len(items)
    L = 1024 if n >= 25 else 768
    W, H = (L, max(1, round(L / ay))) if ay >= 1 else (max(1, round(L * ay)), L)
    tol = 0.5 * (lon1 - lon0) / W
    for it in items:
        it["geom"] = it["geom"].buffer(0).simplify(tol, preserve_topology=True)
    color_graph(items)
    f_uv = to_uv(frame, mun["texBounds"])
    total_area = sum(geom_area_km2(it["geom"]) for it in items) or 1.0
    seen = collections.Counter()
    bairros = []
    raster_input = []
    for idx, it in enumerate(items, start=1):
        parts = sorted(pick_geoms(it["geom"]), key=lambda p: -p.area)
        if not parts:
            continue
        main_area = parts[0].area
        keep = [p for p in parts if p.area >= main_area * 0.002][:40]
        rings = [f_uv(p.exterior.coords) for p in keep]
        raster_input.append((idx, [(f_uv(p.exterior.coords), [f_uv(h.coords) for h in p.interiors]) for p in keep]))
        lbl = polylabel(parts[0], tolerance=(lon1 - lon0) / 400)
        lab_uv = f_uv([(lbl.x, lbl.y)])[0]
        allx = [pt[0] for r in rings for pt in r]
        ally = [pt[1] for r in rings for pt in r]
        area = geom_area_km2(it["geom"])
        sg = slug(it["nome"])
        seen[sg] += 1
        bid = sg if seen[sg] == 1 else f"{sg}_{seen[sg]}"
        rp = parts[0].representative_point()
        bairros.append({
            "id": bid, "idx": idx, "nome": it["nome"], "tipo": it["tipo"],
            "areaKm2": round(area, 2), "areaPct": round(100 * area / total_area, 1),
            "color": it["color"], "lon": round(rp.x, 6), "lat": round(rp.y, 6),
            "labelUV": list(lab_uv), "bboxUV": [min(allx), min(ally), max(allx), max(ally)],
            "rings": [[list(pt) for pt in r] for r in rings],
            "photo360": {"ready": False, "url": None},
        })
    ids = rasterize_ids(raster_input, W, H)
    sdf = np.zeros(ids.shape, dtype=np.float32)
    for idx in range(1, len(bairros) + 1):
        m = ids == idx
        if m.any():
            sdf[m] = np.maximum(ndi.distance_transform_edt(m)[m] - 0.5, 0)
    outside = ids == 0
    if outside.any():
        sdf[outside] = ndi.distance_transform_edt(outside)[outside]
    data = {"meta": {"ibge": code, "totalBairros": len(bairros), "areaTotalKm2": round(total_area, 2), "uvAffine": mun["uvAffine"]}, "bairros": bairros}
    sdfobj = {"width": W, "height": H, "maxDistPx": 16, "idPngB64": png_b64(ids), "sdfPngB64": png_b64((np.clip(sdf / 16.0, 0, 1) * 255).round())}
    write_js(code, data, sdfobj)
    return data


def apply_picarras(muns, setores, acc):
    code = "4212809"
    mun = muns[code]
    sec = setores[setores["CD_MUN"] == code]
    P = unary_union(list(sec.geometry))
    frame = P.bounds
    root = ET.parse("dados_fonte/prefeituras/cigageo/4212809_balneariopicarras.kml").getroot()
    pretty = {"SANTO ANTONIO": "Santo Antônio"}
    by_name = collections.defaultdict(list)
    for pm in root.findall(".//k:Placemark", KML_NS):
        raw = pm.findtext("k:name", "", KML_NS).strip()
        geoms = []
        for poly in pm.findall(".//k:Polygon", KML_NS):
            ext = [tuple(map(float, p.split(",")[:2])) for p in poly.findtext(".//k:outerBoundaryIs/k:LinearRing/k:coordinates", "", KML_NS).strip().split()]
            holes = []
            for h in poly.findall(".//k:innerBoundaryIs/k:LinearRing/k:coordinates", KML_NS):
                hc = [tuple(map(float, p.split(",")[:2])) for p in h.text.strip().split()]
                if len(hc) >= 3:
                    holes.append(hc)
            if len(ext) >= 3:
                geoms.append(Polygon(ext, holes).buffer(0))
        if geoms:
            nome = pretty.get(norm(raw), acc.display(raw))
            by_name[nome].extend(geoms)
    items = []
    for nome, gs in by_name.items():
        g = unary_union(gs).intersection(P)
        if not g.is_empty:
            items.append({"nome": nome, "tipo": "Bairro Oficial (Prefeitura · CigaGEO)", "geom": g})
    data = emit_municipality(code, mun, items, frame)
    print(f"Picarras ({code}): {len(data['bairros'])} bairros oficiais -> {[b['nome'] for b in data['bairros']]}")
    return code, len(data["bairros"]), f"Modelo 3D: SEPLAN-SC / DITER · Bairros: Prefeitura Municipal / CigaGEO ({len(data['bairros'])})"


def apply_osm_rural_fix(code, muns, setores, acc):
    """Para municipios onde CNEFE traz INTERIOR nos setores rurais (Ibiam/Tigrinhos), separa setores rurais com OSM hamlets via Voronoi."""
    mun = muns[code]
    sec = setores[setores["CD_MUN"] == code].copy()
    sec["cod"] = sec["CD_SETOR"].astype(str)
    P = unary_union(list(sec.geometry))
    frame = P.bounds
    cnefe = read_cnefe(code, sec)
    osm = json.load(open(f"dados_fonte/osm/{code}.json", encoding="utf-8"))["elements"]
    osm_pts = []
    for e in osm:
        t = e.get("tags", {})
        nm = t.get("name")
        lat = e.get("lat") or (e.get("center") or {}).get("lat")
        lon = e.get("lon") or (e.get("center") or {}).get("lon")
        if nm and lat and lon and norm(nm) != norm(mun["name"]) and P.buffer(0.002).contains(Point(lon, lat)):
            osm_pts.append((lon, lat, nm))

    by_sec = collections.defaultdict(list)
    for sid, loc, lon, lat in cnefe:
        if loc in ("INTERIOR", "ZONA RURAL", "AREA RURAL", "RURAL", ""):
            loc = ""
        by_sec[sid].append(((lon, lat), loc))

    pieces = collections.defaultdict(list)
    urban_names = set()
    for _, row in sec.iterrows():
        poly = row.geometry
        if poly is None or poly.is_empty:
            continue
        urban = row["SITUACAO"] == "Urbana"
        lst = by_sec.get(row["cod"], [])
        named = [(p, l) for p, l in lst if l]
        if urban or (named and len(named) / max(1, len(lst)) >= 0.35):
            if named:
                dom = collections.Counter(l for _, l in named).most_common(1)[0][0]
                pieces[acc.display(dom)].append(poly)
                if urban:
                    urban_names.add(acc.display(dom))
            else:
                pieces["Centro"].append(poly)
                urban_names.add("Centro")
        else:
            # Setor rural com enderecos genericos (INTERIOR): subdivide pelas localidades OSM contidas/proximas
            local = [(x, y, nm) for x, y, nm in osm_pts if poly.buffer(0.005).contains(Point(x, y))]
            if len(local) >= 2:
                uniq = {(round(x, 6), round(y, 6)): nm for x, y, nm in local}
                keys = list(uniq.keys())
                cells = voronoi_diagram(MultiPoint(keys), envelope=poly.buffer(0.02))
                for cell in cells.geoms:
                    for k in keys:
                        if cell.contains(Point(k)):
                            g = cell.intersection(poly)
                            if not g.is_empty:
                                pieces[uniq[k]].append(g)
                            break
            elif len(local) == 1:
                pieces[local[0][2]].append(poly)
            else:
                pieces["Área Rural"].append(poly)

    items = []
    for nome, gs in pieces.items():
        g = unary_union(gs).intersection(P)
        if g.is_empty:
            continue
        if nome == "Área Rural":
            tipo = "Área Rural (complemento IBGE)"
        elif nome in urban_names:
            tipo = "Bairro (CNEFE + Setores IBGE 2022)"
        else:
            tipo = "Comunidade Rural (Setores IBGE + OSM 2022)"
        items.append({"nome": nome, "tipo": tipo, "geom": g})
    data = emit_municipality(code, mun, items, frame)
    print(f"Rural fix {mun['name']} ({code}): {len(data['bairros'])} -> {[b['nome'] for b in data['bairros'][:10]]}")
    return code, len(data["bairros"]), f"Modelo 3D: SEPLAN-SC / DITER · Bairros/Localidades: CNEFE + Setores IBGE + OSM 2022 ({len(data['bairros'])})"


def update_igrs(updates):
    by_code = {c: (n, lbl) for c, n, lbl in updates}
    for p in sorted(glob.glob("js/igrs/*-data.js")):
        txt = open(p, encoding="utf-8").read()
        i = txt.find("]={") + 2
        prefix, obj = txt[:i], json.loads(txt[i:].rstrip(";\n "))
        changed = False
        for m in obj["municipios"]:
            if m["ibge"] in by_code:
                n, lbl = by_code[m["ibge"]]
                m["hasBairros"] = True
                m["bairrosCount"] = n
                m["sourceLabel"] = lbl
                changed = True
        if changed:
            open(p, "w", encoding="utf-8", newline="").write(f"{prefix}{json.dumps(obj, ensure_ascii=False, separators=(',',':'))};\n")


def main():
    muns = load_muns()
    setores = gpd.read_file("dados_fonte/ibge2022/setores/SC_setores_CD2022.shp")
    bairros_gdf = gpd.read_file("dados_fonte/ibge2022/bairros/SC_bairros_CD2022.shp")
    acc = build_accents(setores, bairros_gdf, "dados_fonte/osm")
    updates = [
        apply_picarras(muns, setores, acc),
        apply_osm_rural_fix("4206751", muns, setores, acc),
        apply_osm_rural_fix("4217956", muns, setores, acc),
    ]
    update_igrs(updates)


if __name__ == "__main__":
    main()
