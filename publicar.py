"""Publicador: roda no GitHub Actions a cada 5 minutos (passo 6).

Abre cada fila/<cliente>.json e publica no Instagram o que já passou do
horário. Antes, lê os cliques de aprovação no Telegram e cuida do prazo de
cada horário: lembretes, aviso 2 h antes e "passou do horário" (aprovacao.py).
Cada item anda assim, salvando no GitHub a cada passo:

  esperando aprovação -> aguardando (clique em Aprovar no grupo do cliente)
  aguardando -> publicando        (salvo antes de falar com a Meta)
             -> caixa preparada   (número da Meta salvo antes de soltar)
             -> publicado         (número do post salvo)

Se uma volta cai no meio, o item fica em "publicando" e a próxima pergunta
à Meta se a caixa já saiu (PUBLISHED). Por isso nunca posta duas vezes.

Carrossel (item 8.4, tipo "carrossel", lista "imagens" na ordem) tem um
passo a mais antes da caixa: uma caixa por slide (is_carousel_item), com os
números salvos na fila ("slides preparados"). Com todos prontos, a caixa do
álbum (media_type CAROUSEL, children e a legenda) é a "caixa" de sempre:
salva antes de soltar, e a trava contra post duplicado é a mesma. Slide sozinho
nunca vai pro ar. Slide que deu erro ou venceu (24 h) é refeito do zero.
Reels (06/12/2026, tipo "reels"): "video" é o MP4 no Pages e "imagem" a capa
que o cliente aprovou (vai como cover_url), com a legenda. Uma caixa só, como
o feed, mas o vídeo demora: a hora da caixa fica salva ("caixa_em") junto com
o número, e o robô confere o status_code uma vez por minuto até 5 min contados
dali, mesmo que a volta caia e a seguinte continue. FINISHED solta; passou dos
5 min, ERROR ou EXPIRED gastam uma tentativa e a caixa é largada (nunca foi
solta, então não tem como sair duas vezes) pra próxima volta pedir outra.
Formato que a Meta recusa (2207026) vira "erro" direto, porque pedir de novo
não resolve. A espera de vídeo para aos 6 min de volta (o job tem 10 com o
quadro) e segue na seguinte. share_to_feed e Reel de teste (trial_params)
não vão no pedido: anotados no formatos/reels-texto-sobre-video.md.
Carrossel com slide de vídeo (09/12/2026, "videos": {"2": url} no item): a
caixa daquele slide vai com media_type VIDEO e video_url, sem legenda. A hora
dos slides fica salva ("slides_em") junto com caixas_dos_slides e a espera é a
do Reels (uma vez por minuto, até 5 min contados dali, valendo entre voltas);
passou, ERROR ou EXPIRED largam os slides e a próxima volta pede outros; 2207026
e 2207023 viram "erro" direto. Carrossel sem "videos" anda como antes.
Antes de pedir a caixa, confere se a arte está no Pages: com 404 (build
atrasado ou falho) espera a volta seguinte sem gastar tentativa e avisa se
continuar. Um cliente com problema (fila quebrada, horário sem fuso) avisa e
fica sem publicar naquela volta; os outros seguem.
Falha passageira tenta de novo na volta seguinte; na 6ª vira "erro". Mais
de 2 h atrasado vira "atrasado" e não sai sem alguém decidir. Erro, atraso
e qualquer outro problema viram aviso no Telegram (avisos.py), na conversa
privada de quem cuida do robô, sem repetir a cada volta. Quando sai aviso a
execução falha, e o GitHub manda e-mail também.

Token de cada cliente: segredo IG_TOKEN_<CLIENTE> no GitHub
(teste-livro -> IG_TOKEN_TESTE_LIVRO), passado pelo nome no publicar.yml.

Dois caminhos pra postar (30/11/2026), com as mesmas chamadas e a mesma trava:
  link (IG_TOKEN_<CLIENTE>): graph.instagram.com/me, token do Instagram que
       vale 60 dias e o robô renova (abaixo).
  BM   (FB_TOKEN_<CLIENTE>): graph.facebook.com/<id do Instagram>, token da
       Página pelo login do Facebook do Mateus na BM do cliente
       (ligar-instagram/token_facebook.py). Não vence e não renova; o acesso
       aos dados vence (data nos vencimentos do tokens.json). O id do
       Instagram o robô pergunta à Meta a cada volta (me com token de Página
       é a própria Página), pra não ficar no repositório público.
Com os dois segredos, vai pela BM (ensaio no aloe sem apagar o token do link).

Renovação: o token do Instagram vale 60 dias. O tokens.json guarda só a
data da última renovação de cada cliente (nenhum token). Passou de 30 dias,
o robô pede um token novo à Meta e grava por cima do segredo, usando a
chave GH_SEGREDOS (só mexe nos segredos deste repositório). Falhou, tenta
de novo no dia seguinte e avisa. Cliente novo entra no tokens.json sozinho,
com a data do dia.

Vencimentos: o tokens.json lista as chaves que vencem (GH_SEGREDOS, a do
cron-job.org, a GH_DESPERTADOR do Cloudflare, a versão da API do GitHub),
com a data e o que fazer. O robô avisa 30, 7 e 1 dia antes, e a cada 12 h
depois de vencida, até alguém mudar a data.

Robô parado: o cron-job.org acorda o robô a cada 5 min. Se a volta anterior
foi há mais de 30 min, o despertador falhou e esta volta veio do agendamento
do GitHub (que roda quando dá); o robô avisa. A volta anterior é a de número
menor, e a conta usa o relógio desta volta: em 01/11/2026, no fim do horário
de verão dos EUA, o GitHub informou por 1 h o horário das voltas com 1 h a
mais e o robô avisou um buraco que não existiu. Se já existe volta mais nova
que esta, não avisa: esta só ficou presa na fila do GitHub (16/11/2026, 33 min).
"""
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import aprovacao
from aprovacao import ATRASO_MAXIMO, aviso

