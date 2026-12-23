<p align="center"><img src="./.github/assets/syntra-overview-v2.webp" alt="Syntra Studio para Windows e Android: efeitos por LED e por zona, perfis e RGB que reage aos jogos, controle de ventoinhas e sensores, controle pelo celular na rede local e atualizações pelo app." width="100%"></p>

<!-- Syntra Studio | documentação principal -->

<p align="center">
  <img src="syntra_studio/assets/logo.png" alt="Syntra Studio" width="190">
</p>

<h1 align="center">Syntra Studio</h1>

<p align="center">
  Controle unificado de RGB, ventoinhas, sensores e periféricos para Windows.
  <br>
  Um único aplicativo para gerenciar iluminação, efeitos, Canvas, perfis, jogos, overlay, controles e otimização do PC.
</p>

<p align="center">
  <a href="https://github.com/MorfyLabs/SyntraStudio/releases/latest"><img src="https://img.shields.io/github/v/release/MorfyLabs/SyntraStudio?display_name=tag&style=for-the-badge" alt="Última versão"></a>
  <a href="https://github.com/MorfyLabs/SyntraStudio/actions/workflows/build.yml"><img src="https://img.shields.io/github/actions/workflow/status/MorfyLabs/SyntraStudio/build.yml?branch=main&style=for-the-badge" alt="Build"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--2.0--or--later-blue?style=for-the-badge" alt="Licença"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows 10 e 11">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.12 no build oficial">
  <img src="https://img.shields.io/badge/C%2B%2B-17-00599C?style=for-the-badge&logo=cplusplus&logoColor=white" alt="C++17">
  <img src="https://img.shields.io/badge/Android-8%2B-3DDC84?style=for-the-badge&logo=android&logoColor=white" alt="Android 8 ou mais novo">
</p>

<p align="center">
  <a href="https://github.com/MorfyLabs/SyntraStudio/releases/latest/download/SyntraStudio-Setup.exe"><img src="./.github/assets/botao-windows.svg" alt="Baixar para Windows" width="250" height="64"></a>
  <a href="https://github.com/MorfyLabs/SyntraStudio/releases/latest/download/SyntraMobile.apk"><img src="./.github/assets/botao-android.svg" alt="Baixar para Android" width="250" height="64"></a>
  <a href="https://github.com/MorfyLabs/SyntraStudio/releases"><img src="./.github/assets/botao-versoes.svg" alt="Ver todas as versões" width="250" height="64"></a>
</p>

---

## Visão geral

O **Syntra Studio** é um aplicativo desktop para centralizar o controle da iluminação RGB e da refrigeração do computador. A aplicação combina uma interface nativa em **Python + PySide6** com o núcleo do **OpenRGB 1.1**, compilado como biblioteca compartilhada e carregado diretamente pelo processo do Syntra.

O OpenRGB não precisa estar instalado, aberto ou executando como servidor separado. A comunicação entre Python e o núcleo nativo é feita por uma ponte C/C++ e `ctypes`.

O foco de distribuição e suporte do projeto é **Windows 10 e Windows 11 (64 bits)**. A presença de caminhos internos para outros sistemas não significa que exista um fluxo oficial de build, instalação ou suporte para eles.

> **Versão do código:** veja `__version__` em `syntra_studio/__init__.py` (o `pyproject.toml` lê dali). Cada versão publicada gera a Release `vX.Y.Z` com o instalador.
>
> **Sobre o que foi testado:** a suíte automatizada roda no CI do Windows, mas boa parte do hardware (mouse Redragon M686, mouse Rapoo VT9 PRO, JBL Quantum 610, teclado genérico, controles, Isengard 360 mm) **ainda não foi validada em equipamento real**. As seções abaixo dizem o que está implementado e o que ainda é rascunho ou hipótese.

## Funcionalidades

### Controle RGB

- Detecção e controle de dispositivos compatíveis com os controladores do OpenRGB 1.1 embarcado.
- Controle global ou individual por dispositivo.
- Configuração de efeitos por zona/saída, quando o hardware permite.
- Ajuste de cor, brilho, velocidade e direção conforme os recursos expostos pelo controlador.
- Efeitos por software e modos executados diretamente pelo firmware do dispositivo.
- Sincronização de efeitos entre dispositivos selecionados.
- Pintura personalizada por LED e identificação visual de zonas.
- Desligamento geral, por dispositivo ou saída.

Entre os efeitos por software estão:

| Efeito | Comportamento |
|---|---|
| Desligado | LEDs apagados |
| Estático | Cor uniforme |
| Personalizado | Cor definida individualmente para cada LED |
| Gradiente | Transição entre cores |
| Respiração | Variação gradual de brilho |
| Arco-íris | Animação multicolorida |
| Ciclo de espectro | Alternância contínua de tonalidades |
| Onda de cor | Movimento de cores entre LEDs |
| Starlight | Pontos de luz animados |
| Canvas | Composição do Canvas distribuída pelos LEDs |

A lista de modos disponíveis também depende das capacidades reportadas pelo firmware de cada dispositivo.

### Integrações específicas

**Corsair iCUE SDK v4**

