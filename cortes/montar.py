"""Monta um corte 9:16: corta no som, segue o rosto, põe placa e legenda."""
import json, os, re, subprocess, wave
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from ouvir import _norm as _n

AQUI = os.path.dirname(os.path.abspath(__file__))
L, A = 1080, 1920
BASE_LEGENDA = 1222          # base da linha: medida nos cortes publicados e mantida por ele


def rodar(*c):
    subprocess.run(list(c), check=True)


def medir(video):
    d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,avg_frame_rate:format=duration",
                                   "-of", "json", video], capture_output=True, text=True, check=True).stdout)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    n, q = map(int, v["avg_frame_rate"].split("/"))
    return {"w": v["width"], "h": v["height"], "fps": n / q, "dur": float(d["format"]["duration"])}


def extrair_audio(video, wav):
    # first_pts=0: o som do mp4 costuma começar depois da imagem, e sem isso toda emenda cai adiantada
    rodar("ffmpeg", "-y", "-v", "error", "-i", video, "-vn", "-af", "aresample=48000:async=1:first_pts=0",
          "-ac", "2", "-c:a", "pcm_s16le", wav)


def ler_wav(wav):
    with wave.open(wav) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, 2)


def energia(pcm, passo=480):
    n = len(pcm) // passo
    out = np.empty(n, np.float32)
    for i in range(0, n, 6000):      # em blocos: uma hora de som inteira em float não cabe bem na memória
        m = pcm[i * passo:min(n, i + 6000) * passo].astype(np.float32).mean(1) / 32768
        out[i:i + 6000] = np.sqrt((m.reshape(-1, passo) ** 2).mean(1) + 1e-12)
    return out                        # um valor a cada 10 ms


# ------------------------------------------------------------------ corte
def palavras(pal, fr, manter):
    """`manter` = números de frase, ou [número, "de estas palavras", "até estas"] para usar só um pedaço dela (null = ponta da frase)."""
    idx = []
    for m in manter:
        n, de, ate = (m + [None, None])[:3] if isinstance(m, list) else (m, None, None)
        js = list(range(fr[n]["i"], fr[n]["f"] + 1))

        def acha(txt, fim):
            alvo = [_n(x) for x in txt.split()]
            ks = [k for k in range(len(js) - len(alvo) + 1) if [_n(pal[j]["w"]) for j in js[k:k + len(alvo)]] == alvo]
            if len(ks) != 1:
                raise ValueError("frase %d: ponta aparece %d vezes" % (n, len(ks)))
            return ks[0] + (len(alvo) if fim else 0)
        x, y = acha(de, False) if de else 0, acha(ate, True) if ate else len(js)
        idx += js[x:y]
    return idx


def segmentos(pal, idx, env):
    """Palavras mantidas viram trechos do vídeo, com a fronteira encaixada no som e as pausas mortas fora."""
    lo, hi = int(pal[idx[0]]["a"] * 100) - 300, int(pal[idx[-1]]["b"] * 100) + 300
    jan = env[max(0, lo):hi]
    lim = max(np.percentile(jan, 8) * 3.2, np.percentile(jan, 90) * 0.06)

    def voz(t):
        return env[min(len(env) - 1, max(0, int(t * 100)))] > lim

    def entra(j):      # começo do som mais perto da palavra
        t, ant = pal[j]["a"], pal[j - 1]["b"] if j else 0.0
        k = t
        if voz(t):
            while k > max(ant, t - 0.35) and voz(k - 0.01):
                k -= 0.01
        else:
            while k < pal[j]["b"] and not voz(k):
                k += 0.01
        return max(min(ant, t), k - 0.05, 0.0)

    def sai(j):        # fim do som depois da palavra, com respiro
        t = pal[j]["b"]
        prox = pal[j + 1]["a"] if j + 1 < len(pal) else t + 1
        k = t - 0.05
        while k < min(prox, t + 0.5) and voz(k):
            k += 0.01
        return max(t, min(k + 0.18, prox - 0.03))

    def calado(x, y):
        return not any(voz(t) for t in np.arange(x, y, 0.02))

    seg, gr = [], [idx[0]]
    for j, k in zip(idx, idx[1:]):
        fim, com = pal[j]["b"], pal[k]["a"]
        if k != j + 1 or (com - fim > 0.62 and calado(fim + 0.15, com - 0.15)):
            seg.append((entra(gr[0]), sai(j), gr))
            gr = [k]
        else:
            gr.append(k)
    seg.append((entra(gr[0]), sai(gr[-1]), gr))
    limpo = []
    for a, b, g in seg:
        if limpo and limpo[-1][0] < a < limpo[-1][1]:   # nunca repetir som entre dois trechos
            a = limpo[-1][1]
        if b - a > 0.12:
            limpo.append((a, b, g))
    return limpo