try:
    import avisos as central
except Exception as e:  # erro nos avisos nunca pode parar a publicação
    central = None
    print(f"Avisos: não carreguei o avisos.py ({type(e).__name__}: {e}), fica só o e-mail do GitHub")

RAIZ = Path(__file__).resolve().parent
API = "https://graph.instagram.com"
API_FB = "https://graph.facebook.com/v27.0"
BRASILIA = timezone(timedelta(hours=-3))
TENTATIVAS = 6  # com volta a cada 5 min, uns 30 min de insistência (eram 3 voltas de 15 min, uns 45 min)
TOKENS = RAIZ / "tokens.json"
RENOVAR_COM = timedelta(days=30)
PARADO = timedelta(minutes=30)
# Reels: a Meta pede conferir o status_code uma vez por minuto por até 5 min antes do media_publish
VIDEO_ESPERA = timedelta(minutes=5)
VIDEO_INTERVALO = 60
VOLTA_MAXIMA = timedelta(minutes=6)  # o job tem 10 min junto com o quadro: espera de vídeo para aqui
# subcódigo que vem no campo status da caixa com ERROR: formato de vídeo (2207026) e tipo de mídia desconhecido
# (2207023) não se resolvem pedindo de novo (tabela de erros da Meta, lida em 06/12/2026)
VIDEO_RECUSADO = ("2207026", "2207023")
# slide de vídeo no carrossel (09/12/2026): thumb_offset existe "pra vídeos" na documentação, sem exemplo em carrossel.
# Fica desligado (None) até o ensaio confirmar; ligado, vai em milissegundos na caixa do slide de vídeo
THUMB_OFFSET = None
INICIO_VOLTA = None  # o main marca; sem ele (testes chamando o processar direto) não tem limite de volta


def agora_br():
    return datetime.now(BRASILIA)


class ErroMeta(Exception):
    pass


class ErroVideo(ErroMeta):
    """A caixa do vídeo não serve mais (recusada, vencida ou passou dos 5 min): a próxima volta pede outra.
    definitivo: a Meta recusou o arquivo em si, então nem adianta tentar de novo"""
    def __init__(self, texto, definitivo=False):
        super().__init__(texto)
        self.definitivo = definitivo


def pedir(url, dados=None, **params):
    """GET na API (POST quando vem dados). Erro vira ErroMeta, sem o token"""
    if params:
        url += "?" + urllib.parse.urlencode(params)
    corpo = urllib.parse.urlencode(dados).encode() if dados else None
    try:
        with urllib.request.urlopen(url, data=corpo, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            erro = json.load(e).get("error", {})
        except ValueError:
            erro = {}
        raise ErroMeta(f"{e.code}: {erro.get('message', e.reason)}") from None
    except urllib.error.URLError as e:
        raise ErroMeta(f"sem conexão com a Meta: {e.reason}") from None
    except (OSError, http.client.HTTPException, ValueError) as e:
        # demora de mais de 60 s, conexão caída no meio ou resposta que não é JSON: o urllib deixa passar
        # cru e, antes, isso derrubava a volta inteira sem contar tentativa nem avisar no Telegram
        raise ErroMeta(f"a Meta não respondeu direito ({type(e).__name__})") from None


def arte_sumiu(url):
    """True só quando o Pages responde 404 pra arte (o build com ela ainda não saiu ou falhou). Qualquer
    outra resposta, ou falha de conexão, segue como antes e quem decide é a Meta"""
    try:
        urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "publicador-wdr"}),
                               timeout=20).close()
    except urllib.error.HTTPError as e:
        return e.code == 404
    except Exception:
        pass
    return False


