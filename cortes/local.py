"""Roda o motor num arquivo local (desenvolvimento): python local.py video.mp4 pasta_saida"""
import json, os, sys
import ia, montar, motor

video, saida = sys.argv[1], sys.argv[2]
os.makedirs(saida, exist_ok=True)
info = montar.medir(video)
wav = os.path.join(saida, "som.wav")
if not os.path.exists(wav):
    montar.extrair_audio(video, wav)


def guardado(nome, fazer):
    p = os.path.join(saida, nome)
    if not os.path.exists(p):
        json.dump(fazer(), open(p, "w"), ensure_ascii=False)
    return json.load(open(p))


pal = guardado("pal.json", lambda: ia.transcrever(wav, info["dur"], saida))
cortes = guardado("plano.json", lambda: motor.planejar(pal, info["dur"], [], {}))
pcm = montar.ler_wav(wav)
env = montar.energia(pcm)
for n, c in enumerate(cortes):
    r = motor.cortar(video, pcm, env, pal, info, c, n, os.path.join(saida, "%d.mp4" % (n + 1)))
    print(json.dumps(r, ensure_ascii=False, indent=1), flush=True)
