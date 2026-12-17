"""O robô: pega vídeos longos do Jaylton no Drive, tira os melhores cortes e devolve prontos no Drive.

Roda no GitHub Actions. O log deste repositório é público: aqui só saem contagens, nunca nome, id nem fala.
Estado e transcrições ficam na pasta de saída, em "_robo": parar no meio (cota da IA, queda) não perde nada.
"""
import datetime, json, os, re, shutil, sys, tempfile, time, traceback, unicodedata
import requests
import ia, inventario, montar, motor

JAYLTON = "1LwMn0iB-Bfme3srGZ8vmCKbzOilV3GT4"                       # pasta do YouTube dele
FONTES = ("14Xx9ziO3WVJ_k6vtS9C_4-kkb5kQ480x", "1wmDM4O2LJzAIOUTkzSt-RvwQajFYR7mw")   # 04. Postado, 07. Lives Semanais
SAIDA = "08. Cortes do robô"
MESES = "Janeiro Fevereiro Março Abril Maio Junho Julho Agosto Setembro Outubro Novembro Dezembro".split()
QUANTOS = int(os.environ.get("QUANTOS") or 2)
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
    f = achar(pai, nome)
    i = f["id"] if f else drive("POST", API, json={"name": nome, "mimeType": "application/json", "parents": [pai]}).json()["id"]
    drive("PATCH", SUBIR + "/" + i, params={"uploadType": "media"}, data=json.dumps(obj, ensure_ascii=False).encode(), cab={"Content-Type": "application/json"})


def baixar(i, destino):
    r = drive("GET", API + "/" + i, params={"alt": "media"}, stream=True)
    with open(destino, "wb") as f:
        shutil.copyfileobj(r.raw, f, 1 << 22)


def subir(arq, meta):
    r = drive("POST", SUBIR, params={"uploadType": "resumable"}, json=meta, cab={"X-Upload-Content-Type": "video/mp4"})
    with open(arq, "rb") as f:
        requests.put(r.headers["Location"], data=f, headers={"Content-Type": "video/mp4"}, timeout=1200).raise_for_status()


def _pal(s):
    s = unicodedata.normalize("NFD", s.lower())
    return {w[:6] for w in re.findall(r"[a-z]{4,}", "".join(c for c in s if unicodedata.category(c) != "Mn"))}


def fila(estado):
    """Vídeos horizontais de 3 min ou mais, uma versão de cada, o mais novo e o mais visto se revezando."""
    arqs = {}
    for raiz in FONTES:
        for f in inventario.arvore(_tok[0], raiz):
            m = f.get("videoMediaMetadata") or {}
            dur = int(m.get("durationMillis", 0)) / 1000
            if dur >= 180 and m.get("width", 0) > m.get("height", 1):
                arqs[f["id"]] = dict(f, dur=dur)
    yt = inventario.canal()
    for f in arqs.values():      # o nome do arquivo quase nunca traz o título: pela duração dá só um palpite, que serve para a ordem
        f["pares"] = [v for v in yt if abs(v["dur"] - f["dur"]) <= 1.5]
        f["views"] = max([v["views"] or 0 for v in f["pares"]], default=0)
        f["titulo"] = re.sub(r"\.\w{3,4}$", "", f["name"])
    feitos = [e for e in estado["videos"].values() if e.get("pronto")]
    vistos, livres = [e["dur"] for e in feitos], []
    for f in sorted(arqs.values(), key=lambda f: f["createdTime"], reverse=True):
        e = estado["videos"].get(f["id"], {})
        if e.get("pronto") or e.get("erros", 0) >= 2 or any(abs(f["dur"] - d) < 0.3 for d in vistos):
            continue
        vistos.append(f["dur"])
        livres.append(f)
    meio = [f for f in livres if "cand" in estado["videos"].get(f["id"], {})]   # começado e não terminado
    novos, vistas, ordem = [f for f in livres if f not in meio], sorted(livres, key=lambda f: -f["views"]), list(meio)
    while novos or vistas:
        for l in (novos, vistas):
            while l and l[0] in ordem:
                l.pop(0)
            if l:
                ordem.append(l.pop(0))
    print("fonte: %d vídeos longos, %d com par provável no canal, %d já feitos, %d na fila" % (
        len(arqs), sum(bool(f["pares"]) for f in arqs.values()), len(feitos), len(ordem)))
    return ordem


def identificar(f, pal):
    """Confirma qual vídeo do canal é este: as palavras do título têm de ter sido ditas nele."""
    dito = _pal(" ".join(w["w"] for w in pal))
    notas = sorted(((len(t & dito) / len(t), v["id"], v) for v in f["pares"] for t in [_pal(v["titulo"]) - {"inscre", "jaylto", "direit", "podcas"}] if len(t) >= 2),
                   key=lambda x: -x[0])
    if notas and notas[0][0] >= 0.6 and (len(notas) == 1 or notas[0][0] - notas[1][0] >= 0.2):
        f["titulo"], f["yt"] = notas[0][2]["titulo"], notas[0][1]


