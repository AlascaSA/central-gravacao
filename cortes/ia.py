"""Tudo que passa pela Groq: ouvir, achar candidatos, escolher e aparar."""
import difflib, json, os, re, subprocess, time, unicodedata
import requests

BASE = os.environ.get("GROQ_BASE", "https://api.groq.com/openai/v1")
CHAVE = os.environ.get("GROQ_KEY", "")
# Cada modelo tem cota própria. A do forte é de 100 pedidos por dia para a casa inteira: aqui ele só decide, apara, escreve e
# audita; varrer o vídeo e a conferência simples ficam com o leve. TETO_FORTE impede a rodada de deixar as outras ferramentas sem.
FORTE, LEVE = os.environ.get("MODELO_FORTE") or "openai/gpt-oss-120b", "openai/gpt-oss-20b"
TETO_FORTE = int(os.environ.get("TETO_FORTE") or 40)
PEDIDOS = {}
VOCAB = ("Jaylton Lopes Jr., inventário extrajudicial, ITCMD, usucapião, de cujus, espólio, inventariante, meação, "
         "legítima, quinhão, cessão de direitos hereditários, formal de partilha, arrolamento, sonegados, colação, "
         "testamenteiro, propter rem, CPC, STJ, STF, tabelião, matrícula, imitir na posse, embargos, agravo.")


class SemCota(Exception):
    """A cota do dia acabou: parar e continuar na próxima rodada, sem trocar por modelo pior."""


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
        if r.status_code == 400 and "json_validate_failed" in r.text:
            return {}                  # o rascunho comeu o espaço da resposta: quem chamou tenta com mais folga
        if not r.ok:
            raise RuntimeError("Groq %d: %s" % (r.status_code, r.text[:200]))
        return r.json()
    raise SemCota("Groq não respondeu depois de 12 tentativas")


def chat(sistema, usuario, modelo=FORTE, teto=2600, esforco="low", calor=0.3):
    for tent in range(3):
        if modelo == FORTE != LEVE and PEDIDOS.get(modelo, 0) >= TETO_FORTE:
            raise SemCota("teto de %d pedidos da rodada" % TETO_FORTE)
        PEDIDOS[modelo] = PEDIDOS.get(modelo, 0) + 1
        d = _pedir("/chat/completions", lambda: {"json": {
            "model": modelo, "temperature": calor, "max_tokens": teto, "reasoning_effort": esforco,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}]}})
        try:
            return json.loads(d["choices"][0]["message"]["content"])
        except (ValueError, KeyError):
            teto, esforco = min(teto + 800, 4200), "low"
    raise RuntimeError("a IA não devolveu JSON válido")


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


# --------------------------------------------------------------- escolher
CRITERIO = """Os cortes são de um professor de Direito (inventário, sucessões, família, imobiliário, processo civil) para TikTok,
Reels e Shorts. São dois públicos, e cada corte fala com UM deles: advogados que querem aplicar amanhã no processo, e famílias com herança,
imóvel ou dívida para resolver. Vídeo técnico rende corte para advogado, e isso é bom.

O que funciona no perfil dele (medido em 150 cortes publicados):
- responde UMA pergunta concreta que um cliente ou um advogado faria: "Construiu na casa dos pais e agora eles querem vender?",
  "É possível renunciar a herança para beneficiar a mãe?", "O que acontece quando o inventariante omite bens?";
- caso contado com começo, problema e saída ("entrou com a usucapião com 13 anos de posse e o processo demorou: vale?") ganha de
  tudo; passo a passo do que fazer no cartório ou no processo vem logo depois; definição de conceito vem por último;
- conflito real de família, dinheiro ou imóvel ganha de conceito solto; regra que contraria o senso comum ganha de definição;
- termina com a resposta dada, nunca prometendo o resto para depois;
- 50 a 92 segundos é onde estão os campeões; aceita-se de 30 a 140.

Um trecho SÓ serve se quem nunca viu o vídeo entende tudo: sem "como vimos", "nesse caso aqui" (de um caso contado antes),
slide que precisa ser lido, ou pergunta cuja resposta ficou fora. Recuse: abertura e despedida de aula, propaganda de curso,
pedido de inscrição, conversa de bastidor, notícia datada, "a partir do ano que vem"."""


