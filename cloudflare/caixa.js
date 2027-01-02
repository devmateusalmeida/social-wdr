// Caixa de correio do bot de aprovação (passo 7). Roda grátis no Cloudflare
// (Workers & Pages), colado no editor do painel.
//
// O Telegram entrega aqui cada novidade do bot (clique de botão ou mensagem)
// na hora. O Worker guarda no banco, responde "Recebido" pro clique e acorda
// o robô no GitHub. O robô lê a caixa a cada volta e marca como lido o que
// gravou na fila. Sem isto o clique se perde: o Telegram só entrega clique
// pra quem está lendo a caixa do bot naquele momento.
//
// Ligações (Settings > Bindings):
//   BANCO            banco D1 (a tabela se cria sozinha)
// Segredos (Settings > Variables and Secrets, tipo Secret):
//   SEGREDO_WEBHOOK  o mesmo WEBHOOK_SEGREDO de segredos/telegram.env
//   CHAVE_CAIXA      o mesmo CAIXA_CHAVE de segredos/telegram.env e do
//                    segredo TELEGRAM_CAIXA_CHAVE no GitHub
//   GH_DESPERTADOR   chave fine-grained do GitHub, só Actions do repositório
//   TOKEN_BOT        token do bot (o mesmo TELEGRAM_TOKEN de segredos/telegram.env).
//                    Só pro áudio do mês (18/11): a página manda o áudio pra cá
//                    e daqui ele vai pro privado de quem está em AVISAR.
// O "Recebido" do clique vai dentro da resposta ao Telegram, e o webhook é
// ligado do PC (python sistema/telegram.py caixa ligar).
//
// Fluxo novo (22/11): o cliente sai do Telegram. Tabela meses (cria sozinha) com a etapa de cada cliente
// e mês; a página pergunta em GET /estado e o PC grava em POST /estado. Chave da página no fim do link
// (#c= cliente, #w= William). Teste: node sistema/teste_caixa_mes.mjs (MazyOS) e
// python sistema/teste_fluxo_novo.py (ponta a ponta com a página).

const REPOSITORIO = "devmateusalmeida/social-wdr"; // trocar quando passar pra conta da WDR
const GUARDAR_LIDAS = 24 * 3600; // segundos: o descobrir ainda vê o que o robô já leu
const VISITAS = 30; // mensagens de quem não está cadastrado, só pro descobrir (01/01/2027)
const AVISAR = [1874038076]; // quem recebe o áudio do mês no privado (ensaio: só o Mateus)
const AUDIO_MAX = 20 * 1024 * 1024; // o Telegram só deixa o bot baixar até 20 MB
const NOTA_MAX = 600; // texto escrito por post (28/11), o mesmo limite da página
// Quem aprova cada cliente (o mesmo aprovacao.json do robô), lido pelo cliqueDoMes (21/11). Só funciona
// com o repositório público: quando ficar privado, os botões mz/mo respondem "tenta de novo" até a lista
// passar pra uma variável do Worker ou pra VPS.
const CONFIG = `https://raw.githubusercontent.com/${REPOSITORIO}/main/aprovacao.json`;
const PC_SEM_SINAL = 10 * 60; // segundos: a vigia do PC bate em /vivo a cada 2 min

