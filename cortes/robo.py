"""O robô de cortes do Jaylton. O braçal roda aqui, no GitHub Actions; as escolhas são do Claude, na conversa.

  python robo.py ouvir    baixa os vídeos novos do Drive, transcreve e deixa a fala numerada em "_robo/falas"
  python robo.py montar   lê os planos em "_robo/planos", monta os cortes e sobe no Drive com os textos na descrição

O log deste repositório é público: aqui só saem contagens, nunca nome, id nem fala. O que o Claude precisa ver (falas e
quadros de prova) sai em PROVAS, que o workflow tranca com a chave pública antes de guardar.
"""
import datetime, json, os, re, shutil, sys, tempfile, time, traceback
import requests
import inventario, montar, ouvir

JAYLTON = "1LwMn0iB-Bfme3srGZ8vmCKbzOilV3GT4"                       # pasta do YouTube dele
FONTES = ("14Xx9ziO3WVJ_k6vtS9C_4-kkb5kQ480x", "1wmDM4O2LJzAIOUTkzSt-RvwQajFYR7mw")   # 04. Postado, 07. Lives Semanais
SAIDA = "08. Cortes do robô"
MESES = "Janeiro Fevereiro Março Abril Maio Junho Julho Agosto Setembro Outubro Novembro Dezembro".split()
QUANTOS = int(os.environ.get("QUANTOS") or 6)
PRAZO = time.time() + 60 * float(os.environ.get("MINUTOS") or 290)
PASTA, API, SUBIR = "application/vnd.google-apps.folder", "https://www.googleapis.com/drive/v3/files", "https://www.googleapis.com/upload/drive/v3/files"
_tok = [None, 0]


def drive(metodo, url, **k):
    for t in range(6):
        if time.time() > _tok[1]:
            _tok[:] = [inventario.token(), time.time() + 3000]
        cab = dict(k.pop("cab", {}), Authorization="Bearer " + _tok[0])
        try:
            r = requests.request(metodo, url, headers=cab, timeout=600, params=dict(k.get("params", {}), supportsAllDrives="true"),
                                 **{a: b for a, b in k.items() if a != "params"})
        except requests.ConnectionError:
            if t == 5 or metodo == "POST":      # POST pode ter chegado: repetir criaria em dobro
                raise
            time.sleep(5 * (t + 1))
            k["cab"] = {a: b for a, b in cab.items() if a != "Authorization"}
            continue
        if r.status_code in (403, 429, 500, 502, 503) and t < 5 and not re.search("insufficient|notFound|storageQuota", r.text if not k.get("stream") else ""):
            time.sleep(2 ** t)
            k["cab"] = {a: b for a, b in cab.items() if a != "Authorization"}
            continue
        if not r.ok:
            raise RuntimeError("Drive %d em %s" % (r.status_code, metodo))
        return r


def achar(pai, nome, campos="id"):
    q = "'%s' in parents and name='%s' and trashed=false" % (pai, nome.replace("'", "\\'"))
    f = drive("GET", API, params={"q": q, "fields": "files(%s)" % campos, "includeItemsFromAllDrives": "true"}).json()["files"]
    return f[0] if f else None


def pasta(pai, nome):
    f = achar(pai, nome)
    return f["id"] if f else drive("POST", API, json={"name": nome, "mimeType": PASTA, "parents": [pai]}).json()["id"]


def ler(pai, nome, vazio):
    f = achar(pai, nome)
    return drive("GET", API + "/" + f["id"], params={"alt": "media"}).json() if f else vazio


def gravar(pai, nome, obj):
    texto = isinstance(obj, str)
    f = achar(pai, nome)
    i = f["id"] if f else drive("POST", API, json={"name": nome, "mimeType": "text/plain" if texto else "application/json", "parents": [pai]}).json()["id"]
    drive("PATCH", SUBIR + "/" + i, params={"uploadType": "media"}, data=(obj if texto else json.dumps(obj, ensure_ascii=False)).encode(),
          cab={"Content-Type": "text/plain; charset=utf-8" if texto else "application/json"})


