<p align="center"><img src="../../desktop/public/brand/kiloray.png" width="88" alt="KILORAY"></p>

<h1 align="center">KILORAY · 千曜</h1>

<p align="center">
  <a href="../../README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.es.md">Español</a> ·
  <strong>Português (Brasil)</strong>
</p>

<p align="center">Hospede celulares Android nos seus próprios servidores Linux. No macOS ou Windows, gerencie vários servidores, espelhe as telas e sincronize os toques entre os aparelhos.</p>

<p align="center">
  <a href="https://o0o0o0o0o0o0.xyz/">Site</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/downloads">Downloads</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/plugins">Loja de plugins</a> ·
  <a href="https://o0o0o0o0o0o0.xyz/images">Loja de imagens</a> ·
  <a href="https://github.com/KILORAY/kiloray/releases/latest">GitHub Release</a>
</p>

**[KILORAY 1.0.4](https://github.com/KILORAY/kiloray/releases/tag/v1.0.4)** · O Android é a plataforma principal. O suporte ao iOS é experimental.

Use as abas para alternar entre Android e iOS. Acompanhe a criação de dispositivos Android em lote na Central de tarefas. Para sincronizar os toques em vários aparelhos Android, basta abrir a tela do aparelho principal.

**Contato comercial** · Fale com [@KilorayQAQ](https://t.me/KilorayQAQ) pelo Telegram.

| O que você quer fazer? | Por onde começar |
| --- | --- |
| Configurar seu primeiro dispositivo Android | [Início rápido](#início-rápido) · [Requisitos do host e opções de instalação](../../deploy/linux/README.md) |
| Repetir as mesmas ações em vários dispositivos sem programar | [Executar seu primeiro fluxo de trabalho](#executar-seu-primeiro-fluxo-de-trabalho) · [Guia do aplicativo para computador](../../desktop/README.md) |
| Entrar na loja e executar um plugin em vários dispositivos | [Plugins hospedados](#executar-plugins-hospedados-no-aplicativo-para-computador) · [Conta da loja](https://o0o0o0o0o0o0.xyz/creator) |
| Criar dispositivos com os mesmos aplicativos, tela inicial e configurações | [Importar uma receita de imagem](#importar-uma-receita-de-imagem) · [Personalizar uma imagem](../../desktop/docs/images.md) · [Imagens base do Android](../../resources/redroid-images.json) |
| Criar um plugin para instalar e distribuir | [Exemplo offline](#desenvolver-e-instalar-um-plugin) · [SDK](../../plugin-sdk/README.md) · [Especificação de plugins](../../plugin-standard/README.md) |
| Compilar e depurar o projeto | [Compilar a partir do código-fonte](#compilar-a-partir-do-código-fonte) · [Testes e publicação de versões](#testes-e-publicação-de-versões) |

## Plataformas compatíveis

| Recurso | Android | iOS (experimental) |
| --- | --- | --- |
| Host | Linux x86_64 ou ARM64 com Docker e Binder. Algumas imagens também exigem ashmem. | Linux ARM64 com suporte a LSE, kernel 5.13 ou superior, imagem de contêiner e firmware compatíveis. |
| Dispositivos e vídeo | ReDroid, imagens personalizadas, clonagem, backups, transmissão de tela e controle remoto. | Contêineres iDroid, transmissão de tela, snapshots de dispositivos desligados e clonagem. Os snapshots não incluem o conteúdo da memória RAM. A transmissão em H.264 exige FFmpeg com libx264. |
| Automação | Fluxos de trabalho visuais, seletor de elementos da interface, JavaScript e plugins assinados. | Scripts e plugins compatíveis podem simular toques em coordenadas específicas, deslizar pela tela, acionar algumas teclas do sistema e detectar mudanças na tela. A árvore de elementos da interface e os fluxos visuais não estão disponíveis. |

Por padrão, o instalador prepara o Android 16. Em hosts x86_64, você pode testar a tradução de instruções para executar aplicativos ARM64 no Android 16. A compatibilidade depende do aplicativo e da imagem. A tradução se aplica apenas a aplicativos Android. Para usar o iOS, consulte primeiro os [requisitos do host](../../deploy/linux/README.md#ios-实验性容器). O modo experimental de armazenamento compartilhado do iOS não permite criar snapshots nem clonar dispositivos.

## Início rápido

### 1. Prepare um host Linux e um computador

Recomendamos um host dedicado com Ubuntu 24.04. Você precisa de acesso root, systemd, Docker e dos módulos de kernel necessários. Os contêineres Android são executados em modo privilegiado. O instalador pode instalar dependências, carregar módulos e reiniciar o Docker. Se o host já executar outros serviços, faça um backup e agende uma janela de manutenção antes de começar.

Baixe os arquivos necessários em [GitHub Release](https://github.com/KILORAY/kiloray/releases/latest).

| Arquivo | Finalidade |
| --- | --- |
| `KILORAY-macOS-arm64.zip` | Aplicativo para Mac com chip da Apple. O aplicativo tem assinatura ad hoc e ainda não passou pelo processo de notarização da Apple. |
| `KILORAY-1.0.4-win-x64-setup.exe` | Instalador para Windows x64. O instalador não é assinado. Confira o hash SHA-256 antes de abri-lo. |
| `kiloray-linux.run` | Instalador para Linux x86_64 e ARM64. Você pode instalar online ou copiar o pacote para o host e instalar manualmente. |
| `KILORAY-source.tar.gz` | Código-fonte e SDK para desenvolvimento local. Consulte as [instruções de compilação para Windows](../../desktop/README.md#可选的-windows-构建). |

Por padrão, o aplicativo para computador usa o idioma do sistema. Em **Configurações → Padrões → Idioma do aplicativo**, escolha entre chinês simplificado, chinês tradicional, inglês, japonês, coreano, espanhol e português do Brasil. A alteração também se aplica às janelas de dispositivos que estiverem abertas. Cada dispositivo mantém o próprio idioma.

### 2. Instale o KILORAY no Linux

Execute este comando no servidor de destino. Ele baixa o script e o pacote do GitHub Releases e verifica o SHA-256 da versão antes da instalação. Na primeira instalação, escolha um endereço IPv4 da rede local acessível pelo aplicativo para computador. As atualizações preservam os pareamentos.

```sh
s=$(curl -qfsSL --proto '=https' --proto-redir '=https' https://github.com/KILORAY/kiloray/releases/latest/download/bootstrap.sh) && sudo bash -c "$s" --
```

Se estiver usando root, omita `sudo`. Para verificar o ambiente sem instalar, acrescente `--check` ao final. Para instalar manualmente, baixe [`kiloray-linux.run`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run) e [`kiloray-linux.run.sha256`](https://github.com/KILORAY/kiloray/releases/download/v1.0.4/kiloray-linux.run.sha256) do GitHub.

<details>
<summary>Verificar e instalar o pacote manualmente</summary>

Coloque o instalador e o arquivo de verificação na mesma pasta e execute o comando abaixo. Prossiga somente se a verificação for bem-sucedida.

```sh
sha256sum -c kiloray-linux.run.sha256
```

Se os valores coincidirem, execute o instalador. Na primeira instalação, informe um endereço do host acessível pelo seu computador. Para que o aplicativo detecte o host automaticamente, use o endereço IPv4 da rede local atribuído à interface de rede do host. Deixe o campo em branco para permitir apenas o acesso local.

```sh
sudo bash ./kiloray-linux.run
sudo kiloray status
sudo kiloray pair
```

</details>

Depois da instalação, execute `sudo kiloray status` para conferir o estado do serviço e o endereço HTTPS. Execute `sudo kiloray pair` para ver o código de pareamento. **O código de pareamento completo exibido por `pair` concede acesso de administrador ao host.** Não inclua esse código em capturas de tela, logs, chamados de suporte ou repositórios Git. Para instalações sem intervenção manual, consulte as [opções do instalador e a implantação via SSH](../../deploy/linux/README.md#安装选项).

### 3. Faça o pareamento do host e teste o primeiro dispositivo

1. Abra **Hosts → Buscar** e clique em **Parear** ao lado do host desejado (主机管理 → 扫描 → 配对). Para conectar um host em outra sub-rede ou usar um nome de domínio, escolha **Adicionar host → Pela internet** (添加主机 → 公网配对). Cole o código de pareamento completo e confirme que o host aparece online.
2. Abra **Celulares → Novo** (云机管理 → 新建). Selecione o host e uma imagem do Android já preparada, defina a quantidade como 1 e aguarde a inicialização do dispositivo.
3. Abra o dispositivo em uma janela separada. Acesse as configurações do Android, role a lista e volte à tela inicial. Feche a janela e abra-a novamente. Antes de adicionar mais dispositivos, confira se a transmissão é retomada e se a tela responde aos toques.

Por padrão, o gerenciamento e a transmissão de tela usam a porta TCP 17443. A porta UDP 7678 serve apenas para detectar hosts na mesma sub-rede. Não é preciso expor as portas das APIs internas nem as do ADB à internet. Consulte [Pareamento e rede](../../deploy/linux/README.md#配对与网络).

## Executar plugins hospedados no aplicativo para computador

Compradores e desenvolvedores usam a mesma conta. O cadastro exige um código de convite dentro do prazo de validade. Você pode navegar pela loja sem parear um host e instalar o aplicativo e o host sem convite.

1. Cadastre-se na [Central do desenvolvedor](https://o0o0o0o0o0o0.xyz/creator). No aplicativo para computador, abra **Plugins → Plugins hospedados** e clique em **Entrar na loja** no canto superior direito.
2. Confira o publicador, a versão e as permissões. Para plugins gratuitos, clique em **Obter grátis**. Para os demais, clique em **Ver licença** para acessar o site. Depois de obter a licença, volte ao aplicativo, clique em **Atualizar loja** e confira se aparece **Com licença**.
3. Se o plugin controlar dispositivos, selecione os que estiverem ligados em um host pareado e online e marque **Permitir uma vez**. Se ele funcionar sem dispositivos, escolha o sistema operacional quando solicitado. Configure os parâmetros e clique em **Executar agora**. Não é necessário um código de execução. O aplicativo processa lotes de até quatro dispositivos por vez, conforme a licença.
4. Acompanhe o progresso, o tempo decorrido e o resultado de cada dispositivo. O serviço recebe os parâmetros e os resultados das ações autorizadas nos dispositivos. Não informe senhas nem chaves privadas. Ao terminar, você pode sair da conta da loja. Encerrar o aplicativo também limpa a sessão local.

Você ainda pode instalar e executar plugins offline assinados em **Plugins → Plugins locais**.

## Importar uma receita de imagem

Baixe `kiloray.json` no [guia do desenvolvedor](https://o0o0o0o0o0o0.xyz/developers). Selecione o host de destino e abra o arquivo em **Imagens → Personalizar → Abrir receita**. Se a receita incluir APKs ou papéis de parede, clique em **Abrir kit** e selecione a pasta inteira.

Se faltar a imagem base necessária, clique em **Baixar e importar**. O aplicativo verifica o hash, a versão do Android e a arquitetura. Se as arquiteturas forem diferentes, troque de host ou de receita. Confira a tag da nova imagem e clique em **Compilar e importar**.

## Executar seu primeiro fluxo de trabalho

Abra **Automação → Fluxo → Modelos** (自动化 → 工作流 → 模板) e selecione **Verificar câmera** (相机启动检查). Confira as etapas e crie uma cópia. Selecione um dispositivo de teste, abra a visualização **Ao vivo** e faça um teste. Para que o fluxo reaja a uma mudança na tela, selecione um elemento na visualização ao vivo e defina o que fazer se ele aparecer e se o tempo de espera se esgotar. Teste os dois caminhos antes de selecionar vários dispositivos.

Você pode continuar editando o arquivo `.flow.json` exportado. Ele não inclui os dispositivos de destino, mas mantém os textos digitados, as mensagens de log e as condições. Revise o conteúdo antes de compartilhar o arquivo. A importação aceita até 128 KiB, 64 nós e 6 níveis de aninhamento.

**Para programar sua própria lógica**, abra **Automação → Scripts** (自动化 → 脚本编辑) e selecione um dispositivo Android de teste. Este script lê o nível da bateria sem instalar aplicativos.

```js
const level = await step("Read battery level", () => battery().level)
check(Number.isInteger(level), "Could not read a valid battery level")
return { level, low: level < (params.min ?? 30) }
```

Defina `{"min":30}` em um dispositivo e `{"min":90}` em outro. Se ambos estiverem com 82% de bateria, o primeiro retornará `low: false` e o segundo, `low: true`. Você pode consultar o histórico de etapas e o resultado de cada dispositivo separadamente. Digite `openApp` para selecionar um aplicativo instalado pelo nome em chinês. Consulte o guia de [scripts, parâmetros por dispositivo e recuperação de erros](../../desktop/docs/automation.md).

## Desenvolver e instalar um plugin

Execute estes comandos na raiz do código-fonte. Você só precisa de Node.js e Python 3 para testar o plugin de verificação da bateria em um dispositivo simulado. Use a chave privada do diretório temporário apenas para este teste.

```sh
work="$(mktemp -d)"
node plugin-sdk/cli.cjs keygen "$work/private.pem" "$work/public.pem"
node plugin-sdk/cli.cjs pack plugin-sdk/examples/battery-check "$work/private.pem" "$work/check.kplug"
node plugin-sdk/cli.cjs check "$work/check.kplug" "$work/public.pem"
node plugin-sdk/cli.cjs test "$work/check.kplug" "$work/public.pem" --params '{"min":90}'
```

O exemplo offline fixa o nível da bateria em 82%. O campo `result` deve conter `{"level":82,"ok":false}`. Isso indica que o script foi executado com sucesso e que o nível da bateria está abaixo do limite definido.

Antes de executar o plugin em um dispositivo real, peça a um administrador que [verifique o publicador e o marque como confiável](../../docs/plugins.md#2-目标主机信任发布者) no host de destino. Em **Plugins → Plugins locais**, selecione o host e clique em **Instalar plugin** (安装插件). Escolha o pacote assinado e cole a impressão digital SHA-256 da chave pública do publicador após confirmá-la por um canal confiável. Clique em **Verificar e instalar**. Revise a versão, os dispositivos, os parâmetros e as permissões desta execução. A assinatura permite verificar a integridade do pacote com a chave pública do publicador. Teste o comportamento do plugin separadamente. Nunca distribua a chave privada.

## Compilar a partir do código-fonte

Recomendamos Node.js 22, npm e Python 3.10 ou superior em um computador de desenvolvimento com macOS ou Linux. Extraia o arquivo de código-fonte e abra o diretório raiz do projeto, onde está o arquivo `package.json`.

```sh
npm ci --ignore-scripts
npm --prefix desktop ci
npm --prefix desktop run build
npm --prefix desktop start
```

No macOS, execute `npm --prefix desktop run package:mac` para gerar `desktop/artifacts/KILORAY.app`. Para gerar o instalador do Linux separadamente em `desktop/artifacts/linux/`, execute `python3 -B deploy/linux/package.py`. A janela de pareamento baixa o instalador do Linux pelo GitHub Releases. A compilação padrão usa os componentes nativos fornecidos. Para recompilá-los, você precisa das ferramentas de desenvolvimento do Android correspondentes.

Comece pelo [cliente para computador](../../desktop/), pelos [serviços do host](../../server/), pelas [ferramentas](../../tools/) ou pelos [testes](../../tests/). Mantenha os diretórios `state/` e `outputs/` intactos.

## Testes e publicação de versões

Execute as verificações offline na raiz do projeto. Teste separadamente, no hardware de destino, a inicialização dos dispositivos, a prévia das câmeras, a codificação por GPU e a capacidade de executar vários dispositivos ao mesmo tempo.

```sh
python3 -B -m unittest discover
python3 -B -m unittest deploy.linux.test_bootstrap deploy.linux.test_installer deploy.linux.test_plugin_cli
node --test tests/test_*.cjs plugin-sdk/test_sdk.cjs desktop/scripts/*.test.cjs
npm --prefix desktop run typecheck
```

- Se você extraiu o arquivo de código-fonte, execute `python3 -B tools/export-source.py` para gerar `artifacts/KILORAY-source.tar.gz` e seu arquivo SHA-256 com base no [manifesto do pacote](../../tools/source-files.txt).
- Para publicar uma versão a partir de uma cópia de trabalho do Git, revise as alterações preparadas para o commit e execute `python3 -B tools/export-source.py --check-index`. A verificação é interrompida se houver divergências na lista de arquivos, nos caminhos do índice, no conteúdo ou nas permissões de execução. Revise manualmente as alterações na lista de arquivos.

## Operação e solução de problemas

| Sintoma | O que verificar primeiro |
| --- | --- |
| A busca não encontra o host | Confira a sub-rede, o isolamento de clientes Wi-Fi e a porta UDP 7678. Se os equipamentos estiverem em sub-redes diferentes, faça o pareamento manual. |
| O host está online, mas a criação do dispositivo continua na fila | Execute `sudo kiloray status` e `sudo kiloray logs`. Verifique a memória disponível, a arquitetura da imagem, o Binder e a fila de inicialização. |
| As capturas aparecem, mas a tela fica parada | Confira se a grade de dispositivos está pausada ou em modo de captura. Abra a janela do dispositivo para verificar a taxa de quadros ao vivo. Consulte [Densidade de dispositivos e codificação](../../desktop/docs/density.md). |
| Nenhum host aparece em Plugins locais | Confirme se o host está pareado, online e é compatível com plugins v1. Depois, verifique se o host confia no publicador. |
| Um lote indica que uma operação não foi confirmada | Antes de tentar de novo, verifique o lote original e o estado do dispositivo para evitar repetir uma ação que já tenha surtido efeito. |
| Um código de pareamento foi exposto | Execute `sudo kiloray rotate` e faça novamente o pareamento dos clientes confiáveis. |

Antes de atualizar, faça backup de `/var/lib/kiloray`, `/etc/kiloray`, dos volumes do Docker e das imagens personalizadas. Guarde o instalador anterior e os diretórios de versões que os contêineres ainda mantêm montados. É possível selecionar uma versão anterior de um plugin pelo hash. Revise e desfaça separadamente as mudanças que o plugin já fez em cada dispositivo. Consulte [Atualização e recuperação do host](../../deploy/linux/README.md#运维与升级) e [Como reverter a versão de um plugin](../../docs/plugins.md#7-回退移除和撤销信任).

## Licença e contato comercial

A [KILORAY Source License 1.0](../../LICENSE) (`LicenseRef-KILORAY-1.0`) rege o material original do KILORAY incluído nesta versão. A seção 3 proíbe que a Anthropic e seus modelos leiam, escrevam ou modifiquem o material coberto pela licença. Também proíbe que qualquer pessoa permita que esses modelos processem o material por meio do Claude, do Claude Code ou de outras ferramentas. Ao distribuir o material coberto ou partes substanciais dele, mantenha o aviso de direitos autorais e o texto integral da licença.

Componentes de terceiros e materiais com licenças próprias continuam sujeitos aos respectivos termos. Consulte [NOTICE](../../NOTICE) e [THIRD_PARTY.md](../../THIRD_PARTY.md).

Para implantações em empresas, parcerias no desenvolvimento de plugins ou ajuda na adaptação de imagens, fale com [@KilorayQAQ](https://t.me/KilorayQAQ) pelo Telegram.
