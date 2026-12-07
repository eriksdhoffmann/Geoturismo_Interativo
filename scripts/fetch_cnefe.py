"""Baixa o CNEFE 2022 (IBGE) por municipio de SC -> dados_fonte/cnefe/<ibge>.csv (so colunas necessarias)."""
import csv, io, json, os, re, sys, time, urllib.parse, urllib.request, zipfile

BASE = "https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/Censo_Demografico_2022/Arquivos_CNEFE/CSV/Municipio/42_SC/"
OUT = "dados_fonte/cnefe"
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "GeoSC-Geoturismo/1.0 (projeto academico)"}
KEEP = ["COD_SETOR", "DSC_LOCALIDADE", "LATITUDE", "LONGITUDE", "COD_ESPECIE"]


def list_zips():
    req = urllib.request.Request(BASE, headers=UA)
    html = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
    names = re.findall(r'href="([^"?/][^"]*\.zip)"', html)
    return {n.split("_")[0]: n for n in names}


def fetch(code, href):
    path = f"{OUT}/{code}.csv"
    if os.path.exists(path):
        return "cache"
    req = urllib.request.Request(BASE + href, headers=UA)
    data = urllib.request.urlopen(req, timeout=300).read()
    z = zipfile.ZipFile(io.BytesIO(data))
    name = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
    raw = z.read(name).decode("utf-8", "ignore")
    rd = csv.DictReader(io.StringIO(raw), delimiter=";")
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(KEEP)
        n = 0
        for r in rd:
            w.writerow([r.get(k, "") for k in KEEP])
            n += 1
    return n


def main(codes):
    zips = list_zips()
    if not codes:
        muns = json.load(open("scripts/_muns.json", encoding="utf-8"))
        codes = [m["ibge"] for m in muns if not m["hasBairros"]]
    for c in codes:
        try:
            r = fetch(c, zips[c])
            print(c, r, flush=True)
        except Exception as e:
            print(c, "FALHOU", repr(e)[:150], flush=True)
            time.sleep(3)
        time.sleep(0.3)


if __name__ == "__main__":
    main(sys.argv[1:])
