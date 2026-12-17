const dialog = document.querySelector("#vaga-dialog");
const detalhes = document.querySelector("#detalhes-vaga");
let pedido;
let abrirPor;

async function abrirVaga(id, origem) {
  if (!/^\d+$/.test(id)) return;
  pedido?.abort();
  pedido = new AbortController();
  abrirPor = origem;
  detalhes.innerHTML =
    '<div class="dialog-head"><h2 id="vaga-titulo">Carregando vaga…</h2><button class="close-dialog" type="button" aria-label="Fechar" data-fechar>×</button></div>';
  if (!dialog.open) dialog.showModal();
  try {
    const resposta = await fetch(dialog.dataset.detalhes.replace(/0$/, id), {
      signal: pedido.signal,
    });
    if (!resposta.ok) throw new Error("Detalhes indisponíveis.");
    detalhes.innerHTML = await resposta.text();
    detalhes.querySelectorAll("[data-secao-campo]").forEach((campo) => {
      campo.value = dialog.dataset.secao;
    });
    detalhes.querySelector("[data-fechar]")?.focus();
  } catch (erro) {
    if (erro.name !== "AbortError")
      detalhes.querySelector("h2").textContent = "Detalhes indisponíveis";
  }
}

document.querySelectorAll("[data-vaga]").forEach((botao) => {
  botao.addEventListener("click", () => abrirVaga(botao.dataset.vaga, botao));
});
dialog.addEventListener("close", () => {
  pedido?.abort();
  abrirPor?.focus();
});
dialog.addEventListener("click", (evento) => {
  if (evento.target.closest("[data-fechar]")) dialog.close();
  const editar = Boolean(evento.target.closest("[data-editar]"));
  const cancelar = Boolean(evento.target.closest("[data-cancelar]"));
  if (!editar && !cancelar) return;
  if (cancelar) dialog.querySelector("#form-respostas")?.reset();
  dialog.querySelectorAll("[data-campo-edicao]").forEach((campo) => {
    campo.hidden = !editar;
  });
  dialog.querySelectorAll("[data-leitura]").forEach((campo) => {
    campo.hidden = editar;
  });
  const rodape = dialog.querySelector(".dialog-footer");
  if (rodape) rodape.hidden = editar;
  const botao = dialog.querySelector("[data-editar]");
  if (botao) botao.hidden = editar;
  if (editar)
    dialog
      .querySelector(
        "[data-campo-edicao]:not([hidden]) input, [data-campo-edicao]:not([hidden]) textarea, [data-campo-edicao]:not([hidden]) select",
      )
      ?.focus();
  else botao?.focus();
});
if (dialog.dataset.abertura) abrirVaga(dialog.dataset.abertura);

const rotulos = {
  conectada: "Conectada",
  expirada: "Sessão expirada",
  sem_sessao: "Sem sessão salva",
  indisponivel: "Indisponível",
  incerta: "Sessão não confirmada",
};

const progressoBusca = document.querySelector("#progresso-busca");
if (progressoBusca) {
  const iniciar = document.querySelector("#iniciar-busca");
  async function atualizarProgresso() {
    try {
      const resposta = await fetch(progressoBusca.dataset.url, {cache: "no-store"});
      if (!resposta.ok) throw new Error();
      const estado = await resposta.json();
      iniciar.disabled = estado.rodando;
      iniciar.textContent = estado.rodando ? "Busca em andamento" : "Iniciar busca";
      for (const painel of progressoBusca.querySelectorAll("[data-etapa]")) {
        const etapa = estado.etapas[painel.dataset.etapa];
        painel.querySelector("progress").value = etapa?.percentual ?? 0;
        painel.querySelector("[data-percentual]").textContent = `${etapa?.percentual ?? 0}%`;
        painel.querySelector("[data-situacao]").textContent = etapa?.status ?? "Aguardando seleção";
        painel.querySelector("[data-detalhe]").textContent = etapa?.detalhe ?? "";
      }
    } catch {
      iniciar.textContent = "Progresso indisponível";
    } finally {
      setTimeout(atualizarProgresso, 1500);
    }
  }
  iniciar.closest("form").addEventListener("submit", () => {
    iniciar.disabled = true;
    iniciar.textContent = "Iniciando busca…";
  });
  atualizarProgresso();
}

const experiencias = document.querySelector("#experiencias");
if (experiencias) {
  document.querySelector("#adicionar-experiencia").addEventListener("click", () => {
    experiencias.append(document.querySelector("#modelo-experiencia").content.cloneNode(true));
    experiencias.lastElementChild.querySelector("input").focus();
  });
  experiencias.addEventListener("click", (evento) => {
    const botao = evento.target.closest("[data-remover-experiencia]");
    if (botao) botao.closest("fieldset").remove();
  });
}
document.querySelectorAll(".connection-form").forEach((form) => {
  form.addEventListener("submit", async (evento) => {
    evento.preventDefault();
    const botao = form.querySelector("button");
    const conexao = form.closest(".connection");
    const estado = conexao.querySelector("[data-estado]");
    const mensagem = conexao.querySelector("[data-mensagem]");
    botao.disabled = true;
    botao.textContent = "Verificando…";
    try {
      const resposta = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
      });
      if (!resposta.ok) throw new Error("Falha na verificação");
      const dados = await resposta.json();
      estado.textContent = rotulos[dados.estado];
      estado.className = `badge ${dados.estado === "conectada" ? "good" : "warn"}`;
      mensagem.textContent = `${dados.mensagem} Verificado às ${dados.horario}.`;
    } catch {
      estado.textContent = "Verificação indisponível";
      estado.className = "badge danger";
      mensagem.textContent = "Atualize o painel e tente novamente.";
    } finally {
      botao.disabled = false;
      botao.textContent = "Verificar conexão";
    }
  });
});