def candidatos(fr, dur):
    """Passa o vídeo em janelas de ~6 min com 1 min de sobra e recolhe os trechos com potencial."""
    achados, t = [], 0.0
    while t < dur - 20:
        jan = [f for f in fr if f["a"] >= t and f["b"] <= t + 380]
        if len(jan) >= 4:
            txt = "\n".join("[%d] (%d:%02d) %s" % (f["n"], f["a"] // 60, f["a"] % 60, f["t"]) for f in jan)
            d = chat(CRITERIO + """

Você recebe um pedaço da transcrição com frases numeradas. Devolva SÓ JSON:
{"trechos":[{"ini":nº da primeira frase,"fim":nº da última frase,"pergunta":"a pergunta que o trecho responde, como uma pessoa comum faria","angulo":"pergunta|erro|passo|conceito|caso|alerta|opiniao","gancho":nota 0-10 da primeira frase,"sozinho":nota 0-10 de quanto se entende sem o resto,"interesse":nota 0-10 de quanto alguém mandaria isso para um parente ou colega}]}
Traga de 3 a 5 trechos, os melhores desta parte, cada um sobre uma pergunta diferente. Comece na frase que arma o caso ou a pergunta e só
termine depois da resposta completa. Trecho de um exemplo inteiro vale mais que pedaço de teoria. Dê notas que separem o ótimo do comum.""", txt, LEVE, 3000, "medium")
            validos = {f["n"] for f in jan}
            for c in d.get("trechos", []):
                try:
                    i, f = int(c["ini"]), int(c["fim"])
                    if i in validos and f in validos and i <= f and 22 <= fr[f]["b"] - fr[i]["a"] <= 210:
                        achados.append({"ini": i, "fim": f, "pergunta": str(c["pergunta"]), "angulo": str(c.get("angulo", "pergunta")),
                                        "nota": round(0.3 * float(c["gancho"]) + 0.35 * float(c["sozinho"]) + 0.35 * float(c["interesse"]), 2)})
                except (KeyError, ValueError, TypeError):
                    continue
        t += 320
    achados.sort(key=lambda c: -c["nota"])
    unicos = []
    for c in achados:   # a sobra entre janelas acha o mesmo trecho duas vezes
        if all(min(c["fim"], u["fim"]) - max(c["ini"], u["ini"]) < 0.4 * (min(c["fim"] - c["ini"], u["fim"] - u["ini"]) + 1) for u in unicos):
            unicos.append(c)
    return unicos


def _resumo(t):
    """Começo e fim do trecho: é onde se vê o gancho e se a resposta chegou (a Groq aceita 8 mil tokens por minuto)."""
    return t if len(t) <= 1350 else t[:750] + " [...] " + t[-580:]


def escolher(cand, fr, ja_feitos, maximo):
    """O júri: compara os finalistas entre si, tira repetido e varia o ângulo."""
    cand = cand[:10]
    if not cand:
        return []
    assunto = {w[:6] for c in cand for w in map(_norm, c["pergunta"].split()) if len(w) > 3}      # dos já publicados, os parecidos
    ja_feitos = sorted(ja_feitos, key=lambda t: -len(assunto & {_norm(w)[:6] for w in t.split()}))
    txt = "\n\n".join("CANDIDATO %d · %s · %d s\nPergunta: %s\n%s" % (
        k, c["angulo"], fr[c["fim"]]["b"] - fr[c["ini"]]["a"], c["pergunta"],
        _resumo(" ".join(f["t"] for f in fr[c["ini"]:c["fim"] + 1]))) for k, c in enumerate(cand))
    d = chat(CRITERIO + """

Você é o editor-chefe. Escolha até %d candidatos para publicar, do melhor para o pior. Eles saem na mesma semana, então precisam
ser DIFERENTES entre si: nem o mesmo assunto nem todos com o mesmo ângulo. Recuse o que já foi publicado (lista abaixo) com a
mesma pergunta. Se dois candidatos tratam do mesmo caso, fique com o que conta o caso inteiro, do problema à resposta. Dê 8 ou mais ao que
você publicaria hoje, 6 ou 7 ao que é bom, abaixo de 6 ao que não deve sair (confuso sozinho, sem resposta, só definição).
Devolva SÓ JSON {"escolhidos":[{"n":nº do candidato,"nota":0-10,"porque":"uma frase"}]}""" % maximo,
             "JÁ PUBLICADOS:\n" + "\n".join("- " + t for t in ja_feitos[:40]) + "\n\n" + txt, teto=2400, esforco="medium", calor=0)
    out = []
    for e in d.get("escolhidos", []):
        try:
            if (float(e["nota"]) >= 7 or not out) and int(e["n"]) < len(cand) and int(e["n"]) not in [o["k"] for o in out]:
                out.append(dict(cand[int(e["n"])], k=int(e["n"]), nota=float(e["nota"]), porque=str(e.get("porque", ""))))
        except (KeyError, ValueError, TypeError):
            continue
    return out[:maximo]


def quantos(dur):
    """Um corte a cada quatro minutos de vídeo, entre 2 e 6."""
    return int(min(6, max(2, round(dur / 240))))


def aparar(c, fr, queixa=""):
    """Decide frase a frase o que fica. Com `queixa`, é a segunda tentativa e enxerga mais em volta."""
    a, b = max(0, c["ini"] - (6 if queixa else 2)), min(len(fr) - 1, c["fim"] + (12 if queixa else 3))
    txt = "\n".join("[%d]%s %s" % (f["n"], "" if c["ini"] <= f["n"] <= c["fim"] else " (fora)", f["t"]) for f in fr[a:b + 1])
    d = chat(CRITERIO + """

Você é o editor deste corte. Regras dele, aprendidas com cortes que foram corrigidos à mão:
- a primeira frase tem de prender sozinha: entre direto na pergunta ou na afirmação, sem "então", "muito bem", "olha só";
- tire frase repetida, recomeço, anúncio do que vai falar, menção a aula, bloco, módulo, curso, slide ou outro vídeo, pedido de
  inscrição; mas mantenha "Professor, mas e se..." (é o aluno imaginário) e mantenha a brincadeira inteira, armação e remate;
- nunca deixe pergunta sem resposta nem resposta sem pergunta; leia as pontas de cada emenda: não pode haver palavra ecoando;
- se ele anuncia "três motivos" ou "dois caminhos", entregue todos; se não couber, tire a frase que anuncia a conta;
- feche na conclusão. Se a conclusão estiver numa frase marcada (fora), pode trazê-la;
- o resultado deve ter de 30 a 110 segundos (umas 75 a 280 palavras).

Devolva SÓ JSON {"manter":[números das frases que ficam, em ordem]}""" + (
        "\n\nA versão anterior foi RECUSADA por isto: %s\nResolva, trazendo frases (fora) ou tirando o que sobra." % queixa if queixa else ""), txt, teto=3000, esforco="medium")
    ok = sorted({int(n) for n in d.get("manter", []) if a <= int(n) <= b})
    if not ok:
        ok = list(range(c["ini"], c["fim"] + 1))
    extra = set(ok)
    for n in ok:                       # frase comprida partida em duas: leva o resto junto
        while fr[n]["aberta"]:
            n += 1
            extra.add(n)
    for n in ok:
        while n and fr[n - 1]["aberta"]:
            n -= 1
            extra.add(n)
    ok = sorted(extra)
    if sum(fr[n]["b"] - fr[n]["a"] for n in ok) < 28:      # aparou demais: volta o trecho inteiro
        ok = list(range(c["ini"], c["fim"] + 1))
    return ok


def conferir_corte(texto):
    """Última leitura, por quem não viu o vídeo. Devolve a queixa, ou vazio se o corte está pronto."""
    d = chat("""Você está rolando o TikTok e ouve este trecho inteiro, sem nunca ter visto o vídeo de onde saiu. É transcrição de fala: ignore
repetição, gagueira e pontuação. Recuse SÓ por defeito grave:
- promete uma quantidade ("três motivos", "dois caminhos") e entrega menos;
- faz uma pergunta e não responde, ou termina no meio do raciocínio;
- fala de um caso, pessoa ou documento apresentado antes e que aqui ninguém sabe qual é;
- começa no meio de uma ideia, sem dar para saber o assunto nos primeiros 8 segundos;
- tem frase sem sentido nenhum.
Devolva SÓ JSON {"pronto":true|false,"defeito":"vazio se pronto; senão, qual é e em que frase, em até 30 palavras"}""", texto, LEVE, 2400, "medium")
    return "" if d.get("pronto", True) else str(d.get("defeito") or "não se entende sozinho")


# erros de escuta que se repetem: a troca é certa, não passa pela IA
CERTAS = [(r"\bem procedentes?\b", "improcedente"), (r"\bparte altura\b", "parte autora"), (r"\bnos aulas\b", "nos autos"),
          (r"\bdecretado o réu\b", "decretado revel"), (r"\binaudita alterar parte\b", "inaudita altera parte"),
          (r"\brisco[- ](proveita|provê a|provê)(?=\W)", "risco-proveito"), (r"\bdecujus\b", "de cujus")]
NEGA = re.compile(r"\b(nao|sem|nunca|nem|jamais|exceto|salvo|im|in|ir|des)\b|\b(im|in|ir|des|anti)(?=\w{4})")


def _troca_segura(de, para):
    """Troca de escuta soa parecido e não vira a regra do avesso: negação, prefixo de negação e número são intocáveis."""
    x, y = (unicodedata.normalize("NFD", s.lower()).encode("ascii", "ignore").decode() for s in (de, para))
    if re.findall(r"\d+", x) != re.findall(r"\d+", y) or len(NEGA.findall(x)) != len(NEGA.findall(y)) or "procedente" in x + y:
        return False
    return difflib.SequenceMatcher(None, _norm(x), _norm(y), autojunk=False).ratio() >= 0.62


def revisar(texto, tudo=""):
    """Erro de escuta em termo jurídico aparece na legenda de um professor de Direito: passada só para isso."""
    d = chat("""Você revisa a transcrição automática de um professor de Direito que vai virar legenda. Aponte só palavras que o reconhecimento
OUVIU errado, quando a frase fica sem sentido jurídico e o termo certo soa parecido. Exemplos: "vai ser decretado o réu" → "vai ser decretado revel";
"julgar em procedente" → "julgar improcedente"; "parte altura" → "parte autora"; "nos aulas" → "nos autos"; "tabeliã o" → "tabelião".
Não mexa no jeito de falar, em repetição, em concordância nem em pontuação, e não troque por sinônimo.
"de" é o pedaço exato como está no texto, com 1 a 5 palavras; "para" é como fica esse mesmo pedaço.
Devolva SÓ JSON {"trocas":[{"de":"...","para":"..."}]}. Lista vazia se estiver tudo certo.""", texto, LEVE, 2600, "medium")
    fixas = [(m[0], certo) for erro, certo in CERTAS for m in re.finditer(erro, texto, flags=re.I)]
    return fixas + [(str(t["de"]).strip(), str(t["para"]).strip()) for t in d.get("trocas", [])
                    if isinstance(t, dict) and t.get("de") and t.get("para") and t["de"] != t["para"] and len(str(t["de"]).split()) <= 5
                    and _troca_segura(str(t["de"]), str(t["para"]))
                    and tudo.lower().count(str(t["de"]).lower()) < 3]        # dito igual várias vezes no vídeo: é o termo dele, não erro


def auditar(texto, d):
    """Confere título, placa e legendas contra a fala. Texto de perfil de professor de Direito não pode dizer o que ele não disse."""
    r = chat("""Você é revisor jurídico. Compare os TEXTOS com a FALA. Aponte erro SÓ se um texto:
- afirma regra, prazo, número ou requisito que a fala não traz;
- inverte ou troca o sentido (ex.: "antes da sentença" quando a fala é sobre antes do trânsito em julgado; "procedente" por "improcedente");
- tem título que a fala não responde, ou placa que não faz sentido lida em voz alta;
- está escrito em primeira pessoa.
Resumir e simplificar não é erro. Devolva SÓ JSON {"erro":"vazio se tudo certo; senão, o que corrigir, em até 40 palavras"}""",
             "FALA: %s\n\nTEXTOS: %s" % (texto, json.dumps({k: d.get(k) for k in ("titulo", "placa", "instagram", "tiktok")}, ensure_ascii=False)), teto=2400, esforco="medium")
    return re.sub(r"^(vazio|nenhum|não há)\.?$", "", str(r.get("erro") or "").strip(), flags=re.I)

def escrever(texto, pergunta, video=""):
    """Placa, título e legendas, escritos a partir do corte já pronto."""
    erro = ""
    for _ in range(3):
        d = chat("""Você escreve os textos de um corte do Prof. Jaylton Lopes Jr. para TikTok, Reels e Shorts, no perfil dele. Escreva de forma IMPESSOAL, sobre o
assunto e nunca sobre quem fala: nada de "eu", "minha experiência" nem "o professor explica" (em podcast quem fala pode ser o convidado). Português simples e direto, sem clichê, sem emoji, sem "descubra", "você sabia" ou "fique atento".
Só o que está dito no trecho, e coerente com ele: releia a legenda e confira se responde ao título. Nunca acrescente regra, artigo, prazo ou número. Use os termos técnicos exatamente como aparecem.

Devolva SÓ JSON {
"titulo":"a pergunta do corte como alguém faria em voz alta, até 75 letras. Ex.: Construiu na casa dos pais e agora eles querem vender?",
"placa":["linha de cima","linha de baixo"] nome do assunto partido em duas linhas, que lidas em sequência formam UMA expressão natural, cada uma com
   até 20 letras, a de baixo com a parte mais forte. Ex.: ["Despejo na","locação verbal"], ["Escritura em","nome do falecido"], ["Penhora de","bem de família"],
"instagram":"2 a 4 frases curtas: a situação, a resposta e o cuidado",
"tiktok":"uma frase de até 110 letras",
"hashtags":["4 ou 5 sobre o assunto deste trecho, sem #"],
"conferir":"" ou a regra dita no trecho que você sabe que costuma mudar (alíquota, prazo, tese de tribunal), em até 12 palavras}""",
                 "Vídeo de origem: %s\nPergunta provisória (corrija se o trecho responder outra): %s\n\nTrecho: %s" % (video, pergunta, texto)
                 + ("\n\nA versão anterior tinha este erro, corrija: " + erro if erro else ""), teto=2600, esforco="medium")
        placa = [str(x).strip(" .") for x in (d.get("placa") or [])][:2]
        if len(placa) != 2 or not all(2 <= len(x) <= 23 for x in placa):
            placa, erro = None, "a placa tem de ter duas linhas de até 20 letras"
            continue
        erro = auditar(texto, d)
        if not erro:
            break
        placa = None
    return {"titulo": str(d.get("titulo") or pergunta).strip(), "placa": placa, "instagram": str(d.get("instagram", "")).strip(),
            "tiktok": str(d.get("tiktok", "")).strip(), "hashtags": [h for h in (re.sub(r"\W", "", str(h)) for h in d.get("hashtags", [])) if h][:5],
            "conferir": "; ".join(x for x in (re.sub(r"^(vazio|nenhum[a]?|não há)\.?$", "", str(d.get("conferir") or "").strip(), flags=re.I),
                                              "texto das legendas: " + erro if erro else "") if x)}
