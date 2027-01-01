"""Avisos pra quem cuida do robô, no Telegram (passo 7.5).

Vão pra conversa privada de cada pessoa da lista "_avisos" no
aprovacao.json (número da pessoa no Telegram). A pessoa precisa ter mandado
uma mensagem pro bot antes, senão o Telegram não deixa o bot falar com ela.
Aviso técnico nunca vai pro grupo do cliente.

Cada aviso tem um código (o que é e de onde) e um tipo:
  evento      acontece uma vez (post que desistiu, post atrasado): avisa uma vez
  problema    continua até alguém resolver (segredo faltando): avisa, repete a
              cada 12 h e manda "resolvido" quando some
  passageiro  falha de conexão: igual ao problema, mas só avisa se continuar
              8 min depois, pra não avisar soluço

avisos.json guarda, por código, só o tipo, quando o robô viu e quando avisou.
O texto do aviso vai só pro Telegram: o repositório é público (01/01/2027).
Por isso o "resolvido" sai com a frase curta do RESUMOS. Só grava quando algo
muda.

A volta fica vermelha (e o GitHub manda e-mail) só quando sai aviso novo ou
repetido, ou quando o Telegram recusou o aviso. Assim o e-mail é a reserva
do Telegram, no mesmo ritmo, e não chega um a cada 5 min.
"""
import hashlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import aprovacao

RAIZ = Path(__file__).resolve().parent
ARQUIVO = RAIZ / "avisos.json"
REPETIR = timedelta(hours=12)
ESPERAR_PASSAGEIRO = timedelta(minutes=8)
GUARDAR_EVENTO = timedelta(days=7)  # evento igual dentro desse prazo não avisa de novo
LIMITE = 4000  # o Telegram aceita até 4096 letras por mensagem


# O que dizer quando um problema some, pelo começo do código. {0} é o que vem depois da primeira barra (cliente,
# horário). Só entram aqui os tipos "problema" e "passageiro": evento não tem "resolvido"
RESUMOS = {
    "telegram-ler": "Telegram: não consegui ler os cliques",
    "telegram-erro": "Telegram: erro lendo os cliques",
    "telegram-info": "Telegram: não consegui perguntar se a entrega na caixa está ok",
    "entrega-desligada": "Telegram: a entrega na caixa está desligada",
    "entrega-erro": "Telegram: não está conseguindo entregar na caixa",
    "entrega-conferir": "Telegram: erro conferindo a entrega na caixa",
    "clique-nao-gravado": "Telegram: um clique não foi gravado na fila",
    "lembrete": "{0}: não consegui mandar o lembrete no grupo",
    "prazo": "{0}: erro nos lembretes e no prazo de aprovação",
    "segredo": "{0}: falta o segredo no robô",
    "bm": "{0}: o token da Página (caminho da BM) não serviu",
    "fila": "{0}: erro na fila",
    "pages": "{0}: a arte não estava no ar",
    "estado-gravar": "não consegui gravar o estado do robô",
    "renovacao": "erro na renovação dos tokens",
    "vence": "{0}: vencimento",
}


def resumo(codigo):
    """Frase fixa do aviso, sem nada que veio de fora. Código sem frase aparece ele mesmo"""
    tipo, _, resto = codigo.partition("|")
    return RESUMOS[tipo].format(resto.replace("|", " ")) if tipo in RESUMOS else codigo


def normalizar(a):
    """Aviso antigo (só texto) vira evento. O código é uma marca do texto, que não pode ir pro avisos.json"""
    return a if isinstance(a, dict) else aprovacao.aviso("texto|" + hashlib.sha256(a.encode()).hexdigest()[:12], a)


def pessoas():
    tudo = json.loads((RAIZ / "aprovacao.json").read_text(encoding="utf-8"))
    return tudo.get("_avisos", [])


def link_da_volta():
    if os.environ.get("GITHUB_RUN_ID"):
        return (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                f"{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/{os.environ['GITHUB_RUN_ID']}")
    return None