def descricao(r, f):
    m = "%d:%02d" % (r["origem_s"] // 60, r["origem_s"] % 60)
    tags = " ".join("#" + h for h in r["hashtags"])
    p = ["Corte feito pelo robô.", "INSTAGRAM\n%s\n\n%s\n\n%s" % (r["titulo"], r["instagram"], tags), "TIKTOK\n%s %s" % (r["tiktok"], tags),
         "SHORTS\n%s" % r["titulo"],
         "ORIGEM\n%s, a partir de %s%s\nArquivo de %s" % (f["titulo"], m, " · https://youtu.be/%s?t=%d" % (f["yt"], r["origem_s"]) if "yt" in f else "",
                                                          "/".join(reversed(f["createdTime"][:10].split("-"))))]
    if r["conferir"]:
        p.insert(1, "CONFERIR ANTES DE POSTAR\n" + r["conferir"])
    return "\n\n".join(p)


def um_video(f, estado, raiz, guarda):
    e = estado["videos"].setdefault(f["id"], {"dur": f["dur"], "subidos": 0})
    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    with tempfile.TemporaryDirectory() as tmp:
        video, wav = os.path.join(tmp, "v.mp4"), os.path.join(tmp, "som.wav")
        baixar(f["id"], video)
        info = montar.medir(video)
        montar.extrair_audio(video, wav)
        pal = ler(guarda, f["id"] + ".json", None)
        if pal is None:
            pal = ia.transcrever(wav, info["dur"], tmp)
            gravar(guarda, f["id"] + ".json", pal)
        identificar(f, pal)
        plano = motor.planejar(pal, info["dur"], [c["titulo"] for c in estado["cortes"]][::-1] + estado["shorts"], e,
                               lambda: gravar(guarda, "estado.json", estado))
        pcm = montar.ler_wav(wav)
        env = montar.energia(pcm)
        destino = pasta(raiz, "%s | %d" % (MESES[agora.month - 1], agora.year))
        for n in range(e["subidos"], len(plano)):
            saida = os.path.join(tmp, "c.mp4")
            r = motor.cortar(video, pcm, env, pal, info, plano[n], len(estado["cortes"]), saida, f["titulo"])
            nome = re.sub(r'[\\/:*?"<>|]+', "", r["titulo"]).strip()
            subir(saida, {"name": nome + ".mp4", "parents": [destino], "description": descricao(r, f),
                          "properties": {"secao": "corte", "robo": "cortes", "origem": f["id"]}})
            e["subidos"] = n + 1
            estado["cortes"].append({"titulo": r["titulo"], "origem": f["id"], "dur": r["dur"], "nota": r["nota"], "angulo": r["angulo"], "dia": agora.strftime("%Y-%m-%d")})
            gravar(guarda, "estado.json", estado)
            print("  corte %d: %.0f s, %d emendas, %d planos, %s" % (n + 1, r["dur"], r["emendas"], r["planos"], r["tipos"]), flush=True)
        e["pronto"] = True
        for k in ("cand", "escolhidos", "bons", "vistos"):
            e.pop(k, None)
        gravar(guarda, "estado.json", estado)


def main():
    _tok[:] = [inventario.token(), time.time() + 3000]
    raiz = pasta(JAYLTON, SAIDA)
    guarda = pasta(raiz, "_robo")
    estado = ler(guarda, "estado.json", {"videos": {}, "cortes": []})
    estado["shorts"] = inventario.titulos_shorts() or estado.get("shorts", [])
    feitos = falhas = 0
    for f in fila(estado):
        if feitos >= QUANTOS or falhas >= 3 or time.time() > PRAZO:
            break
        print("vídeo de %.0f min" % (f["dur"] / 60), flush=True)
        try:
            um_video(f, estado, raiz, guarda)
            feitos += 1
        except ia.SemCota as x:
            print("parou pela cota da IA; continua na próxima rodada (%s)" % x)
            gravar(guarda, "estado.json", estado)
            break
        except Exception as x:
            falhas += 1
            e = estado["videos"].setdefault(f["id"], {"dur": f["dur"], "subidos": 0})
            e["erros"] = e.get("erros", 0) + 1
            gravar(guarda, "estado.json", estado)
            # só o tipo e o lugar do erro: a mensagem pode trazer nome de arquivo
            print("falhou: %s em %s" % (type(x).__name__, " < ".join("%s:%d" % (q.name, q.lineno) for q in reversed(traceback.extract_tb(x.__traceback__)[-4:]))))
            if isinstance(x, RuntimeError):
                print("  " + re.sub(r"\S{20,}", "…", str(x))[:120])
    print("pedidos à IA: " + ", ".join("%s %d" % (k.split("-")[-1], v) for k, v in ia.PEDIDOS.items()))
    print("fim: %d vídeos feitos, %d falhas, %d cortes no total" % (feitos, falhas, len(estado["cortes"])))
    sys.exit(1 if falhas and not feitos else 0)


if __name__ == "__main__":
    main()
