"""Atualiza hasBairros, bairrosCount e sourceLabel nos arquivos js/igrs/*-data.js para municipios que ganharam bairros/localidades via CNEFE + Setores IBGE 2022."""
import glob, json, os, re


def load_js(path):
    txt = open(path, encoding="utf-8").read()
    i = txt.find("]={") + 2
    prefix = txt[:i]
    obj = json.loads(txt[i:].rstrip(";\n "))
    return prefix, obj


def main():
    updated = []
    for p in sorted(glob.glob("js/igrs/*-data.js")):
        prefix, obj = load_js(p)
        changed = False
        for m in obj["municipios"]:
            code = m["ibge"]
            bpath = f"js/bairros/{code}-data.js"
            if m.get("hasBairros") or not os.path.exists(bpath):
                continue
            _, bd = load_js(bpath)
            n = len(bd.get("bairros", []))
            if n <= 0:
                continue
            m["hasBairros"] = True
            m["bairrosCount"] = n
            m["sourceLabel"] = f"Modelo 3D: SEPLAN-SC / DITER · Bairros/Localidades: CNEFE + Setores IBGE 2022 ({n})"
            updated.append((code, m["name"], obj["igrName"], n))
            changed = True
        if changed:
            body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            open(p, "w", encoding="utf-8", newline="").write(f"{prefix}{body};\n")

    print(f"Municipios atualizados nas IGRs: {len(updated)}")
    for code, name, igr, n in updated[:20]:
        print(f"  {code} {name} ({igr}): {n}")
    if len(updated) > 20:
        print(f"  ... e mais {len(updated) - 20} municipios.")


if __name__ == "__main__":
    main()