def montar(novos, repetidos, resolvidos):
    partes = []
    if novos:
        partes.append("Robô de publicação, precisa de atenção:\n" + "\n".join(f"- {t}" for t in novos))
    if repetidos:
        partes.append("Continua sem resolver:\n" + "\n".join(f"- {t}" for t in repetidos))
    if resolvidos:
        partes.append("Resolvido:\n" + "\n".join(f"- {t}" for t in resolvidos))
    link = link_da_volta()
    if link:
        partes.append(f"Registro desta volta: {link}")
    texto = "\n\n".join(partes)
    return texto if len(texto) <= LIMITE else texto[:LIMITE - 20] + "\n(... continua no registro)"


def mandar(texto):
    """Manda pra cada pessoa da lista. Devolve quantas recusaram"""
    lista = pessoas()
    if not lista:
        print('Avisos: ninguém em "_avisos" no aprovacao.json, fica só o e-mail do GitHub')
        return 0
    falhas = 0
    for numero in lista:
        try:
            aprovacao.pedir("sendMessage", chat_id=numero, text=texto)
        except aprovacao.ErroTelegram as e:
            falhas += 1
            # sem o número no registro: o registro é público
            print(f"Avisos: o Telegram recusou mandar pra uma pessoa da lista ({e}). Ela já mandou "
                  f"mensagem pro bot no privado?")
    return falhas


def cuidar(lista, agora, salvar_json):
    """lista: avisos desta volta. salvar_json é o do publicar.py.
    Devolve True quando a volta deve ficar vermelha"""
    atuais = {}
    for a in map(normalizar, lista):
        atuais[a["codigo"]] = a
    registro = json.loads(ARQUIVO.read_text(encoding="utf-8")) if ARQUIVO.exists() else {}
    abertos = registro.setdefault("abertos", {})
    antes = json.dumps(registro, sort_keys=True)
    for r in abertos.values():
        r.pop("texto", None)  # registro de antes de 01/01/2027
    novos, repetidos, resolvidos = [], [], []

    for codigo, a in atuais.items():
        r = abertos.setdefault(codigo, {"tipo": a["tipo"], "visto": agora.isoformat()})
        avisado = r.get("avisado")
        if avisado:
            if a["tipo"] != "evento" and agora - datetime.fromisoformat(avisado) >= REPETIR:
                visto = datetime.fromisoformat(r["visto"])
                repetidos.append(f"{a['texto']} (desde {visto:%d/%m %H:%M})")
                r["avisado"] = agora.isoformat()
            continue
        if a["tipo"] == "passageiro" and agora - datetime.fromisoformat(r["visto"]) < ESPERAR_PASSAGEIRO:
            continue  # espera a próxima volta pra ver se continua
        novos.append(a["texto"])
        r["avisado"] = agora.isoformat()

    for codigo, r in list(abertos.items()):
        if codigo in atuais:
            continue
        if r["tipo"] == "evento":
            if agora - datetime.fromisoformat(r["visto"]) > GUARDAR_EVENTO:
                del abertos[codigo]
            continue
        if r.get("avisado"):
            resolvidos.append(resumo(codigo))
        del abertos[codigo]

    falhas = 0
    if novos or repetidos or resolvidos:
        falhas = mandar(montar(novos, repetidos, resolvidos))
        print(f"Avisos: {len(novos)} novo(s), {len(repetidos)} repetido(s), {len(resolvidos)} resolvido(s)"
              + (" mandados pro Telegram" if pessoas() else "") + (f", {falhas} recusa(s)" if falhas else ""))
    if json.dumps(registro, sort_keys=True) != antes:
        def mudar(d):
            d.clear()
            d.update(registro)
        salvar_json(ARQUIVO, mudar, f"avisos: {len(novos)} novo(s), {len(repetidos)} repetido(s), "
                                    f"{len(resolvidos)} resolvido(s)")
    return bool(novos or repetidos or falhas)