- Integração por meio do SDK oficial da Corsair.
- O iCUE precisa permanecer aberto e com a opção **Enable SDK** habilitada.
- A DLL do SDK não é distribuída pelo Syntra: o próprio aplicativo obtém o pacote oficial e guarda a biblioteca na pasta de configuração do usuário.
- O núcleo OpenRGB desativa os detectores Corsair conflitantes quando a integração iCUE está ativa, evitando disputa pelo acesso ao hardware.

**Redragon Ucal Pro (USB HID)**

- Integração direta com o dispositivo identificado por VID/PID `258A:010C`.
- Controle global e individual de LEDs usando relatórios HID baseados em templates capturados.
- Layout visual do teclado para calibrar a associação entre teclas e slots físicos.
- O mapa calibrado é salvo localmente.
- A iluminação é editada em rascunho e só é enviada ao controlador ao clicar em **Gravar na memória do teclado**. Não há gravação automática ao abrir o programa, alterar controles ou atualizar a prévia.
- O comando de gravação grava uma imagem estática na memória do controlador; efeitos animados são convertidos em uma imagem. Para animações, use os efeitos internos do teclado.

- **Sincronização com a memória**: a memória do teclado é a verdade e a tela é rascunho. O Syntra lê (só leitura) ao achar o aparelho, ao abrir a página, ao voltar à janela, após mudança de dispositivo USB e depois de acordar o PC; rascunho da sessão nunca é sobrescrito pela leitura. "Sincronizado" só aparece depois de gravar, reler e comparar. Nada disso foi testado em teclado real.

> A integração Ucal Pro é específica para o protocolo/layout implementado no código. Não representa suporte genérico a todos os teclados Redragon.

### Camadas reativas de teclado

Em teclados com matriz e mapeamento disponível, efeitos podem ser desenhados sobre a iluminação base:

- **Reactive:** a tecla acende quando pressionada.
- **Ripple:** uma onda se propaga a partir da tecla pressionada.

A implementação utiliza o estado de teclas do Windows para produzir os quadros visuais. Ela não tem a finalidade de registrar texto digitado ou manter histórico de digitação.

### Canvas

O Canvas distribui uma composição visual pela área de LEDs dos dispositivos.

- Efeitos procedurais, como onda, plasma, rotação e ripple.
- Exibição de imagens, GIFs e vídeos.
- Espelhamento da tela.
- Layout para posicionar e dimensionar as zonas dos dispositivos.
- Renderização de quadros e envio pelo mecanismo de efeitos do aplicativo.

A disponibilidade e a fluidez dependem do número de LEDs, do dispositivo e da taxa de atualização suportada.

### Iluminação vinculada a jogos

O aplicativo identifica jogos em execução e, quando existe uma integração de estado disponível, utiliza os dados recebidos para adaptar a iluminação. Por padrão, o projeto não depende de injeção de DLL nem de leitura de memória dos processos dos jogos.

| Jogo / integração | Fonte de dados / comportamento |
|---|---|
| Counter-Strike 2 | Game State Integration: vida, colete, flashbang, fogo e bomba |
| Dota 2 | Game State Integration: vida, mana e estado da partida |
| League of Legends | Live Client Data API: vida e mana durante a partida |
| Overwatch 2 | Detecção do processo e integração Razer Chroma |
| Diablo IV | Detecção do processo e integração Razer Chroma |
| Apex Legends | Detecção do processo e integração Razer Chroma |
| Fortnite | Detecção do processo e integração Razer Chroma |
| Call of Duty | Detecção do processo e integração Razer Chroma |
| Rainbow Six Siege | Detecção do processo e integração Razer Chroma |
| Cyberpunk 2077 | Detecção do processo e integração Razer Chroma |
| The Last of Us Part I / II | Detecção do processo e perfil vinculado |

**Importante:** detectar que um jogo está aberto não significa que o Syntra tenha acesso ao estado da partida. Nos jogos sem integração de estado, a aplicação pode reconhecer o processo e aplicar o perfil vinculado, sem receber eventos detalhados do jogo.

**Método avançado (opt-in, risco de banimento):** no card do jogo é possível instalar uma `RzChromaSDK64.dll` do Syntra na pasta do jogo (`native/chroma_wrapper`), que repassa os efeitos por memória compartilhada. A DLL original é guardada como `.syntra-backup` e restaurada ao desinstalar. Só 64 bits; jogos que conferem a assinatura da Razer ignoram a DLL. Fora desse método, o projeto não injeta DLL nem lê memória dos jogos.

A integração Razer Chroma usa uma interface local compatível com o protocolo Chroma. A comunicação depende da disponibilidade da porta local correspondente; outro software, como o Razer Synapse, pode disputar esse recurso.

### Ventoinhas, sensores e segurança térmica

O monitoramento e o controle térmico são implementados por integração com **LibreHardwareMonitor**, carregada via pythonnet em um processo separado (ver *Sensores e painel Fans*).

- Leitura de temperaturas e rotações (RPM) expostas pelo hardware, incluindo módulos DIMM com sensor térmico acessível via SPD.
- Painel de sensores personalizável: arraste cartões para agrupar componentes, separe grupos, minimize cartões, ajuste a largura e escolha uma cor independente por componente. O layout fica salvo localmente.
- Controle por velocidade fixa ou curva de temperatura.
- Perfis predefinidos: silencioso, equilibrado, desempenho e máximo.
- Curvas personalizadas e seleção da fonte de temperatura.
- Piso mínimo de rotação por ventoinha.
- Identificação de ventoinhas por alteração temporária da rotação.
- Modo de segurança: temperatura crítica ou perda do sensor da curva levam os controles gerenciados a 100%.
- Ao encerrar o aplicativo ou ocorrer falha, os controles são devolvidos ao modo automático do hardware.