def git(*args):
    return subprocess.run(["git", *args], cwd=RAIZ, capture_output=True, text=True)


def salvar(cliente, id_item, mudancas, mensagem, esperado=None):
    """Grava a mudança de um item no GitHub. Pega a fila mais nova antes de
    cada tentativa, pra não apagar o que chegou do PC nesse meio tempo.
    Com esperado, só grava se o item ainda estiver nessa situação."""
    arq = RAIZ / "fila" / f"{cliente}.json"
    for _ in range(3):
        git("fetch", "-q", "origin", "main")
        git("reset", "-q", "--hard", "origin/main")
        fila = json.loads(arq.read_text(encoding="utf-8"))
        item = next((i for i in fila["itens"] if i["id"] == id_item), None)
        if not item or (esperado and item["situacao"] != esperado):
            return False
        item.update(mudancas)
        arq.write_text(json.dumps(fila, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        git("commit", "-q", "-am", f"{cliente} {id_item}: {mensagem}")
        if git("push", "-q", "origin", "HEAD:main").returncode == 0:
            return True
        time.sleep(5)
    return False


def segredo(cliente, prefixo="IG_TOKEN_"):
    return prefixo + cliente.upper().replace("-", "_")


def abrir_conta(cliente):
    """Por onde o cliente posta: {"api", "dono", "token", "caminho"}, ou None sem segredo.
    No link fica graph.instagram.com + me, as mesmas URLs de antes do caminho da BM"""
    token_fb = os.environ.get(segredo(cliente, "FB_TOKEN_"))
    if token_fb:
        r = pedir(f"{API_FB}/me", fields="instagram_business_account", access_token=token_fb)
        ig = (r.get("instagram_business_account") or {}).get("id")
        if not ig:
            raise ErroMeta("a Página não tem mais Instagram ligado (ou o token perdeu o acesso a ele)")
        return {"api": API_FB, "dono": ig, "token": token_fb, "caminho": "BM"}
    token = os.environ.get(segredo(cliente))
    if token:
        return {"api": API, "dono": "me", "token": token, "caminho": "link"}
    return None


def salvar_json(arq, mudar, mensagem):
    """Mesma ideia do salvar, pra um arquivo inteiro (tokens.json, avisos.json)"""
    for _ in range(3):
        git("fetch", "-q", "origin", "main")
        git("reset", "-q", "--hard", "origin/main")
        dados = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}
        mudar(dados)
        arq.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        git("add", arq.name)
        git("commit", "-q", "-m", mensagem)
        if git("push", "-q", "origin", "HEAD:main").returncode == 0:
            return True
        time.sleep(5)
    return False


def salvar_tokens(mudar, mensagem):
    """tokens.json: só datas, nenhum token"""
    return salvar_json(TOKENS, mudar, mensagem)


def renovar(cliente, token):
    """Pede token novo à Meta e grava no segredo do cliente. O antigo segue
    valendo até vencer, então uma falha aqui não derruba a publicação"""
    chave = os.environ.get("GH_SEGREDOS")
    if not chave:
        raise ErroMeta("falta o segredo GH_SEGREDOS no GitHub")
    novo = pedir(f"{API}/refresh_access_token", grant_type="ig_refresh_token", access_token=token)["access_token"]
    print(f"::add-mask::{novo}")  # o GitHub esconde esse valor em todo o registro
    r = subprocess.run(["gh", "secret", "set", segredo(cliente), "--repo", os.environ["GITHUB_REPOSITORY"]],
                       input=novo, text=True, capture_output=True, env={**os.environ, "GH_TOKEN": chave})
    if r.returncode != 0:
        raise ErroMeta(f"o GitHub não aceitou gravar {segredo(cliente)}: {r.stderr.strip()[:200]}")


def cuidar_dos_tokens(tokens, agora):
    """Renova o que passou de 30 dias. Devolve avisos pra quem cuida"""
    dados = json.loads(TOKENS.read_text(encoding="utf-8")) if TOKENS.exists() else {}
    hoje = agora.date().isoformat()
    forcar = os.environ.get("RENOVAR_AGORA") == "true"
    avisos = []

    for cliente, token in tokens.items():
        info = dados.get("clientes", {}).get(cliente)
        if not info:
            salvar_tokens(lambda d: d.setdefault("clientes", {}).update({cliente: {"renovado_em": hoje}}),
                          f"{cliente}: token novo, 60 dias contando de hoje")
            print(f"{cliente}: token novo anotado com a data de hoje")
            continue
        idade = (agora.date() - date.fromisoformat(info["renovado_em"])).days
        if not forcar and (idade < RENOVAR_COM.days or info.get("tentou_em") == hoje):
            print(f"{cliente}: token com {idade} dias, renova com {RENOVAR_COM.days}")
            continue
        try:
            renovar(cliente, token)
        except ErroMeta as e:
            salvar_tokens(lambda d: d["clientes"][cliente].update(tentou_em=hoje), f"{cliente}: renovação do token falhou")
            avisos.append(aviso(f"renovar|{cliente}|{hoje}",
                                f"{cliente}: não consegui renovar o token ({idade} dias de uso, vence com 60). "
                                f"Tento de novo amanhã. Erro: {e}"))
            continue
        salvar_tokens(lambda d: d["clientes"].update({cliente: {"renovado_em": hoje}}), f"{cliente}: token renovado")
        print(f"{cliente}: token renovado, vale mais 60 dias")

    for nome, v in dados.get("vencimentos", {}).items():
        vence = date.fromisoformat(v["vence"])
        dias = (vence - agora.date()).days
        if dias > 30:
            continue
        etapa = "venceu" if dias <= 0 else "1" if dias <= 1 else "7" if dias <= 7 else "30"
        quando = "já venceu" if dias <= 0 else f"falta {dias} dia" if dias == 1 else f"faltam {dias} dias"
        avisos.append(aviso(f"vence|{nome}|{etapa}",
                            f"{nome} vence em {vence:%d/%m/%Y} ({quando}). {v['o_que_fazer']} Depois, mudar a data "
                            f"em vencimentos no tokens.json.", "problema" if etapa == "venceu" else "evento"))
    return avisos


def ler_voltas():
    """Últimas voltas deste robô, pela API do GitHub (chave da própria volta, só leitura)"""
    chave = os.environ.get("GH_LEITURA")
    pedido = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ.get('GITHUB_REPOSITORY')}/actions/workflows/publicar.yml/runs"
        "?per_page=10", headers={"Accept": "application/vnd.github+json", "User-Agent": "publicador-wdr",
                                 **({"Authorization": f"Bearer {chave}"} if chave else {})})
    with urllib.request.urlopen(pedido, timeout=30) as r:
        return json.load(r)["workflow_runs"]