export default {
  async fetch(pedido, env, ctx) {
    const url = new URL(pedido.url);
    try {
      if (pedido.method === "OPTIONS" && ["/audio", "/confirmar", "/estado", "/caixinha", "/caixinha/estado"].includes(url.pathname)) return new Response(null, { status: 204, headers: CORS });
      // caixinha do cliente (28/11): página fixa por cliente, ver a seção "Caixinha" no fim
      if (pedido.method === "POST" && url.pathname === "/caixinha") return await receberCaixinha(pedido, env);
      if (pedido.method === "GET" && url.pathname === "/caixinha/estado") return await estadoCaixinha(env, url);
      if (pedido.method === "GET" && url.pathname === "/caixinha/novos") return await novosCaixinha(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/caixinha/lido") return await lidoCaixinha(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/caixinha/marcar") return await marcarCaixinha(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/caixinha/config") return await configCaixinha(pedido, env);
      if (pedido.method === "GET" && url.pathname === "/caixinha/config") return await verConfigCaixinha(pedido, env, url);
      if (pedido.method === "GET" && url.pathname === "/estado") return await estadoDoMes(pedido, env, url);
      if (pedido.method === "POST" && url.pathname === "/estado") return await gravarEstado(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/confirmar") return await receberConfirmacao(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/audio") return await receberAudio(pedido, env);
      if (pedido.method === "GET" && url.pathname === "/audios") return await listarAudios(pedido, env);
      if (pedido.method === "GET" && url.pathname === "/respostas") return await listarRespostas(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/respostas/lido") return await respostaLida(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/audios/lido") return await audioLido(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/vivo") return await sinalDoPc(pedido, env);
      if (pedido.method === "POST" && url.pathname === "/telegram") return await doTelegram(pedido, env, ctx);
      if (pedido.method === "GET" && url.pathname === "/caixa") return await abrirCaixa(pedido, env, url);
      if (pedido.method === "POST" && url.pathname === "/lido") return await marcarLido(pedido, env);
      if (pedido.method === "GET" && url.pathname === "/") return new Response("Caixa do bot de aprovação no ar.");
    } catch (e) {
      // erro vira 500: o Telegram tenta entregar de novo, o robô tenta na próxima volta.
      // Com CORS (23/12): sem ele a página só via "Load failed", igual a internet caindo, e não "código 500"
      console.log("erro: " + e);
      return new Response("erro", { status: 500, headers: CORS });
    }
    return new Response("nada aqui", { status: 404 });
  },
};

// Entrega do Telegram. Só vale com o segredo do webhook no cabeçalho.
async function doTelegram(pedido, env, ctx) {
  if (!confere(pedido.headers.get("X-Telegram-Bot-Api-Secret-Token"), env.SEGREDO_WEBHOOK)) {
    return new Response("não", { status: 401 });
  }
  const novidade = await pedido.json();
  if (!Number.isInteger(novidade.update_id)) return new Response("ok");
  // botões da pergunta do áudio do mês (mz| e mo|): resolvidos aqui, o robô nem fica sabendo
  const dadosClique = novidade.callback_query && String(novidade.callback_query.data || "");
  if (/^m[zo]\|/.test(dadosClique)) return await cliqueDoMes(novidade.callback_query, env);
  if (/^rf\|/.test(dadosClique)) return await cliqueRefacao(novidade.callback_query, env);
  if (/^c[xs]\|/.test(dadosClique)) return await cliqueCaixinha(novidade.callback_query, env);
  await preparar(env);
  // mensagem de grupo ou pessoa que não está no aprovacao.json (01/01/2027): o robô não precisa dela, então não entra
  // na fila dele. Fica à parte, só as últimas, pro telegram.py descobrir cadastrar grupo novo. Clique entra sempre:
  // só existe em mensagem do próprio bot, e o robô confere o grupo e a pessoa.
  if (!novidade.callback_query && !(await conhecido(novidade))) {
    await env.BANCO.batch([
      env.BANCO.prepare("INSERT OR IGNORE INTO visitas (id, recebido, dados) VALUES (?, ?, ?)")
        .bind(novidade.update_id, agora(), JSON.stringify(novidade)),
      env.BANCO.prepare("DELETE FROM visitas WHERE recebido < ? OR id NOT IN (SELECT id FROM visitas ORDER BY id DESC LIMIT ?)")
        .bind(agora() - GUARDAR_LIDAS, VISITAS)]);
    return new Response("ok");
  }
  // a mesma novidade entregue duas vezes fica uma só (o número é a chave)
  await env.BANCO.prepare("INSERT OR IGNORE INTO caixa (id, recebido, dados) VALUES (?, ?, ?)")
    .bind(novidade.update_id, agora(), JSON.stringify(novidade)).run();
  const clique = novidade.callback_query;
  if (!clique) return new Response("ok");
  ctx.waitUntil(acordarRobo(env));
  return Response.json({
    method: "answerCallbackQuery",
    callback_query_id: clique.id,
    // janela com OK (17/11): o aviso pequeno passava despercebido e a pessoa clicava de novo antes da confirmação
    text: "Recebido! Em até 1 minuto esta mensagem muda pra mostrar a decisão. Não precisa clicar de novo.",
    show_alert: true,
  });
}

// A conversa é de um grupo cadastrado, ou de alguém da lista no privado? Sem conseguir ler a lista, conta como
// conhecido: a mensagem entra na fila do robô, como sempre foi, e nada se perde.
async function conhecido(novidade) {
  const chat = ((novidade.message || {}).chat || {}).id;
  if (chat === undefined) return false;
  try {
    const r = await fetch(CONFIG, { cf: { cacheTtl: 60 } });
    if (!r.ok) throw new Error("status " + r.status);
    const lista = await r.json();
    const ids = new Set((lista._avisos || []).map(String));
    for (const c of Object.values(lista)) {
      if (!c || typeof c !== "object" || Array.isArray(c)) continue;
      ids.add(String(c.grupo));
      for (const n of Array.isArray(c.aprovadores) ? c.aprovadores : Object.keys(c.aprovadores || {})) ids.add(String(n));
    }
    return ids.has(String(chat));
  } catch (e) {
    console.log("não li o aprovacao.json pra conferir a conversa: " + e);
    return true;
  }
}

// Robô e descobrir. ?tudo=1 traz também o que já foi lido nas últimas 24 h e as visitas (quem não está cadastrado).
async function abrirCaixa(pedido, env, url) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  await preparar(env);
  const tudo = url.searchParams.get("tudo") === "1";
  const { results } = await env.BANCO.prepare(
    `SELECT dados FROM caixa ${tudo ? "" : "WHERE lido = 0"} ORDER BY id LIMIT 100`).all();
  const visitas = tudo ? (await env.BANCO.prepare("SELECT dados FROM visitas ORDER BY id").all()).results : [];
  return Response.json([...results, ...visitas].map((r) => JSON.parse(r.dados)));
}

// O robô manda os números que gravou na fila: {"ids": [..]}
async function marcarLido(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const { ids } = await pedido.json();
  if (!Array.isArray(ids) || !ids.every(Number.isInteger)) return new Response("ids errados", { status: 400 });
  await preparar(env);
  const passos = ids.map((id) => env.BANCO.prepare("UPDATE caixa SET lido = ? WHERE id = ?").bind(agora(), id));
  passos.push(env.BANCO.prepare("DELETE FROM caixa WHERE lido > 0 AND lido < ?").bind(agora() - GUARDAR_LIDAS));
  await env.BANCO.batch(passos);
  return Response.json({ ok: true });
}

// Mesmo pedido que o cron-job.org faz a cada 5 min. Se falhar, ele cobre.
async function acordarRobo(env) {
  const r = await fetch(`https://api.github.com/repos/${REPOSITORIO}/actions/workflows/publicar.yml/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_DESPERTADOR}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "caixa-aprovacao",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  if (r.status !== 204) console.log(`não acordei o robô (${r.status}), o despertador de 5 min cobre`);
}

async function preparar(env) {
  // lido = 0: ainda não lido; senão, a hora em que o robô leu
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS caixa (id INTEGER PRIMARY KEY, recebido INTEGER NOT NULL, " +
    "lido INTEGER NOT NULL DEFAULT 0, dados TEXT NOT NULL)").run();
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS visitas (id INTEGER PRIMARY KEY, recebido INTEGER NOT NULL, " +
    "dados TEXT NOT NULL)").run();
}

function autorizado(pedido, env) {
  return confere((pedido.headers.get("Authorization") || "").replace(/^Bearer /, ""), env.CHAVE_CAIXA);
}

// compara sem dar pista de quantas letras acertou
function confere(recebido, certo) {
  if (!recebido || !certo) return false;
  const a = new TextEncoder().encode(recebido);
  const b = new TextEncoder().encode(certo);
  return a.byteLength === b.byteLength && crypto.subtle.timingSafeEqual(a, b);
}

function agora() {
  return Math.floor(Date.now() / 1000);
}

// ---------- Áudio do mês (18/11) ----------
// A página do mês (GitHub Pages) manda: cliente, mes, chave, duracao, marcas
// (JSON com qual post estava na tela em cada segundo) e o áudio. A chave é
// HMAC de "cliente|mes" com a CHAVE_CAIXA, gerada pelo montar.py: só a página
// daquele cliente e mês consegue mandar.

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

function respostaPagina(corpo, status = 200) {
  return new Response(JSON.stringify(corpo), { status, headers: { ...CORS, "Content-Type": "application/json" } });
}

// papel "c" (cliente): HMAC de "cliente|mes", igual desde 18/11. Papel "w" (William, fluxo novo de 22/11):
// HMAC de "cliente|mes|w", outra chave, então o link do cliente não serve pra revisão do William.
// versao (02/01/2027): sobe no mes.py trocar-links e entra no fim do texto, então o link velho morre. Na 1 o texto é o
// de sempre: nenhum link que já existia mudou.
async function versaoDoLink(env, cliente, mes) {
  const ler = () => env.BANCO.prepare("SELECT versao FROM meses WHERE cliente = ? AND mes = ?").bind(cliente, mes).first();
  let r;
  try { r = await ler(); } catch (e) { await prepararMeses(env); r = await ler(); }   // banco ainda sem a coluna
  return (r && r.versao) || 1;
}

async function chaveDaPagina(env, cliente, mes, papel = "c") {
  const versao = await versaoDoLink(env, cliente, mes);
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(env.CHAVE_CAIXA),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const texto = cliente + "|" + mes + (papel === "w" ? "|w" : "") + (versao > 1 ? "|v" + versao : "");
  const assinatura = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(texto));
  return [...new Uint8Array(assinatura)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

const papelDe = (v) => (String(v || "c") === "w" ? "w" : "c");

// Tira <falas> e <caixinha> até não sobrar nenhuma (02/01/2027): numa passada só, uma dentro da outra deixava a de
// fora inteira. Corta antes, pra texto gigante não prender o Worker.
function semMarcas(t, maximo) {
  let antes = null;
  t = String(t || "").slice(0, maximo * 3);
  while (t !== antes) { antes = t; t = t.replace(/<\s*\/?\s*(falas|caixinha)\s*\/?\s*>/gi, ""); }
  return t.trim().slice(0, maximo);
}

const mmss = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");

async function receberAudio(pedido, env) {
  const form = await pedido.formData();
  const cliente = String(form.get("cliente") || "");
  const mes = String(form.get("mes") || "");
  const papel = papelDe(form.get("papel"));
  if (!/^[a-z0-9-]{1,40}$/.test(cliente) || !/^\d{4}-\d{2}$/.test(mes)) return respostaPagina({ erro: "pedido errado" }, 400);
  if (!confere(String(form.get("chave") || ""), await chaveDaPagina(env, cliente, mes, papel))) return respostaPagina({ erro: "não" }, 401);
  // fluxo novo (22/11): mês aberto pelo mes.py. Sem linha em meses é a página antiga do aloe (18/11), que segue igual.
  const m = await lerMes(env, cliente, mes);
  if (!m && papel === "w") return respostaPagina({ erro: "mês não aberto" }, 404);
  // envio (28/11): um id por pacote, o mesmo no "Tentar de novo". Já recebido: devolve o estado e não repete nada.
  const envio = String(form.get("envio") || "");
  if (envio && !/^[A-Za-z0-9.-]{8,64}$/.test(envio)) return respostaPagina({ erro: "pedido errado" }, 400);
  if (envio) {
    await prepararAudios(env);
    const ja = await env.BANCO.prepare("SELECT id FROM audios WHERE envio = ?").bind(envio).first();
    if (ja) return respostaPagina({ ok: true, ja: true, estado: m ? publico(m, papel) : undefined });
  }
  if (m && !podeAgir(m, papel)) return respostaPagina({ erro: "fora de hora", estado: publico(m, papel) }, 409);
  // texto escrito no post (28/11, pedido do William): vem junto do áudio ou sozinho
  let notas = [];
  if (form.get("notas")) {
    try { notas = JSON.parse(String(form.get("notas"))); } catch { notas = null; }
    if (!Array.isArray(notas) || notas.length > 60 || !notas.every((n) => n && /^\d{4}-\d{2}-\d{2}$/.test(String(n.post || ""))
      && typeof n.texto === "string")) return respostaPagina({ erro: "texto errado" }, 400);
    // o texto vai pro resumo do Claude dentro de <falas>: a tag não pode vir de fora
    notas = notas.map((n) => ({ post: n.post, texto: semMarcas(n.texto, NOTA_MAX) }))
      .filter((n) => n.texto);
  }
  // aba velha: texto escrito numa rodada que já passou era sobre outra versão dos posts
  if (m && notas.length && Number(form.get("rodada")) !== m.rodada) {
    return respostaPagina({ erro: "a página mudou", estado: publico(m, papel) }, 409);
  }
  const audio = form.get("audio");
  const temAudio = !!audio && typeof audio !== "string" && audio.size > 0;
  if (!temAudio && !notas.length) return respostaPagina({ erro: "sem áudio" }, 400);
  if (temAudio && audio.size > AUDIO_MAX) return respostaPagina({ erro: "áudio grande demais" }, 413);
  let marcas;
  try { marcas = JSON.parse(String(form.get("marcas") || "[]")); } catch { marcas = null; }
  if (!Array.isArray(marcas) || marcas.length > 1000) return respostaPagina({ erro: "marcas erradas" }, 400);
  for (const x of marcas) if (x && typeof x.nome === "string") x.nome = semMarcas(x.nome, 120);   // também vai pro resumo
  const duracao = temAudio ? Number(form.get("duracao")) || 0 : 0;

  // linha do tempo legível pra mensagem
  const linhas = [];
  for (let k = 0; k < marcas.length - 1; k++) {
    const a = marcas[k], b = marcas[k + 1];
    if (b.t - a.t < 0.8) continue;
    linhas.push(mmss(a.t) + " a " + mmss(b.t) + "  " + String(a.nome || "").slice(0, 80));
  }
  const tipo = temAudio ? audio.type || "audio/webm" : "";
  const ext = tipo.includes("mp4") ? "m4a" : tipo.includes("ogg") ? "ogg" : "webm";
  const aviso = await avisoDoPc(env).catch(() => "");
  const quem = m ? (papel === "w" ? " (do William)" : " (do cliente)") : "";
  const escrito = notas.map((n) => n.post.slice(8, 10) + "/" + n.post.slice(5, 7) + ": " + n.texto).join("\n");
  const texto = aviso + (temAudio
    ? `Áudio do mês${quem}: ${cliente}, ${mes} (${mmss(duracao)})\n\n` + linhas.join("\n")
    : `Texto do mês${quem}: ${cliente}, ${mes}`);

  let arquivo = "";
  for (const chat of AVISAR) {
    let j;
    if (temAudio) {
      const corpo = new FormData();
      corpo.append("chat_id", String(chat));
      corpo.append("document", new File([audio], `${cliente}-${mes}.${ext}`, { type: tipo }));
      corpo.append("caption", texto.slice(0, 1000));
      j = await (await fetch(`https://api.telegram.org/bot${env.TOKEN_BOT}/sendDocument`, { method: "POST", body: corpo })).json();
      if (j.ok) arquivo = arquivo || j.result.document.file_id;
    }
    // o escrito vai numa mensagem própria (a legenda do arquivo tem limite de 1000 letras)
    if ((!temAudio || j.ok) && escrito) {
      j = await (await fetch(`https://api.telegram.org/bot${env.TOKEN_BOT}/sendMessage`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: chat, text: ((temAudio ? "Escrito junto do áudio:\n\n" : texto + "\n\n") + escrito).slice(0, 4000) }),
      })).json();
    }
    if (!j || !j.ok) {
      console.log("Telegram recusou o envio: " + JSON.stringify(j).slice(0, 300));
      return respostaPagina({ erro: "não consegui entregar" }, 502);
    }
  }

  await prepararAudios(env);
  let novo;
  try {
    novo = await env.BANCO.prepare("INSERT INTO audios (recebido, cliente, mes, duracao, marcas, arquivo, tipo, papel, notas, envio) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
      .bind(agora(), cliente, mes, duracao, JSON.stringify(marcas), arquivo, tipo, papel, JSON.stringify(notas), envio || null).run();
  } catch (e) {
    // dois toques ao mesmo tempo com o mesmo envio: o índice único segura o segundo
    if (envio && /UNIQUE/i.test(String(e))) return respostaPagina({ ok: true, ja: true, estado: m ? publico(await lerMes(env, cliente, mes), papel) : undefined });
    throw e;
  }
  if (!m) return respostaPagina({ ok: true });
  // a página passa a mostrar "Ouvindo seu áudio..." até o PC gravar a lista ou a pergunta.
  // anterior: o PC precisa saber se a lista desta rodada ainda estava aberta (áudio novo soma com ela).
  const rodada = Number((novo.meta || {}).last_row_id) || m.rodada + 1;
  const campos = { etapa: "ouvindo", rodada, anterior: m.etapa === "ouvindo" ? m.anterior : { etapa: m.etapa, rodada: m.rodada } };
  await gravarMes(env, cliente, mes, campos);
  return respostaPagina({ ok: true, estado: publico(await lerMes(env, cliente, mes), papel) });
}