A disponibilidade depende da placa-mãe, GPU, memória, firmware, drivers e permissões do Windows. A leitura térmica dos módulos DIMM depende de o módulo expor sensor SPD e de o controlador/barramento permitir o acesso. Alguns controladores exigem execução como administrador e o driver **PawnIO**. Nem todo sensor detectado oferece um controle de ventoinha gravável.

### Display SuperFrame Isengard

A integração Isengard é independente dos dispositivos RGB e aparece como um dispositivo próprio na navegação quando o adaptador USB-Serial CH340 esperado é detectado (`VID_1A86`, `PID_7523`).

- Página individual com seleção separada de temperatura, RPM da bomba e RPM das fans.
- O campo de temperatura aceita apenas sensores térmicos; os campos de bomba e fans listam todo o inventário RPM para permitir selecionar uma bomba que o LibreHardwareMonitor classifique como `Fan`.
- Os nomes personalizados de fans e componentes são compartilhados entre a página Fans, os cartões de sensores e a página Isengard.
- Transmissão serial experimental pelo CH340 em 115200 baud, 8N1. O pacote contém temperatura em décimos de °C e RPM da bomba/fans em inteiros de 16 bits big-endian; a confirmação esperada é `0x21`.
- Keepalive `02 01 00` para manter o display ativo, enviado a cada 69 segundos enquanto a conexão permanece aberta.
- Intervalo de atualização configurável entre 0,5 e 10 segundos, padrão de 1 segundo; a preferência fica salva localmente.
- O envio começa automaticamente quando o CH340 é detectado e os três sensores foram selecionados; pode ser pausado pelo controle da página Isengard.
- Reaproveita o snapshot do `FanService`; não inicia uma segunda instância do LibreHardwareMonitor.
- A comunicação serial não acessa PWM, OpenRGB, iCUE ou a Commander Core XT.
- **Validação física pendente:** o protocolo foi publicado por um projeto comunitário testado no Isengard Smart 240 mm com CH340 `1A86:7523`; a variante SF-W360B-S de 360 mm precisa ser confirmada no hardware do usuário. O Syntra exibe o estado de envio e se recebeu ACK.
### Display ROUND5 Zephyro

A integração ROUND5 é uma página nativa em PySide6 para o LCD do water cooler. Ela só aparece na navegação depois que o Syntra encontra o controlador serial USB e confirma o modelo exato pela resposta de identificação do próprio display (`TXW818-ST7701S-4.0inch`).

- Identificação serial pela família VID/PID `33C3:7788` e `33C3:7791–7810`, seguida da consulta de identidade do painel (comando `0x06`).
- Comunicação serial 2.000.000 baud, 8N1, usando o enquadramento binário e checksum do R5ync.
- Biblioteca local de imagens, GIFs e vídeos, com arquivos copiados para a pasta de configuração do Syntra.
- Perfis de transmissão equivalentes aos do R5ync: desempenho, equilibrado e qualidade, aplicados conforme modelo, firmware e região retornada pelo painel.
- O intervalo de envio também considera o tamanho real do JPEG e a capacidade física da serial 2 Mbps; selecionar 60 FPS define um teto de perfil, não uma promessa de 60 FPS com qualquer imagem.
- Compressão JPEG adaptativa com poucas tentativas por quadro, sem `flush()` síncrono a cada imagem; quadros atrasados são limitados pela cadência efetivamente possível.
- Prévia, rotação automática/manualmente ajustável, brilho do LCD, envio em tempo real e reprodução em loop de GIF/MP4.
- Editor visual **Personalizar** com canvas na resolução do LCD, widgets arrastáveis de temperatura CPU/GPU e RPM de bomba/fans, texto livre, cor, tamanho, posições persistidas e envio de um layout independente de imagem.
- Layout personalizado pode ser sobreposto à imagem/GIF/vídeo ou enviado sozinho. Sensores são lidos pelo `FanService` existente.
- O serviço ROUND5 é independente do Isengard e não assume controle de PWM, bomba ou ARGB pelo protocolo do LCD. O controle térmico continua no painel Fans e o RGB continua nas integrações de dispositivos/controladores.

A reprodução de vídeo usa Qt Multimedia e depende dos codecs disponíveis; MP4/H.264 é a opção mais compatível. O teste automatizado cobre montagem dos quadros, perfis regionais, orientação, compressão, fila de transmissão e editor visual. A validação final de taxa de quadros e orientação continua dependente do cooler físico conectado.

### Reprodução e perfis do LCD ROUND5