def robo_parado(agora):
    """Avisa se a volta anterior foi há mais de 30 min (despertador do cron-job.org falhou)"""
    try:
        voltas = ler_voltas()
    except Exception as e:
        print(f"Não consegui ver a volta anterior ({type(e).__name__}), sigo sem conferir")
        return []
    atual = int(os.environ.get("GITHUB_RUN_ID") or 0)
    # volta mais nova que esta já existe: o despertador está rodando, esta só ficou presa na fila do GitHub
    # (16/11/2026: a das 09:30 esperou 33 min, as seguintes saíram na hora e ela avisou um buraco que não existiu)
    if atual and any(int(v["id"]) > atual for v in voltas):
        return []
    antes = [v for v in voltas if not atual or int(v["id"]) < atual]
    if not antes:
        return []
    # horário errado do GitHub só deixa a anterior mais perto (ou no futuro): pode perder um aviso, nunca inventar
    esta = agora
    anterior = datetime.fromisoformat(max(antes, key=lambda v: int(v["id"]))["created_at"]
                                      .replace("Z", "+00:00")).astimezone(BRASILIA)
    if esta - anterior <= PARADO:
        return []
    minutos = int((esta - anterior).total_seconds() // 60)
    duracao = f"{minutos} min" if minutos < 120 else f"{minutos / 60:.1f} h".replace(".", ",")
    return [aviso(f"parado|{anterior:%Y-%m-%dT%H:%M}",
                  f"O robô ficou {duracao} sem rodar (de {anterior:%d/%m %H:%M} a {esta:%d/%m %H:%M}). O despertador "
                  f"do cron-job.org deve ter parado: conferir o histórico do trabalho em console.cron-job.org e se a "
                  f"chave despertador-social-wdr ainda vale.")]


def situacao_caixa(caixa, conta):
    return pedir(f"{conta['api']}/{caixa}", fields="status_code", access_token=conta["token"]).get("status_code")


def preparar(item, conta):
    dados = {"image_url": item["imagem"], "access_token": conta["token"]}
    if item["tipo"] == "story":
        dados["media_type"] = "STORIES"
    else:
        dados["caption"] = item["legenda"]
    return pedir(f"{conta['api']}/{conta['dono']}/media", dados=dados)["id"]


def esperar(caixa, conta):
    """True quando a Meta terminou de processar a imagem"""
    return esperar_todas([caixa], conta)


def esperar_todas(caixas, conta):
    """True quando a Meta terminou de processar todas (os slides do carrossel ou uma caixa só)"""
    faltam = list(caixas)
    for _ in range(12):
        for caixa in list(faltam):
            status = situacao_caixa(caixa, conta)
            if status == "FINISHED":
                faltam.remove(caixa)
            elif status in ("ERROR", "EXPIRED"):
                raise ErroMeta(f"a Meta não processou a imagem ({status})")
        if not faltam:
            return True
        time.sleep(5)
    return False


def preparar_slides(item, conta):
    """Uma caixa por slide, na ordem. Sem legenda: a legenda vai no álbum.
    Slide de vídeo (09/12/2026, "videos": {"2": url} no item): a caixa daquele slide vai com media_type VIDEO e
    video_url. A Meta não tem regra própria de vídeo em carrossel (vale a do Reels), recorta pela proporção do
    primeiro item e cover_url é só do Reels; thumb_offset fica atrás do THUMB_OFFSET, desligado até o ensaio"""
    videos = item.get("videos") or {}
    caixas = []
    for n, imagem in enumerate(item["imagens"], 1):
        if str(n) in videos:
            dados = {"media_type": "VIDEO", "video_url": videos[str(n)], "is_carousel_item": "true",
                     "access_token": conta["token"]}
            if THUMB_OFFSET is not None:
                dados["thumb_offset"] = str(THUMB_OFFSET)
        else:
            dados = {"image_url": imagem, "is_carousel_item": "true", "access_token": conta["token"]}
        caixas.append(pedir(f"{conta['api']}/{conta['dono']}/media", dados=dados)["id"])
    return caixas


def esperar_slides_com_video(item, slides, conta):
    """Carrossel com slide de vídeo: confere o status de todos os slides uma vez por minuto até 5 min contados da
    criação deles (slides_em, salvo na fila junto com caixas_dos_slides, então vale entre voltas), como o Reels.
    True com todos FINISHED; False quando a volta passou do limite (segue na próxima). ERROR, EXPIRED ou os 5 min
    viram ErroVideo: o item larga os slides e a próxima volta pede outros"""
    criados = datetime.fromisoformat(item.get("slides_em") or agora_br().isoformat())
    while True:
        faltam = []
        for s in slides:
            r = pedir(f"{conta['api']}/{s}", fields="status_code,status", access_token=conta["token"])
            status = r.get("status_code")
            if status in ("ERROR", "EXPIRED"):
                detalhe = r.get("status") or status
                raise ErroVideo(f"a Meta recusou um slide do carrossel ({detalhe})" if status == "ERROR" else
                                "um slide do carrossel venceu antes de sair (EXPIRED)",
                                definitivo=any(c in str(detalhe) for c in VIDEO_RECUSADO))
            if status != "FINISHED":
                faltam.append(status)
        if not faltam:
            return True
        agora = agora_br()
        if agora - criados >= VIDEO_ESPERA:
            raise ErroVideo(f"a Meta passou de {int(VIDEO_ESPERA.total_seconds() // 60)} min processando o slide de "
                            f"vídeo ({faltam[0] or 'sem status'})")
        if INICIO_VOLTA and agora - INICIO_VOLTA >= VOLTA_MAXIMA:
            return False
        time.sleep(VIDEO_INTERVALO)


def preparar_album(item, slides, conta):
    return pedir(f"{conta['api']}/{conta['dono']}/media",
                 dados={"media_type": "CAROUSEL", "children": ",".join(slides), "caption": item["legenda"],
                        "access_token": conta["token"]})["id"]


def preparar_reels(item, conta):
    """Caixa do Reel. Sem share_to_feed (fica o padrão da Meta) e sem trial_params, de propósito por enquanto"""
    return pedir(f"{conta['api']}/{conta['dono']}/media",
                 dados={"media_type": "REELS", "video_url": item["video"], "cover_url": item["imagem"],
                        "caption": item["legenda"], "access_token": conta["token"]})["id"]


def esperar_video(item, caixa, conta):
    """True com o vídeo processado. Confere uma vez por minuto até 5 min contados da criação da caixa (caixa_em,
    salva na fila, então vale entre voltas). False: a volta já passou do limite, segue na próxima"""
    criada = datetime.fromisoformat(item.get("caixa_em") or agora_br().isoformat())
    while True:
        r = pedir(f"{conta['api']}/{caixa}", fields="status_code,status", access_token=conta["token"])
        status = r.get("status_code")
        if status == "FINISHED":
            return True
        if status in ("ERROR", "EXPIRED"):
            detalhe = r.get("status") or status
            raise ErroVideo(f"a Meta recusou o vídeo ({detalhe})" if status == "ERROR" else
                            "a caixa do vídeo venceu antes de sair (EXPIRED)",
                            definitivo=any(c in str(detalhe) for c in VIDEO_RECUSADO))
        agora = agora_br()
        if agora - criada >= VIDEO_ESPERA:
            raise ErroVideo(f"a Meta passou de {int(VIDEO_ESPERA.total_seconds() // 60)} min processando o vídeo "
                            f"({status or 'sem status'})")
        if INICIO_VOLTA and agora - INICIO_VOLTA >= VOLTA_MAXIMA:
            return False
        time.sleep(VIDEO_INTERVALO)


def processar(cliente, item, conta, agora):
    """Leva um item até publicado. Devolve um aviso quando precisa de alguém"""
    def marcar(mudancas, mensagem, esperado=None):
        ok = salvar(cliente, item["id"], mudancas, mensagem, esperado)
        if ok:
            item.update(mudancas)
        return ok

    nome = f"{cliente} {item['id']}"
    if item["situacao"] == "aguardando" and not marcar({"situacao": "publicando"}, "publicando", "aguardando"):
        return None  # não travou o item, fica pra próxima volta

    try:
        caixa = item.get("caixa")
        if caixa:
            status = situacao_caixa(caixa, conta)
            if status == "PUBLISHED":
                marcar({"situacao": "publicado", "publicado_em": agora.isoformat()}, "já tinha saído")
                print(f"{nome}: já tinha saído na volta anterior")
                return None
            if status in ("ERROR", "EXPIRED"):
                caixa = None
                item["caixas_dos_slides"] = None  # álbum vencido: os slides também, refaz tudo
                if item.get("videos"):
                    # 09/12: com slide de vídeo a espera dos slides novos pode passar da volta; sem gravar, a volta
                    # seguinte via o álbum velho de novo, jogava fora os slides em processamento e não saía disso
                    if not marcar({"caixa": None, "caixas_dos_slides": None, "slides_em": None},
                                  "álbum vencido, refaz os slides"):
                        return None
        if not caixa:
            atraso = agora - datetime.fromisoformat(item["quando"])
            if atraso > ATRASO_MAXIMO:
                marcar({"situacao": "atrasado"}, "atrasado, não publicado")
                return aviso(f"atrasado|{nome}", f"{nome}: {atraso.total_seconds() / 3600:.1f} h atrasado, "
                                                 f"ficou sem publicar pra alguém decidir")
            # no Reels confere a capa e o vídeo, no carrossel os slides e o MP4 do slide de vídeo (09/12); nos outros
            # a mesma lista de antes
            urls = ((item["imagens"] + list((item.get("videos") or {}).values())) if item.get("imagens") else
                    [item.get("imagem")] + ([item["video"]] if item.get("video") else []))
            sumiu = next((u for u in urls if u and arte_sumiu(u)), None)
            if sumiu:
                print(f"{nome}: a arte ainda não está no Pages ({sumiu.rsplit('/', 1)[-1]}), tento na próxima volta")
                return aviso(f"pages|{nome}", f"{nome}: a arte {sumiu.rsplit('/', 1)[-1]} não está no Pages, então a "
                                              f"Meta não teria de onde baixar. Tento a cada volta sem gastar tentativa. "
                                              f"Se continuar: GitHub > Actions > pages build and deployment > Re-run "
                                              f"do mais recente", "passageiro")
            if item["tipo"] == "carrossel":
                com_video = bool(item.get("videos"))   # 09/12: slide de vídeo espera como o Reels
                slides = item.get("caixas_dos_slides")
                if slides and not com_video and any(situacao_caixa(s, conta) in ("ERROR", "EXPIRED") for s in slides):
                    slides = None
                if not slides:
                    slides = preparar_slides(item, conta)
                    # com vídeo guarda a hora dos slides: os 5 min de espera contam dali, mesmo se a volta cair
                    junto = {"slides_em": agora_br().isoformat()} if com_video else {}
                    if not marcar({"caixas_dos_slides": slides, **junto}, "slides preparados"):
                        return None  # sem os números salvos não segue; os slides somem sozinhos em 24 h
                pronto = esperar_slides_com_video(item, slides, conta) if com_video else esperar_todas(slides, conta)
                if not pronto:
                    print(f"{nome}: a Meta ainda está processando os slides, segue na próxima volta")
                    return None
                caixa = preparar_album(item, slides, conta)
            elif item["tipo"] == "reels":
                caixa = preparar_reels(item, conta)
            else:
                caixa = preparar(item, conta)
            # Reels guarda também a hora da caixa: os 5 min de espera contam dali, mesmo se a volta cair
            junto = {"caixa_em": agora_br().isoformat()} if item["tipo"] == "reels" else {}
            if not marcar({"caixa": caixa, **junto}, "caixa preparada"):
                return None  # sem o número salvo não solta; a caixa some sozinha em 24 h
        pronto = esperar_video(item, caixa, conta) if item["tipo"] == "reels" else esperar(caixa, conta)
        if not pronto:
            print(f"{nome}: a Meta ainda está processando, segue na próxima volta")
            return None
        post = pedir(f"{conta['api']}/{conta['dono']}/media_publish",
                     dados={"creation_id": caixa, "access_token": conta["token"]})
        marcar({"situacao": "publicado", "instagram_id": post["id"],
                "publicado_em": datetime.now(BRASILIA).isoformat()}, "publicado")
        print(f"{nome}: publicado")
    except ErroMeta as e:
        tentativas = item.get("tentativas", 0) + 1
        definitivo = getattr(e, "definitivo", False)
        final = tentativas >= TENTATIVAS or definitivo
        mudancas = {"situacao": "erro" if final else "publicando", "tentativas": tentativas, "ultimo_erro": str(e)}
        if isinstance(e, ErroVideo):  # caixa de vídeo que não serve: larga (nunca foi solta) e a próxima pede outra
            if item["tipo"] == "carrossel":   # 09/12: no carrossel larga os slides, que é onde está o vídeo
                mudancas.update(caixas_dos_slides=None, slides_em=None)
            else:
                mudancas.update(caixa=None, caixa_em=None)
        marcar(mudancas, f"falhou ({tentativas}ª vez)")
        print(f"{nome}: falhou ({tentativas}ª vez): {e}")
        if definitivo:
            onde = ("formatos/carrossel-video/LEIAME.md" if item["tipo"] == "carrossel"
                    else "formatos/reels-texto-sobre-video.md")
            return aviso(f"erro|{nome}", f"{nome}: {e}. Pedir de novo não resolve: conferir o MP4 com o que a Meta "
                                         f"aceita ({onde}) e pôr o item de volta na fila")
        if final:
            return aviso(f"erro|{nome}", f"{nome}: desistiu depois de {TENTATIVAS} tentativas. Último erro: {e}")
    return None


def conferir_fila(itens):
    """Erro claro pra fila mexida à mão: horário sem fuso (sem o -03:00) dava erro de comparação a cada volta"""
    for i in itens:
        if datetime.fromisoformat(i["quando"]).tzinfo is None:
            raise ValueError(f"{i['id']} com horário sem fuso ({i['quando']}): falta o -03:00 no fim")


def cuidar_da_fila(cliente, arq, conta, agora):
    """Lembretes, prazo e publicação de um cliente. Devolve avisos"""
    avisos = []
    conferir_fila(json.loads(arq.read_text(encoding="utf-8"))["itens"])
    try:
        avisos += aprovacao.cuidar_dos_horarios(cliente, salvar, agora)
    except Exception as e:  # lembrete quebrado nunca pode parar a publicação
        avisos.append(aviso(f"prazo|{cliente}", f"{cliente}: erro nos lembretes e no prazo de aprovação "
                                                f"({type(e).__name__}: {e})", "problema"))
    itens = json.loads(arq.read_text(encoding="utf-8"))["itens"]  # lido depois: o prazo pode ter mudado a fila
    vencidos = [i for i in itens if i["situacao"] in ("aguardando", "publicando")
                and datetime.fromisoformat(i["quando"]) <= agora]
    contagem = {s: sum(1 for i in itens if i["situacao"] == s) for s in {i["situacao"] for i in itens}}
    print(f"{cliente}: token {'ok, pelo ' + conta['caminho'] if conta else 'FALTANDO'}, {len(vencidos)} pra "
          f"publicar agora, {contagem}")
    # avisa assim que tiver post na fila, e não só na hora de publicar (cliente novo sem o segredo ou sem a linha
    # no publicar.yml só aparecia quando o primeiro post já devia estar saindo)
    pendentes = [i for i in itens if i["situacao"] in (aprovacao.ESPERANDO, "aguardando", "publicando")]
    if pendentes and not conta:
        primeiro = datetime.fromisoformat(min(i["quando"] for i in pendentes))
        avisos.append(aviso(f"segredo|{cliente}", f"{cliente}: falta o segredo {segredo(cliente)} (link) ou "
                                                   f"{segredo(cliente, 'FB_TOKEN_')} (BM) no GitHub, ou a linha dele "
                                                   f"no publicar.yml. Primeiro post na fila: "
                                                   f"{primeiro:%d/%m %H:%M}. Nada desse cliente sai até colocar",
                            "problema"))
        return avisos
    for item in vencidos:
        problema = processar(cliente, item, conta, agora)
        if problema:
            avisos.append(problema)
    return avisos


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("O publicador roda só no GitHub, porque mexe na fila direto lá. No PC, usar o fila.py.")
    git("config", "user.name", "publicador")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    agora = datetime.now(BRASILIA)
    global INICIO_VOLTA
    INICIO_VOLTA = agora

    avisos = robo_parado(agora)
    # tokens antes de tudo (01/01/2027): problema na fila ou no Telegram não atrasa a renovação
    try:
        clientes = [arq.stem for arq in sorted((RAIZ / "fila").glob("*.json"))]
        tokens = {cliente: os.environ.get(segredo(cliente)) for cliente in clientes}
        avisos_tokens = cuidar_dos_tokens({c: t for c, t in tokens.items() if t}, agora)
    except Exception as e:  # renovação quebrada nunca pode parar a publicação: o token de hoje segue valendo
        avisos_tokens = [aviso("renovacao", f"Erro na renovação dos tokens ({type(e).__name__}: {e}). Os de hoje seguem "
                                            "valendo até vencer", "problema")]
    # aprovações antes da fila, pra um clique de 8h55 já valer na volta das 9h
    do_telegram = []
    try:
        do_telegram = aprovacao.ler_cliques(salvar, agora)
    except Exception as e:  # problema no Telegram nunca pode parar o que já foi aprovado
        do_telegram = [aviso("telegram-erro", f"Telegram: erro lendo os cliques ({type(e).__name__}: {e})", "problema")]
    avisos += do_telegram
    try:
        avisos += aprovacao.conferir_entrega(agora)
    except Exception as e:
        avisos.append(aviso("entrega-conferir", f"Telegram: erro conferindo a entrega na caixa ({type(e).__name__}: {e})",
                            "problema"))
    if os.environ.get("TESTAR_AVISO") == "true":  # caixa "Mandar um aviso de teste" no Run workflow
        avisos.append(aviso(f"teste-aviso|{os.environ.get('GITHUB_RUN_ID')}",
                            "Aviso de teste pedido no Run workflow. Se chegou aqui, os avisos estão funcionando."))
    for arq in sorted((RAIZ / "fila").glob("*.json")):
        cliente = arq.stem
        try:
            conta = abrir_conta(cliente)
        except ErroMeta as e:  # token da BM recusado (4xx) ou Meta fora do ar: só esse cliente fica nessa volta
            print(f"{cliente}: caminho da BM com problema ({e}), sigo com os outros clientes")
            recusado = str(e)[:1] == "4"
            avisos.append(aviso(f"bm|{cliente}", f"{cliente}: o token da Página (caminho da BM) não serviu: {e}. "
                                                 + ("Nada desse cliente sai até rodar o token_facebook.py de novo e "
                                                    f"regravar {segredo(cliente, 'FB_TOKEN_')}" if recusado else
                                                    "Tento de novo na próxima volta"),
                                "problema" if recusado else "passageiro"))
            continue
        try:
            avisos += cuidar_da_fila(cliente, arq, conta, agora)
        except Exception as e:  # um cliente com problema não para os outros
            print(f"{cliente}: ERRO ({type(e).__name__}: {e}), sigo com os outros clientes")
            avisos.append(aviso(f"fila|{cliente}", f"{cliente}: erro na fila, nada desse cliente sai enquanto não "
                                                   f"resolver; os outros clientes seguem ({type(e).__name__}: {e})",
                                "problema"))

    avisos += avisos_tokens
    if avisos:
        # o que nasceu da leitura do Telegram pode ter nome e mensagem de gente: no registro público sai só o código
        print("\nPRECISA DE ATENÇÃO:\n" + "\n".join(
            a["codigo"] + " (texto no Telegram)" if any(a is t for t in do_telegram) else
            a["texto"] if isinstance(a, dict) else a for a in avisos))
    if not central:
        vermelho = bool(avisos)
    else:
        try:
            vermelho = central.cuidar(avisos, agora, salvar_json)
        except Exception as e:  # aviso quebrado: fica o e-mail do GitHub
            print(f"Avisos: erro no avisos.py ({type(e).__name__}: {e})")
            vermelho = True
    if vermelho:
        sys.exit(1)


if __name__ == "__main__":
    main()
