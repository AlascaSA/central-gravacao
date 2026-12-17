"""Do vídeo aos cortes prontos: o mesmo caminho na nuvem e no teste local."""
import os, tempfile
import ia, montar

ESTILOS = ("barras", "moldura", "limpo")


def planejar(pal, dur, ja_feitos, e, salvar=lambda: None, avisar=print):
    """Guarda cada etapa em `e`: se a cota da IA acabar no meio, a próxima rodada continua dali."""
    fr = ia.frases(pal)
    if "cand" not in e:
        ruins = [(pal[i]["a"], pal[f]["b"]) for i, f in ia._suspeitos(pal)]      # o que nem ouvindo de novo se entendeu
        e["cand"] = [c for c in ia.candidatos(fr, dur) if not any(fr[c["ini"]]["a"] < y and fr[c["fim"]]["b"] > x for x, y in ruins)]
        salvar()
    if "escolhidos" not in e:
        e["escolhidos"] = ia.escolher(e["cand"], fr, ja_feitos, ia.quantos(dur))
        e["bons"], e["vistos"] = [], 0
        salvar()
    for c in e["escolhidos"][e["vistos"]:]:
        queixa = ""
        for _ in range(3):             # corta, lê como quem não viu o vídeo, e refaz com a queixa
            manter = ia.aparar(c, fr, queixa)
            queixa = ia.conferir_corte(" ".join(fr[n]["t"] for n in manter))
            if not queixa:
                e["bons"].append(dict(c, manter=manter))
                break
        e["vistos"] += 1
        salvar()
    avisar("%d frases, %d candidatos, %d escolhidos, %d aprovados na leitura final" % (len(fr), len(e["cand"]), len(e["escolhidos"]), len(e["bons"])))
    return e["bons"]


def cortar(video, pcm, env, pal, info, c, n, saida, origem=""):
    """Monta um corte e devolve a ficha dele. `n` faz as placas se revezarem."""
    fr = ia.frases(pal)
    seg, idx = montar.segmentos(pal, fr, c["manter"], env)
    p2 = montar.corrigir(pal, idx, ia.revisar(montar.texto(pal, seg), " ".join(w["w"] for w in pal)))
    txt = ia.escrever(montar.texto(p2, seg), c["pergunta"], origem)
    estilo = ESTILOS[n % 3] if txt["placa"] else "limpo"
    with tempfile.TemporaryDirectory() as tmp:
        r = montar.montar(video, pcm, p2, seg, info, txt["placa"], estilo, saida, tmp)
    return dict(txt, estilo=estilo, nota=c["nota"], angulo=c["angulo"], porque=c["porque"], origem_s=round(seg[0][0]), **r)
