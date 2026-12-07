"""Baixa do OpenStreetMap (Overpass API) os lugares nomeados (bairros/localidades) por municipio de SC.
Uma consulta por municipio (bbox) -> dados_fonte/osm/<ibge>.json. Retoma de onde parou."""
import json, os, re, sys, time, glob, urllib.request, urllib.parse

OUT = "dados_fonte/osm"
os.makedirs(OUT, exist_ok=True)
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
UA = "GeoSC-Geoturismo/1.0 (projeto academico Geoturismo SC; github.com/eriksdhoffmann/Geoturismo_Interativo)"


def load(path):
    txt = open(path, encoding="utf-8").read()
    i = txt.find("]={") + 2
    return json.loads(txt[i:].rstrip(";\n "))


def query_for(s, w, n, e):
    bb = f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"
    return f"""[out:json][timeout:120];
(
  node["place"~"^(suburb|neighbourhood|quarter|village|hamlet|town|city|locality|city_block)$"]["name"]({bb});
  way["place"~"^(suburb|neighbourhood|quarter)$"]["name"]({bb});
  relation["boundary"="administrative"]["admin_level"~"^(9|10|11)$"]["name"]({bb});
  relation["place"~"^(suburb|neighbourhood|quarter)$"]["name"]({bb});
);
out center tags geom;"""


def fetch(q):
    data = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for ep in ENDPOINTS:
        try:
            req = urllib.request.Request(ep, data=data, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=150) as r:
                body = r.read()
            j = json.loads(body)
            if "elements" in j:
                return j
        except Exception as ex:
            last = repr(ex)[:160]
            time.sleep(3)
    raise RuntimeError(last)


def main(codes):
    t = open("js/sc-regioes-turisticas.js", encoding="utf-8").read()
    g = json.loads(re.search(r'"georef":\s*(\{[^}]*\})', t).group(1))
    A, B, C, D = g["A"], g["B"], g["C"], g["D"]
    muns = {}
    for p in glob.glob("js/igrs/*-data.js"):
        for m in load(p)["municipios"]:
            muns[m["ibge"]] = m
    todo = codes or sorted(muns)
    ok = fail = 0
    for code in todo:
        path = f"{OUT}/{code}.json"
        if os.path.exists(path):
            continue
        m = muns[code]
        u0, v0, u1, v1 = m["bboxUV"]
        w, e = (u0 - B) / A, (u1 - B) / A
        s, n = (v0 - D) / C, (v1 - D) / C
        pad = 0.01
        try:
            j = fetch(query_for(s - pad, w - pad, n + pad, e + pad))
            json.dump({"code": code, "name": m["name"], "elements": j["elements"]}, open(path, "w", encoding="utf-8"), ensure_ascii=False)
            ok += 1
            print(code, m["name"], len(j["elements"]), flush=True)
        except Exception as ex:
            fail += 1
            print(code, m["name"], "FALHOU", ex, flush=True)
        time.sleep(1.5)
    print("concluido ok=", ok, "falhas=", fail)


if __name__ == "__main__":
    main(sys.argv[1:])