def baixar(i, destino):
    r = drive("GET", API + "/" + i, params={"alt": "media"}, stream=True)
    with open(destino, "wb") as f:
        shutil.copyfileobj(r.raw, f, 1 << 22)


def subir(arq, meta):
    """Corte refeito entra por cima do arquivo antigo: a conta do robô não pode apagar nada neste Drive."""
    f = achar(meta["parents"][0], meta["name"])
    url = SUBIR + "/" + f["id"] if f else SUBIR
    r = drive("PATCH" if f else "POST", url, params={"uploadType": "resumable"}, json={k: v for k, v in meta.items() if not f or k != "parents"},
              cab={"X-Upload-Content-Type": "video/mp4"})
    with open(arq, "rb") as f:
        requests.put(r.headers["Location"], data=f, headers={"Content-Type": "video/mp4"}, timeout=1200).raise_for_status()


PROVAS = os.environ.get("PROVAS") or "provas"


def fontes():
    """Vídeos horizontais de 3 min ou mais, uma versão de cada, do mais novo ao mais antigo."""
    arqs = []
    for raiz in FONTES:
        for f in inventario.arvore(_tok[0], raiz):
            m = f.get("videoMediaMetadata") or {}
            f["dur"] = int(m.get("durationMillis", 0)) / 1000
            if f["dur"] >= 180 and m.get("width", 0) > m.get("height", 1):
                arqs.append(f)
    unicos = []
    for f in sorted(arqs, key=lambda f: f["createdTime"], reverse=True):
        if all(abs(f["dur"] - u["dur"]) > 0.3 for u in unicos):
            unicos.append(f)
    return unicos


def alternar(livres):
    """O mais novo e o mais visto se revezando."""
    novos, vistos, ordem = list(livres), sorted(livres, key=lambda f: -f["views"]), []
    while novos or vistos:
        for l in (novos, vistos):
            while l and l[0] in ordem:
                l.pop(0)
            if l:
                ordem.append(l.pop(0))
    return ordem


def fala(f, pal):
    """A transcrição como o Claude lê: frase numerada, minuto, e o silêncio antes dela quando é grande."""
    fr = ouvir.frases(pal)
    ruins = [(pal[i]["a"], pal[j]["b"]) for i, j in ouvir._suspeitos(pal)]
    cab = ["id: " + f["id"], "arquivo: %s (%s)" % (f["name"], f["createdTime"][:10]), "duração: %.0f min" % (f["dur"] / 60)]
    cab += ["no canal, mesma duração: https://youtu.be/%s · %s · %s views" % (v["id"], v["titulo"], v["views"]) for v in f["pares"]]
    linhas = []
    for k, x in enumerate(fr):
        vao = x["a"] - fr[k - 1]["b"] if k else 0
        linhas.append("[%d] %d:%02d%s%s %s" % (x["n"], x["a"] // 60, x["a"] % 60, " (pausa %.1f)" % vao if vao > 1.2 else "",
                                               " (TRECHO MAL OUVIDO)" if any(x["a"] < b and x["b"] > a for a, b in ruins) else "", x["t"]))
    return "\n".join(cab) + "\n\n" + "\n".join(linhas) + "\n"


