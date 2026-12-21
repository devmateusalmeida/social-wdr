# social-wdr

Publicador automático do social media da WDR (fase de teste, conta
@intemocionalmasculina).

- `imagens/`: artes aprovadas, num endereço público (GitHub Pages) pra Meta
  baixar na hora de postar
- `fila/`: posts aprovados de cada cliente, com data, hora e situação
  (aguardando, publicando, publicado, erro)

O token de cada Instagram fica guardado como segredo do GitHub, nunca nos
arquivos daqui. Ficha, voz e material do cliente ficam fora deste repositório.

## Tipos que o robô posta

Feed, story, carrossel e, desde 06/12/2026, Reels. Pelos dois caminhos do
`publicar.py` (link, com `IG_TOKEN_<CLIENTE>`, e BM, com `FB_TOKEN_<CLIENTE>`),
com as mesmas chamadas.

**Reels** (item `"tipo": "reels"`): `video` é o MP4 em `imagens/<cliente>/` e
`imagem` é a capa que o cliente aprovou, que vai como `cover_url`, mais a
`legenda`. O robô cria a caixa (`media_type=REELS`), grava o número e a hora
(`caixa`, `caixa_em`) e confere o `status_code` uma vez por minuto até 5 min
contados da criação; só com `FINISHED` chama o `media_publish`.

- Volta do GitHub que cai no meio: a seguinte continua a mesma caixa, contando
  os 5 min de quando ela foi criada. Caiu depois de soltar: a seguinte vê
  `PUBLISHED` e só marca publicado (a mesma trava contra post duplicado de
  sempre).
- Passou dos 5 min processando, ou a Meta devolveu `ERROR` ou `EXPIRED`: gasta
  uma tentativa e larga a caixa, que nunca foi solta; a volta seguinte pede
  outra. Na 6ª tentativa vira `erro` e avisa no Telegram.
- Formato que a Meta recusa (subcódigo 2207026 ou 2207023 no campo `status`):
  vira `erro` na hora, com aviso, porque pedir de novo não resolve.
- A espera de vídeo para quando a volta passa de 6 min (o job tem 10 com o
  quadro do dia) e segue na volta seguinte, sem gastar tentativa.
- Vídeo ou capa com 404 no Pages: espera o build sem gastar tentativa, como a
  arte do feed.
- Fica de fora por enquanto, anotado: `share_to_feed` (vai o padrão da Meta) e
  Reel de teste (`trial_params`).

No PC, o `mes.py fila` aceita Reels quando o lote tem `reels-MM-DD.mp4` e
`reels-MM-DD-capa.jpg` (saída do `sistema/reels.py` com esse nome), confere o
MP4 com o que a Meta aceita (`fila.conferir_video`) e só deixa entrar se a capa
for a imagem que a página do mês mostrou ao cliente. Testes:
`sistema/teste_reels_publicador.py` e `sistema/teste_reels_fila.py`.

**Carrossel com slide de vídeo** (09/12/2026, ensaio no aloe em 09/12, 21h17, conferido): o item de
carrossel ganha `videos: {"2": url}` (o MP4 em `imagens/<cliente>/`, ao lado
dos jpg). A caixa desse slide vai com `media_type=VIDEO`, `video_url` e
`is_carousel_item=true`, sem legenda; os outros slides como sempre. A hora dos
slides fica em `slides_em`, junto com `caixas_dos_slides`, e o robô confere o
status de todos uma vez por minuto até 5 min contados dali (vale entre voltas,
como o Reels). Passou, `ERROR` ou `EXPIRED`: gasta uma tentativa e larga os
slides; 2207026 e 2207023 viram `erro` direto. A conferência do Pages inclui o
MP4. `thumb_offset` fica atrás do `THUMB_OFFSET` (desligado, `None`) até o
ensaio confirmar. Carrossel sem `videos` anda como antes. No PC: `mes.py fila`
(MP4 conferido com os limites do slide, jpg do slide igual à página e quadro do
MP4 igual ao jpg); detalhes em `formatos/carrossel-video/LEIAME.md`.