# --------------------------------------------------------------- enquadrar
def _ler_quadros(video, a, n, w, h, fps, escala=None):
    vf = "fps=%f" % fps + (",scale=%d:%d" % escala if escala else "")
    ww, hh = escala or (w, h)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", "%.4f" % a, "-i", video, "-frames:v", str(n), "-vf", vf,
                          "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, bufsize=10 ** 8)
    ult, k = None, 0
    while k < n:
        b = p.stdout.read(ww * hh * 3)
        if len(b) < ww * hh * 3:
            break
        ult = np.frombuffer(b, np.uint8).reshape(hh, ww, 3)
        yield ult
        k += 1
    p.stdout.close()
    p.wait()
    while k < n and ult is not None:     # faltou quadro no fim: segura a imagem
        yield ult
        k += 1


def analisar(video, seg, info, fps):
    """Planos (troca de câmera ou emenda) com os rostos de cada um."""
    w = 1280
    h = int(round(info["h"] * w / info["w"] / 2) * 2)
    det = cv2.FaceDetectorYN.create(os.path.join(AQUI, "modelos", "yunet.onnx"), "", (w // 2, h // 2), 0.72)
    planos, q = [], 0
    for s, (a, b, _) in enumerate(seg):
        ant, at = None, None
        for im in _ler_quadros(video, a, int(round((b - a) * fps)), info["w"], info["h"], fps, (w, h)):
            p = cv2.resize(im, (64, 36), interpolation=cv2.INTER_AREA).astype(np.int16)
            if ant is None or np.abs(p - ant).mean() > 22:
                at = {"ini": q, "seg": s, "novo_seg": ant is None, "rostos": [], "img": p, "arte": [], "gx": [], "gy": []}
                planos.append(at)
            ant = p
            if (q - at["ini"]) % 5 == 0:
                _, r = det.detect(cv2.resize(im, (w // 2, h // 2), interpolation=cv2.INTER_AREA))
                at["rostos"].append((q, [(2 * f[0] / w, 2 * f[1] / h, 2 * f[2] / w, 2 * f[3] / h) for f in (r if r is not None else [])]))
                if len(at["rostos"][-1][1]) and len(at["gx"]) < 8:
                    i = im.astype(np.int16)
                    at["gx"].append(np.pad(np.abs(np.diff(i, axis=1)).max(2) > 14, ((0, 0), (1, 0))))
                    at["gy"].append(np.pad(np.abs(np.diff(i, axis=0)).max(2) > 14, ((1, 0), (0, 0))))
                if _tem_arte(im):
                    at["arte"].append(q)
            at["fim"] = q + 1
            at["ult"] = p
            q += 1
    for p in planos:
        gx, gy, fs = p.pop("gx"), p.pop("gy"), [max(r, key=lambda f: f[3]) for _, r in p["rostos"] if r]
        p["janela"] = _janela(np.mean(gx, 0) > 0.6, np.mean(gy, 0) > 0.6, np.median(fs, 0)) if gx else None
    return _separar_arte(planos, fps), q


def _janela(gx, gy, rosto):
    """Professor dentro de uma janela da arte da aula: quatro bordas retas fechando um retângulo em volta do rosto."""
    h, w = gx.shape
    fx0, fx1, fy0, fy1 = int(rosto[0] * w), int((rosto[0] + rosto[2]) * w), int(rosto[1] * h), int((rosto[1] + rosto[3]) * h)
    col = gx[fy0:min(h, fy1 + int(0.2 * h))].mean(0) > 0.85
    esq, dir_ = np.where(col[:max(0, fx0)])[0][::-1], np.where(col[fx1:])[0] + fx1
    for x0 in esq[:12]:
        for x1 in dir_[:12]:
            if x1 - x0 > 0.75 * w:
                continue
            lin = gy[:, x0 + 3:x1 - 3].mean(1) > 0.8
            for y0 in np.where(lin[:fy0])[0][::-1][:4]:
                for y1 in np.where(lin[fy1:])[0][-6:] + fy1:
                    if y1 - y0 > 0.4 * h and min(gx[y0 + 3:y1 - 3, x0].mean(), gx[y0 + 3:y1 - 3, x1].mean()) > 0.8:
                        return x0 / w, y0 / h, x1 / w, y1 / h


def _tem_arte(im):
    """Botão de inscrição (pílula branca) ou faixa com QR Code no terço de baixo do vídeo publicado."""
    h, w = im.shape[:2]
    y0 = int(0.7 * h)
    faixa = im[y0:int(0.93 * h), int(0.18 * w):int(0.82 * w)]
    branco = (faixa.min(2) > 238).astype(np.uint8)
    branco = cv2.morphologyEx(branco, cv2.MORPH_CLOSE, np.ones((9, 61), np.uint8))
    _, _, st, _ = cv2.connectedComponentsWithStats(branco)
    for x, y, lw, lh, ar in st[1:]:
        if lw > 0.14 * w and 0.012 * h < lh < 0.16 * h and ar > 0.7 * lw * lh:
            return True
    # faixa do QR: duas bordas retas que atravessam a tela inteira, por cima dele
    meio = im[y0:int(0.93 * h), int(0.34 * w):int(0.74 * w)].mean(2)
    linha = (np.abs(np.diff(meio, axis=0)) > 18).astype(np.uint8)
    linha = cv2.dilate(linha, np.ones((3, 1), np.uint8))
    ys = np.where(linha.mean(1) > 0.82)[0]
    return len(ys) > 1 and 0.06 * h < ys[-1] - ys[0] < 0.2 * h


def _separar_arte(planos, fps):
    """Onde há arte por cima, o plano vira um pedaço próprio, que ganha enquadramento mais fechado."""
    out = []
    for p in planos:
        if not p["arte"]:
            out.append(p)
            continue
        a, b = max(p["ini"], p["arte"][0] - int(1.3 * fps)), min(p["fim"], p["arte"][-1] + int(1.3 * fps))
        if a - p["ini"] < 1.2 * fps:
            a = p["ini"]
        if p["fim"] - b < 1.2 * fps:
            b = p["fim"]
        for x, y, arte in ((p["ini"], a, False), (a, b, True), (b, p["fim"], False)):
            if y > x:
                r = [z for z in p["rostos"] if x <= z[0] < y] or p["rostos"][:1]
                out.append(dict(p, ini=x, fim=y, rostos=r, tapa=arte, novo_seg=p["novo_seg"] and x == p["ini"]))
    return out


def _suave(qs, vs, ini, fim, fps):
    x = np.interp(np.arange(ini, fim), qs, vs)
    if len(x) < 5 or np.ptp(vs) == 0:
        return x
    s = 0.45 * fps
    k = np.exp(-0.5 * (np.arange(-int(3 * s), int(3 * s) + 1) / s) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(x, len(k) // 2, mode="edge"), k, "valid")[:len(x)]


def enquadrar(planos, info, fps):
    """Para cada plano decide o formato (rosto, dupla ou tela inteira) e o caminho do recorte."""
    prop = info["w"] / info["h"]
    alterna, ant = False, None
    for p in planos:
        am = [r for _, r in p["rostos"]]
        grandes = [[f for f in r if f[3] > 0.085] for r in am]
        p["tipo"] = "rosto" if sum(bool(g) for g in grandes) >= 0.5 * len(am) else "tela"
        pares = []
        for r in am:
            o = sorted([f for f in r if f[3] > 0.05], key=lambda f: -f[3])[:2]
            if len(o) == 2 and o[1][3] > 0.55 * o[0][3] and abs(o[0][0] - o[1][0]) > 0.3:
                pares.append(sorted(o))
        if len(pares) >= 0.5 * len(am):
            p["tipo"] = "dupla"
            p["pares"] = [tuple(np.median([x[i] for x in pares], 0)) for i in (0, 1)]
        if p["tipo"] == "rosto":
            qs, cx, cy, al, ult = [], [], [], [], None
            for (q, _), g in zip(p["rostos"], grandes):
                if not g:
                    continue
                f = max(g, key=lambda f: f[3]) if ult is None else min(g, key=lambda f: abs(f[0] + f[2] / 2 - ult) - 0.6 * f[3])
                ult = f[0] + f[2] / 2
                qs.append(q)
                cx.append(ult)
                cy.append(f[1] + f[3] / 2)
                al.append(f[3])
            fh = float(np.median(al))
            # emenda dentro da mesma câmera ganha aproximação, para o salto parecer escolha e não defeito
            mesma = ant is not None and ant["tipo"] == "rosto" and p["novo_seg"] and np.abs(ant["ult"] - p["img"]).mean() < 22
            alterna = (not alterna) if mesma else False
            z = min(max(1.0, 0.19 / fh), 1.4) * (1.13 if alterna else 1.0)
            if p.get("tapa"):                      # a arte começa em 72% da altura: recorta acima dela
                z = max(z, 1 / 0.7)
            x0, y0, x1, y1 = p.get("janela") or (0, 0, 1, 1)
            if p.get("janela"):                    # professor numa janela da arte: o recorte não sai dela
                x0, y0, x1, y1 = x0 + 0.004, y0 + 0.006, x1 - 0.004, y1 - 0.006
                z = max(z, max(1 / (y1 - y0), L / A / prop / (x1 - x0)) * (1.13 if alterna else 1.0))
            y1 = min(y1, 0.72) if p.get("tapa") and y1 - y0 > 0.99 else y1
            cw, ch = L / A / prop / z, 1 / z       # recorte em fração do quadro
            if np.ptp(cx) < 0.12 * cw:             # ele parado, câmera parada
                cx = [float(np.median(cx))] * len(cx)
            p["x"] = np.clip(_suave(qs, cx, p["ini"], p["fim"], fps) - cw / 2, x0, x1 - cw)
            p["y"] = float(np.clip(np.median(cy) - 0.36 * ch, y0, y1 - ch))
            p["cw"], p["ch"] = cw, ch
        ant = p
    return planos


def _recorte(im, x, y, cw, ch, w, h):
    H, W = im.shape[:2]
    m = np.float32([[w / (cw * W), 0, -x * w / cw], [0, h / (ch * H), -y * h / ch]])
    return cv2.warpAffine(im, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def quadro(im, p, q):
    if p["tipo"] == "rosto":
        return _recorte(im, float(p["x"][q - p["ini"]]), p["y"], p["cw"], p["ch"], L, A)
    H, W = im.shape[:2]
    if p["tipo"] == "dupla":
        out = np.empty((A, L, 3), np.uint8)
        meia = A // 2
        for i, f in enumerate(p["pares"]):
            ch = min(1.0, max(0.42, f[3] / 0.34))
            cw = min(0.5, ch * H * L / meia / W)
            ch = cw * W * meia / L / H
            x = float(np.clip(f[0] + f[2] / 2 - cw / 2, 0, 1 - cw))
            y = float(np.clip(f[1] + f[3] / 2 - 0.42 * ch, 0, 1 - ch))
            out[i * meia:(i + 1) * meia] = _recorte(im, x, y, cw, ch, L, meia)
        out[meia - 2:meia + 2] = 12
        return out
    fundo = cv2.GaussianBlur(_recorte(cv2.resize(im, (96, 54)), 0.34, 0, 0.32, 1, L // 4, A // 4), (0, 0), 14)
    out = (cv2.resize(fundo, (L, A)).astype(np.float32) * 0.45).astype(np.uint8)
    alt = int(L * H / W)
    y = (A - alt) // 2 - 180
    out[y:y + alt] = cv2.resize(im, (L, alt), interpolation=cv2.INTER_AREA)
    return out


# ------------------------------------------------------------------ texto
def fonte(nome, peso, tam):
    f = ImageFont.truetype(os.path.join(AQUI, "fontes", nome), tam)
    eixos = f.get_variation_axes()
    f.set_variation_by_axes([peso if b"eight" in (e.get("name") or b"") else e["default"] for e in eixos])
    return f


def _escrever(d, xy, txt, f, cor, ap=0.0):
    x, y = xy
    for c in txt:
        d.text((x, y), c, font=f, fill=cor, anchor="ls")
        x += f.getlength(c) + ap


def _larg(txt, f, ap=0.0):
    return sum(f.getlength(c) + ap for c in txt) - ap


OBLIQUAS = set("de do da dos das e o a os as um uma que em no na nos nas por para com ou ao se nao seu sua pelo pela mas como "
               "esse essa este esta eu ele ela voce".split())


def legendas(pal, seg):
    """Frase curta inteira na tela (3 a 5 palavras), quebrando na pausa e na pontuação."""
    f, ap = fonte("Inter-Variable.ttf", 700, 60), -1.2
    cues, t0 = [], 0.0
    for a, b, g in seg:
        ws = [(pal[j]["w"], t0 + max(0, pal[j]["a"] - a), t0 + min(b - a, pal[j]["b"] - a)) for j in g if pal[j]["w"]]
        i = 0
        while i < len(ws):
            melhor, custo = i + 1, 1e9
            for j in range(i + 1, min(len(ws), i + 7) + 1):
                txt = " ".join(w[0] for w in ws[i:j])
                if j > i + 1 and (_larg(txt, f, ap) > 900 or any(re.search(r"[.!?…]$", w[0]) for w in ws[i:j - 1])):
                    break
                c = abs(len(txt) - 22) + (0 if j - i >= 2 else 14)
                fim = j == len(ws)
                if fim or re.search(r"[.!?…]$", ws[j - 1][0]):
                    c -= 16
                elif re.search(r"[,;:]$", ws[j - 1][0]):
                    c -= 10
                elif _n(ws[j - 1][0]) in OBLIQUAS:
                    c += 18
                if not fim and len(ws) - j == 1:
                    c += 12
                if c < custo:
                    melhor, custo = j, c
            cues.append([" ".join(w[0] for w in ws[i:melhor]), ws[i][1], ws[melhor - 1][2]])
            i = melhor
        t0 += b - a
    for c, n in zip(cues, cues[1:]):      # sem piscar entre uma frase e outra
        c[2] = n[1] if n[1] - c[2] < 0.5 else c[2] + 0.15
    cues[-1][2] = t0
    return cues


def img_legenda(txt):
    f, ap = fonte("Inter-Variable.ttf", 700, 60), -1.2
    w = int(_larg(txt, f, ap)) + 60
    im = Image.new("RGBA", (w, 120), (0, 0, 0, 0))
    _escrever(ImageDraw.Draw(im), (30, 78), txt, f, (0, 0, 0, 235), ap)
    s = Image.alpha_composite(im.filter(ImageFilter.GaussianBlur(7)), im.filter(ImageFilter.GaussianBlur(3)))
    _escrever(ImageDraw.Draw(s), (30, 76), txt, f, (255, 255, 255, 255), ap)
    return np.array(s), ((L - w) // 2, BASE_LEGENDA - 76)


def img_placa(linhas, estilo):
    """As duas placas que já saem nos cortes dele: barra preta e branca, ou moldura dourada."""
    a, b = linhas
    e = 3                      # desenha em 3x e reduz, para a borda sair lisa

    def caber(peso, tam, txt, teto):
        while True:
            f = fonte("Montserrat-Variable.ttf", peso, tam * e)
            if f.getlength(txt) <= teto * e or tam <= 34:
                return f
            tam -= 2
    if estilo == "barras":
        f1, f2 = caber(700, 56, a, 720), caber(900, 62, b, 720)
        w1, w2 = f1.getlength(a) + 120 * e, f2.getlength(b) + 84 * e
        W, H = int(max(w1, w2)) + 20 * e, 210 * e
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([(W - w1) / 2, 4 * e, (W + w1) / 2, 96 * e], 14 * e, fill=(10, 10, 12, 255))
        d.rounded_rectangle([(W - w2) / 2, 90 * e, (W + w2) / 2, 196 * e], 14 * e, fill=(255, 255, 255, 255))
        d.text((W / 2, 50 * e), a, font=f1, fill="white", anchor="mm")
        d.text((W / 2, 143 * e), b, font=f2, fill=(10, 10, 12, 255), anchor="mm")
    else:
        a, b = a.upper(), b.upper()
        f1, f2 = caber(400, 54, a, 760), caber(900, 62, b, 760)
        W, H = int(max(f1.getlength(a), f2.getlength(b)) + 96 * e), 212 * e
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rectangle([4 * e, 4 * e, W - 4 * e, H - 4 * e], fill=(8, 10, 16, 150), outline=(232, 163, 61, 255), width=6 * e)
        d.text((W / 2, 68 * e), a, font=f1, fill="white", anchor="mm")
        d.text((W / 2, 140 * e), b, font=f2, fill="white", anchor="mm")
    return np.array(im.resize((im.width // e, im.height // e), Image.LANCZOS))


def colar(q, rgba, xy, alfa=1.0):
    x, y = xy
    h, w = rgba.shape[:2]
    x0, x1 = max(0, x), min(L, x + w)
    s = rgba[:, x0 - x:x1 - x]
    al = (s[..., 3:4].astype(np.float32) / 255) * alfa
    reg = q[y:y + h, x0:x1].astype(np.float32)
    q[y:y + h, x0:x1] = (reg * (1 - al) + s[..., 2::-1].astype(np.float32) * al).astype(np.uint8)


# ----------------------------------------------------------------- render
def corrigir(pal, idx, trocas):
    pal = [dict(p) for p in pal]
    for de, para in trocas:
        d, p = de.split(), para.split()
        if not d or not p:
            continue
        for k in range(len(idx) - len(d) + 1):
            js = idx[k:k + len(d)]
            if all(_n(pal[j]["w"]) == _n(x) for j, x in zip(js, d)):
                fim = re.search(r"[.,!?;:…]+$", pal[js[-1]]["w"])
                novo = p if len(p) == len(d) else [" ".join(p)] + [""] * (len(d) - 1)     # tamanho diferente: junta na primeira
                for j, x in zip(js, novo):
                    m = re.search(r"[.,!?;:…]+$", pal[j]["w"]) if len(p) == len(d) else None
                    pal[j]["w"] = re.sub(r"[.,!?;:…]+$", "", x) + (m[0] if m else "")
                if len(p) != len(d):
                    pal[js[0]]["w"] += fim[0] if fim else ""
                    pal[js[0]]["b"] = pal[js[-1]]["b"]
    return pal


def texto(pal, seg):
    return " ".join(pal[j]["w"] for _, _, g in seg for j in g if pal[j]["w"])


def montar(video, pcm, pal, seg, info, placa, estilo, saida, tmp):
    fps = info["fps"] if info["fps"] < 31 else info["fps"] / 2
    seg = [(round(a * fps) / fps, max(round(a * fps) + 3, round(b * fps)) / fps, g) for a, b, g in seg]
    prim = seg[0][2][0]
    pal[prim] = dict(pal[prim], w=pal[prim]["w"][:1].upper() + pal[prim]["w"][1:])
    planos, total = analisar(video, seg, info, fps)
    enquadrar(planos, info, fps)

    sobe = np.linspace(0, 1, 384, dtype=np.float32)[:, None]     # 8 ms em cada ponta: emenda sem estalo
    partes, pos = [], 0
    for a, b, _ in seg:
        fim = pos + int(round((b - a) * fps))
        n = int(round(fim * 48000 / fps)) - int(round(pos * 48000 / fps))
        ini = int(round(a * 48000))
        x = np.zeros((n, 2), np.float32)
        y = pcm[ini:ini + n]
        x[:len(y)] = y
        x[:384] *= sobe
        x[-384:] *= sobe[::-1]
        partes.append(x)
        pos = fim
    som = os.path.join(tmp, "som.wav")
    with wave.open(som, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(np.concatenate(partes).astype(np.int16).tobytes())

    cues = legendas(pal, seg)
    imgs = [img_legenda(c[0]) for c in cues]
    pl = img_placa(placa, estilo) if placa and estilo != "limpo" else None
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "%dx%d" % (L, A), "-r", "%f" % fps, "-i", "-",
                            "-i", som, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000", "-vf", "scale=out_color_matrix=bt709:out_range=tv",
                            "-c:v", "libx264", "-preset", os.environ.get("PRESET", "medium"), "-crf", "18", "-pix_fmt", "yuv420p",
                            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", saida], stdin=subprocess.PIPE)
    q, ip, ic = 0, 0, 0
    for a, b, _ in seg:
        for im in _ler_quadros(video, a, int(round((b - a) * fps)), info["w"], info["h"], fps):
            while ip + 1 < len(planos) and q >= planos[ip + 1]["ini"]:
                ip += 1
            fr = quadro(im, planos[ip], q)
            t = q / fps
            while ic + 1 < len(cues) and t >= cues[ic + 1][1]:
                ic += 1
            if cues[ic][1] <= t < cues[ic][2]:
                colar(fr, *imgs[ic])
            if pl is not None and t < 3.6:
                ent = 1 - (1 - min(1, t / 0.3)) ** 3
                colar(fr, pl, ((L - pl.shape[1]) // 2, int(1290 + 26 * (1 - ent))), ent if t < 3.3 else (3.6 - t) / 0.3)
            enc.stdin.write(fr.tobytes())
            q += 1
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError("ffmpeg falhou ao gravar o corte")
    tipos = {}
    for p in planos:
        tipos[p["tipo"]] = round(tipos.get(p["tipo"], 0) + (p["fim"] - p["ini"]) / total, 2)
    return {"dur": round(total / fps, 1), "planos": len(planos), "tipos": tipos, "emendas": len(seg) - 1,
            "texto": texto(pal, seg)}
