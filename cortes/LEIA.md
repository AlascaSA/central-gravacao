# Robô de cortes do Jaylton

Todo dia: dois vídeos longos do Drive (um recente, um dos mais vistos) → melhores cortes em 9:16 → `08. Cortes do robô / Mês | Ano`,
com os textos de Instagram, TikTok e Shorts na descrição do arquivo. Não posta em rede nenhuma.

- `robo.py` fila, Drive e estado · `motor.py` do vídeo ao corte · `ia.py` tudo que passa pela Groq · `montar.py` imagem e som
- Estado e transcrições: pasta `_robo`, dentro da pasta de saída. Apagar um vídeo de `estado.json` faz ele ser refeito.
- O YouTube recusa download na nuvem; a fonte é o arquivo do Drive e o canal só dá título, views e os shorts já publicados.
- O log do Actions é público: imprimir só contagens.
- Teste em arquivo local: `GROQ_BASE=... python cortes/local.py video.mp4 pasta`.