- Imagem, GIF e MP4 repetem continuamente; **Pausar** mantém o último quadro e **Parar** encerra a transmissão. O modo de imagem fica ativo entre quadros e há keepalive sem apagar o display.
- Três perfis de envio (25/30/até 60 FPS) com limites JPEG por região/firmware, seguindo o `region.json` do R5ync. A cadência é calculada pelo tamanho de cada quadro e pela largura de banda da serial.
- Rotação automática (`defaultRotate`/ângulo do painel) ou manual (0°, 90°, 180°, 270°), aplicada ao quadro final composto, com rotação própria só para a prévia.
- **Editor** visual com abas *Perfis* (galeria com miniaturas) e *Editor*: textos, dados de sensores, barras, arcos, blocos de cor, gráficos e mídia, com alças para redimensionar, girar e escolher faixa min/max, trilha e preenchimento (gradiente, segmentado ou cor única).
- Perfis ficam em `config.round5.themes`; cada jogo pode ter um perfil ligado.

### Perfil do LCD por jogo (RGB ON GAME)

- Com o interruptor **Funcionar com RGB ON GAME** ligado no cabeçalho do LCD, o Syntra aplica o perfil do LCD ligado ao jogo aberto e, ao fechar o jogo, devolve o perfil/quadro/mídia de antes.
- Se você trocar, pausar ou parar a mídia durante o jogo, o Syntra deixa de mexer até o jogo fechar.
- A mídia padrão fica guardada enquanto uma mídia de jogo está no LCD, para recuperação caso o app caia.
- A playlist por jogo antiga continua no modelo de dados, mas não tem mais tela.
- Reproduzir vídeo no LCD físico precisa ser validado no hardware.

### Sensores e painel Fans (processo separado)

A leitura de sensores acontece em um **processo à parte** (`SyntraStudio.exe --lhm-worker`, protocolo JSON por linha). O motivo é que, em alguns PCs, a leitura da CPU pela LibreHardwareMonitor leva de 6 a 30 s e travava a interface inteira. Se o processo auxiliar não sobe, o app volta ao modo antigo dentro do processo (`SYNTRA_LHM_INPROC=1` força esse modo).

Temperaturas de CPU, GPU, placa-mãe, memória (módulos com sensor SPD acessível) e SSD/NVMe entram no mesmo inventário usado pela página Fans e pelo Isengard. Com a janela escondida e o overlay desligado, a GPU NVIDIA é lida a cada 2 s para reduzir o consumo.

### Overlay de FPS e sensores

- Aba **Overlay** com FPS, tempo de quadro, 1% low, gráfico e leituras de GPU/CPU/RAM, com temas prontos, fonte, cores, posição, escolha do monitor, linhas e alertas; atalho `Ctrl+Shift+O`.
- FPS medido por **ETW** (eventos de apresentação do DXGI/D3D9) em Python, sem injetar DLL nos jogos; exige administrador.
- Janela transparente que deixa o clique passar e se reafirma no topo.
- Com o **RTSS** aberto, o texto vai para a memória compartilhada documentada dele e aparece até em tela cheia exclusiva.
- O MSI Afterburner e o RTSS não são usados como dependência: o Syntra funciona sem eles.

### Otimização do PC

Aba **Otimização** (lógica sem Qt em `optimizer.py`):

- **Limpeza de arquivos** por categoria: temporários, relatórios de erro, miniaturas, cache do Windows Update, cache de shaders, navegadores e lixeira. Primeiro só mede; só apaga o que o usuário confirma e ignora arquivos em uso ou com menos de 10 minutos.
- **Liberar RAM**: esvazia o working set dos outros processos e a lista de espera (precisa de administrador). Pula o jogo aberto, o desktop do Windows e o próprio Syntra.
- **Atalhos de acessibilidade**: desliga só o *atalho* das teclas de aderência/filtro/alternância (não o recurso), e restaura quando o jogo fecha ou o app sai.
- **Modo jogo**: ao detectar um jogo novo, roda uma otimização leve (apenas temporários e relatórios de erro; o cache de shaders fica de fora porque causa engasgo) e mostra um aviso no canto da tela. Jogos que já estavam abertos quando o Syntra iniciou não são otimizados.

### Controles de videogame

- **DualSense / DualSense Edge / DualShock 4 / Xbox / genéricos (HID)**: leitura por HID e XInput, página com desenho ao vivo do controle.
- **Luz do controle**: barra de luz do DualSense entra em "Todos os dispositivos", com sincronização, cor própria, luzes de jogador e luz do botão de mudo.
- **Funções do DualSense**: gatilhos adaptativos, giroscópio/acelerômetro, segundo dedo do touchpad, volumes de alto-falante/fone/microfone e microfone mudo. Hápticos/alto-falante pelo áudio USB de 4 canais (só USB). No Edge, botões Fn e pás viram tecla ou botão de controle.
- **Correção de drift**: centro calibrado, zona morta radial com reescala, alcance e zona dos gatilhos, com calibração automática (analógico solto por 2,5 s).
- **Controle virtual Xbox 360** (ViGEmBus) com a vibração do jogo devolvida ao controle real, e **HidHide** para esconder o físico. Regra do projeto: o controle virtual só existe com a correção de drift ligada. ViGEmBus e HidHide instalam por Ajustes > Drivers e programas (winget).
- **Perfis por jogo** de ajustes do controle, escolhidos pelos jogos abertos.
- Testado no Xbox Series X|S por Bluetooth; o restante (DualSense USB/BT, GameSir etc.) está implementado a partir do protocolo e dos testes simulados, e falta validar no hardware.

### Calibração de cor