// Cliente confirma na página: etapa "lista" (o Entendi assim está certo) ou
// "final" (as versões novas ficaram certas). Avisa no privado e guarda.
// Fala vaga (19/11): "zero" (faz outro do zero, com o post) e "outros" (os
// outros posts estão ok) vêm dos botões da pergunta no grupo.
// "nada" (23/11): "Não pedi nada nesse", a fala caiu no post errado e ele sai da lista.
const ETAPAS = {
  lista: "confirmou a lista de ajustes", final: "confirmou que ficou tudo certo",
  zero: "pediu outro do zero", outros: "disse que os outros posts estão ok",
  nada: "disse que não pediu nada",
};

async function receberConfirmacao(pedido, env) {
  const form = await pedido.formData();
  const cliente = String(form.get("cliente") || "");
  const mes = String(form.get("mes") || "");
  const etapa = String(form.get("etapa") || "");
  const papel = papelDe(form.get("papel"));
  if (!/^[a-z0-9-]{1,40}$/.test(cliente) || !/^\d{4}-\d{2}$/.test(mes) || !(ETAPAS[etapa] || etapa === "liberar")) return respostaPagina({ erro: "pedido errado" }, 400);
  if (!confere(String(form.get("chave") || ""), await chaveDaPagina(env, cliente, mes, papel))) return respostaPagina({ erro: "não" }, 401);
  const post = String(form.get("post") || "");
  if (post && !/^\d{4}-\d{2}-\d{2}$/.test(post)) return respostaPagina({ erro: "pedido errado" }, 400);
  if ((etapa === "zero" || etapa === "nada") && !post) return respostaPagina({ erro: "pedido errado" }, 400);
  const m = await lerMes(env, cliente, mes);
  if (m) return await confirmarNoMes(env, m, papel, etapa, post, Number(form.get("rodada")));
  if (papel === "w" || etapa === "liberar") return respostaPagina({ erro: "mês não aberto" }, 404);
  const hora = new Date().toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short" });
  const texto = `${cliente} (${mes}): o cliente ${ETAPAS[etapa]}${post ? " pro post " + post : ""}, em ${hora}.`;
  for (const chat of AVISAR) {
    const r = await fetch(`https://api.telegram.org/bot${env.TOKEN_BOT}/sendMessage`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: chat, text: texto }),
    });
    if (!(await r.json()).ok) return respostaPagina({ erro: "não consegui avisar" }, 502);
  }
  await prepararRespostas(env);
  await env.BANCO.prepare("INSERT INTO respostas (recebido, cliente, mes, etapa, post) VALUES (?, ?, ?, ?, ?)")
    .bind(agora(), cliente, mes, etapa, post || null).run();
  return respostaPagina({ ok: true });
}

// Script do PC (depois o robô): áudios ainda não transcritos. Um de cada cliente por vez (01/01/2027): quem manda
// muitos não ocupa os 20 lugares dos outros. Dentro do mesmo cliente segue a ordem de chegada.
async function listarAudios(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  await prepararAudios(env);
  const { results } = await env.BANCO.prepare(
    "SELECT id, recebido, cliente, mes, duracao, marcas, arquivo, tipo, papel, notas FROM (SELECT *, " +
    "ROW_NUMBER() OVER (PARTITION BY cliente ORDER BY id) AS vez FROM audios WHERE lido = 0) ORDER BY vez, id LIMIT 20").all();
  return Response.json(results.map((r) => ({ ...r, marcas: JSON.parse(r.marcas), notas: JSON.parse(r.notas || "[]") })));
}

async function audioLido(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const { ids } = await pedido.json();
  if (!Array.isArray(ids) || !ids.every(Number.isInteger)) return new Response("ids errados", { status: 400 });
  await prepararAudios(env);
  await env.BANCO.batch(ids.map((id) => env.BANCO.prepare("UPDATE audios SET lido = ? WHERE id = ?").bind(agora(), id)));
  return Response.json({ ok: true });
}

async function prepararAudios(env) {
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS audios (id INTEGER PRIMARY KEY AUTOINCREMENT, recebido INTEGER NOT NULL, " +
    "cliente TEXT NOT NULL, mes TEXT NOT NULL, duracao REAL, marcas TEXT NOT NULL, arquivo TEXT NOT NULL, tipo TEXT, " +
    "lido INTEGER NOT NULL DEFAULT 0)").run();
  // papel (22/11): quem gravou, "c" cliente ou "w" William. Acrescenta uma vez (dá erro se já existe).
  try { await env.BANCO.prepare("ALTER TABLE audios ADD COLUMN papel TEXT NOT NULL DEFAULT 'c'").run(); } catch (e) { /* já existe */ }
  // notas (28/11): texto escrito por post, JSON [{post, texto}]; envio: id do pacote, contra toque duplo
  try { await env.BANCO.prepare("ALTER TABLE audios ADD COLUMN notas TEXT NOT NULL DEFAULT '[]'").run(); } catch (e) { /* já existe */ }
  try { await env.BANCO.prepare("ALTER TABLE audios ADD COLUMN envio TEXT").run(); } catch (e) { /* já existe */ }
  await env.BANCO.prepare("CREATE UNIQUE INDEX IF NOT EXISTS audios_envio ON audios (envio)").run();
}

// Respostas da página (confirmações e botões da pergunta) que o script do PC ainda não leu.
async function listarRespostas(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  await prepararRespostas(env);
  const { results } = await env.BANCO.prepare(
    "SELECT id, recebido, cliente, mes, etapa, post, origem FROM respostas WHERE lido = 0 ORDER BY id LIMIT 50").all();
  return Response.json(results);
}

async function respostaLida(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const { ids } = await pedido.json();
  if (!Array.isArray(ids) || !ids.every(Number.isInteger)) return new Response("ids errados", { status: 400 });
  await prepararRespostas(env);
  await env.BANCO.batch(ids.map((id) => env.BANCO.prepare("UPDATE respostas SET lido = ? WHERE id = ?").bind(agora(), id)));
  return Response.json({ ok: true });
}

// A tabela nasceu em 18/11 sem post e sem lido: acrescenta as colunas uma vez (dá erro se já existem).
async function prepararRespostas(env) {
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS respostas (id INTEGER PRIMARY KEY AUTOINCREMENT, recebido INTEGER NOT NULL, " +
    "cliente TEXT NOT NULL, mes TEXT NOT NULL, etapa TEXT NOT NULL)").run();
  for (const coluna of ["post TEXT", "lido INTEGER NOT NULL DEFAULT 0", "origem TEXT"]) {
    try { await env.BANCO.prepare("ALTER TABLE respostas ADD COLUMN " + coluna).run(); } catch (e) { /* já existe */ }
  }
}

