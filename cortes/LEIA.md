# Robô de cortes do Jaylton

A nuvem faz o braçal; o Claude, na conversa, escolhe, apara e escreve. Nenhum modelo de texto da Groq decide nada (ordem do Gustavo, 17/12/2026).

1. `robo.py ouvir` (todo dia, 4h20): vídeos longos do Drive, o mais novo e o mais visto se revezando → Whisper → `_robo/falas/<id>.txt`.
2. Claude lê as falas e grava um plano JSON em `08. Cortes do robô/_robo/planos`.
3. `robo.py montar`: corta, enquadra em 9:16, legenda, sobe em `08. Cortes do robô/Mês | Ano` com os textos de cada rede na descrição. Não posta nada.

Plano: `{"lixeira":[ids], "videos":[{"id","titulo","yt","cortes":[{"manter":[12, [13,"de estas","até estas"], 14], "titulo", "placa":["cima","baixo"],
"estilo":"barras|moldura|limpo", "trocas":[["ouvido","certo"]], "instagram","tiktok","hashtags":[],"conferir":""}]}]}`

- A conta do robô cria e edita no Drive, mas não apaga: `lixeira` só renomeia para "APAGAR - ..." (quem apaga é gente), e corte com `"refazer":true` é regravado por cima.
- `abrir-provas.sh RUN pasta` abre as falas e os quadros de uma rodada (vêm trancados: o repositório e o log são públicos; imprimir só contagens).
- O YouTube recusa download na nuvem: a fonte é o arquivo do Drive; o canal só dá título, views e os shorts já publicados.
- No ramo `robo-cortes`, mudar `cortes/disparo` ("ouvir QUANTOS HORA" ou "montar HORA", com a hora só para o arquivo mudar) dispara a fase.