Cada aparelho tem ganho R/G/B próprio (0–1) para compensar LEDs que "puxam" para uma cor. É aplicado só no envio ao hardware (a prévia na tela não muda), não entra nos perfis e não afeta "Todos".

### Periféricos que o Syntra reconhece

A aba **Dispositivos** mostra, além dos aparelhos controláveis, periféricos detectados pelo Windows (`inventory.py`, só leitura via PowerShell):

| Periférico | Situação |
|---|---|
| **Teclado Genérico** (qualquer teclado USB que o Syntra não controla) | Página com Tecla de Aderência, Num/Scroll/Caps Lock, **macros** e **auto clique** (ver abaixo). Tudo é software no Windows; nada é enviado ao teclado. |
| **Redragon Horus K619 RGB** (`258A:0049`) | Reconhecido por ID e nome, com foto própria e as funções de software do teclado genérico. A luz (22 modos, cor, brilho e velocidade) é gravada na memória do teclado, com backup e conferência; a cor por tecla ainda não (formato desconhecido). Ainda não testado no teclado real. Ver [docs/hardware/redragon-k619.md](docs/hardware/redragon-k619.md). |
| **Rapoo VT9 PRO** (`24AE:418A`, `185A`, `1601`, `4146`, `1616`, `1861`, `4400`, `1200`, `4411`, `1211`) | Reconhecido por ID (cabo e receptor viram um card só, com foto própria). Página no estilo do controle: mouse desenhado e animado (frente e costas lado a lado, clique nos botões, modo de teste) e as funções do software oficial da Rapoo (DPI de 7 estágios, botões com combinação de teclas, polling até 8000 Hz conforme o modelo, LOD, debounce, macros com gravação, vários perfis) **só como rascunho: nada é enviado ao mouse**, porque o protocolo ainda não foi decifrado. O VT9 PRO não tem luz controlável no software. Ver [docs/hardware/rapoo-vt9-pro.md](docs/hardware/rapoo-vt9-pro.md). |
| **Mouse Redragon Vampire Elite M686** | Página com abas Luz/DPI/Botões/Macros/Avançado. **Hoje só o DPI é gravado no mouse**, pelo botão "Gravar no mouse" (lê, confirma, grava bloco a bloco numa lista branca, relê e compara). Luz, polling, botões e macros ficam em rascunho até o mapa de memória ser confirmado. Escrita ainda não testada no mouse real. Ver [docs/hardware/redragon-m686-mouse.md](docs/hardware/redragon-m686-mouse.md). |
| **Outros mouses** (ex.: Logitech M90) | Apenas os ajustes do Windows (velocidade do ponteiro, aceleração, rolagem, duplo clique). |
| **Fone JBL Quantum 610** | Reconhecido pelo nome; o protocolo de luz ainda não foi encontrado. Ver [docs/hardware/jbl-quantum-610.md](docs/hardware/jbl-quantum-610.md). |
| **Hardware do PC** | Card em Ajustes > Dispositivos com SSD/HD, cada pente de RAM, etc. |

Mouse e fone **não** são `Device`: ficam fora de "Todos", do motor de efeitos e dos perfis.

#### Teclado genérico: macros e auto clique

- **Macros**: digitar um texto, enviar uma combinação ("Ctrl+C Ctrl+V") ou abrir programa, arquivo ou site, acionados por um atalho global (`RegisterHotKey`; o Syntra avisa se outro programa já usa a combinação). Combinação sozinha só vale para F1–F24, Insert, Delete, Home, End, PgUp, PgDn, Pause, PrtSc e teclado numérico; letras exigem Ctrl/Shift/Alt/Win.
- **Auto clique**: escolhe a combinação, o botão (esquerdo/direito/meio) e o intervalo (10–60000 ms); a mesma combinação liga e desliga. Também aparece na página de todo teclado com luz.
- **Windows**: Tecla de Aderência (só o ligar/desligar do recurso, sem alterar o atalho do Shift 5×) e Num/Scroll/Caps Lock.
- Nada disso foi testado no Windows além de objetos simulados e do CI.

### Suspensão e estado de energia

Ao suspender o PC, o Syntra pausa o motor e manda preto (menos Ucal e aparelhos liberados); ao acordar, retoma. Isso evita RAM acesa com o PC suspenso. Fora de foco a prévia cai para 8 quadros/s e, minimizado, o app libera memória.

### Perfis e experiência de uso

- Criação, aplicação, duplicação, renomeação e exclusão de perfis.
- Configurações salvas localmente em JSON.
- Três temas: **SYNTRA** (padrão, azul-noite), **Dark** e **Light**; o botão da barra de título mostra o tema atual.
- Interface desktop nativa em Qt (PySide6), sem QtWebEngine; visual em vidro desenhado só com QPainter por desempenho.
- Barra lateral com RGB ON GAME, Início, Dispositivos, Fans, Overlay, Otimização, Perfis e Ajustes, mais os controles conectados; o Início resume aparelhos, jogos, sistema e fans.
- Fotos dos aparelhos: biblioteca própria em `syntra_studio/assets/devices` (ligada por `vinculos.json`, também lida do GitHub a cada busca), fotos oficiais da Razer pelo VID:PID, ou uma imagem escolhida pelo usuário.
- Inicialização com o Windows como tarefa agendada elevada (o app sempre abre como administrador).
- Instância única e log em `%APPDATA%\syntra-studio\syntra-studio.log`.
- Verificação e instalação de atualizações por GitHub Releases nas versões instaladas (aba Atualizações e sino da barra de título).

