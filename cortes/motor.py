"""Do vídeo aos cortes prontos: o mesmo caminho na nuvem e no teste local."""
import os, tempfile
import ia, montar

ESTILOS = ("barras", "moldura", "limpo")


def planejar(pal, dur, ja_feitos, avisar=print):
    fr = ia.frases(pal)
    cand = ia.candidatos(fr, dur)
    ruins = [(pal[i]["a"], pal[f]["b"]) for i, f in ia._suspeitos(pal)]      # o que nem ouvindo de novo se entendeu
    cand = [c for c in cand if not any(fr[c["ini"]]["a"] < y and fr[c["fim"]]["b"] > x for x, y in ruins)]
    avisar("%d frases, %d candidatos" % (len(fr), len(cand)))
    bons, recusados = [], 0
    for c in ia.escolher(cand, fr, ja_feitos, ia.quantos(dur)):
        queixa = ""
        for _ in range(3):             # corta, lê como quem não viu o vídeo, e refaz com a queixa
            manter = ia.aparar(c, fr, queixa)
            queixa = ia.conferir_corte(" ".join(fr[n]["t"] for n in manter))
            if not queixa:
                bons.append(dict(c, manter=manter))
                break
        else:
            recusados += 1
    avisar("%d cortes aprovados, %d recusados na leitura final, %d mil tokens" % (len(bons), recusados, ia.GASTO[0] / 1000))
    return bons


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