def fase_ouvir(raiz, guarda, estado):
    falas = pasta(guarda, "falas")
    yt = inventario.canal()
    fs = fontes()
    for f in fs:
        f["pares"] = [v for v in yt if abs(v["dur"] - f["dur"]) <= 1.5]
        f["views"] = max([v["views"] or 0 for v in f["pares"]], default=0)
    livres = [f for f in fs if not estado["videos"].get(f["id"], {}).get("ouvido") and estado["videos"].get(f["id"], {}).get("erros", 0) < 2]
    print("fonte: %d vídeos longos, %d por ouvir" % (len(fs), len(livres)))
    estado["shorts"] = inventario.titulos_shorts() or estado.get("shorts", [])
    with open(os.path.join(PROVAS, "ja-publicados.txt"), "w") as a:
        a.write("\n".join([c["titulo"] for c in estado["cortes"]] + estado["shorts"]))
    feitos = 0
    for f in alternar(livres):
        if feitos >= QUANTOS or time.time() > PRAZO:
            break
        e = estado["videos"].setdefault(f["id"], {"dur": f["dur"]})
        try:
            with tempfile.TemporaryDirectory() as tmp:
                video, wav = os.path.join(tmp, "v.mp4"), os.path.join(tmp, "som.wav")
                pal = ler(guarda, f["id"] + ".json", None)
                if pal is None:
                    baixar(f["id"], video)
                    montar.extrair_audio(video, wav)
                    os.remove(video)
                    pal = ouvir.transcrever(wav, f["dur"], tmp)
                    gravar(guarda, f["id"] + ".json", pal)
            t = fala(f, pal)
            gravar(falas, f["id"] + ".txt", t)
            with open(os.path.join(PROVAS, f["id"] + ".txt"), "w") as a:
                a.write(t)
            e.update(ouvido=True, nome=f["name"], criado=f["createdTime"][:10])
            feitos += 1
            print("ouvido: %.0f min, %d palavras" % (f["dur"] / 60, len(pal)), flush=True)
        except ouvir.SemCota as x:
            print("cota de transcrição: %s; continua na próxima" % x)
            break
        except Exception as x:
            erro(x, e)
        gravar(guarda, "estado.json", estado)
    gravar(guarda, "estado.json", estado)
    print("fim: %d ouvidos nesta rodada" % feitos)