### Syntra Mobile (controle pelo celular)

Controle o Syntra pelo celular, na mesma rede local do PC: pelo app Android ou pelo navegador.

1. No PC, abra **Ajustes > Integrações > Syntra Mobile** e ligue a opção (fica ligada).
2. **Android:** aponte a câmera para o QR code que aparece no PC. Se o app estiver instalado, a página oferece abri-lo;
   se não, o mesmo botão baixa o
   [SyntraMobile.apk](https://github.com/MorfyLabs/SyntraStudio/releases/latest/download/SyntraMobile.apk) (o Android
   pede para permitir apps de fora da loja). Dentro do app também há **Ler o QR code do PC**, e ele procura o PC na rede
   sozinho (aí é só digitar o PIN).
3. **Outros celulares:** abra o endereço que aparece no PC no navegador e digite o PIN.

O app se atualiza sozinho: ao abrir, confere a última versão no GitHub, baixa e pede ao Android para instalar. Isso
exige que as versões sejam assinadas com a mesma chave (segredo `ANDROID_KEYSTORE_B64` do repositório, ver
`android/build.sh`). O APK é só a porta de entrada: a tela vem do Syntra do PC, então ela acompanha as atualizações do
PC. O app usa a biblioteca [ZXing](https://github.com/zxing/zxing) (Apache 2.0) para ler o QR code.

O celular tem telas de Início, Dispositivos, Jogos, Fans, Overlay, Otimização, Perfis, Controles e telas e Ajustes,
com os mesmos três temas. Mostra os mesmos aparelhos do Início do PC e, tocando em cada um, os ajustes dele: nome,
saídas e LEDs, calibração de cor, DPI do M686, ponteiro e rolagem, luz do K619, teclas, auto clique e macros, barra de
luz, gatilhos, vibração e drift do controle, display do Isengard e tela do water cooler. Curvas das fans, Canvas,
pintura tecla a tecla e o editor do LCD continuam só no PC.

Segurança: desligado por padrão; só aceita a rede local; cada celular é pareado com um PIN de 6 dígitos; a porta
(37900) é aberta no Firewall só para redes marcadas como particulares. A conexão é HTTP sem criptografia: use na sua
rede de casa. Um celular pareado muda luzes, fans e ajustes dos aparelhos, limpa arquivos temporários e cria e roda
macros (um macro pode digitar, apertar teclas e abrir programas, com o Syntra como administrador).

### Interface de linha de comando

O projeto oferece o comando `syntra-studio-cli` para listar dispositivos, definir efeitos, configurar zonas e manter animações em execução.

Exemplos:

```powershell
syntra-studio-cli list
syntra-studio-cli set --mode sw:static --color "#ff0000"
syntra-studio-cli set --device razer --mode sw:rainbow
syntra-studio-cli zones --device nollie --leds 30,30,0,0,0,0,0,0
syntra-studio-cli run
```

O filtro `--device` aceita parte do nome ou identificador do dispositivo. Consulte `syntra-studio-cli --help` e os subcomandos para as opções disponíveis.

## Download e instalação

1. Abra a página de [Releases](https://github.com/MorfyLabs/SyntraStudio/releases/latest).
2. Baixe o instalador `SyntraStudio-Setup-X.Y.Z.exe`.
3. Execute o instalador e siga as instruções.

O instalador é configurado para instalação por usuário. O aplicativo empacotado solicita elevação do Windows porque alguns recursos de acesso a sensores e controladores dependem de privilégios administrativos.

Durante a instalação, é possível selecionar a instalação do **PawnIO**, necessário para determinados recursos de acesso de baixo nível ao hardware. O PawnIO é obtido de sua distribuição oficial, não é um componente escrito pelo Syntra.

### Windows SmartScreen

O instalador pode não possuir assinatura digital. O Windows pode, portanto, exibir um aviso do SmartScreen. Antes de executar, confira se o arquivo veio da página oficial de Releases do projeto.

### Atualizações

A aplicação instalada consulta as GitHub Releases e pode oferecer o download do instalador mais recente. Quando executada diretamente do código-fonte, a atualização automática não substitui o ambiente de desenvolvimento.

## Requisitos

### Aplicativo instalado

- Windows 10 ou Windows 11, 64 bits.
- Hardware RGB suportado pelos controladores embarcados do OpenRGB 1.1 ou pelas integrações específicas implementadas.
- Para ventoinhas e sensores: hardware reconhecido pelo LibreHardwareMonitor.
- PawnIO e elevação administrativa quando exigidos pelo controlador.

O suporte é específico por dispositivo e firmware. A presença de um controlador no OpenRGB não garante que todos os modos ou recursos estejam disponíveis em todos os modelos.

### Desenvolvimento e build local

- Python **3.12** para seguir o fluxo de build validado pelo script do projeto.
- Visual Studio 2022 Build Tools com o workload de desenvolvimento C++.
- CMake, normalmente instalado junto ao Visual Studio Build Tools.
- Inno Setup 6, somente para gerar o instalador com a opção `-Installer`.

O metadado do pacote Python declara `requires-python = >=3.10`, mas o script de build recria o ambiente virtual caso ele não use Python 3.12. Para reproduzir o pacote Windows, use Python 3.12.

## Desenvolvimento

Clone o repositório:

```powershell
git clone https://github.com/MorfyLabs/SyntraStudio.git
cd SyntraStudio
```

Crie o ambiente virtual e instale as dependências:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

Execute os testes:

```powershell
python -m pytest -q
```

Inicie a interface:

```powershell
python -m syntra_studio
```

### Build completo para Windows

O script automatiza os testes, a obtenção das dependências nativas, a compilação do núcleo OpenRGB, o empacotamento com PyInstaller e, opcionalmente, a geração do instalador.

```powershell
# Testes + núcleo nativo + aplicativo empacotado
.\scripts\build-windows.ps1

# Inclui o instalador Inno Setup
.\scripts\build-windows.ps1 -Installer

# Compila e abre o aplicativo ao final
.\scripts\build-windows.ps1 -Run
```

Para ignorar os testes:

```powershell
.\scripts\build-windows.ps1 -SkipTests
```

Saídas esperadas:

```text
dist/
├── SyntraStudio/
│   └── SyntraStudio.exe
└── SyntraStudio-Setup-X.Y.Z.exe   # quando usado -Installer
```

O build nativo prepara a DLL do OpenRGB, bibliotecas auxiliares, módulos PawnIO e avisos de licença de terceiros. O executável é empacotado no formato de diretório do PyInstaller, não como um único arquivo independente.

### Testes

```powershell
python -m pytest -q
```

A suíte (700+ testes) cobre Canvas, efeitos, gerenciamento de dispositivos, ventoinhas, jogos, interface, OpenRGB, iCUE, Ucal Pro, ROUND5, controles, mouse/teclado, inventário, otimizador e atualização. O teste do núcleo nativo usa só dispositivos de depuração, sem depender de periféricos físicos. Os testes não enviam entrada real ao sistema: no CI, o teclado/atalhos usam objetos falsos.

Não há um fluxo de testes suportado fora do Windows: o CI do Windows é a verificação de referência.

## Arquitetura

```mermaid
flowchart TD
    UI["Interface PySide6"] --> CORE["Gerenciador e configurações"]
    CLI["CLI"] --> CORE
    CORE --> FX["Motor de efeitos RGB"]
    CORE --> GAME["Integrações com jogos"]
    CORE --> FAN["Sensores e controle de ventoinhas"]
    FX --> ORGB["Ponte C/C++"]
    ORGB --> LIB["OpenRGB 1.1 embarcado"]
    LIB --> DEV["Dispositivos RGB compatíveis"]
    FX --> HID["USB HID: Ucal Pro e DualSense"]
    FX --> ICUE["Corsair iCUE SDK v4"]
    FAN --> WRK["Processo --lhm-worker"]
    WRK --> LHM["LibreHardwareMonitor"]
    FAN --> ISG["Display Isengard (serial CH340)"]
    FAN --> LCD["LCD ROUND5 (serial)"]
    UI --> KB["Teclado/mouse: macros, auto clique, ajustes do Windows"]
    UI --> PAD["Controles: drift, ViGEmBus, HidHide"]
    UI --> OPT["Otimização e overlay (ETW / RTSS)"]
```

## Estrutura do repositório

```text
SyntraStudio/
├── .github/workflows/       # Build, testes, tag e Release
├── docs/                    # Análises de hardware (docs/hardware) e protocolo do Isengard
├── native/
│   ├── bridge/              # Ponte C/C++ para o núcleo OpenRGB
│   ├── chroma_wrapper/      # RzChromaSDK64.dll do Syntra (método avançado)
│   ├── CMakeLists.txt       # Build da biblioteca nativa
│   ├── fetch_openrgb.py     # Preparação do código OpenRGB
│   └── fetch_lhm.py         # Obtenção da biblioteca de sensores
├── packaging/windows/       # PyInstaller, launcher, Inno Setup
├── scripts/build-windows.ps1
├── syntra_studio/
│   ├── devices/             # OpenRGB, iCUE, Ucal Pro, DualSense (luz)
│   ├── gui/                 # Interface PySide6 (janela, páginas, editor, LCD)
│   │   └── lcd/             # Editor e quadros do LCD ROUND5
│   ├── assets/devices/      # Fotos dos aparelhos + vinculos.json
│   ├── manager.py effects.py canvas.py color.py   # Motor RGB
│   ├── fans.py fans_worker.py isengard.py         # Sensores e displays
│   ├── round5*.py           # LCD do water cooler
│   ├── games.py game_fx.py chroma_wrapper.py      # Jogos
│   ├── gamepad*.py vpad.py pad_audio.py           # Controles
│   ├── inventory.py mouse_*.py winmouse.py        # Periféricos
│   ├── keyboard_*.py hotkeys.py                   # Teclado genérico
│   ├── overlay.py fps.py rtss.py optimizer.py     # Overlay e otimização
│   ├── updater.py autostart.py                    # Atualização e inicialização
│   └── cli.py               # Interface de linha de comando
├── tests/                   # Testes automatizados
├── CLAUDE.md                # Contexto interno de desenvolvimento
├── pyproject.toml           # Metadados e dependências Python
└── README.md
```

## Tecnologias

| Tecnologia | Responsabilidade |
|---|---|
| Python | Aplicação, lógica e integrações |
| PySide6 / Qt | Interface gráfica desktop |
| C++17 e CMake | Compilação do núcleo nativo |
| OpenRGB 1.1 | Detecção e controle RGB embarcados |
| ctypes | Comunicação Python com a biblioteca nativa |
| USB HID | Comunicação direta com o Redragon Ucal Pro |
| Corsair iCUE SDK v4 | Integração com dispositivos Corsair |
| LibreHardwareMonitor | Sensores e controle de ventoinhas |
| pyserial | Detecção de portas seriais USB (sem abrir a COM do Isengard) |
| pythonnet | Interoperação com a biblioteca .NET |
| PyInstaller | Empacotamento do aplicativo |
| Inno Setup 6 | Instalador Windows |
| Win32 via ctypes | SendInput, RegisterHotKey, HID, WASAPI, XInput, ETW |
| ViGEmBus / HidHide | Controle virtual e ocultação do controle físico (opcionais, via winget) |
| pytest | Testes automatizados |

## Solução de problemas

**Nenhum dispositivo RGB foi encontrado**
- Feche temporariamente softwares que disputem acesso ao mesmo controlador USB.
- Faça uma nova busca de dispositivos no Syntra.
- Confira se o dispositivo e o controlador são compatíveis com a versão embarcada do OpenRGB.

**Um dispositivo não responde ou apresenta efeitos inconsistentes**
- Verifique se o software do fabricante está controlando o mesmo hardware.
- Para Corsair, mantenha o iCUE aberto e habilite o SDK.
- Se o dispositivo foi aberto pelo controlador conflitante anteriormente na mesma sessão, reinicie o Syntra após alterar a integração.

**iCUE não encontra os dispositivos Corsair**
- Abra o iCUE e habilite **Enable SDK**.
- Confirme que a DLL oficial do SDK está disponível na pasta de configuração do usuário.
- Evite que o OpenRGB e o iCUE tentem controlar o mesmo dispositivo simultaneamente.

**Ventoinhas ou sensores não aparecem**
- Confira a compatibilidade com LibreHardwareMonitor.
- Instale o PawnIO quando necessário.
- Execute o aplicativo com a elevação solicitada pelo Windows.
- Lembre que nem todo sensor expõe um canal de controle gravável.

**O Ucal Pro não mapeia as teclas corretamente**
- Abra a tela de calibração e associe os slots aos locais físicos correspondentes.
- Confira o layout do teclado e a conexão USB.
- O knob do modelo documentado não possui LED.

**A iluminação do jogo não reage**
- Confira se a integração correspondente está habilitada.
- Para CS2 e Dota 2, verifique a configuração Game State Integration.
- Para League of Legends, os dados da Live Client Data API são disponibilizados durante uma partida.
- Para integrações Chroma, confira a disponibilidade da interface/porta local e possíveis conflitos com outros softwares.

**O mouse ou o teclado aparece como "Genérico" ou sem luz**
- Mouse e teclado que o Syntra não controla só recebem funções de software (ajustes do Windows, macros, auto clique); nada é enviado ao aparelho.
- O mouse M686 grava apenas o DPI; luz, botões e macros continuam em rascunho.

**Uma macro ou o auto clique não dispara**
- A combinação pode estar em uso por outro programa (o Syntra avisa). Letras sozinhas não são aceitas: use Ctrl/Shift/Alt/Win ou uma tecla F, Insert, Delete, etc.

### Logs e configurações

No Windows, os dados persistentes são armazenados em:

```text
%APPDATA%\syntra-studio\
```

O log principal da instalação fica em:

```text
%APPDATA%\syntra-studio\syntra-studio.log
```

## CI e publicação

`.github/workflows/build.yml` roda os testes no Windows, compila o núcleo nativo, empacota com PyInstaller e gera o instalador. **Publicar uma versão** é mudar `__version__` em `syntra_studio/__init__.py` e enviar para a `main`: o workflow cria a tag `vX.Y.Z` e a Release com `SyntraStudio-Setup-X.Y.Z.exe`, e os apps instalados se atualizam a partir dela. O fluxo de build local está em `scripts/build-windows.ps1`.

## Licença e componentes de terceiros

O projeto declara **GNU General Public License v2.0 ou posterior (GPL-2.0-or-later)**. Consulte o arquivo [LICENSE](LICENSE) para o texto integral.

O núcleo OpenRGB embarcado também é distribuído sob GPL-2.0. O processo de build copia o aviso de licença do OpenRGB para a distribuição. Componentes externos, como LibreHardwareMonitor, PawnIO e o SDK Corsair, mantêm seus próprios termos e condições; a licença do Syntra não substitui as licenças desses componentes.

- [Releases](https://github.com/MorfyLabs/SyntraStudio/releases)
- [Código-fonte](https://github.com/MorfyLabs/SyntraStudio)
- [OpenRGB](https://openrgb.org)
- [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
- [Corsair iCUE SDK](https://github.com/CorsairOfficial/cue-sdk)
- [PawnIO](https://pawnio.eu)