// ---------- Pergunta da fala vaga (19/11): cliques direto no Telegram ----------
// mz|cliente|mes|post|fim   Faz outro do zero (fim=1: ele já disse "o restante está tudo certo")
// mo|cliente|mes            Sim, os outros posts estão certos
// Guarda em respostas (o script do PC lê), avisa no privado e muda a mensagem na hora.
async function cliqueDoMes(clique, env) {
  const partes = clique.data.split("|");
  const [tipo, cliente, mes] = partes;
  const post = tipo === "mz" ? partes[3] : "";
  const fim = partes[4] === "1";
  const msg = clique.message || {};
  const responder = (texto) => Response.json({ method: "answerCallbackQuery", callback_query_id: clique.id, text: texto, show_alert: true });
  if (!/^[a-z0-9-]{1,40}$/.test(cliente || "") || !/^\d{4}-\d{2}$/.test(mes || "") ||
      (tipo === "mz" && !/^\d{4}-\d{2}-\d{2}$/.test(post)) || !msg.chat) return responder("Botão antigo, não deu pra usar.");
  const etapa = tipo === "mz" ? "zero" : "outros";
  const origem = msg.chat.id + ":" + msg.message_id;

  // só vale clique de quem aprova esse cliente, no grupo dele (ou no privado de AVISAR, no ensaio),
  // igual ao Aprovar do robô (21/11). Sem conseguir ler a lista, não grava nada e pede pra tentar de novo.
  let cfg;
  try {
    const r = await fetch(CONFIG, { cf: { cacheTtl: 60 } });
    if (!r.ok) throw new Error("status " + r.status);
    cfg = (await r.json())[cliente];
  } catch (e) {
    console.log("não li o aprovacao.json: " + e);
    return responder("Não consegui conferir agora. Tenta de novo em 1 minuto.");
  }
  const quem = String((clique.from || {}).id || "");
  const lugarCerto = cfg && (msg.chat.id === cfg.grupo || AVISAR.includes(msg.chat.id));
  // aprovadores hoje é {número: nome}; o lembrete de 07/11 tira os nomes (lista ou nome vazio): vale qualquer um
  const ap = cfg ? cfg.aprovadores : null;
  const aprova = Array.isArray(ap) ? ap.map(String).includes(quem) : !!ap && Object.prototype.hasOwnProperty.call(ap, quem);
  if (!lugarCerto || !aprova) {
    const nome = (clique.from || {}).first_name || "Alguém";
    const botao = tipo === "mz" ? "Faz outro do zero" : "Sim, estão certos";
    for (const chat of AVISAR) {
      await telegram(env, "sendMessage", { chat_id: chat,
        text: `${cliente} (${mes}): ${nome} (${quem}) clicou em ${botao}, mas não está na lista de aprovadores desse cliente ` +
          `(ou o botão estava fora do grupo dele). Não valeu.` });
    }
    return responder("Só quem está na lista de aprovadores pode clicar aqui.");
  }

  // clique duplo antes de a mensagem mudar: registra uma vez só
  await prepararRespostas(env);
  const ja = await env.BANCO.prepare("SELECT id FROM respostas WHERE origem = ? AND etapa = ? AND IFNULL(post, '') = ?")
    .bind(origem, etapa, post).first();
  if (!ja) {
    await env.BANCO.prepare("INSERT INTO respostas (recebido, cliente, mes, etapa, post, origem) VALUES (?, ?, ?, ?, ?, ?)")
      .bind(agora(), cliente, mes, etapa, post || null, origem).run();
    const hora = new Date().toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short" });
    const aviso = await avisoDoPc(env).catch(() => "");
    for (const chat of AVISAR) {
      await telegram(env, "sendMessage", { chat_id: chat,
        text: aviso + `${cliente} (${mes}): o cliente ${ETAPAS[etapa]}${post ? " pro post " + post : ""}, em ${hora} (botão do grupo).` });
    }
  }

  // a mensagem muda: tira os botões desse post; no último, pergunta dos outros ou fecha
  const linhas = ((msg.reply_markup || {}).inline_keyboard || []);
  const urlGravar = (linhas.flat().find((b) => b.url) || {}).url || "";
  const pagina = urlGravar.split("&d=")[0];
  const texto = msg.text || "";
  const FECHO = "Combinado! Te avisamos aqui quando o post novo ficar pronto.";
  let novo, botoes = [];
  if (tipo === "mz") {
    const resto = linhas.filter((l) => !l.some((b) => (b.url || "").includes("post=" + post) || (b.callback_data || "").includes("|" + post + "|")));
    if (resto.length) {
      novo = texto + "\n\nCombinado: o post de " + post.slice(8, 10) + "/" + post.slice(5, 7) + " vai ser refeito do zero.";
      botoes = resto;
    } else if (!fim) {
      novo = texto + "\n\nCombinado, vamos refazer do zero, com outra ideia.\n\nE os outros posts, estão certos?";
      botoes = [[{ text: "Sim, estão certos", callback_data: `mo|${cliente}|${mes}` }]];
      if (pagina) botoes.push([{ text: "Quero mudar outro", url: pagina }]);
    } else {
      novo = texto + "\n\n" + FECHO;
    }
  } else {
    novo = texto + "\n\n" + FECHO;
  }
  if (!ja || linhas.length) {
    await telegram(env, "editMessageText", { chat_id: msg.chat.id, message_id: msg.message_id, text: novo.slice(0, 4000),
      reply_markup: { inline_keyboard: botoes } });
  }
  return responder(tipo === "mz" ? "Combinado! Vamos refazer esse post do zero." : "Combinado! Os outros ficam como estão.");
}

// ---------- Mês no fluxo novo (22/11) ----------
// O cliente sai do Telegram. O mes.py (PC) abre o mês na fase "william" (ele revisa pelo link com #w=),
// depois vem "cliente" (o William manda o link com #c= pelo WhatsApp) e "fechado" (aprovado). A etapa de cada
// cliente e mês fica aqui: a página pergunta a cada poucos segundos e mostra; o PC (audio_mes.py, mes.py) grava.
// Etapas: gravar, ouvindo (áudio chegou), pergunta (fala vaga), processando (respondeu a pergunta, o PC
// decide), lista (Entendi assim), ajustando (Mateus refazendo), versoes (Ajustes prontos), fechado.
const CAMPOS_MES = ["fase", "etapa", "rodada", "ajustes", "vagos", "frase", "outros", "trocas", "antes", "anterior",
  "nome", "mes_nome", "william", "whatsapp", "link_william", "fechado_em", "total", "link_cliente", "versao"];
const JSON_MES = { ajustes: "[]", vagos: "[]", trocas: "{}", antes: "{}", anterior: "{}" };
const FASES = ["william", "cliente", "fechado"];
const ETAPAS_MES = ["gravar", "ouvindo", "pergunta", "processando", "lista", "ajustando", "versoes", "fechado"];
const QUEM = { c: "o cliente", w: "o William" };

async function prepararMeses(env) {
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS meses (cliente TEXT NOT NULL, mes TEXT NOT NULL, " +
    "fase TEXT NOT NULL DEFAULT 'william', etapa TEXT NOT NULL DEFAULT 'gravar', rodada INTEGER NOT NULL DEFAULT 0, " +
    "ajustes TEXT NOT NULL DEFAULT '[]', vagos TEXT NOT NULL DEFAULT '[]', frase INTEGER NOT NULL DEFAULT 0, " +
    "outros INTEGER NOT NULL DEFAULT 0, trocas TEXT NOT NULL DEFAULT '{}', antes TEXT NOT NULL DEFAULT '{}', " +
    "anterior TEXT NOT NULL DEFAULT '{}', nome TEXT, mes_nome TEXT, william TEXT, whatsapp TEXT, link_william TEXT, " +
    "fechado_em INTEGER, total INTEGER, atualizado INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (cliente, mes))").run();
  // link_cliente (28/11): a caixinha mostra "Dezembro espera tua aprovação" com o botão pro link do mês
  try { await env.BANCO.prepare("ALTER TABLE meses ADD COLUMN link_cliente TEXT").run(); } catch (e) { /* já existe */ }
  // versao (02/01/2027): a dos links do mês, ver chaveDaPagina
  try { await env.BANCO.prepare("ALTER TABLE meses ADD COLUMN versao INTEGER NOT NULL DEFAULT 1").run(); } catch (e) { /* já existe */ }
}

async function lerMes(env, cliente, mes) {
  await prepararMeses(env);
  const r = await env.BANCO.prepare("SELECT * FROM meses WHERE cliente = ? AND mes = ?").bind(cliente, mes).first();
  if (!r) return null;
  for (const [k, vazio] of Object.entries(JSON_MES)) {
    try { r[k] = JSON.parse(r[k] || vazio); } catch (e) { r[k] = JSON.parse(vazio); }
  }
  return r;
}

// se = {etapa, rodada}: só grava se o mês ainda está ali (toque duplo, PC e página ao mesmo tempo). Devolve se gravou.
async function gravarMes(env, cliente, mes, campos, se = null) {
  await prepararMeses(env);
  await env.BANCO.prepare("INSERT OR IGNORE INTO meses (cliente, mes) VALUES (?, ?)").bind(cliente, mes).run();
  const nomes = Object.keys(campos).filter((k) => CAMPOS_MES.includes(k));
  const valores = nomes.map((k) => {
    const v = campos[k];
    if (k in JSON_MES) return JSON.stringify(v ?? JSON.parse(JSON_MES[k]));
    return typeof v === "boolean" ? (v ? 1 : 0) : v ?? null;
  });
  let sql = "UPDATE meses SET " + nomes.map((n) => n + " = ?").concat(["atualizado = ?"]).join(", ") + " WHERE cliente = ? AND mes = ?";
  const args = [...valores, agora(), cliente, mes];
  if (se) { sql += " AND etapa = ? AND rodada = ?"; args.push(se.etapa, se.rodada); }
  const r = await env.BANCO.prepare(sql).bind(...args).run();
  return ((r.meta || {}).changes ?? 1) > 0;
}

