#!/usr/bin/env python3
"""Casa os vídeos longos e lives do canal com os arquivos do Drive, pela duração.

O YouTube recusa download a partir da nuvem; a fonte do corte é o arquivo do Drive.
O log deste repositório é público: aqui só saem contagens, nunca nome nem id de arquivo.
"""
import base64, json, os, subprocess, sys, time, urllib.parse, urllib.request

CANAL = "UCTi9U2eFepx7Jx048tzO-Fw"
API = "https://www.googleapis.com/drive/v3/files"


def token():
    """Conta de serviço da Central (não vence, ao contrário do login de usuário)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    sa = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_KEY"])
    b64 = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=")
    agora = int(time.time())
    corpo = b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + b64(json.dumps({
        "iss": sa["client_email"], "scope": "https://www.googleapis.com/auth/drive",
        "aud": "https://oauth2.googleapis.com/token", "iat": agora, "exp": agora + 3600}).encode())
    chave = serialization.load_pem_private_key(sa["private_key"].encode(), None)
    jwt = corpo + b"." + b64(chave.sign(corpo, padding.PKCS1v15(), hashes.SHA256()))
    d = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": jwt.decode()}).encode()
    return json.load(urllib.request.urlopen("https://oauth2.googleapis.com/token", d))["access_token"]


def listar(tok, q, campos):
    saida, pag = [], None
    while True:
        p = {"q": q, "fields": "nextPageToken,files(%s)" % campos, "pageSize": 1000,
             "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if pag:
            p["pageToken"] = pag
        r = json.load(urllib.request.urlopen(urllib.request.Request(
            API + "?" + urllib.parse.urlencode(p), headers={"Authorization": "Bearer " + tok})))
        saida += r["files"]
        pag = r.get("nextPageToken")
        if not pag:
            return saida


def arvore(tok, raiz):
    """Todos os vídeos debaixo de uma pasta (o Drive não busca em subpasta: desce nível a nível)."""
    videos, fila = [], [raiz]
    while fila:
        lote, fila = fila[:40], fila[40:]
        pais = " or ".join("'%s' in parents" % i for i in lote)
        for f in listar(tok, "(%s) and trashed=false and (mimeType='application/vnd.google-apps.folder' or mimeType contains 'video/')" % pais,
                        "id,name,mimeType,size,parents,createdTime,videoMediaMetadata"):
            if f["mimeType"].endswith(".folder"):
                fila.append(f["id"])
            else:
                videos.append(f)
    return videos


def canal():
    v = []
    for aba in ("videos", "streams"):   # shorts já são cortes: ficam fora da fonte
        r = subprocess.run(["yt-dlp", "--extractor-args", "youtube:lang=pt", "--flat-playlist", "-j", "https://www.youtube.com/channel/%s/%s" % (CANAL, aba)],
                           capture_output=True, text=True)
        for l in r.stdout.splitlines():
            d = json.loads(l)
            if d.get("duration"):
                v.append({"id": d["id"], "titulo": d.get("title"), "dur": float(d["duration"]),
                          "views": d.get("view_count"), "aba": aba})
    return v


def titulos_shorts():
    """Só os títulos: o que já virou corte não se repete."""
    r = subprocess.run(["yt-dlp", "--extractor-args", "youtube:lang=pt", "--flat-playlist", "--print", "title", "https://www.youtube.com/channel/%s/shorts" % CANAL],
                       capture_output=True, text=True)
    return [l for l in r.stdout.splitlines() if l.strip()]


def casar(yt, arquivos):
    """Mesma duração até 1,5 s; havendo mais de um candidato, o maior arquivo (a melhor cópia)."""
    pares = {}
    for v in yt:
        c = [a for a in arquivos if abs(int((a.get("videoMediaMetadata") or {}).get("durationMillis", 0)) / 1000 - v["dur"]) <= 1.5]
        if c:
            pares[v["id"]] = max(c, key=lambda a: int(a.get("size", 0)))
    return pares


if __name__ == "__main__":
    tok = token()
    yt = canal()
    print("canal: %d longos, %d lives" % (sum(v["aba"] == "videos" for v in yt), sum(v["aba"] == "streams" for v in yt)))
    todos = []
    for nome, pid in (("postado", "14Xx9ziO3WVJ_k6vtS9C_4-kkb5kQ480x"), ("para editar", "1FJG7hfGj2HDK0zdfKj56aZUCtzAs0a_e"),
                      ("lives", "1wmDM4O2LJzAIOUTkzSt-RvwQajFYR7mw")):
        a = arvore(tok, pid)
        com = [x for x in a if (x.get("videoMediaMetadata") or {}).get("durationMillis")]
        print("%s: %d vídeos, %d com duração lida, %.0f GB" % (nome, len(a), len(com), sum(int(x.get("size", 0)) for x in a) / 1e9))
        todos += com
    p = casar(yt, todos)
    for aba in ("videos", "streams"):
        t = [v for v in yt if v["aba"] == aba]
        ok = [v for v in t if v["id"] in p]
        print("%s casados: %d de %d (%.1f h)" % (aba, len(ok), len(t), sum(v["dur"] for v in ok) / 3600))
