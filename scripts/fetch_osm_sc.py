"""Baixa do OpenStreetMap (Overpass API) lugares nomeados (bairros/localidades) e limites administrativos de bairro em SC."""
import json, os, sys, time, urllib.request, urllib.parse

OUT = "dados_fonte/osm"
os.makedirs(OUT, exist_ok=True)
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
UA = "GeoSC-Geoturismo/1.0 (projeto academico Geoturismo SC; contato: github.com/eriksdhoffmann/Geoturismo_Interativo)"

QUERIES = {
    "places": """[out:json][timeout:300];
area["ISO3166-2"="BR-SC"]->.sc;
(
  node["place"~"^(suburb|neighbourhood|quarter|village|hamlet|town|locality|city_block|isolated_dwelling)$"]["name"](area.sc);
);
out body;""",
    "admin_bairros": """[out:json][timeout:300];
area["ISO3166-2"="BR-SC"]->.sc;
(
  relation["boundary"="administrative"]["admin_level"~"^(9|10|11)$"]["name"](area.sc);
  relation["place"~"^(suburb|neighbourhood|quarter)$"]["name"](area.sc);
);
out geom;""",
}


def run(name):
    path = f"{OUT}/{name}.json"
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        print(name, "ja existe")
        return
    data = urllib.parse.urlencode({"data": QUERIES[name]}).encode()
    for ep in ENDPOINTS:
        try:
            print(name, "->", ep, flush=True)
            req = urllib.request.Request(ep, data=data, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=420) as r:
                body = r.read()
            j = json.loads(body)
            if "elements" in j:
                open(path, "wb").write(body)
                print(name, "ok", len(j["elements"]), "elementos", len(body) // 1024, "KB", flush=True)
                return
        except Exception as e:
            print("  falhou:", repr(e)[:200], flush=True)
            time.sleep(5)
    print(name, "FALHOU em todos os endpoints")


if __name__ == "__main__":
    for n in sys.argv[1:] or QUERIES:
        run(n)