// mês fechado não reabre (22/11, Mateus): depois do aprovado, ninguém grava nem toca mais
function podeAgir(m, papel) {
  return papel === "w" ? m.fase === "william" : m.fase === "cliente";
}

// o que a página vê. O cliente não vê nada enquanto o William revisa; o número do cliente só vai pro William.
function publico(m, papel) {
  if (!m) return { fase: "sem" };
  if (papel === "c" && m.fase === "william") return { fase: "preparando", etapa: "preparando", rodada: 0, mes_nome: m.mes_nome };
  const e = { fase: m.fase, etapa: m.etapa, rodada: m.rodada, ajustes: m.ajustes, vagos: m.vagos, frase: !!m.frase,
    outros: !!m.outros, trocas: m.trocas, antes: m.antes, fechado_em: m.fechado_em, atualizado: m.atualizado,
    nome: m.nome, mes_nome: m.mes_nome, total: m.total };
  if (papel === "w") e.whatsapp = m.whatsapp || "";
  return e;
}

const validoMes = (cliente, mes) => /^[a-z0-9-]{1,40}$/.test(cliente) && /^\d{4}-\d{2}$/.test(mes);

// GET /estado: a página (chave do papel) ou o PC (Authorization) pergunta em que etapa o mês está.
async function estadoDoMes(pedido, env, url) {
  const cliente = url.searchParams.get("cliente") || "";
  const mes = url.searchParams.get("mes") || "";
  if (!validoMes(cliente, mes)) return respostaPagina({ erro: "pedido errado" }, 400);
  if (autorizado(pedido, env)) return Response.json(await lerMes(env, cliente, mes));
  const papel = papelDe(url.searchParams.get("papel"));
  if (!confere(url.searchParams.get("chave") || "", await chaveDaPagina(env, cliente, mes, papel))) return respostaPagina({ erro: "não" }, 401);
  const m = await lerMes(env, cliente, mes);
  if (!m) return respostaPagina({ fase: "sem" }, 404);
  const e = publico(m, papel);
  // mês aprovado (28/11): a tela de aprovado pergunta "e pro mês que vem?" e oferece a caixinha do cliente
  if (papel === "c" && m.fase === "fechado") {
    const cx = await lerCaixinha(env, cliente).catch(() => null);
    if (cx && cx.pagina) e.caixinha = cx.pagina + "#c=" + await chaveCaixinha(env, cliente, cx.versao);
    else if (cx) e.caixinha = "";
  }
  return respostaPagina(e);
}

// POST /estado (só o PC): {cliente, mes, ...campos, se?: {etapa, rodada}, apagar?: true}
async function gravarEstado(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const c = await pedido.json();
  if (!validoMes(c.cliente || "", c.mes || "")) return new Response("pedido errado", { status: 400 });
  if ((c.fase && !FASES.includes(c.fase)) || (c.etapa && !ETAPAS_MES.includes(c.etapa))) return new Response("fase ou etapa errada", { status: 400 });
  if ("versao" in c && !(Number.isInteger(c.versao) && c.versao >= 1)) return new Response("versão errada", { status: 400 });
  if (c.apagar) {
    await prepararMeses(env);
    await env.BANCO.prepare("DELETE FROM meses WHERE cliente = ? AND mes = ?").bind(c.cliente, c.mes).run();
    return Response.json({ ok: true });
  }
  const gravou = await gravarMes(env, c.cliente, c.mes, c, c.se || null);
  return Response.json({ ok: gravou, estado: await lerMes(env, c.cliente, c.mes) });
}

function horaBR() {
  return new Date().toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short" });
}

// toques na página: lista (Tá certo), final (Ficou tudo certo), liberar (Está tudo certo sem gravar), zero e outros
// (pergunta da fala vaga). Toque repetido ou de aba velha devolve o estado de agora, sem gravar de novo.
async function confirmarNoMes(env, m, papel, etapa, post, rodada) {
  const mudou = (atual) => respostaPagina({ erro: "a página mudou", estado: publico(atual, papel) }, 409);
  const voltar = async (extra = {}) => respostaPagina({ ok: true, ...extra, estado: publico(await lerMes(env, m.cliente, m.mes), papel) });
  // toque repetido no aprovar depois de fechado: só devolve o estado
  if (papel === "c" && m.fase === "fechado" && (etapa === "final" || etapa === "liberar")) return voltar({ ja: true });
  if (!podeAgir(m, papel)) return mudou(m);
  const hora = horaBR();
  const titulo = `${m.nome || m.cliente} (${m.mes_nome || m.mes})`;
  const se = { etapa: m.etapa, rodada: m.rodada };

  if (etapa === "lista") {
    if (m.etapa === "ajustando" && m.rodada === rodada) return voltar({ ja: true });
    if (m.etapa !== "lista" || m.rodada !== rodada) return mudou(m);
    if (!(await gravarMes(env, m.cliente, m.mes, { etapa: "ajustando" }, se))) return mudou(await lerMes(env, m.cliente, m.mes));
    await registrar(env, m, etapa, null, papel);
    await avisar(env, m, papel, `${titulo}: ${QUEM[papel]} confirmou a lista de ajustes, em ${hora}.` +
      (papel === "c" ? " O Mateus já vai refazer." : ""));
    return voltar();
  }

  if (etapa === "final" || etapa === "liberar") {
    const de = etapa === "final" ? "versoes" : "gravar";
    if (m.etapa !== de || (etapa === "final" && m.rodada !== rodada)) return mudou(m);
    // o que o William aprovou vira o mês do cliente: some o "versão nova" e a rodada dele
    const campos = papel === "w"
      ? { fase: "cliente", etapa: "gravar", ajustes: [], vagos: [], antes: {}, frase: 0, outros: 0, anterior: {} }
      : { fase: "fechado", etapa: "fechado", vagos: [], antes: {}, fechado_em: agora() };
    if (!(await gravarMes(env, m.cliente, m.mes, campos, se))) return mudou(await lerMes(env, m.cliente, m.mes));
    await registrar(env, m, etapa, null, papel);
    if (papel === "c") {
      await avisar(env, m, papel, `${titulo}: aprovado pelo cliente em ${hora}.` + (m.total ? ` Os ${m.total} posts estão liberados.` : ""));
      return voltar();
    }
    const foi = await mandarWhatsapp(env, m, `${titulo} liberado. Toque no botão pra mandar o link pro cliente no WhatsApp ` +
      "(dá pra mudar o texto antes de enviar).");
    await avisar(env, m, "w", `${titulo}: o William liberou pro cliente em ${hora}.` +
      (foi ? "" : " O botão do WhatsApp não chegou nele: ver a mensagem acima."));
    return voltar({ whatsapp: foi });
  }

  if (etapa === "zero" || etapa === "nada" || etapa === "outros") {
    if (m.etapa === "processando") return voltar({ ja: true });
    if (m.etapa !== "pergunta") return mudou(m);
    const doPost = etapa !== "outros";
    if (doPost) {
      const v = m.vagos.find((x) => x.post === post);
      if (!v) return respostaPagina({ erro: "post errado" }, 400);
      if (v.resposta) return voltar({ ja: true });
    } else if (m.outros) return voltar({ ja: true });
    const vagos = m.vagos.map((v) => (doPost && v.post === post ? { ...v, resposta: etapa } : v));
    const outros = etapa === "outros" ? 1 : m.outros;
    const campos = { vagos, outros };
    if (vagos.every((v) => v.resposta) && (m.frase || outros)) campos.etapa = "processando";
    if (!(await gravarMes(env, m.cliente, m.mes, campos, se))) return mudou(await lerMes(env, m.cliente, m.mes));
    await registrar(env, m, etapa, post || null, papel);
    await avisar(env, m, papel, `${titulo}: ${QUEM[papel]} ${ETAPAS[etapa]}${post ? " pro post " + post : ""}, em ${hora}.`, true);
    return voltar();
  }
  return respostaPagina({ erro: "pedido errado" }, 400);
}

// guarda em respostas: o audio_mes.py lê zero, nada e outros (fala vaga); o resto fica de registro
async function registrar(env, m, etapa, post, papel) {
  await prepararRespostas(env);
  await env.BANCO.prepare("INSERT INTO respostas (recebido, cliente, mes, etapa, post, origem) VALUES (?, ?, ?, ?, ?, ?)")
    .bind(agora(), m.cliente, m.mes, etapa, post, "pagina-" + papel).run();
}

// privado do Mateus (AVISAR) sempre; o William também quando foi o cliente que agiu. pc = depende da vigia do PC.
// Falha do Telegram não desfaz o que o cliente fez: fica no log.
async function avisar(env, m, papel, texto, pc = false) {
  const aviso = pc ? await avisoDoPc(env).catch(() => "") : "";
  const chats = [...AVISAR];
  const william = Number(m.william);
  if (papel === "c" && william && !chats.includes(william)) chats.push(william);
  for (const chat of chats) {
    try {
      await telegram(env, "sendMessage", { chat_id: chat, text: (AVISAR.includes(chat) ? aviso : "") + texto });
    } catch (e) { console.log("aviso não foi: " + e); }
  }
}

