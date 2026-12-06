"""Quadro do dia no Telegram (01/12/2026, enquanto a VPS não chega).

Na primeira volta do robô depois das 8h (Brasília), junta o que está marcado
pro dia em todas as filas (fila/*.json) e manda uma imagem só pro Mateus:
miniatura de cada post (primeira arte), horário, cliente e tipo, com a
legenda repetindo em texto. Só feed e carrossel: story fica fora (pedido do
Mateus em 01/12), e dia só com story conta como dia sem post. Na segunda
vai também o quadro da semana (segunda a domingo), em lista por dia. Dia
sem post não manda o do dia.

Vai só pra lista "_avisos" do aprovacao.json, o mesmo caminho do avisos.py.
Nada vai pro William nem pro grupo do cliente: o Mateus salva a imagem e
repassa no WhatsApp.

Uma vez por dia: quadro.json guarda só a data da última conferência (sem
nome de ninguém, o repositório é público). A data grava também em dia sem
post, então a decisão é tomada uma vez, na primeira volta depois das 8h.

Roda num passo separado do publicar.yml, depois da publicação e com
continue-on-error: se o quadro falhar, o robô segue publicando normal e a
volta não fica vermelha por causa dele. O Pillow só é instalado no dia em
que tem quadro pra mandar.

No PC (ensaio, não grava nada no quadro.json):
  python quadro.py --dia 2026-11-30              gera as imagens em quadro/ensaio/
  python quadro.py --dia 2026-11-30 --teste      gera e manda pro Telegram com "Teste:" na frente
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
ARQUIVO = RAIZ / "quadro.json"
FONTES = RAIZ / "quadro" / "fontes"
BRASILIA = timezone(timedelta(hours=-3))
A_PARTIR_DAS = 8
PAGES = "https://devmateusalmeida.github.io/social-wdr/"
LEGENDA_MAXIMA = 1000  # o Telegram aceita até 1024 letras na legenda da foto
# story fora do quadro (Mateus, 01/12): hoje todo story acompanha um feed. Se um dia tiver cliente só de
# story, trocar pra True e ele volta no quadro do dia e da semana
MOSTRAR_STORY = False

# Nome que aparece no quadro. Cliente sem linha aqui aparece pelo nome da fila
NOMES = {
    "evandro-hs": "Evandro HS",
    "teste-aloe": "Aloe (teste)",
    "teste-livro": "Livro (teste)",
    "leandro-gedoz": "Leandro Gedoz",
}
ORDEM_TIPO = {"feed": 0, "carrossel": 1, "reels": 2, "story": 3}
DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
# post que não sai do jeito que está: marca no quadro pra ninguém repassar como certo
MARCAS = {
    "esperando aprovação": "falta aprovar",
    "ajuste": "em ajuste",
    "passou do horário": "não aprovado",
    "erro": "deu erro",
    "atrasado": "atrasado",
}
FORA = {"cancelado", "removido"}

# cores da página do mês (aprovacao-site/modelo.html)
FUNDO = (11, 10, 10)
ALTO = (26, 25, 24)
LINHA = (42, 40, 39)
TEXTO = (228, 226, 221)
CINZA = (142, 139, 135)
ACENTO = (255, 59, 48)


# ---------- dados ----------

def nome(cliente):
    return NOMES.get(cliente, cliente.replace("-", " ").title())


def hora(quando):
    return f"{quando:%H}h" + (f"{quando:%M}" if quando.minute else "")


def posts(de, ate, filas=None):
    """Itens com data entre de e ate (inclusive), em ordem de horário"""
    lista = []
    for arq in sorted((RAIZ / "fila").glob("*.json")):
        if filas and arq.stem not in filas:
            continue
        if not filas and arq.stem.startswith("teste-"):  # só cliente de verdade no quadro (Mateus, 01/12)
            continue
        try:
            itens = json.loads(arq.read_text(encoding="utf-8"))["itens"]
        except Exception as e:  # fila quebrada já vira aviso no publicar.py; aqui só pula
            print(f"Quadro: pulei a fila {arq.stem} ({type(e).__name__}: {e})")
            continue
        for item in itens:
            try:
                quando = datetime.fromisoformat(item["quando"]).astimezone(BRASILIA)
            except Exception:
                continue
            if not (de <= quando.date() <= ate) or item.get("situacao") in FORA:
                continue
            if item.get("tipo") == "story" and not MOSTRAR_STORY:
                continue
            imagens = item.get("imagens") or [item.get("imagem")]
            lista.append({"cliente": arq.stem, "nome": nome(arq.stem), "quando": quando,
                          "tipo": item.get("tipo", "feed"), "arte": imagens[0], "slides": len(imagens),
                          "marca": MARCAS.get(item.get("situacao"))})
    lista.sort(key=lambda p: (p["quando"], p["nome"], ORDEM_TIPO.get(p["tipo"], 9)))
    return lista


def linha(p):
    return f"{hora(p['quando'])} {p['nome']}, {p['tipo']}" + (f" ({p['marca']})" if p["marca"] else "")


def legenda_dia(dia, lista, teste=False):
    cabeca = f"{'Teste: ' if teste else ''}Hoje, {dia:%d/%m}:"
    texto = f"{cabeca} {linha(lista[0])}" if len(lista) == 1 else cabeca + "\n" + "\n".join(map(linha, lista))
    return cortar(texto)


def legenda_semana(segunda, lista, teste=False):
    partes = [f"{'Teste: ' if teste else ''}Semana {segunda:%d/%m} a {segunda + timedelta(days=6):%d/%m}:"]
    for n in range(7):
        d = segunda + timedelta(days=n)
        do_dia = [p for p in lista if p["quando"].date() == d]
        if do_dia:
            partes.append(f"{DIAS[n]} {d:%d/%m}: " + "; ".join(map(linha, do_dia)))
    return cortar("\n".join(partes))


def cortar(texto):
    return texto if len(texto) <= LEGENDA_MAXIMA else texto[:LEGENDA_MAXIMA - 30] + "\n(... o resto está na imagem)"


# ---------- imagem ----------

def pillow():
    try:
        import PIL  # noqa: F401
    except ImportError:
        print("Quadro: instalando o Pillow")
        base = [sys.executable, "-m", "pip", "install", "--quiet", "pillow"]
        if subprocess.run(base + ["--break-system-packages"]).returncode != 0:
            subprocess.run(base, check=True)
        # pip pode instalar numa pasta que não existia quando o Python abriu (a do usuário), e aí o import
        # não acha (02/12: quadro quebrou assim no 1º dia com post). Põe a pasta no caminho e limpa o cache
        import importlib
        import site
        for pasta in [site.getusersitepackages(), *site.getsitepackages()]:
            if pasta not in sys.path:
                site.addsitedir(pasta)
        importlib.invalidate_caches()
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    return Image, ImageDraw, ImageFont, ImageOps


class Pincel:
    def __init__(self):
        self.Image, self.ImageDraw, self.ImageFont, self.ImageOps = pillow()
        self._fontes = {}

    def fonte(self, tipo, tamanho, peso=500):
        chave = (tipo, tamanho, peso)
        if chave not in self._fontes:
            if tipo == "titulo":
                f = self.ImageFont.truetype(str(FONTES / "SpaceGrotesk.ttf"), tamanho)
                try:
                    f.set_variation_by_axes([peso])
                except Exception:
                    pass
            else:
                arq = "SpaceMono-Bold.ttf" if peso >= 600 else "SpaceMono-Regular.ttf"
                f = self.ImageFont.truetype(str(FONTES / arq), tamanho)
            self._fontes[chave] = f
        return self._fontes[chave]

    def arte(self, url, largura, altura):
        """Primeira arte do post, cortada no tamanho. Lê do repositório (mesmo
        arquivo do Pages); sem o arquivo, baixa; sem nada, um quadro vazio"""
        img = None
        local = RAIZ / url[len(PAGES):] if url and url.startswith(PAGES) else None
        try:
            if local and local.exists():
                img = self.Image.open(local)
            elif url:
                with urllib.request.urlopen(url, timeout=20) as r:
                    from io import BytesIO
                    img = self.Image.open(BytesIO(r.read()))
        except Exception as e:
            print(f"Quadro: sem a arte {url} ({type(e).__name__})")
        if img is None:
            vazio = self.Image.new("RGB", (largura, altura), ALTO)
            d = self.ImageDraw.Draw(vazio)
            d.text((largura / 2, altura / 2), "sem arte", font=self.fonte("mono", 18), fill=CINZA, anchor="mm")
            return vazio
        return self.ImageOps.fit(img.convert("RGB"), (largura, altura), self.Image.LANCZOS)


PROPORCAO = {"story": 16 / 9, "feed": 5 / 4, "carrossel": 5 / 4, "reels": 16 / 9}  # altura / largura (no reels, a capa)
LARGURA = 1080
MARGEM = 64


def colar_miniatura(p, tela, desenho, pincel, x, y, altura):
    largura = round(altura / PROPORCAO.get(p["tipo"], 5 / 4))
    mini = pincel.arte(p["arte"], largura, altura)
    mascara = pincel.Image.new("L", (largura, altura), 0)
    pincel.ImageDraw.Draw(mascara).rounded_rectangle((0, 0, largura - 1, altura - 1), radius=14, fill=255)
    tela.paste(mini, (x, y), mascara)  # sem selo de slides em cima: tapava o título da arte (o texto já diz)
    return largura


def quadro_dia(dia, lista, pincel):
    """Uma linha por post: miniatura à esquerda, horário, cliente e tipo à direita"""
    alto = 300 if len(lista) <= 5 else 230
    espaco = 28
    topo = 230
    altura = topo + len(lista) * (alto + espaco) + MARGEM - espaco + 20
    tela = pincel.Image.new("RGB", (LARGURA, altura), FUNDO)
    d = pincel.ImageDraw.Draw(tela)

    d.text((MARGEM, 70), f"{DIAS[dia.weekday()]}, {dia:%d/%m}", font=pincel.fonte("titulo", 64, 600), fill=TEXTO)
    clientes = len({p["cliente"] for p in lista})
    resumo = (f"{len(lista)} post{'s' if len(lista) > 1 else ''}, "
              f"{clientes} cliente{'s' if clientes > 1 else ''}")
    d.text((MARGEM, 158), resumo, font=pincel.fonte("mono", 26), fill=CINZA)

    y = topo
    for p in lista:
        d.line((MARGEM, y - espaco / 2, LARGURA - MARGEM, y - espaco / 2), fill=LINHA, width=2)
        largura = colar_miniatura(p, tela, d, pincel, MARGEM, y, alto)
        # coluna de texto alinhada pelo story mais largo possível, pra todos os horários ficarem na mesma reta
        x = MARGEM + round(alto / PROPORCAO["feed"]) + 44
        meio = y + alto / 2
        d.text((x, meio - 58), hora(p["quando"]), font=pincel.fonte("mono", 64, 700), fill=ACENTO, anchor="ls")
        d.text((x, meio + 8), p["nome"], font=pincel.fonte("titulo", 44, 600), fill=TEXTO, anchor="ls")
        tipo = p["tipo"] + (f", {p['slides']} slides" if p["slides"] > 1 else "")
        d.text((x, meio + 56), tipo, font=pincel.fonte("mono", 28), fill=CINZA, anchor="ls")
        if p["marca"]:
            f = pincel.fonte("mono", 24, 700)
            w = d.textlength(p["marca"], font=f)
            d.rounded_rectangle((x, meio + 76, x + w + 24, meio + 116), radius=8, outline=ACENTO, width=2)
            d.text((x + 12, meio + 96), p["marca"], font=f, fill=ACENTO, anchor="lm")
        y += alto + espaco
    return tela


def quadro_semana(segunda, lista, pincel):
    """Um bloco por dia: nome do dia e, embaixo, cada post numa linha curta com miniatura"""
    alto = 120
    linha_alto = alto + 18
    topo = 230
    dias = [(segunda + timedelta(days=n), [p for p in lista if p["quando"].date() == segunda + timedelta(days=n)])
            for n in range(7)]
    vazio = 84  # dia sem post: só uma linha, com o "nada marcado" ao lado do nome
    altura = topo + sum(70 + len(l) * linha_alto + 24 if l else vazio for _, l in dias) + MARGEM
    tela = pincel.Image.new("RGB", (LARGURA, altura), FUNDO)
    d = pincel.ImageDraw.Draw(tela)

    d.text((MARGEM, 70), "Semana", font=pincel.fonte("titulo", 64, 600), fill=TEXTO)
    d.text((MARGEM, 158), f"{segunda:%d/%m} a {segunda + timedelta(days=6):%d/%m}, {len(lista)} posts",
           font=pincel.fonte("mono", 26), fill=CINZA)

    y = topo
    for dia, do_dia in dias:
        d.line((MARGEM, y, LARGURA - MARGEM, y), fill=LINHA, width=2)
        d.text((MARGEM, y + 50), f"{DIAS[dia.weekday()]} {dia:%d/%m}", font=pincel.fonte("titulo", 38, 600),
               fill=TEXTO if do_dia else CINZA, anchor="ls")
        if not do_dia:
            d.text((LARGURA - MARGEM, y + 50), "nada marcado", font=pincel.fonte("mono", 24), fill=CINZA, anchor="rs")
            y += vazio
            continue
        y += 70
        for p in do_dia:
            colar_miniatura(p, tela, d, pincel, MARGEM, y, alto)
            x = MARGEM + round(alto / PROPORCAO["feed"]) + 32
            meio = y + alto / 2
            d.text((x, meio + 12), hora(p["quando"]), font=pincel.fonte("mono", 36, 700), fill=ACENTO, anchor="ls")
            x2 = x + 150
            d.text((x2, meio - 2), p["nome"], font=pincel.fonte("titulo", 34, 600), fill=TEXTO, anchor="ls")
            tipo = p["tipo"] + (f", {p['slides']} slides" if p["slides"] > 1 else "")
            if p["marca"]:
                tipo += f"  ·  {p['marca']}"
            d.text((x2, meio + 38), tipo, font=pincel.fonte("mono", 24), fill=ACENTO if p["marca"] else CINZA,
                   anchor="ls")
            y += linha_alto
        y += 24
    return tela


# ---------- envio ----------

def mandar(imagem, legenda):
    """Manda pra cada pessoa da lista "_avisos". Devolve quantas receberam"""
    import aprovacao
    lista = json.loads((RAIZ / "aprovacao.json").read_text(encoding="utf-8")).get("_avisos", [])
    certos = 0
    for numero in lista:
        try:
            aprovacao.pedir("sendPhoto", {"foto": imagem}, chat_id=numero, photo="attach://foto", caption=legenda)
            certos += 1
        except aprovacao.ErroTelegram as e:
            # sem o número no registro: o registro é público
            print(f"Quadro: o Telegram recusou mandar pra uma pessoa da lista ({e})")
    return certos


def gerar(dia, pasta, filas=None, teste=False):
    """Monta as imagens do dia (e da semana, se for segunda). Devolve [(arquivo, legenda)]"""
    do_dia = posts(dia, dia, filas)
    segunda = dia - timedelta(days=dia.weekday())
    da_semana = posts(segunda, segunda + timedelta(days=6), filas) if dia.weekday() == 0 else []
    if not do_dia and not da_semana:
        return []
    pincel = Pincel()
    pasta.mkdir(parents=True, exist_ok=True)
    saida = []
    if do_dia:
        arq = pasta / f"quadro-dia-{dia:%Y-%m-%d}.jpg"
        quadro_dia(dia, do_dia, pincel).save(arq, quality=92)
        saida.append((arq, legenda_dia(dia, do_dia, teste)))
    if da_semana:
        arq = pasta / f"quadro-semana-{segunda:%Y-%m-%d}.jpg"
        quadro_semana(segunda, da_semana, pincel).save(arq, quality=92)
        saida.append((arq, legenda_semana(segunda, da_semana, teste)))
    return saida


def avisar_falha(registro, hoje, erro, salvar_json):
    """Quadro quebrou montando a imagem (02/12: passou a manhã quebrando sem ninguém saber). Manda um texto
    curto pra lista _avisos, uma vez por dia (data em "falha_avisada"), e segue tentando a cada volta"""
    if registro.get("falha_avisada") == hoje:
        return
    import aprovacao
    texto = (f"Quadro de hoje ({hoje[8:10]}/{hoje[5:7]}) falhou e não saiu: {type(erro).__name__}. "
             "O robô segue publicando normal e tenta de novo a cada volta. Olhar o passo do quadro no registro.")
    lista = json.loads((RAIZ / "aprovacao.json").read_text(encoding="utf-8")).get("_avisos", [])
    certos = 0
    for numero in lista:
        try:
            aprovacao.pedir("sendMessage", chat_id=numero, text=texto)
            certos += 1
        except aprovacao.ErroTelegram as e:
            print(f"Quadro: não consegui avisar a falha pra uma pessoa da lista ({e})")
    if certos:
        salvar_json(ARQUIVO, lambda d: d.update({"falha_avisada": hoje}), f"quadro: {hoje} falhou, aviso mandado")


def no_github():
    """Volta do robô: decide, manda e grava a data. Erro aqui nunca para a publicação"""
    sys.path.insert(0, str(RAIZ))
    from publicar import git, salvar_json
    agora = datetime.now(BRASILIA)
    hoje = agora.date().isoformat()
    git("fetch", "-q", "origin", "main")
    git("reset", "-q", "--hard", "origin/main")
    registro = json.loads(ARQUIVO.read_text(encoding="utf-8")) if ARQUIVO.exists() else {}
    if agora.hour < A_PARTIR_DAS or registro.get("ultimo") == hoje:
        return
    git("config", "user.name", "publicador")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    import tempfile
    try:
        envios = gerar(agora.date(), Path(tempfile.mkdtemp()))
    except Exception as e:
        avisar_falha(registro, hoje, e, salvar_json)
        raise
    certos = 0
    for arq, legenda in envios:
        certos += mandar(arq, legenda)
    if envios and not certos:
        sys.exit("Quadro: ninguém recebeu, tento de novo na próxima volta")  # a data não grava
    salvar_json(ARQUIVO, lambda d: d.update({"ultimo": hoje}),
                f"quadro: {hoje} " + (f"mandado ({len(envios)} imagem(ns))" if envios else "sem post"))
    print(f"Quadro: {len(envios)} imagem(ns) mandada(s)" if envios else "Quadro: dia sem post, nada mandado")


def no_pc(args):
    dia = date.fromisoformat(args.dia) if args.dia else datetime.now(BRASILIA).date()
    envios = gerar(dia, RAIZ / "quadro" / "ensaio", args.filas, args.teste)
    if not envios:
        print("Nada marcado pra esse dia (nem na semana, se for segunda)")
        return
    for arq, legenda in envios:
        print(f"\n{arq}\n{legenda}")
    if args.teste:
        segredos = RAIZ.parent / "segredos" / "telegram.env"
        for l in segredos.read_text(encoding="utf-8").splitlines():
            k, _, v = l.partition("=")
            if k.strip() == "TELEGRAM_TOKEN" and v.strip():
                os.environ["TELEGRAM_TOKEN"] = v.strip()
        sys.path.insert(0, str(RAIZ))
        certos = sum(mandar(arq, legenda) for arq, legenda in envios)
        print(f"\nTeste: {certos} envio(s) aceito(s) pelo Telegram")


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") == "true":
        no_github()
    else:
        p = argparse.ArgumentParser()
        p.add_argument("--dia", help="AAAA-MM-DD (padrão: hoje)")
        p.add_argument("--filas", nargs="*", help="só essas filas (padrão: todas)")
        p.add_argument("--teste", action="store_true", help="manda pro Telegram com 'Teste:' na frente")
        no_pc(p.parse_args())
