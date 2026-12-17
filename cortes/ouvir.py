"""Do som às frases numeradas. A Groq só transcreve (Whisper): quem escolhe, apara e escreve os cortes é o Claude, na conversa."""
import difflib, os, re, subprocess, time, unicodedata
import requests

BASE = os.environ.get("GROQ_BASE", "https://api.groq.com/openai/v1")
CHAVE = os.environ.get("GROQ_KEY", "")
VOCAB = ("Jaylton Lopes Jr., inventário extrajudicial, ITCMD, usucapião, de cujus, espólio, inventariante, meação, "
         "legítima, quinhão, cessão de direitos hereditários, formal de partilha, arrolamento, sonegados, colação, "
         "testamenteiro, propter rem, CPC, STJ, STF, tabelião, matrícula, imitir na posse, embargos, agravo.")


class SemCota(Exception):
    """A cota do dia acabou: parar e continuar na próxima rodada."""


def _pedir(rota, montar, teto=240):
    for k in range(12):
        try:
            r = requests.post(BASE + rota, headers={"Authorization": "Bearer " + CHAVE, "User-Agent": "robo-cortes"}, timeout=300, **montar())
        except requests.RequestException:
            time.sleep(8 * (k + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", r.text)
            espera = (int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + float(m[3])) if m else 10 * (k + 1)
            if espera > teto:
                raise SemCota("Groq pediu %d min de espera" % (espera / 60))
            time.sleep(espera + 1)
            continue
        if not r.ok:
            raise RuntimeError("Groq %d: %s" % (r.status_code, r.text[:200]))
        return r.json()
    raise SemCota("Groq não respondeu depois de 12 tentativas")


# ------------------------------------------------------------------ ouvir
def _silencios(audio):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", audio, "-af", "silencedetect=n=-35dB:d=0.35", "-f", "null", "-"],
                       capture_output=True, text=True)
    ini = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    fim = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    return [(a + b) / 2 for a, b in zip(ini, fim)]


def transcrever(audio, dur, tmp):
    """Palavras com tempo e pontuação. Pedaços de ~9 min, sempre partidos num silêncio."""
    sil, cortes, t = _silencios(audio), [0.0], 0.0
    while dur - t > 600:
        perto = [s for s in sil if t + 420 <= s <= t + 590]
        t = perto[-1] if perto else t + 560
        cortes.append(t)
    cortes.append(dur)
    palavras = []
    for i, (a, b) in enumerate(zip(cortes, cortes[1:])):
        mp3 = os.path.join(tmp, "p%02d.mp3" % i)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", audio, "-ac", "1", "-ar", "16000", "-b:a", "48k", mp3], check=True)
        dados = open(mp3, "rb").read()

        def montar(modelo="whisper-large-v3"):
            return {"files": {"file": ("a.mp3", dados, "audio/mpeg")},
                    "data": [("model", modelo), ("language", "pt"), ("response_format", "verbose_json"), ("temperature", "0"),
                             ("prompt", VOCAB), ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment")]}
        try:
            d = _pedir("/audio/transcriptions", montar)
        except SemCota:
            d = _pedir("/audio/transcriptions", lambda: montar("whisper-large-v3-turbo"))
        palavras += [dict(w=w, a=a + x, b=a + y) for w, x, y in _pontuar(d)]
    return consertar(palavras, audio, tmp)


def _suspeitos(p):
    """Trechos em que o Whisper inventou: palavra que volta no tempo, sete palavras em meio segundo, palavra de 4 s."""
    ruim = set()
    for i in range(len(p)):
        if i and p[i]["a"] < p[i - 1]["b"] - 1.5:
            ruim |= {i - 1, i}
        if p[i]["b"] - p[i]["a"] > 4:
            ruim.add(i)
        if i + 6 < len(p) and p[i + 6]["b"] - p[i]["a"] < 0.6:
            ruim |= set(range(i, i + 7))
    blocos = []
    for i in sorted(ruim):
        if blocos and i - blocos[-1][1] <= 12:
            blocos[-1][1] = i
        else:
            blocos.append([i, i])
    return blocos


def consertar(p, audio, tmp):
    """Ouve de novo só os trechos suspeitos, com 6 s de folga de cada lado, e troca pelo que vier."""
    for i, f in reversed(_suspeitos(p)):
        t0 = max(0, min(w["a"] for w in p[i:f + 1]) - 6)
        t1 = max(w["b"] for w in p[i:f + 1]) + 6
        mp3 = os.path.join(tmp, "conserto.mp3")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t0), "-t", str(t1 - t0), "-i", audio, "-ac", "1", "-ar", "16000", "-b:a", "64k", mp3], check=True)
        dados = open(mp3, "rb").read()
        d = _pedir("/audio/transcriptions", lambda: {"files": {"file": ("a.mp3", dados, "audio/mpeg")}, "data": [
            ("model", "whisper-large-v3"), ("language", "pt"), ("response_format", "verbose_json"), ("temperature", "0"),
            ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment")]})
        novo = [dict(w=w, a=t0 + x, b=t0 + y) for w, x, y in _pontuar(d)]
        novo = [w for w in novo if t0 + 1.5 < w["a"] and w["b"] < t1 - 1.5]
        if not novo or _suspeitos(novo):
            continue
        ini, fim = novo[0]["a"] - 0.05, novo[-1]["b"] + 0.05
        esq = [w for w in p[:i] if (w["a"] + w["b"]) / 2 < ini]
        dir = [w for w in p[f + 1:] if (w["a"] + w["b"]) / 2 > fim]
        p = esq + novo + dir
    return p


def _norm(s):
    s = unicodedata.normalize("NFD", s.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if unicodedata.category(c) != "Mn"))


def _pontuar(d):
    """As palavras com tempo vêm sem pontuação; o texto corrido tem. Casa uma lista na outra."""
    ws = [(w["word"].strip(), w["start"], w["end"]) for w in d.get("words", []) if w["word"].strip()]
    toks = d.get("text", "").split()
    saida = [list(w) for w in ws]
    sm = difflib.SequenceMatcher(None, [_norm(w[0]) for w in ws], [_norm(t) for t in toks], autojunk=False)
    for bl in sm.get_matching_blocks():
        for k in range(bl.size):
            saida[bl.a + k][0] = toks[bl.b + k]
    return saida


def frases(palavras):
    """Agrupa em frases: ponto final, pausa longa ou 38 palavras."""
    out, at = [], []
    for i, p in enumerate(palavras):
        at.append(i)
        prox = palavras[i + 1]["a"] - p["b"] if i + 1 < len(palavras) else 9
        if re.search(r"[.!?…]$", p["w"]) or prox > 1.3 or len(at) >= 38:
            out.append({"i": at[0], "f": at[-1]})
            at = []
    for k, f in enumerate(out):
        f["n"] = k
        f["a"], f["b"] = palavras[f["i"]]["a"], palavras[f["f"]]["b"]
        f["t"] = " ".join(palavras[j]["w"] for j in range(f["i"], f["f"] + 1))
        # partida só pelo tamanho: a frase continua na próxima, e o corte não pode acabar aqui
        f["aberta"] = not re.search(r"[.!?…]$", palavras[f["f"]]["w"]) and k + 1 < len(out)
    return out