// botão "Mandar no WhatsApp" (wa.me com o número do cliente e o texto com o link) no privado do William.
// Não chegou (ele nunca abriu o bot no privado, Telegram fora): vai pro Mateus repassar.
async function mandarWhatsapp(env, m, texto) {
  if (!m.whatsapp) {
    await avisar(env, m, "w", `${m.nome || m.cliente}: sem o link do WhatsApp do cliente no mês. Rodar o mes.py whatsapp.`);
    return false;
  }
  const botao = { inline_keyboard: [[{ text: "Mandar no WhatsApp", url: m.whatsapp }]] };
  const chat = Number(m.william) || AVISAR[0];
  let j = { ok: false, description: "sem resposta" };
  try { j = await telegram(env, "sendMessage", { chat_id: chat, text: texto, reply_markup: botao }); } catch (e) { j.description = String(e); }
  if (j.ok) return true;
  for (const a of AVISAR) {
    try {
      await telegram(env, "sendMessage", { chat_id: a, reply_markup: botao,
        text: `Não consegui mandar o botão do WhatsApp pro William (${String(j.description || "").slice(0, 120)}). Repassa pra ele:\n\n` + texto });
    } catch (e) { console.log("nem pro Mateus: " + e); }
  }
  return false;
}

// ---------- Conferência da refação automática (22/11) ----------
// rf|cliente|mes|rodada|s (Seguir) ou |e (Eu refaço), mandados pelo refazer_mes.py só pro privado do Mateus.
// Vale o primeiro clique; o PC lê em /respostas (etapa rf_s ou rf_e, origem rf:<rodada>).
async function cliqueRefacao(clique, env) {
  const [, cliente, mes, rodada, escolha] = String(clique.data).split("|");
  const msg = clique.message || {};
  const responder = (texto) => Response.json({ method: "answerCallbackQuery", callback_query_id: clique.id, text: texto, show_alert: true });
  if (!validoMes(cliente || "", mes || "") || !/^\d+$/.test(rodada || "") || !["s", "e"].includes(escolha) || !msg.chat) {
    return responder("Botão antigo, não deu pra usar.");
  }
  if (!AVISAR.includes(Number((clique.from || {}).id))) return responder("Esse botão é só do Mateus.");
  await prepararRespostas(env);
  const origem = "rf:" + rodada;
  const ja = await env.BANCO.prepare("SELECT etapa FROM respostas WHERE cliente = ? AND mes = ? AND origem = ?")
    .bind(cliente, mes, origem).first();
  if (!ja) {
    await env.BANCO.prepare("INSERT INTO respostas (recebido, cliente, mes, etapa, post, origem) VALUES (?, ?, ?, ?, ?, ?)")
      .bind(agora(), cliente, mes, "rf_" + escolha, null, origem).run();
  }
  const valeu = ja ? ja.etapa.slice(3) : escolha;
  const aviso = valeu === "s" ? await avisoDoPc(env).catch(() => "") : "";
  const fim = valeu === "s" ? "Seguindo: as versões sobem em até 2 min." : "Fica contigo. Quando terminar, mes.py versoes.";
  await telegram(env, "editMessageText", { chat_id: msg.chat.id, message_id: msg.message_id,
    text: ((msg.text || "") + "\n\n" + aviso + fim).slice(0, 4000), reply_markup: { inline_keyboard: [] } });
  return responder(ja ? "Já tinha resposta: vale a primeira." : valeu === "s" ? "Seguindo." : "Combinado, fica contigo.");
}

// ---------- Sinal de vida do PC (21/11) ----------
// A vigia do PC (audio_mes.py --vigia) bate em /vivo a cada 2 min. Áudio ou botão que chega com o PC sem
// sinal há mais de 10 min vai pro privado com o aviso na frente: senão o cliente vê "Recebido!" e nada
// acontece, e ninguém fica sabendo.
async function sinalDoPc(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  await prepararSinais(env);
  await env.BANCO.prepare("INSERT OR REPLACE INTO sinais (nome, quando) VALUES ('pc', ?)").bind(agora()).run();
  return Response.json({ ok: true });
}

async function prepararSinais(env) {
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS sinais (nome TEXT PRIMARY KEY, quando INTEGER NOT NULL)").run();
}