const loginPortal = document.querySelector("#login-portal");
if (loginPortal) {
  const mensagem = loginPortal.querySelector("[data-login-mensagem]");
  const janela = loginPortal.querySelector("[data-login-janela]");
  const iniciar = loginPortal.querySelector("[data-login-iniciar]");
  const salvar = loginPortal.querySelector("[data-login-salvar]");
  const cancelar = loginPortal.querySelector("[data-login-cancelar]");

  async function atualizarLogin() {
    try {
      const resposta = await fetch(loginPortal.dataset.url, {cache: "no-store"});
      if (!resposta.ok) throw new Error();
      const login = await resposta.json();
      const emAndamento = ["abrindo", "aguardando", "verificando"].includes(login.estado);
      mensagem.textContent = login.mensagem;
      janela.hidden = !login.url;
      if (login.url) janela.href = login.url;
      else janela.removeAttribute("href");
      iniciar.hidden = emAndamento || login.estado === "conectada";
      salvar.hidden = login.estado !== "aguardando";
      cancelar.hidden = !emAndamento;
      if (emAndamento) setTimeout(atualizarLogin, 750);
    } catch {
      mensagem.textContent = "O painel não conseguiu consultar o login. Atualize a página para tentar novamente.";
    }
  }

  atualizarLogin();
}

const configOllama = document.querySelector("#config-ollama");
if (configOllama) {
  const mensagem = configOllama.querySelector("[data-ollama-mensagem]");
  const barra = configOllama.querySelector("[data-ollama-progresso]");
  const botoes = configOllama.querySelectorAll("[data-ollama-acao]");

  async function atualizarOllama() {
    try {
      const resposta = await fetch(configOllama.dataset.url, {cache: "no-store"});
      if (!resposta.ok) throw new Error();
      const estado = await resposta.json();
      mensagem.textContent = estado.mensagem || (estado.conectado
        ? (estado.instalado ? "Ollama conectado. Modelo pronto para usar." : "Ollama conectado. Prepare o modelo escolhido antes de usar.")
        : "Ollama ainda não conectado.");
      barra.hidden = !estado.rodando;
      if (estado.percentual === null) barra.removeAttribute("value");
      else barra.value = estado.percentual;
      botoes.forEach((botao) => { botao.disabled = estado.rodando; });
      if (estado.rodando) setTimeout(atualizarOllama, 1000);
    } catch {
      mensagem.textContent = "Não foi possível consultar o Ollama. Atualize a página para tentar novamente.";
    }
  }

  atualizarOllama();
}

const modeloGemini = document.querySelector("#config-gemini-modelo");
if (modeloGemini) {
  const lista = modeloGemini.elements.modelo;
  const modeloAtivo = lista.value;
  const status = modeloGemini.querySelector("[data-gemini-catalogo]");
  const atualizar = modeloGemini.querySelector("[data-atualizar-gemini]");
  const testar = modeloGemini.querySelector("button[type=submit]");

  async function carregarModelos() {
    const selecionado = lista.value;
    atualizar.disabled = true;
    status.textContent = "Consultando modelos do Gemini…";
    try {
      const resposta = await fetch(modeloGemini.dataset.catalogo, {cache: "no-store"});
      const dados = await resposta.json();
      if (!resposta.ok) throw new Error(dados.erro || "Não foi possível consultar os modelos.");
      const opcoes = [new Option(`${modeloAtivo} · Em uso`, modeloAtivo)];
      for (const modelo of dados.modelos) {
        if (modelo.id !== modeloAtivo) opcoes.push(new Option(`${modelo.nome} · ${modelo.id}`, modelo.id));
      }
      lista.replaceChildren(...opcoes);
      lista.value = opcoes.some(opcao => opcao.value === selecionado) ? selecionado : modeloAtivo;
      status.textContent = dados.modelos.length ? "Selecione um modelo e teste o acesso com sua chave."
        : "O catálogo da chave não retornou outros modelos de texto.";
    } catch (erro) {
      status.textContent = erro.message;
    } finally {
      atualizar.disabled = false;
    }
  }

  atualizar.hidden = false;
  atualizar.addEventListener("click", carregarModelos);
  modeloGemini.addEventListener("submit", () => {
    testar.disabled = true;
    status.textContent = `Testando ${lista.value} com o Gemini…`;
  });
  carregarModelos();
}

const menu = document.querySelector("#menu");
menu.addEventListener("click", () => {
  const aberto = document.body.classList.toggle("menu-aberto");
  menu.setAttribute("aria-expanded", String(aberto));
});
