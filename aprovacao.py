"""Aprovação dos posts pelo Telegram (passo 7).

Um bot só pra WDR (token no segredo TELEGRAM_TOKEN), um grupo por cliente.
aprovacao.json diz o grupo de cada cliente e quem pode aprovar (número da
pessoa no Telegram: nome). Os números não são segredo; sem o token ninguém
faz nada com eles.

Cada horário vai pro grupo como as artes (feed e story juntos) e uma mensagem
com a legenda e os botões Aprovar e Ajustar. O story não vai pro grupo (sai
junto e aparece no PDF do mês, pedido do William em 17/11). No carrossel vão
os slides na ordem, no mesmo álbum (até 10 imagens por álbum no Telegram; passou
disso, vai em mais de um), e a mensagem com os botões logo abaixo. O post fica "esperando
aprovação" na fila e o publicador não mexe nele até alguém aprovar.

A cada volta o publicador lê os cliques (o Telegram guarda 24 h) antes de
publicar:
  Aprovar: esperando aprovação -> aguardando (sai no horário)
  Ajustar: esperando aprovação ou aguardando -> ajuste (não sai até o
           William refazer e mandar de novo)
Só vale clique de quem está na lista do cliente, no grupo do cliente. A
mensagem do grupo perde os botões e mostra quem decidiu (os lembretes daquele
horário também perdem). Clique em horário já decidido não muda nada e mostra
a situação atual na mensagem. Cada vez que um horário é refeito
(sistema/refazer.py) a versão sobe e o botão leva o número dela: botão de
versão antiga não vale, pra ninguém aprovar sem ver a peça nova. O clique só
é dado como lido depois de gravado na fila; se a volta cair no meio, a
próxima lê de novo sem estragar nada.

Prazo (cuidar_dos_horarios, a cada volta, passo 7.5 parte 3):
  24 h e 2 h antes, sem aprovação: lembrete no grupo, respondendo à mensagem
  original, com os botões. Não sai se o post chegou no grupo menos de 3 h
  antes da hora do lembrete.
  2 h antes, sem aprovação ou em ajuste: aviso técnico (avisos.py).
  Aprovação depois do horário vale até 2 h (ATRASO_MAXIMO) e sai na hora.
  Passou disso sem aprovação: o post vira "passou do horário", os botões
  somem, o grupo é avisado e o aviso técnico leva o comando pra remarcar
  (refazer.py --para).

Caixa do Cloudflare (cloudflare/caixa.js, endereço em "_caixa" no
aprovacao.json, chave no segredo TELEGRAM_CAIXA_CHAVE): o Telegram só
entrega clique pra quem está lendo naquele momento, então com o robô lendo a
cada 5 min quase todo clique se perdia. Com a caixa, o Telegram entrega na
hora pro Worker, que guarda, responde "Recebido" e acorda o robô; o robô lê
a caixa no lugar do getUpdates. Sem "_caixa", volta ao jeito antigo (VPS).
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
ESPERANDO = "esperando aprovação"
AJUSTE = "ajuste"
PASSOU = "passou do horário"
ATRASO_MAXIMO = timedelta(hours=2)  # aprovação vale até 2 h depois do horário; o publicar.py usa o mesmo
CHEGOU_HA_POUCO = timedelta(hours=3)  # post que chegou no grupo há menos que isso não ganha lembrete
DEMONSTRACAO = 0  # versão do botão de post de demonstração (fora da fila); a de verdade começa em 1
DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


# O registro da volta é público (GitHub Actions). Nada que alguém escreve no Telegram (nome, mensagem, dado de botão
# antes de conferido) pode sair num print: vai só no aviso, que chega no privado de quem cuida (01/01/2027)
HORARIO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", re.ASCII)


class ErroTelegram(Exception):
    pass


def aviso(codigo, texto, tipo="evento"):
    """Aviso pra quem cuida do robô. avisos.py decide quando mandar pelo tipo:
    evento (uma vez), problema (repete até resolver) ou passageiro (conexão)"""
    return {"codigo": codigo, "texto": texto, "tipo": tipo}


def config(cliente):
    tudo = json.loads((RAIZ / "aprovacao.json").read_text(encoding="utf-8"))
    # "_caixa" e "_avisos" moram no mesmo arquivo e não são clientes
    if cliente.startswith("_") or not isinstance(tudo.get(cliente), dict):
        raise ErroTelegram(f"{cliente} sem grupo de aprovação no aprovacao.json")
    return tudo[cliente]


def caixa():
    """Endereço da caixa do Cloudflare, ou None se o robô lê direto do Telegram"""
    tudo = json.loads((RAIZ / "aprovacao.json").read_text(encoding="utf-8"))
    return tudo.get("_caixa", "").rstrip("/") or None


def pedir_caixa(caminho, corpo=None):
    """GET /caixa (novidades não lidas; ?tudo=1 inclui as lidas nas últimas 24 h)
    ou POST /lido com {"ids": [...]}. Erro vira ErroTelegram, sem a chave"""
    chave = os.environ.get("TELEGRAM_CAIXA_CHAVE", "")
    if not chave:
        raise ErroTelegram("falta o TELEGRAM_CAIXA_CHAVE")
    pedido = urllib.request.Request(
        caixa() + caminho, data=None if corpo is None else json.dumps(corpo).encode(),
        headers={"Authorization": f"Bearer {chave}", "Content-Type": "application/json",
                 "User-Agent": "publicador-wdr"})
    try:
        with urllib.request.urlopen(pedido, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise ErroTelegram(f"a caixa do Cloudflare recusou ({e.code})") from None
    except Exception as e:
        raise ErroTelegram("sem conexão com a caixa do Cloudflare: " + str(e).replace(chave, "***")) from None


def conferir_entrega(agora):
    """Com a caixa ligada, pergunta ao Telegram se ele está conseguindo entregar nela
    (o mesmo que o telegram.py caixa mostra). Devolve avisos"""
    na_caixa = caixa()
    if not na_caixa:
        return []
    try:
        info = pedir("getWebhookInfo")
    except ErroTelegram as e:
        return [aviso("telegram-info", f"Telegram: não consegui perguntar se a entrega na caixa está ok ({e})",
                      "passageiro")]
    if info.get("url") != na_caixa + "/telegram":
        return [aviso("entrega-desligada", "Telegram: a entrega na caixa do Cloudflare está desligada, então os "
                                           "cliques de aprovação não chegam no robô. Ligar de novo no PC: "
                                           "python sistema/telegram.py caixa ligar", "problema")]
    pendentes, erro = info.get("pending_update_count", 0), info.get("last_error_date", 0)
    print(f"Telegram: entrega na caixa ligada, {pendentes} esperando entrega")
    if pendentes and erro and agora.timestamp() - erro < 30 * 60:
        return [aviso("entrega-erro", f"Telegram: não está conseguindo entregar na caixa do Cloudflare "
                                      f"({info.get('last_error_message')}), {pendentes} clique(s) esperando. Conferir "
                                      f"no PC com python sistema/telegram.py caixa e olhar o Worker caixa-aprovacao no "
                                      f"painel do Cloudflare", "passageiro")]
    return []


def pedir(metodo, arquivos=None, **params):
    """Chama a API do bot. Com arquivos, manda as imagens do PC junto (não
    depende do Pages já estar no ar). Erro vira ErroTelegram, sem o token"""
    token = os.environ.get("TELEGRAM_TOKEN", "")
    if not token:
        raise ErroTelegram("falta o TELEGRAM_TOKEN")
    campos = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
              for k, v in params.items()}
    limite = uuid.uuid4().hex
    corpo = b""
    for k, v in campos.items():
        corpo += f'--{limite}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, caminho in (arquivos or {}).items():
        corpo += (f'--{limite}\r\nContent-Disposition: form-data; name="{k}"; filename="{Path(caminho).name}"\r\n'
                  f"Content-Type: image/jpeg\r\n\r\n").encode() + Path(caminho).read_bytes() + b"\r\n"
    corpo += f"--{limite}--\r\n".encode()
    pedido = urllib.request.Request(f"https://api.telegram.org/bot{token}/{metodo}", data=corpo,
                                    headers={"Content-Type": f"multipart/form-data; boundary={limite}"})
    if not campos and not arquivos:  # pedido sem nenhum campo (getMe): formulário vazio o Telegram recusa
        pedido = urllib.request.Request(f"https://api.telegram.org/bot{token}/{metodo}")
    try:
        with urllib.request.urlopen(pedido, timeout=60) as r:
            resposta = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            resposta = json.load(e)
        except ValueError:
            raise ErroTelegram(f"Telegram recusou ({e.code})") from None
    except Exception as e:
        raise ErroTelegram("sem conexão com o Telegram: " + str(e).replace(token, "***")) from None
    if not resposta.get("ok"):
        raise ErroTelegram(f"Telegram recusou ({resposta.get('error_code')}): {resposta.get('description')}")
    return resposta["result"]


def versao(itens):
    return max(i.get("versao", 1) for i in itens)


def hora(quando):
    return f"{quando:%H}h" + (f"{quando:%M}" if quando.minute else "")


def nome_do_horario(itens):
    """Ex.: feed e story de terça, 10/11, às 19h"""
    quando = datetime.fromisoformat(itens[0]["quando"])
    tipos = " e ".join(i["tipo"] for i in itens)
    return f"{tipos} de {DIAS[quando.weekday()]}, {quando:%d/%m}, às {hora(quando)}"


def limite(itens):
    """Até quando a aprovação vale, ex.: 21h de 10/11"""
    fim = datetime.fromisoformat(itens[0]["quando"]) + ATRASO_MAXIMO
    return f"{hora(fim)} de {fim:%d/%m}"


def o_que_mudou(itens):
    """Por que o horário tem versão nova, ex.: refeita depois do ajuste e remarcada. O refazer.py anota em
    "motivo_da_versao" (ajuste, peça nova, remarcado). Ficha de antes disso: com ajuste pedido foi refeita
    depois do ajuste; sem, só pode ter sido remarcada (sem --para o refazer.py só aceita post em ajuste)"""
    motivo = next((i["motivo_da_versao"] for i in itens if "motivo_da_versao" in i), None)
    if motivo is None:
        motivo = ["ajuste", "peça nova"] if any(i.get("ajuste_pedido_por") for i in itens) else ["remarcado"]
    partes = []
    if "peça nova" in motivo:
        partes.append("refeita depois do ajuste" if "ajuste" in motivo else "refeita")
    if "remarcado" in motivo:
        partes.append("remarcada")
    return " e ".join(partes) or "refeita"


def texto_do_dia(itens):
    refeito = f" (versão {versao(itens)}, {o_que_mudou(itens)})" if versao(itens) > 1 else ""
    feed = next((i for i in itens if i["tipo"] in ("feed", "carrossel")), None)
    legenda = f"Legenda do {feed['tipo']}:\n\n{feed['legenda']}" if feed else "(story sai sem legenda)"
    return (f"{nome_do_horario(itens).capitalize()}{refeito}\n\n{legenda}\n\n"
            "Aprovar: sai no horário. Ajustar: segura o post e pede a mudança.\n"
            "Depois do clique, a confirmação aparece aqui em até 1 min.")


def botoes(cliente, itens):
    horario = itens[0]["quando"][:16]  # dia e hora: dois horários no mesmo dia aprovam separado
    v = versao(itens)
    return {"inline_keyboard": [[{"text": "Aprovar", "callback_data": f"a|{cliente}|{horario}|{v}"},
                                 {"text": "Ajustar", "callback_data": f"j|{cliente}|{horario}|{v}"}]]}


ALBUM_MAXIMO = 10  # imagens por álbum no Telegram


def artes_em_ordem(itens, artes):
    """Arquivos do horário na ordem da fila. artes: id do item -> arquivo (ou lista, no carrossel)"""
    return [a for i in itens for a in (artes[i["id"]] if isinstance(artes[i["id"]], list) else [artes[i["id"]]])]


def enviar_dia(cliente, itens, artes):
    """Manda as artes de um dia e a mensagem com os botões. artes: id do item -> arquivo no PC
    (no carrossel, a lista dos slides na ordem). Devolve o número da mensagem dos botões"""
    grupo = config(cliente)["grupo"]
    # o story não aparece no grupo (pedido do William, 17/11): ele sai junto e é visto no PDF do mês
    sem_story = [i for i in itens if i["tipo"] != "story"] or itens
    arquivos = artes_em_ordem(sem_story, artes)
    for inicio in range(0, len(arquivos), ALBUM_MAXIMO):
        parte = arquivos[inicio:inicio + ALBUM_MAXIMO]
        if len(parte) == 1:  # álbum precisa de 2 ou mais
            pedir("sendPhoto", {"foto": parte[0]}, chat_id=grupo, photo="attach://foto")
        else:
            pedir("sendMediaGroup", {f"foto{n}": a for n, a in enumerate(parte)}, chat_id=grupo,
                  media=[{"type": "photo", "media": f"attach://foto{n}"} for n in range(len(parte))])
    return pedir("sendMessage", chat_id=grupo, text=texto_do_dia(itens), reply_markup=botoes(cliente, itens))["message_id"]


def mensagem_original(itens):
    """Número da mensagem com os botões no grupo (o PC anota depois de mandar)"""
    return next((i["mensagem"] for i in itens if i.get("mensagem")), None)


TENTATIVAS_EDITAR = 3
ESPERA_EDITAR = 2  # segundos entre as tentativas


def editar(grupo, numero, texto):
    """Troca o texto de uma mensagem do grupo e tira os botões. Devolve o erro, ou None.
    Tenta de novo quando a falha é de conexão ou do Telegram (18/11: uma troca falhou no robô e funcionou igual
    logo depois, e o botão ficou ativo). Recusa de verdade (mensagem sumiu, texto igual) não repete"""
    for tentativa in range(TENTATIVAS_EDITAR):
        try:
            pedir("editMessageText", chat_id=grupo, message_id=numero, text=texto,
                  reply_markup={"inline_keyboard": []})
            return None
        except ErroTelegram as e:
            erro = e
            print(f"Telegram: troca da mensagem {numero} falhou ({e}), tentativa {tentativa + 1}")
            if "not modified" in str(e) or "not found" in str(e) or "can't be edited" in str(e):
                return erro
            if tentativa + 1 < TENTATIVAS_EDITAR:
                time.sleep(ESPERA_EDITAR)
    return erro


def fechar(grupo, itens, situacao, exceto=None):
    """Tira os botões da mensagem original e dos lembretes de um horário, menos a que já foi editada"""
    original = mensagem_original(itens)
    if original and original != exceto:
        editar(grupo, original, texto_do_dia(itens).rsplit("\n\n", 1)[0] + f"\n\n{situacao}")
    for numero in {n for i in itens for n in i.get("lembretes", {}).values() if n} - {exceto, original}:
        try:
            pedir("editMessageReplyMarkup", chat_id=grupo, message_id=numero, reply_markup={"inline_keyboard": []})
        except ErroTelegram:
            pass  # lembrete apagado ou já sem botão


def situacao_atual(itens, agora):
    """O que mostrar quando clicam num horário que já foi decidido"""
    s = {i["situacao"] for i in itens}
    quando = datetime.fromisoformat(itens[0]["quando"])
    quem = lambda campo: next((i[campo] for i in itens if i.get(campo)), "alguém")  # noqa: E731
    if PASSOU in s or (ESPERANDO in s and agora > quando + ATRASO_MAXIMO):
        return "PASSOU DO HORÁRIO, não saiu. O William pode remarcar pra outro dia."
    if AJUSTE in s:
        return f"AJUSTE já pedido por {quem('ajuste_pedido_por')}. O William refaz e manda de novo pra aprovar."
    if s & {"atrasado", "erro"}:
        return "NÃO SAIU por um problema na publicação. O William já foi avisado."
    if s == {"publicado"}:
        return "JÁ PUBLICADO."
    if s & {"publicando", "publicado"}:
        return "SAINDO AGORA."
    if "aguardando" in s:
        return f"Já APROVADO por {quem('aprovado_por')}. " + ("Sai no horário." if agora < quando else "Saindo agora.")
    return None


CLIQUE_COM_ERRO = timedelta(hours=24)  # o clique que dá erro é tentado de novo a cada volta até esse prazo


def clique_sem_conserto(codigo, agora):
    """Clique que dá erro há mais de 24 h (a hora do primeiro erro fica no avisos.json): para de tentar"""
    try:
        abertos = json.loads((RAIZ / "avisos.json").read_text(encoding="utf-8"))["abertos"]
        return agora - datetime.fromisoformat(abertos[codigo]["visto"]) > CLIQUE_COM_ERRO
    except (OSError, ValueError, KeyError, TypeError):
        return False


def ler_cliques(salvar, agora):
    """Roda no publicador, antes de publicar. salvar é o do publicar.py
    (grava um item no GitHub). Devolve avisos pra quem cuida do robô"""
    na_caixa = caixa()
    try:
        if na_caixa:
            atualizacoes = pedir_caixa("/caixa")
        else:
            atualizacoes = pedir("getUpdates", timeout=0, allowed_updates=["message", "callback_query"])
    except ErroTelegram as e:
        return [aviso("telegram-ler", f"Telegram: não consegui ler os cliques ({e}). Enquanto isso, "
                                      f"nenhum clique de aprovação é gravado.", "passageiro")]
    print(f"Telegram: {len(atualizacoes)} novidade(s){' na caixa do Cloudflare' if na_caixa else ''}")
    avisos, lidos = [], []
    for u in atualizacoes:
        # número e tipo de cada novidade, pra achar clique perdido (número em sequência)
        print(f"Telegram: novidade {u['update_id']} "
              f"({'clique' if 'callback_query' in u else ', '.join(k for k in u if k != 'update_id')})")
        try:
            gravou = tratar(u, salvar, agora, avisos)
        except Exception as e:  # uma novidade com problema não para a leitura das outras (01/01/2027)
            codigo = f"clique-com-erro|{u['update_id']}"
            print(f"Telegram: novidade {u['update_id']} deu erro ({type(e).__name__}), sigo com as outras")
            # mensagem não muda post nenhum: fica lida. Clique pode ser uma aprovação de verdade: tenta de novo
            if "callback_query" not in u or clique_sem_conserto(codigo, agora):
                lidos.append(u["update_id"])
            avisos.append(aviso(codigo, f"Telegram: uma novidade do grupo deu erro e foi pulada "
                                        f"({type(e).__name__}: {e}). {de_onde_veio(u)} Se era um Aprovar ou Ajustar, "
                                        f"tento de novo a cada volta por 24 h; conferir se o post está como a pessoa quis."))
            continue
        if not gravou:
            # não gravou: fica sem marcar como lido e a próxima volta tenta de novo
            avisos.append(aviso("clique-nao-gravado", "Telegram: um clique não foi gravado na fila. Tento de "
                                "novo a cada volta (o clique fica guardado por 24 h)", "passageiro"))
            break
        lidos.append(u["update_id"])
    if lidos:
        try:
            if na_caixa:
                pedir_caixa("/lido", {"ids": lidos})
            else:
                pedir("getUpdates", offset=lidos[-1] + 1, limit=1, timeout=0)  # marca como lido até aqui
        except ErroTelegram:
            pass  # a próxima volta lê de novo, e clique repetido não muda nada
    return avisos


def de_onde_veio(u):
    """Pro aviso de novidade com erro (vai só pro Telegram de quem cuida): quem, em que grupo e o dado do botão"""
    clique = u.get("callback_query") or {}
    msg = u.get("message") or clique.get("message") or {}
    quem = (clique.get("from") or msg.get("from") or {}).get("first_name", "alguém")
    botao = f", botão {str(clique.get('data'))[:60]}" if clique else ""
    return f"Veio de {quem}, no grupo {(msg.get('chat') or {}).get('title', 'sem nome')}{botao}."


def tratar(u, salvar, agora, avisos):
    """Um clique ou aviso do Telegram. Devolve False se não conseguiu gravar na fila"""
    msg = u.get("message")
    if msg:
        if msg.get("migrate_to_chat_id"):
            avisos.append(aviso(f"supergrupo|{msg['chat']['id']}",
                                f"O grupo {msg['chat'].get('title')} virou supergrupo: no aprovacao.json, trocar "
                                f"{msg['chat']['id']} por {msg['migrate_to_chat_id']}"))
        pergunta = msg.get("reply_to_message") or {}
        if pergunta.get("from", {}).get("is_bot") and PERGUNTA_AJUSTE in pergunta.get("text", "") and msg.get("text"):
            anotar_ajuste(msg, pergunta, avisos)
        return True
    clique = u.get("callback_query")
    if not clique:
        return True

    def responder(texto=None):
        try:
            pedir("answerCallbackQuery", callback_query_id=clique["id"], **({"text": texto} if texto else {}))
        except ErroTelegram:
            pass  # clique antigo já não aceita resposta; a mensagem do grupo é que avisa

    msg = clique.get("message") or {}
    partes = clique.get("data", "").split("|")
    if len(partes) == 2 and partes[0] == "t":
        return clique_de_teste(partes[1], msg, agora, responder, avisos)
    if len(partes) == 4 and partes[0] == "p":
        return clique_do_plano(partes[1], partes[2], partes[3], clique, msg, responder)
    try:
        if len(partes) == 3:
            partes.append("1")  # mensagem de antes da versão no botão
        acao, cliente, horario, versao_botao = partes
        versao_botao = int(versao_botao)
        if not HORARIO.fullmatch(horario):
            raise ValueError("horário fora do formato")
        cfg = config(cliente)
    except (ValueError, ErroTelegram):
        print("Telegram: clique com dado desconhecido, ignorado")
        responder()
        return True
    if msg.get("chat", {}).get("id") != cfg["grupo"] or acao not in ("a", "j"):
        print(f"Telegram: clique de outro grupo ({msg.get('chat', {}).get('id')}), ignorado")
        responder()
        return True
    botao = "Aprovar" if acao == "a" else "Ajustar"
    nome = cfg["aprovadores"].get(str(clique["from"]["id"]))
    if not nome:
        print(f"Telegram: {botao} em {cliente} {horario}: pessoa fora da lista, não valeu")
        responder("Só quem está na lista de aprovadores pode clicar aqui.")
        avisar(cfg["grupo"], f"{clique['from'].get('first_name', 'Alguém')} clicou em {botao}, mas não está na lista "
                             f"de aprovadores deste cliente, então o clique não valeu. Pra incluir, o William põe "
                             f"o número {clique['from']['id']} no aprovacao.json.", msg.get("message_id"), avisos)
        return True
    if versao_botao == DEMONSTRACAO:
        return clique_de_demonstracao(cfg["grupo"], cliente, horario, botao, nome, msg, responder, clique["from"],
                                      avisos)

    if acao == "a":
        de, para = (ESPERANDO,), {"situacao": "aguardando", "aprovado_por": nome, "aprovado_em": agora.isoformat()}
    else:
        de, para = (ESPERANDO, "aguardando"), {"situacao": AJUSTE, "ajuste_pedido_por": nome,
                                               "ajuste_pedido_em": agora.isoformat()}
    fila = json.loads((RAIZ / "fila" / f"{cliente}.json").read_text(encoding="utf-8"))
    do_horario = [i for i in fila["itens"] if i["quando"][:16] == horario]
    if do_horario and versao_botao != versao(do_horario):
        print(f"Telegram: {botao} em {cliente} {horario}: botão da versão {versao_botao}, "
              f"a atual é {versao(do_horario)}, não valeu")
        responder("Esse botão é de uma versão antiga. Use a mensagem mais nova.")
        base = msg.get("text", "").rsplit("\n\n", 1)[0]
        try:
            pedir("editMessageText", chat_id=cfg["grupo"], message_id=msg["message_id"],
                  text=f"{base}\n\nVERSÃO ANTIGA. Vale a mensagem mais nova deste horário.",
                  reply_markup={"inline_keyboard": []})
        except ErroTelegram:
            pass
        return True
    quando = datetime.fromisoformat(do_horario[0]["quando"]) if do_horario else None
    passou = quando and agora > quando + ATRASO_MAXIMO  # depois de 2 h o clique não vale mais
    mudou = False
    for item in do_horario:
        if item["situacao"] in de and not passou:
            if not salvar(cliente, item["id"], para, "aprovado" if acao == "a" else "ajuste pedido",
                          esperado=item["situacao"]):
                return False
            mudou = True
    situacoes = sorted({i["situacao"] for i in do_horario})
    print(f"Telegram: {botao} em {cliente} {horario}: "
          f"{'gravado' if mudou else 'passou do horário' if passou else 'nada mudou'} "
          f"(antes: {', '.join(situacoes) or 'post não achado'})")
    responder("Recebido")
    base = msg.get("text", "").rsplit("\n\n", 1)[0]
    if mudou:
        if acao == "a":
            situacao = f"APROVADO por {nome}. " + ("Sai no horário." if agora < quando else
                                                   "Saindo agora, depois do horário.")
        else:
            situacao = TEXTO_AJUSTE.format(nome=nome)
        erro = editar(cfg["grupo"], msg["message_id"], f"{base}\n\n{situacao}")
        if acao == "j":
            perguntar_o_ajuste(cfg["grupo"], clique["from"], horario)
        if erro:
            avisos.append(aviso(f"editar|{cliente}|{horario}",
                                f"{cliente} {horario}: gravado na fila, mas não consegui mudar a mensagem do grupo ({erro})"))
        fechar(cfg["grupo"], do_horario, situacao, exceto=msg["message_id"])  # mensagem original e lembretes
    elif do_horario:
        atual = situacao_atual(do_horario, agora)
        if atual:  # clique em horário já decidido (lembrete e original têm botões iguais)
            editar(cfg["grupo"], msg["message_id"], f"{base}\n\n{atual}")
    return True


def cuidar_dos_horarios(cliente, salvar, agora):
    """Roda no publicador depois de ler os cliques: lembretes no grupo, aviso técnico 2 h antes e
    "passou do horário" depois de 2 h sem aprovação. Devolve avisos pra quem cuida do robô"""
    try:
        cfg = config(cliente)
    except ErroTelegram:
        return []  # cliente sem grupo de aprovação
    arq = RAIZ / "fila" / f"{cliente}.json"
    if not arq.exists():
        return []
    por_horario = {}
    for i in json.loads(arq.read_text(encoding="utf-8"))["itens"]:
        if i["situacao"] in (ESPERANDO, AJUSTE):
            por_horario.setdefault(i["quando"][:16], []).append(i)
    avisos = []
    for horario, itens in sorted(por_horario.items()):
        quando = datetime.fromisoformat(itens[0]["quando"])
        if agora > quando + ATRASO_MAXIMO:
            avisos += expirar(cliente, cfg["grupo"], horario, itens, salvar, agora)
        elif agora >= quando - timedelta(hours=24):
            avisos += lembrar(cliente, cfg["grupo"], horario, itens, salvar, agora)
    return avisos


def lembrar(cliente, grupo, horario, itens, salvar, agora):
    quando = datetime.fromisoformat(itens[0]["quando"])
    qual = "2h" if agora >= quando - timedelta(hours=2) else "24h"
    marco = quando - timedelta(hours=int(qual[:-1]))
    chegou = max((datetime.fromisoformat(i["enviado_em"]) for i in itens if i.get("enviado_em")), default=None)
    if chegou and chegou > marco - CHEGOU_HA_POUCO:
        return []  # chegou no grupo há pouco: sem lembrete nem aviso
    esperando = [i for i in itens if i["situacao"] == ESPERANDO]
    avisos = []
    if qual == "2h":
        if esperando:
            falta = f"está sem aprovação. Chamar o cliente no grupo. Sem aprovação até as {limite(itens)}, não sai."
        else:
            falta = (f"teve ajuste pedido e ainda não foi refeito (python sistema/refazer.py {cliente} {horario}). "
                     f"Passando das {limite(itens)}, não sai.")
        avisos.append(aviso(f"sem-aprovacao|{cliente}|{horario}|v{versao(itens)}",
                            f"{cliente}: o {nome_do_horario(itens)} {falta}"))
    feitos = {k: v for i in itens for k, v in i.get("lembretes", {}).items()}
    if not esperando or qual in feitos:
        return avisos  # em ajuste o grupo não tem o que clicar
    original = mensagem_original(itens)
    extra = {"reply_parameters": {"message_id": original, "allow_sending_without_reply": True}} if original else {}
    try:
        numero = pedir("sendMessage", chat_id=grupo, reply_markup=botoes(cliente, itens), **extra,
                       text=f"Lembrete: falta aprovar o {nome_do_horario(itens)}. Sem aprovação até as "
                            f"{limite(itens)}, não sai.\n\nAprovar: sai no horário. Ajustar: segura o post e "
                            f"pede a mudança.")["message_id"]
    except ErroTelegram as e:
        return avisos + [aviso(f"lembrete|{cliente}|{horario}",
                               f"{cliente} {horario}: não consegui mandar o lembrete no grupo ({e})", "passageiro")]
    feitos = {"24h": 0, **feitos, qual: numero}  # 0: o de 24 h não saiu, já é hora do de 2 h
    for i in esperando:
        salvar(cliente, i["id"], {"lembretes": feitos}, f"lembrete de {qual} no grupo", esperado=ESPERANDO)
    print(f"Telegram: lembrete de {qual} de {cliente} {horario} no grupo")
    return avisos


def expirar(cliente, grupo, horario, itens, salvar, agora):
    em_ajuste = any(i["situacao"] == AJUSTE for i in itens)
    mudou = False
    for i in itens:
        if salvar(cliente, i["id"], {"situacao": PASSOU, "passou_em": agora.isoformat()},
                  "passou do horário sem aprovação", esperado=i["situacao"]):
            mudou = True
    if not mudou:
        return []  # alguém clicou no meio ou o GitHub recusou: a próxima volta vê de novo
    motivo = "com o ajuste sem refazer" if em_ajuste else "sem aprovação"
    print(f"Telegram: {cliente} {horario} passou do horário {motivo}")
    if not em_ajuste:  # em ajuste a mensagem já está sem botão e mostra quem pediu
        fechar(grupo, itens, f"PASSOU DO HORÁRIO {motivo.upper()}, não saiu. O William pode remarcar pra outro dia.")
    avisos = []
    avisar(grupo, f"O {nome_do_horario(itens)} não saiu: passaram 2 h do horário {motivo}. O William combina "
                  f"aqui um novo dia e hora.", mensagem_original(itens), avisos)
    avisos.append(aviso(f"passou|{cliente}|{horario}|v{versao(itens)}",
                        f"{cliente}: o {nome_do_horario(itens)} não saiu, passaram 2 h do horário {motivo}. "
                        f"Pra remarcar: python sistema/refazer.py {cliente} {horario} --para AAAA-MM-DDTHH:MM"))
    return avisos


DEMO_DECIDIDOS = set()  # (grupo, mensagem) de demonstração já decidida nesta volta


def clique_de_demonstracao(grupo, cliente, horario, botao, nome, msg, responder, pessoa, avisos):
    """Post de demonstração (botão com versão 0, sistema/demo_mes.py): fica igual ao de verdade no grupo, mas está
    fora da fila e não sai. Vale o primeiro clique, como no de verdade (lá a fila guarda a decisão): quem clica de
    novo antes da confirmação aparecer não troca o que já foi decidido"""
    chave = (grupo, msg.get("message_id"))
    ultimo = msg.get("text", "").rsplit("\n\n", 1)[-1]
    if chave in DEMO_DECIDIDOS or ultimo.startswith(("APROVADO por", "AJUSTE pedido por")):
        print(f"Telegram: {botao} em {cliente} {horario}: demonstração já decidida, nada mudou")
        responder("Esse post já foi decidido.")
        return True
    DEMO_DECIDIDOS.add(chave)
    print(f"Telegram: {botao} em {cliente} {horario}: demonstração, nada gravado")
    responder("Recebido")
    if botao == "Aprovar":
        situacao = f"APROVADO por {nome}. Sai no horário."
    else:
        situacao = TEXTO_AJUSTE.format(nome=nome)
    base = msg.get("text", "").rsplit("\n\n", 1)[0]
    erro = editar(grupo, msg.get("message_id"), f"{base}\n\n{situacao}\n(Demonstração: este post não sai pelo robô.)")
    if erro:
        DEMO_DECIDIDOS.discard(chave)  # o próximo clique tenta de novo
        avisos.append(aviso(f"editar|{cliente}|{horario}|demo",
                            f"{cliente} {horario}: {botao} de {nome} (demonstração) recebido, mas a mensagem do grupo "
                            f"não mudou depois de {TENTATIVAS_EDITAR} tentativas ({erro})"))
    if botao == "Ajustar":
        perguntar_o_ajuste(grupo, pessoa, horario, demo=True)
    return True


TEXTO_AJUSTE = ("AJUSTE pedido por {nome}. Responda a pergunta logo abaixo com o que mudar; o William refaz "
                "e manda de novo pra aprovar.")
PERGUNTA_AJUSTE = "o que você quer mudar no post de"


def perguntar_o_ajuste(grupo, pessoa, horario, demo=False):
    """Depois do Ajustar: pergunta no grupo o que mudar, já com a caixa de resposta aberta pra quem clicou"""
    d = datetime.fromisoformat(horario)
    nome = pessoa.get("first_name") or "Oi"
    texto = (f"{nome}, {PERGUNTA_AJUSTE} {DIAS[d.weekday()]}, {d:%d/%m}? Responda esta mensagem com o que trocar."
             + ("\n(Demonstração.)" if demo else ""))
    try:
        pedir("sendMessage", chat_id=grupo, text=texto,
              entities=[{"type": "text_mention", "offset": 0, "length": len(nome.encode("utf-16-le")) // 2,
                         "user": pessoa}],
              reply_markup={"force_reply": True, "selective": True, "input_field_placeholder": "O que mudar no post"})
    except ErroTelegram as e:
        print(f"Telegram: não consegui perguntar o ajuste ({e})")


def anotar_ajuste(msg, pergunta, avisos):
    """Resposta à pergunta do ajuste: confirma no grupo e, no de verdade, avisa quem refaz"""
    grupo = msg.get("chat", {}).get("id")
    tudo = json.loads((RAIZ / "aprovacao.json").read_text(encoding="utf-8"))
    cliente = next((c for c, v in tudo.items() if isinstance(v, dict) and v.get("grupo") == grupo), None)
    if not cliente:
        return
    demo = "(Demonstração.)" in pergunta.get("text", "")
    quem = msg.get("from", {}).get("first_name", "Alguém")
    dia = pergunta.get("text", "").split(PERGUNTA_AJUSTE, 1)[-1].split("?", 1)[0].strip()
    print(f"Telegram: ajuste de {cliente} escrito no grupo{' (demonstração)' if demo else ''}")
    try:
        pedir("sendMessage", chat_id=grupo, reply_to_message_id=msg.get("message_id"),
              text="Anotado. O William refaz e a versão nova chega aqui pra aprovar."
                   + ("\n(Demonstração: nada foi mudado.)" if demo else ""))
    except ErroTelegram as e:
        print(f"Telegram: não consegui confirmar o ajuste ({e})")
    if not demo:
        avisos.append(aviso(f"ajuste|{cliente}|{msg.get('message_id')}",
                            f"{cliente}: {quem} pediu ajuste no post de {dia}: {msg.get('text', '')[:500]}"))


def clique_do_plano(cliente, escolha, periodo, clique, msg, responder):
    """Botões do PDF do mês: Aprovar tudo ou Acompanhar. Por enquanto só mostra a escolha no grupo e não grava
    nada; o modo por cliente ainda vai ser construído (andamento, "Ideia geral" de 16/11)"""
    try:
        cfg = config(cliente)
    except ErroTelegram:
        responder()
        return True
    if msg.get("chat", {}).get("id") != cfg["grupo"] or escolha not in ("tudo", "acompanhar"):
        print(f"Telegram: plano de {cliente} de outro grupo ou escolha desconhecida, ignorado")
        responder()
        return True
    nome = cfg["aprovadores"].get(str(clique["from"]["id"]))
    if not nome:
        responder("Só quem está na lista de aprovadores pode clicar aqui.")
        return True
    print(f"Telegram: plano de {cliente}: {escolha}, nada gravado")
    responder("Recebido")
    if escolha == "tudo":
        situacao = (f"TUDO APROVADO por {nome}. Os posts saem sozinhos nos dias e horários do calendário. "
                    f"Toda quinta os da semana seguinte chegam aqui pra você conferir.")
    else:
        situacao = (f"ACOMPANHAR escolhido por {nome}. Toda quinta os posts da semana seguinte chegam aqui, "
                    f"um por um, com Aprovar e Ajustar.")
    campo = "caption" if "caption" in msg else "text"
    base = msg.get(campo, "").rsplit("\n\n", 1)[0]
    try:
        if campo == "caption":
            pedir("editMessageCaption", chat_id=cfg["grupo"], message_id=msg.get("message_id"),
                  caption=f"{base}\n\n{situacao}", reply_markup={"inline_keyboard": []})
        else:
            editar(cfg["grupo"], msg.get("message_id"), f"{base}\n\n{situacao}")
    except ErroTelegram as e:
        print(f"Telegram: plano de {cliente}: não consegui mudar a mensagem ({e})")
    return True


def clique_de_teste(cliente, msg, agora, responder, avisos):
    """Botão de teste (sistema/telegram.py testar): mostra no grupo que o clique chegou no robô"""
    try:
        grupo = config(cliente)["grupo"]
    except ErroTelegram:
        grupo = None
    if msg.get("chat", {}).get("id") != grupo:
        print(f"Telegram: clique de teste de outro grupo ({msg.get('chat', {}).get('id')}), ignorado")
        responder()
        return True
    print(f"Telegram: clique de teste em {cliente}: recebido")
    responder("Recebido")
    try:
        pedir("editMessageText", chat_id=grupo, message_id=msg["message_id"],
              text=f"Clique de teste recebido pelo robô às {agora:%H:%M}. O grupo está funcionando.",
              reply_markup={"inline_keyboard": []})
    except ErroTelegram as e:
        avisos.append(aviso(f"teste|{cliente}",
                            f"Telegram: recebi o clique de teste de {cliente}, mas não consegui mudar a mensagem ({e})"))
    return True


def avisar(grupo, texto, responder_a=None, avisos=None):
    """Manda uma mensagem no grupo, de preferência como resposta à mensagem do post"""
    extra = {"reply_parameters": {"message_id": responder_a, "allow_sending_without_reply": True}} if responder_a else {}
    try:
        pedir("sendMessage", chat_id=grupo, text=texto, **extra)
    except ErroTelegram as e:
        if avisos is not None:
            avisos.append(aviso(f"avisar-grupo|{grupo}", f"Telegram: não consegui avisar no grupo {grupo} ({e})"))