async function avisoDoPc(env) {
  await prepararSinais(env);
  const r = await env.BANCO.prepare("SELECT quando FROM sinais WHERE nome = 'pc'").first();
  if (r && agora() - r.quando <= PC_SEM_SINAL) return "";
  const desde = r ? " desde " + new Date(r.quando * 1000).toLocaleString("pt-BR",
    { timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short" }) : " (a vigia nunca bateu aqui)";
  return `ATENÇÃO: o PC não dá sinal${desde}. Vigia parada ou PC desligado: isto fica esperando até ela voltar.\n\n`;
}

async function telegram(env, metodo, corpo) {
  const r = await fetch(`https://api.telegram.org/bot${env.TOKEN_BOT}/${metodo}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo),
  });
  const j = await r.json();
  if (!j.ok) console.log(metodo + " falhou: " + JSON.stringify(j).slice(0, 200));
  return j;
}

// ---------- Caixinha do cliente (28/11) ----------
// Página fixa por cliente (social-wdr/caixinha/<pasta>/#c=<chave>), com a marca do William, fixada no WhatsApp
// do cliente. Ele manda a qualquer hora texto, áudio, foto e link, e responde "pra quando é isso?". O que chega
// entra direto (sem o William filtrar): o PC (sistema/caixinha.py) separa em gavetas e devolve o estado de cada
// envio, que a página mostra em "O que você já mandou". "Pra logo" vai pro William na hora daqui mesmo, sem
// depender do PC, com os botões Fazer post extra / Eu falo com ele / Não precisa (cx|<envio>|f|e|n). O botão
// Segurar post (cs|<envio>|<AAAA-MM-DD>) é mandado pelo PC quando o cliente pede mudança em post já aprovado.
// Chave da página: HMAC de "cliente|caixinha|<versao>"; caixinha.py trocar-link sobe a versão e o link velho morre.
// Desenho e usos tortos: caixinha/desenho.md. Teste: node sistema/teste_caixinha.mjs
const CX_PRAZOS = ["logo", "mes", "ideia"];
const CX_ESTADOS = ["recebido", "guardado", "virou", "avisado", "precisa", "parada", "sem_som", "registro", "pro_mes"];
const CX_TEXTO_MAX = 2000;
const CX_FOTOS_MAX = 10;
const CX_FOTO_MAX = 15 * 1024 * 1024;
const CX_POR_DIA = 30; // teto por cliente: link vazado ou dedo nervoso não enche o Telegram
const CX_ESCOLHAS = {
  f: ["vai fazer um post extra", "avisado", "O William vai fazer um post com isso."],
  e: ["vai falar com o cliente", "avisado", "O William vai falar com você."],
  n: ["disse que não precisa de post agora", "recebido", ""],
};

async function prepararCaixinha(env) {
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS caixinhas (cliente TEXT PRIMARY KEY, nome TEXT, william TEXT, " +
    "versao INTEGER NOT NULL DEFAULT 1, atualizado INTEGER NOT NULL DEFAULT 0)").run();
  // pagina: endereço da página (sem a chave), pra tela de aprovado do mês abrir a caixinha
  try { await env.BANCO.prepare("ALTER TABLE caixinhas ADD COLUMN pagina TEXT").run(); } catch (e) { /* já existe */ }
  await env.BANCO.prepare("CREATE TABLE IF NOT EXISTS cx_envios (id INTEGER PRIMARY KEY AUTOINCREMENT, envio TEXT NOT NULL UNIQUE, " +
    "recebido INTEGER NOT NULL, cliente TEXT NOT NULL, quem TEXT, prazo TEXT NOT NULL, sugestao TEXT, origem TEXT, " +
    "resposta_de INTEGER, texto TEXT, audio TEXT, tipo TEXT, duracao REAL, fotos TEXT NOT NULL DEFAULT '[]', " +
    "lido INTEGER NOT NULL DEFAULT 0, escolha TEXT, escolha_em INTEGER, escolha_lida INTEGER NOT NULL DEFAULT 1, " +
    "estado TEXT NOT NULL DEFAULT 'recebido', detalhe TEXT, pedido TEXT, resumo TEXT, atualizado INTEGER NOT NULL DEFAULT 0)").run();
}

async function chaveCaixinha(env, cliente, versao) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(env.CHAVE_CAIXA),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const assinatura = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(cliente + "|caixinha|" + versao));
  return [...new Uint8Array(assinatura)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

async function lerCaixinha(env, cliente) {
  await prepararCaixinha(env);
  return await env.BANCO.prepare("SELECT * FROM caixinhas WHERE cliente = ?").bind(cliente).first();
}

// quem pode mandar: a página da caixinha (chave da versão de agora) ou a tela de aprovado da página do mês
// (chave do mês, papel cliente, só com o mês fechado: a pergunta "e pro mês que vem?")
async function quemMandaCaixinha(env, form, cliente) {
  const cx = await lerCaixinha(env, cliente);
  if (!cx) return { erro: "caixinha não existe", status: 404 };
  const chave = String(form.get("chave") || "");
  const mes = String(form.get("mes") || "");
  if (mes) {
    if (!/^\d{4}-\d{2}$/.test(mes) || !confere(chave, await chaveDaPagina(env, cliente, mes, "c"))) return { erro: "não", status: 401 };
    const m = await lerMes(env, cliente, mes);
    if (!m || m.fase !== "fechado") return { erro: "fora de hora", status: 409 };
    return { cx, origem: "aprovado:" + mes };
  }
  if (!confere(chave, await chaveCaixinha(env, cliente, cx.versao))) return { erro: "não", status: 401 };
  return { cx, origem: "caixinha" };
}

const cxPrevia = (r) => {
  const partes = [];
  if (r.texto) partes.push(r.texto.length > 90 ? r.texto.slice(0, 88) + "…" : r.texto);
  if (r.audio) partes.push("Áudio (" + mmss(r.duracao || 0) + ")");
  const nf = JSON.parse(r.fotos || "[]").length;
  if (nf) partes.push(nf + (nf > 1 ? " fotos" : " foto"));
  return partes.join(" · ");
};

const cxDia = (s) => new Date(s * 1000).toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo", day: "2-digit", month: "2-digit" });

async function receberCaixinha(pedido, env) {
  const form = await pedido.formData();
  const cliente = String(form.get("cliente") || "");
  if (!/^[a-z0-9-]{1,40}$/.test(cliente)) return respostaPagina({ erro: "pedido errado" }, 400);
  const envio = String(form.get("envio") || "");
  if (!/^[A-Za-z0-9.-]{8,64}$/.test(envio)) return respostaPagina({ erro: "pedido errado" }, 400);
  const quem = await quemMandaCaixinha(env, form, cliente);
  if (quem.erro) return respostaPagina({ erro: quem.erro }, quem.status);
  const { cx, origem } = quem;
  // mesmo envio de novo (toque duplo, Tentar de novo depois de chegar): devolve o que já tem, sem repetir nada
  const ja = await env.BANCO.prepare("SELECT id FROM cx_envios WHERE envio = ?").bind(envio).first();
  if (ja) return respostaPagina({ ok: true, ja: true, id: ja.id });
  const prazo = String(form.get("prazo") || "");
  if (!CX_PRAZOS.includes(prazo)) return respostaPagina({ erro: "sem prazo" }, 400);
  const texto = semMarcas(form.get("texto"), CX_TEXTO_MAX);
  const nomeQuem = semMarcas(String(form.get("quem") || "").slice(0, 400).replace(/\s+/g, " "), 40);
  const sugestao = String(form.get("sugestao") || "").replace(/[^\p{L}\p{N} ,.-]/gu, "").slice(0, 40);
  const respostaDe = Number(form.get("resposta_de")) || null;
  const audio = form.get("audio");
  const temAudio = !!audio && typeof audio !== "string" && audio.size > 0;
  if (temAudio && audio.size > AUDIO_MAX) return respostaPagina({ erro: "áudio grande demais" }, 413);
  const fotos = form.getAll("foto").filter((f) => f && typeof f !== "string" && f.size > 0);
  if (fotos.length > CX_FOTOS_MAX) return respostaPagina({ erro: "fotos demais", max: CX_FOTOS_MAX }, 413);
  if (fotos.some((f) => f.size > CX_FOTO_MAX)) return respostaPagina({ erro: "foto grande demais" }, 413);
  if (!texto && !temAudio && !fotos.length) return respostaPagina({ erro: "vazio" }, 400);
  const dia = await env.BANCO.prepare("SELECT COUNT(*) AS n FROM cx_envios WHERE cliente = ? AND recebido > ?")
    .bind(cliente, agora() - 86400).first();
  if ((dia || {}).n >= CX_POR_DIA) return respostaPagina({ erro: "muitos hoje" }, 429);
  const duracao = temAudio ? Number(form.get("duracao")) || 0 : 0;

  // os arquivos ficam guardados no Telegram (o PC baixa pelo file_id, igual ao áudio do mês). Pra logo: vão direto
  // pro William, com o texto e os botões; o resto vai calado pro arquivo (privado do Mateus).
  const logo = prazo === "logo";
  const william = Number(cx.william) || 0;
  const nome = cx.nome || cliente;
  const rotulo = logo ? "PRA LOGO" : prazo === "mes" ? "pro mês que vem" : "ideia, sem pressa";
  const de = nomeQuem ? ` (${nomeQuem})` : "";
  const cabeca = `Caixinha de ${nome}${de}: ${rotulo}` + (origem.startsWith("aprovado") ? " (do fim da aprovação)" : "");
  let destino = logo && william ? william : AVISAR[0];
  const guardar = async (chat) => {
    let arquivo = "";
    const ids = [];
    const calado = !logo;
    if (temAudio) {
      const tipo = audio.type || "audio/webm";
      const ext = tipo.includes("mp4") ? "m4a" : tipo.includes("ogg") ? "ogg" : "webm";
      const corpo = new FormData();
      corpo.append("chat_id", String(chat));
      corpo.append("document", new File([audio], `${cliente}-caixinha.${ext}`, { type: tipo }));
      corpo.append("caption", (cabeca + " · áudio " + mmss(duracao)).slice(0, 1000));
      if (calado) corpo.append("disable_notification", "true");
      const j = await (await fetch(`https://api.telegram.org/bot${env.TOKEN_BOT}/sendDocument`, { method: "POST", body: corpo })).json();
      if (!j.ok) return { erro: j };
      arquivo = j.result.document.file_id;
    }
    if (fotos.length) {
      const corpo = new FormData();
      corpo.append("chat_id", String(chat));
      if (calado) corpo.append("disable_notification", "true");
      const midia = fotos.map((f, k) => {
        const ext = (f.type || "").includes("png") ? "png" : "jpg";
        const campo = `f${k}`;
        corpo.append(campo, new File([f], `${cliente}-${k + 1}.${ext}`, { type: f.type || "image/jpeg" }));
        return { type: "document", media: "attach://" + campo, ...(k === 0 ? { caption: cabeca.slice(0, 1000) } : {}) };
      });
      corpo.append("media", JSON.stringify(midia));
      const j = await (await fetch(`https://api.telegram.org/bot${env.TOKEN_BOT}/sendMediaGroup`, { method: "POST", body: corpo })).json();
      if (!j.ok) return { erro: j };
      for (const m of j.result || []) if (m.document) ids.push(m.document.file_id);
    }
    return { arquivo, ids };
  };
  let g = await guardar(destino);
  let foiProWilliam = logo && destino === william && !g.erro;
  if (g.erro && destino !== AVISAR[0]) {
    // o William nunca abriu o bot no privado (ou o Telegram recusou): guarda no Mateus, que repassa
    destino = AVISAR[0];
    g = await guardar(destino);
    foiProWilliam = false;
  }
  if (g.erro) {
    console.log("Telegram recusou a caixinha: " + JSON.stringify(g.erro).slice(0, 300));
    return respostaPagina({ erro: "não consegui entregar" }, 502);
  }

  let novo;
  try {
    novo = await env.BANCO.prepare("INSERT INTO cx_envios (envio, recebido, cliente, quem, prazo, sugestao, origem, resposta_de, " +
      "texto, audio, tipo, duracao, fotos, estado, detalhe, atualizado) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
      .bind(envio, agora(), cliente, nomeQuem || null, prazo, sugestao || null, origem, respostaDe, texto || null, g.arquivo || null,
        temAudio ? audio.type || "audio/webm" : null, duracao, JSON.stringify(g.ids), logo ? "avisado" : "recebido",
        logo ? "O William já foi avisado." : null, agora()).run();
  } catch (e) {
    if (/UNIQUE/i.test(String(e))) {
      const r = await env.BANCO.prepare("SELECT id FROM cx_envios WHERE envio = ?").bind(envio).first();
      return respostaPagina({ ok: true, ja: true, id: r && r.id });
    }
    throw e;
  }
  const id = Number((novo.meta || {}).last_row_id) || 0;
  // a resposta a um pedido ("manda um print") tira o pedido do envio de antes
  if (respostaDe) {
    await env.BANCO.prepare("UPDATE cx_envios SET estado = 'recebido', detalhe = 'Você respondeu.', pedido = NULL, atualizado = ? " +
      "WHERE id = ? AND cliente = ? AND estado = 'precisa'").bind(agora(), respostaDe, cliente).run();
  }

  if (logo) {
    const corpoTexto = `Caixinha de ${nome}${de}` + (origem.startsWith("aprovado") ? " (do fim da aprovação)" : "") +
      "\n\nPRA LOGO" + (texto ? "\n\n" + texto : "") +
      (temAudio ? `\n\n(áudio de ${mmss(duracao)} acima, a transcrição chega em alguns minutos)` : "") +
      (fotos.length ? `\n\n(${fotos.length} ${fotos.length > 1 ? "fotos" : "foto"} acima)` : "");
    const botoes = { inline_keyboard: [
      [{ text: "Fazer post extra", callback_data: `cx|${envio}|f` }],
      [{ text: "Eu falo com ele", callback_data: `cx|${envio}|e` }, { text: "Não precisa", callback_data: `cx|${envio}|n` }]] };
    const chat = foiProWilliam ? william : AVISAR[0];
    const repassa = !foiProWilliam && william && william !== AVISAR[0] ? "Não consegui mandar pro William. Repassa pra ele:\n\n" : "";
    try { await telegram(env, "sendMessage", { chat_id: chat, text: (repassa + corpoTexto).slice(0, 4000), reply_markup: botoes }); }
    catch (e) { console.log("aviso da caixinha não foi: " + e); }
    // cópia curta pro Mateus quando foi pro William
    if (foiProWilliam && !AVISAR.includes(william)) {
      const aviso = await avisoDoPc(env).catch(() => "");
      for (const a of AVISAR) {
        try { await telegram(env, "sendMessage", { chat_id: a, text: aviso + cabeca + (texto ? "\n\n" + texto.slice(0, 500) : "") + "\n\n(já foi pro William)" }); }
        catch (e) { /* fica no log */ }
      }
    }
  }
  // só texto e sem pressa: nada vai pro Telegram, o registro fica aqui até o PC ler
  return respostaPagina({ ok: true, id, avisado: logo });
}

// GET /caixinha/estado?cliente=&chave=  (página). O que a pessoa já mandou, com o estado, e o mês esperando aprovação.
async function estadoCaixinha(env, url) {
  const cliente = url.searchParams.get("cliente") || "";
  if (!/^[a-z0-9-]{1,40}$/.test(cliente)) return respostaPagina({ erro: "pedido errado" }, 400);
  const cx = await lerCaixinha(env, cliente);
  if (!cx) return respostaPagina({ erro: "caixinha não existe" }, 404);
  if (!confere(url.searchParams.get("chave") || "", await chaveCaixinha(env, cliente, cx.versao))) return respostaPagina({ erro: "não" }, 401);
  const { results: todos } = await env.BANCO.prepare("SELECT id, recebido, prazo, texto, audio, duracao, fotos, estado, detalhe, pedido, resumo, " +
    "resposta_de FROM cx_envios WHERE cliente = ? ORDER BY id DESC LIMIT 40").bind(cliente).all();
  // resposta a um pedido (29/11, Mateus): aparece embaixo do envio que pediu, não como envio novo
  const respostas = {};
  for (const r of todos) if (r.resposta_de) (respostas[r.resposta_de] = respostas[r.resposta_de] || []).unshift(cxPrevia(r));
  const results = todos.filter((r) => !r.resposta_de || !todos.some((o) => o.id === r.resposta_de)).slice(0, 30);
  await prepararMeses(env);
  const m = await env.BANCO.prepare("SELECT mes, mes_nome, link_cliente FROM meses WHERE cliente = ? AND fase = 'cliente' ORDER BY mes DESC LIMIT 1")
    .bind(cliente).first();
  return respostaPagina({
    nome: cx.nome || cliente,
    envios: results.map((r) => ({ id: r.id, dia: cxDia(r.recebido), prazo: r.prazo, previa: r.resumo || cxPrevia(r),
      estado: r.estado, detalhe: r.detalhe || "", pedido: r.pedido || "", respostas: respostas[r.id] || [] })),
    mes: m ? { mes: m.mes, nome: m.mes_nome, link: m.link_cliente || "" } : null,
  });
}

// PC: envios ainda não lidos e escolhas do William ainda não aplicadas
async function novosCaixinha(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  await prepararCaixinha(env);
  const { results } = await env.BANCO.prepare("SELECT * FROM cx_envios WHERE lido = 0 OR escolha_lida = 0 ORDER BY id LIMIT 30").all();
  return Response.json(results.map((r) => ({ ...r, fotos: JSON.parse(r.fotos || "[]") })));
}

// PC: {ids: [envios processados], escolhas: [envios com a escolha aplicada]}
async function lidoCaixinha(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const c = await pedido.json();
  const ids = c.ids || [], esc = c.escolhas || [];
  if (![...ids, ...esc].every(Number.isInteger)) return new Response("ids errados", { status: 400 });
  await prepararCaixinha(env);
  const passos = ids.map((id) => env.BANCO.prepare("UPDATE cx_envios SET lido = ? WHERE id = ?").bind(agora(), id))
    .concat(esc.map((id) => env.BANCO.prepare("UPDATE cx_envios SET escolha_lida = 1 WHERE id = ?").bind(id)));
  if (passos.length) await env.BANCO.batch(passos);
  return Response.json({ ok: true });
}

// PC: {itens: [{id, estado, detalhe?, pedido?, resumo?}]} muda o que a página mostra de cada envio
async function marcarCaixinha(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const { itens } = await pedido.json();
  if (!Array.isArray(itens) || itens.length > 100 || !itens.every((i) => i && Number.isInteger(i.id) && CX_ESTADOS.includes(i.estado))) {
    return new Response("itens errados", { status: 400 });
  }
  await prepararCaixinha(env);
  if (itens.length) {
    await env.BANCO.batch(itens.map((i) => env.BANCO.prepare("UPDATE cx_envios SET estado = ?, detalhe = ?, pedido = ?, " +
      "resumo = COALESCE(?, resumo), atualizado = ? WHERE id = ?").bind(i.estado, String(i.detalhe || "").slice(0, 200) || null,
      String(i.pedido || "").slice(0, 200) || null, i.resumo ? String(i.resumo).slice(0, 120) : null, agora(), i.id)));
  }
  return Response.json({ ok: true });
}

// PC (caixinha.py criar / trocar-link): {cliente, nome, william, versao}
async function configCaixinha(pedido, env) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  const c = await pedido.json();
  if (!/^[a-z0-9-]{1,40}$/.test(c.cliente || "") || !Number.isInteger(c.versao) || c.versao < 1) return new Response("pedido errado", { status: 400 });
  await prepararCaixinha(env);
  const pagina = /^https:\/\/[^\s#?]+\/$/.test(String(c.pagina || "")) ? String(c.pagina) : null;
  await env.BANCO.prepare("INSERT INTO caixinhas (cliente, nome, william, versao, pagina, atualizado) VALUES (?, ?, ?, ?, ?, ?) " +
    "ON CONFLICT(cliente) DO UPDATE SET nome = excluded.nome, william = excluded.william, versao = excluded.versao, " +
    "pagina = COALESCE(excluded.pagina, caixinhas.pagina), atualizado = excluded.atualizado")
    .bind(c.cliente, String(c.nome || c.cliente).slice(0, 60), String(c.william || ""), c.versao, pagina, agora()).run();
  return Response.json({ ok: true, caixinha: await lerCaixinha(env, c.cliente) });
}

async function verConfigCaixinha(pedido, env, url) {
  if (!autorizado(pedido, env)) return new Response("não", { status: 401 });
  return Response.json(await lerCaixinha(env, url.searchParams.get("cliente") || ""));
}

// Botões no Telegram: cx|<envio>|f|e|n (pra logo) e cs|<envio>|<AAAA-MM-DD> (Segurar post). Vale o primeiro clique,
// de quem está no chat do William desse cliente ou do Mateus. A página do cliente muda na hora; o PC aplica o resto.
async function cliqueCaixinha(clique, env) {
  const [tipo, envio, op] = String(clique.data).split("|");
  const msg = clique.message || {};
  const responder = (texto) => Response.json({ method: "answerCallbackQuery", callback_query_id: clique.id, text: texto, show_alert: true });
  const valido = /^[A-Za-z0-9.-]{8,64}$/.test(envio || "") && msg.chat &&
    (tipo === "cx" ? ["f", "e", "n"].includes(op) : /^\d{4}-\d{2}-\d{2}$/.test(op || ""));
  if (!valido) return responder("Botão antigo, não deu pra usar.");
  await prepararCaixinha(env);
  const r = await env.BANCO.prepare("SELECT * FROM cx_envios WHERE envio = ?").bind(envio).first();
  if (!r) return responder("Esse pedido não existe mais.");
  const cx = await lerCaixinha(env, r.cliente);
  const william = Number((cx || {}).william) || 0;
  const quem = Number((clique.from || {}).id);
  if (!(AVISAR.includes(quem) || AVISAR.includes(msg.chat.id) || (william && (msg.chat.id === william || quem === william)))) {
    return responder("Esse botão é só do William.");
  }
  // vale a primeira escolha de cada tipo (pra logo e segurar são separados: o segurar vem depois, de outro aviso)
  const anterior = String(r.escolha || "");
  if (tipo === "cx" ? /^[fen]$/.test(anterior) : anterior.startsWith("s:")) return responder("Já tinha resposta: vale a primeira.");
  const escolha = tipo === "cx" ? op : "s:" + op;
  const nomeQuem = (clique.from || {}).first_name || "William";
  let frase, estado, detalhe;
  if (tipo === "cx") {
    [frase, estado, detalhe] = CX_ESCOLHAS[op];
  } else {
    const d = op.slice(8, 10) + "/" + op.slice(5, 7);
    frase = `segurou o post de ${d}`;
    estado = "avisado";
    detalhe = `O William segurou o post de ${d} pra ver o que você pediu.`;
  }
  // "Não precisa" volta pra "Recebido": o PC separa na gaveta como qualquer outro
  await env.BANCO.prepare("UPDATE cx_envios SET escolha = ?, escolha_em = ?, escolha_lida = 0, atualizado = ?, estado = ?, detalhe = ? WHERE id = ?")
    .bind(escolha, agora(), agora(), estado, detalhe || null, r.id).run();
  const aviso = await avisoDoPc(env).catch(() => "");
  const fim = tipo === "cs"
    ? "\n\n" + nomeQuem + " " + frase + ". " + aviso + "O post sai da fila em até 2 min."
    : "\n\n" + nomeQuem + " " + frase + "." + (op === "f" ? " " + aviso + "O sistema prepara o post e manda pra sua revisão." : "");
  const linhas = ((msg.reply_markup || {}).inline_keyboard || [])
    .filter((l) => !l.some((b) => (b.callback_data || "").startsWith(tipo + "|" + envio)));
  await telegram(env, "editMessageText", { chat_id: msg.chat.id, message_id: msg.message_id,
    text: ((msg.text || msg.caption || "") + fim).slice(0, 4000), reply_markup: { inline_keyboard: linhas } });
  return responder(tipo === "cs" ? "Post segurado." : op === "n" ? "Combinado, fica guardado." : "Combinado.");
}
