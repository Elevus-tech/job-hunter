# Job Hunter

Painel local para buscar vagas na Catho e no InfoJobs, avaliar a aderência ao perfil, gerar currículos em PDF e revisar candidaturas. A coleta atual cobre São Paulo capital e vagas remotas. O filtro de localidade é reaplicado antes do envio.

## Usar no Windows

1. Extraia **todo** o arquivo `JobHunter-Windows-x64.zip` e abra `JobHunter.exe`. Mantenha a pasta `_internal` ao lado do executável.
2. Abra **Conexões**, faça login nos portais pela janela aberta pelo painel e clique em **Salvar sessão**.
3. Em **Currículo**, preencha seu perfil e salve. Em **Configurações**, escolha os termos de busca e configure a IA.
4. Em **Busca**, selecione **Coletar**, **Triar** ou **Processar candidaturas**. Use **Currículos gerados** para abrir os PDFs e **Em revisão** para conferir os questionários.

O painel abre em `http://127.0.0.1:5051`. O pacote traz Python e Chromium. Para autorizar candidaturas pelo painel, marque **Autorizar envios aos portais** na execução. O envio de formulários exige a autorização adicional **Incluir envio de formulários**. Por padrão, a etapa de candidaturas gera prévias e processa até cinco vagas aprovadas.

Na aba **Em revisão**, use **Editar** para ajustar as respostas antes de aprovar a vaga. O painel preserva os parágrafos das sugestões e, ao apagar uma resposta e salvar, registra o campo em branco.

Quando o portal mostra que você já se candidatou à vaga, o painel registra a inscrição anterior e encerra a tentativa. Questionários pendentes continuam em **Em revisão**.

Para processar mais de cinco vagas em uma execução, marque **Processar candidaturas aprovadas** e **Processar toda a fila de vagas aprovadas** na aba **Busca**.

### Acesso ao InfoJobs

Se o Google mostrar **Esse navegador ou app pode não ser seguro**, feche a janela do Google e entre com o e-mail e a senha do próprio InfoJobs na janela do Job Hunter. Se precisar definir uma senha, use a [recuperação oficial do InfoJobs](https://login.infojobs.com.br/Account/RememberPassword) com o e-mail da conta existente. Depois de entrar, clique em **Salvar sessão** no painel ou pressione Enter se estiver usando o assistente do terminal.

### Configurar a IA

- **Ollama local.** Em **Configurações → Ollama local**, escolha o modelo e clique em **Preparar modelo**. Use **? Requisitos de hardware por modelo** para comparar as opções. O executável reutiliza o Ollama ativo ou baixa o runtime portátil e o modelo na primeira preparação. Esse passo exige internet e espaço em disco. O Docker usa o Ollama que está rodando no Windows.
- **Gemini.** Crie uma [chave no Google AI Studio](https://aistudio.google.com/apikey), cole-a em **Configurações → Gemini** e clique em **Testar e conectar**. Escolha um modelo e clique em **Testar e usar modelo**. Na importação, o PDF selecionado é enviado ao Google. Ao usar Gemini na busca, a API recebe os dados do perfil e da vaga necessários à triagem ou ao formulário. Revise os dados extraídos do PDF antes de salvar o perfil.

## Montar a partir do código

### Gerar o pacote Windows

Com Python 3.14 x64 e o launcher `py` disponíveis no Windows, execute na raiz do repositório.

```powershell
powershell -ExecutionPolicy Bypass -File .\build-windows.ps1
```

O script cria o ambiente virtual se necessário, instala as dependências, empacota o Chromium e gera `dist\JobHunter-Windows-x64.zip`. A versão descompactada fica em `dist\JobHunter\`.

### Executar no Docker Desktop

```powershell
docker compose up -d --build --wait
```

Abra `http://127.0.0.1:5050`. Para entrar nos portais, use **Conexões → Abrir navegador de login**. A janela de login usa a porta local `6080`. Defina `PAINEL_PORTA` ou `LOGIN_PORTA` no `.env` para mudar as portas. Ambas são publicadas apenas em `127.0.0.1`.

```powershell
docker compose ps
docker compose logs -f painel
```

### Executar pelo código no Windows

```powershell
py -3.14 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m playwright install chromium
.\venv\Scripts\python.exe src/painel.py
```

Abra `http://127.0.0.1:5000`. Use `.env.example` como referência para a configuração opcional. Os comandos abaixo pressupõem o ambiente virtual ativo.

| Comando | Função |
| --- | --- |
| `python src/auth_helper.py catho` ou `python src/auth_helper.py infojobs` | Login manual para o terminal |
| `python src/main.py coletar` | Coletar vagas novas |
| `python src/main.py triagem` | Triar vagas coletadas e gerar PDFs |
| `python src/main.py diario` | Coletar e triar |
| `python src/main.py aplicar` | Processar até cinco vagas aprovadas |
| `python src/main.py aplicar --todas` | Processar toda a fila de vagas aprovadas |
| `python src/main.py tudo` | Coletar, triar e processar até cinco vagas aprovadas |

No terminal, `AUTO_SUBMIT` autoriza o envio direto e `AUTO_SUBMIT_FORMULARIOS` autoriza o envio de questionários quando `AUTO_SUBMIT=true`. As duas opções vêm desativadas no arquivo de exemplo.

## Dados locais

O executável usa `%LOCALAPPDATA%\Elevus Tech\Job Hunter`. O Docker e o terminal usam as pastas do projeto. O banco, as sessões e as preferências ficam em `data/`, o perfil em `profile/master_profile.json` e os PDFs e as prévias em `output/`. Esses dados, o `.env` e os pacotes gerados ficam fora do Git.

Se um encerramento brusco deixar `data/jobs.lock` ou `data/execucao.lock`, confirme que o painel, o login e a automação estão parados antes de remover a pasta de trava vazia. Depois, abra o painel novamente.

Enquanto uma janela de login do painel estiver aberta, conclua ou cancele o login em **Conexões** antes de iniciar a busca. O painel exibe um aviso quando outra operação está em andamento.

Desenvolvido pela [Elevus Tech](https://elevustech.com.br/).