def descricao(c, plano, inicio):
    tags = " ".join("#" + h.lstrip("#") for h in c["hashtags"])
    yt = " · https://youtu.be/%s?t=%d" % (plano["yt"], inicio) if plano.get("yt") else ""
    p = ["INSTAGRAM\n%s\n\n%s" % (c["instagram"], tags), "TIKTOK\n%s %s" % (c["tiktok"], tags), "SHORTS\n%s" % c["titulo"],
         "ORIGEM\n%s, a partir de %d:%02d%s" % (plano["titulo"], inicio // 60, inicio % 60, yt), "Corte feito pelo robô."]
    if c.get("conferir"):
        p.insert(0, "CONFERIR ANTES DE POSTAR\n" + c["conferir"])
    return "\n\n".join(p)


def prova(mp4, nome, r, tmp):
    """Oito quadros do corte e o que se ouve nele: é por aqui que o Claude confere."""
    quadros = ["1"] + ["%.2f" % (r["dur"] * x) for x in (.1, .24, .38, .52, .66, .8)] + ["%.2f" % (r["dur"] - .3)]
    for k, t in enumerate(quadros):
        montar.rodar("ffmpeg", "-y", "-v", "error", "-ss", t, "-i", mp4, "-frames:v", "1", "-vf", "scale=300:-2", os.path.join(tmp, "q%d.png" % k))
    montar.rodar("ffmpeg", "-y", "-v", "error", "-i", os.path.join(tmp, "q%d.png"), "-vf", "tile=8x1", "-frames:v", "1", "-q:v", "4", os.path.join(PROVAS, nome + ".jpg"))
    som = os.path.join(tmp, "prova.wav")
    montar.extrair_audio(mp4, som)
    try:
        ouvi = " ".join(w["w"] for w in ouvir.transcrever(som, r["dur"], tmp))
    except ouvir.SemCota:
        ouvi = "(sem cota para ouvir)"
    with open(os.path.join(PROVAS, nome + ".txt"), "w") as a:
        a.write(json.dumps({k: v for k, v in r.items() if k != "texto"}, ensure_ascii=False) + "\n\nLEGENDA: " + r["texto"] + "\n\nOUVIDO: " + ouvi + "\n")


def fase_montar(raiz, guarda, estado):
    planos = pasta(guarda, "planos")
    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    lista = inventario.listar(_tok[0], "'%s' in parents and trashed=false" % planos, "id,name,createdTime")
    falhas = 0
    for p in sorted(lista, key=lambda p: p["createdTime"]):
        if estado.setdefault("planos", {}).get(p["id"]) == "pronto" or time.time() > PRAZO:
            continue
        plano = drive("GET", API + "/" + p["id"], params={"alt": "media"}).json()
        for i in plano.get("lixeira", []):        # só cortes feitos por este robô
            m = drive("GET", API + "/" + i, params={"fields": "name,properties,trashed"}).json()
            if (m.get("properties") or {}).get("robo") == "cortes" and not m["trashed"]:
                drive("PATCH", API + "/" + i, json={"name": "APAGAR - " + re.sub("^APAGAR - ", "", m["name"]), "properties": {"secao": None}})
        ok = True
        for pv in plano["videos"]:
            e = estado["videos"].setdefault(pv["id"], {})
            prontos = e.setdefault("cortes", [])
            faltam = [c for c in pv["cortes"] if c["titulo"] not in prontos or c.get("refazer")]
            if not faltam:
                continue
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    video, wav = os.path.join(tmp, "v.mp4"), os.path.join(tmp, "som.wav")
                    pal = ler(guarda, pv["id"] + ".json", None)
                    fr = ouvir.frases(pal)
                    escolhas = [montar.palavras(pal, fr, c["manter"]) for c in faltam]      # erro de plano aparece antes de baixar
                    baixar(pv["id"], video)
                    info = montar.medir(video)
                    montar.extrair_audio(video, wav)
                    pcm = montar.ler_wav(wav)
                    env = montar.energia(pcm)
                    destino = pasta(raiz, "%s | %d" % (MESES[agora.month - 1], agora.year))
                    for c, idx in zip(faltam, escolhas):
                        saida = os.path.join(tmp, "c.mp4")
                        seg = montar.segmentos(pal, idx, env)
                        r = montar.montar(video, pcm, montar.corrigir(pal, idx, c.get("trocas", [])), seg, info, c.get("placa"), c.get("estilo", "limpo"), saida, tmp)
                        nome = re.sub(r'[\\/:*?"<>|]+', "", c["titulo"]).strip()
                        subir(saida, {"name": nome + ".mp4", "parents": [destino], "description": descricao(c, pv, int(seg[0][0])),
                                      "properties": {"secao": "corte", "robo": "cortes", "origem": pv["id"]}})
                        if c["titulo"] in prontos:
                            estado["cortes"] = [x for x in estado["cortes"] if (x["titulo"], x["origem"]) != (c["titulo"], pv["id"])]
                            prontos.remove(c["titulo"])
                        prontos.append(c["titulo"])
                        estado["cortes"].append({"titulo": c["titulo"], "origem": pv["id"], "dur": r["dur"], "dia": agora.strftime("%Y-%m-%d")})
                        gravar(guarda, "estado.json", estado)
                        prova(saida, "%03d" % (len([x for x in os.listdir(PROVAS) if x.endswith(".jpg")]) + 1), r, tmp)
                        print("corte: %.0f s, %d emendas, %d planos, %s" % (r["dur"], r["emendas"], r["planos"], r["tipos"]), flush=True)
            except Exception as x:
                ok = False
                falhas += 1
                erro(x, {})
        if ok:
            estado["planos"][p["id"]] = "pronto"
        gravar(guarda, "estado.json", estado)
    print("fim: %d cortes no total, %d falhas" % (len(estado["cortes"]), falhas))
    sys.exit(1 if falhas else 0)


def erro(x, e):
    """Só o tipo e o lugar: a mensagem pode trazer nome de arquivo ou fala."""
    e["erros"] = e.get("erros", 0) + 1
    print("falhou: %s em %s" % (type(x).__name__, " < ".join("%s:%d" % (q.name, q.lineno) for q in reversed(traceback.extract_tb(x.__traceback__)[-4:]))))
    if isinstance(x, (RuntimeError, ValueError)):
        print("  " + re.sub(r"\S{20,}", "…", str(x))[:120])


if __name__ == "__main__":
    os.makedirs(PROVAS, exist_ok=True)
    _tok[:] = [inventario.token(), time.time() + 3000]
    raiz = pasta(JAYLTON, SAIDA)
    guarda = pasta(raiz, "_robo")
    estado = ler(guarda, "estado.json", {"videos": {}, "cortes": []})
    pasta(guarda, "planos")
    {"ouvir": fase_ouvir, "montar": fase_montar}[sys.argv[1]](raiz, guarda, estado)
