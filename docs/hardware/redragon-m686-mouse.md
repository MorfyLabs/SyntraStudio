# Redragon Vampire Elite M686 (tri-mode) — o que se sabe

> **Atualização (10/12/2026):** o usuário enviou o instalador do software do **M686** (`Redragon_M686_RGB_Setup_v3.1_20200403.exe`,
> Inno Setup 5.3.3, SHA-256 `9b124b731437eb51e0c7929af2bd9a280a797a4fe27c58086705cacea5a0647b`; analisado só de forma estática).
> A seção "M686 (software oficial v3.1)" abaixo vale para o M686; as seções do **M720** mais abaixo são de outro mouse
> (`04D9:FC5D`) e ficam só como histórico.

## M686 (software oficial v3.1)
### Confirmado (lido nos arquivos)
- `Cfg.ini`: `VID=0x25A7`, `PID=0xFA35`, `PID2=0xFA34`, `Sensor=0x3325`, título "Redragon M686 RGB", app em `JM01`.
  O `25A7:FA34` está na lista USB do usuário; `3554:FA09` também é do mesmo mouse (confirmado pelo usuário).
- Funções da tela (`Text/en/text.xml`): páginas Main / Advanced / Macro / Lighting; botões (esquerdo, direito, meio, avançar,
  voltar, rolagem, duplo clique, DPI+, DPI-, ciclo de DPI, três cliques, tecla de fogo, liga/desliga RGB, troca de taxa de
  polling, trava de DPI, troca de perfil, combinação de teclas, multimídia, macro); perfis (exportar, importar, renomear);
  bateria; atualização de firmware; aviso "mouse offline, mova ou ligue o mouse"; avançado: duplo clique, sensibilidade,
  rolagem, uma página por rolagem, precisão do ponteiro, **taxa de polling USB**, **brilho**, **efeito de LED**
  (Steady, Respiration, Neon, Streaming, OFF), **efeito do LOGO**, **velocidade** (3–255; menor = mais rápido), **cor
  (predefinida ou valor RGB)**, **efeito do DPI**.
- `Lowerdev.dll` (HID por `hid.dll`): exporta `FindHidDevice`, `OpenHidDevice`, `GetFeature`, `SetFeature`,
  `SetOutputReport`, `GetInputReport`, `GetProductID`, `GetVersionNumber`. O `OemDrv.exe` a carrega com `LoadLibrary` e
  guarda os ponteiros num objeto (`+0x8` OpenHidDevice, `+0xc` SetFeature, `+0x10` GetFeature, `+0x14` função não
  nomeada nas strings analisadas, `+0x18` GetInputReport, `+0x1c` GetVersionNumber).
### Moldura dos relatórios (confirmado por leitura do disassembly de `OemDrv.exe`, nada executado)
- Função de envio `0x440ef0` ("SendCommand"): monta um **Feature Report de 17 bytes**: byte 0 = ID `0x08`; bytes 1–15 = 15
  bytes do comando; byte 16 = **checksum = (0x55 − soma(bytes 0..15)) & 0xFF** (a soma inclui o ID 0x08; função `0x440060`).
  Envia por `SetFeature` da Lowerdev (`HidD_SetFeature`) com até 3 tentativas e pausa de 100 ms.
- **Transporte (confirmado no disassembly)**: o `OemDrv.exe` chama `OpenHidDevice` da Lowerdev duas vezes, com o trecho `vid_XXXX&pid_XXXX`
  (VID/PID do `Cfg.ini`) para casar o caminho do dispositivo:
  - envio: coleção de **página de uso `0xFF02`, uso 2**, acesso de leitura e escrita, aberta com `FILE_FLAG_OVERLAPPED`; os comandos
    saem por `HidD_SetFeature` com o ID `0x08` (17 bytes);
  - resposta: coleção de **página de uso `0xFF01`**, aberta só para leitura; uma thread faz `ReadFile` de **17 bytes** (buffer com ID `0x09`)
    em laço e empurra os 16 bytes de dados numa fila. `0x43f800(cmd, saída)` espera até 50×20 ms um item da fila cujo primeiro byte seja
    o `cmd` (não usa `GetFeature`).
  - evento espontâneo: dado[0] = `0x0A` (o software repassa à janela como mensagem `0x7EB`; dado[5]/[6]/[7] trazem bits e valores de
    botão/DPI/estado; significado **não** confirmado).
- Leitura de memória: resposta com `dado[0]=0x08`, `dado[1]=status` (0 = ok), `dado[5..]` = os bytes lidos. Só o status (byte 1) e o início dos dados (byte 5) são derivados do código (o software
  confere apenas comando e status). **Hipótese:** os bytes 2-4 ecoam endereço alto/baixo e tamanho (o software não os lê); por isso o Syntra
  não os confere e mostra a resposta bruta de 16 bytes. Nada disso foi testado no mouse.
- Versão do firmware (`GetVersionNumber`): o nibble alto escolhe o sensor (0 → PMW3325, 1 → 3335, 2 → 3330).
- Comandos vistos (primeiro byte do comando):
  - `0x02` "SendCMD(nCmdID, bData)" / log "TellDrvStatus": byte 4 = 1, byte 5 = valor (o software avisa 0/1 ao mouse; chamadas
    com 1 e 0). Também existe `SendCMD` com cmd `0x09`, valor 0 (uma chamada; sentido não identificado).
  - `0x07` **WriteEEPROM**: `[07, 00, endereço_alto, endereço_baixo, tamanho, dados(até 10 bytes)…]`, em blocos de 10 bytes,
    relê para conferir ("WriteEEPROM Failed", "nRetry").
  - `0x08` **ReadEEPROM / ReadROM**: comando `[08, 00, endereço_alto, endereço_baixo, tamanho]`; o relatório completo no fio é
    `08 | 08 00 hi lo len 00…00 | chk` (o primeiro `08` é o ID do relatório, o segundo é o comando).
- Endereços de escrita vistos (início → tamanho em bytes): `0xA0` (7), `0x54` (8), `0x58` (2), `0x4C` (6), `0x2C` (8; "DpiX=",
  "DpiY=" nos logs), `0x60`, e outros. **O que cada endereço guarda (modo de luz, brilho, velocidade, cor, DPI, polling) ainda
  não foi decifrado.**
### Pistas do mapa de memória (**Hipótese**, só leitura de código, nada verificado)
- Escritas de configuração em `0xA0` (7 bytes; candidato a modo/brilho/velocidade/R/G/B), `0x54` (8), `0x58` (2), `0x4C` (6), `0x02` (2),
  `0x00` (2); na abertura o software lê `0xA0` (8 bytes) e `0x4C` (1 byte).
- `0x2C + 4·i` fica junto dos logs "DpiX=/DpiY=" (provável tabela de estágios de DPI); `0x60 + 4·i` pode ser a cor de cada estágio
  (`ShowDpiColor=1` no Cfg.ini).
- `Lowerdev.dll`: ainda falta ler `FindHidDevice`/`OpenHidDevice` (qual coleção abre, comprimentos do `HidP_GetCaps`).
### Bloco de luz (**Hipótese**, só leitura de código; rotina do `OemDrv.exe` em `0x40b3f0`–`0x40b7xx`)
- O endereço `0xA0` recebe 7 bytes: `[modo, A, B, C, código do efeito, código de velocidade/brilho, checksum]`, com
  `checksum = (0x55 − soma(bytes 0..5)) & 0xFF` (para o modo 4 a constante é `0x51`). Os bytes 1-3 saem de três campos seguidos da
  configuração em memória (`+0xA94`, `+0xA95`, `+0xA96`), provavelmente a cor R, G, B; os bytes 4 e 5 vêm de tabelas (`0x5CB237`: `00 ff e6
  d2 be aa 96 82 6e 46 28`; `0x5CB243`: `00 19 32 4b 64 7d 96 af c8 e1 ff`) indexadas por dois campos de índice (`+0xA8C`, `+0xA90`).
- Há ramos por modo (0 a 4); alguns **leem o bloco antes** (leitura de 7 bytes em `0xA0`) e outros gravam `0x58` (2 bytes). O mapeamento
  exato modo ↔ efeito (Fixo, Respiração, Neon, Fluxo, Desligado) e brilho ↔ tabela **não** foi confirmado.
- Por isso o Syntra não grava nada: o plano é ler `0xA0` com o mouse num estado conhecido do software oficial, comparar e só então liberar.
### Não decifrado
- O mapa de memória da configuração (qual endereço é luz/DPI/polling/botões) e o formato dos dados dentro dele.
- Se `TellDrvStatus` (cmd 2) precisa ser enviado antes da leitura, e como o mouse sem fio (tri-mode) responde estando desligado.
- O Syntra tem `mouse_proto.py` (só comandos de leitura, sem construtor de escrita), `mouse_hid.py` e, na página do mouse, o painel
  "Diagnóstico do mouse": **Listar interfaces HID** (não envia nada) e **Ler memória do mouse** (só comando `0x08`, com confirmação,
  nunca automático). Nada disso foi testado no mouse real. A gravação (cmd `0x07`) **não existe** no Syntra até o mapa de memória ser
  confirmado pela leitura e o usuário concordar.

## M720 (software "M720-RGB", outro mouse)

Origem: instalador de software enviado pelo usuário ("M720-RGB Gaming Mouse", Inno Setup 5.5.7, SHA-256
`fdfe44f0068e07a7bb502000716393e523fb58ed23e048477d643bc7ad42dfb4`). **Analisado só de forma estática**
(`innoextract`, `strings`, leitura de bytes); nada foi executado.

## Confirmado (lido nos arquivos)
- O pacote tem 185 arquivos: `hid.exe` (bandeja), `ldcfg.exe` (configuração), `HIDApi.dll` (Holtek, `OpenUSB/ReadUSB/WriteUSB`),
  `HidDevice.dll` (assembly .NET), `CheckPidVid.dll`, perfis `RSProfile1-5.pfd` e banco de macros.
- `hid.exe` monta, no código, a estrutura de busca do aparelho com **VID `0x04D9` (Holtek)** e **PID `0xFC5D`**, mais os
  valores `2`, `0x0C` e `0xFFA0` (a ordem/significado dos argumentos de `OpenUSB` não foi confirmada; `0xFFA0` parece ser
  a página de uso do fabricante).

## Formato dos comandos do software M720 (estático, só leitura do código de `hid.exe`)
- `hid.exe` fala com o mouse por `HidDevice_SetFeature`/`HidDevice_GetFeature` (`HidDevice.dll`, `hid_*` da Holtek) com
  **Feature Reports** de 16 bytes (alguns de 64 e um de 1024). Os cabeçalhos montados no código são `02 F3 …` (escrita),
  `02 F2 …` (leitura: o `SetFeature` pede e o `GetFeature` devolve), `02 F1 02 <máscara>` (valores 01/02/04/08/10, parecem
  confirmar/aplicar uma área), `02 F5 …` e `03 F2/F3 …` (blocos maiores). Depois do comando vêm 2 bytes (endereço) e o tamanho
  (01, 02, 04, 06, 07, 0A, 20, 32, C8): parece uma memória de configuração acessada por endereço. **Hipótese**: não foi
  decifrado qual endereço guarda DPI, luz, polling ou botões; nada disso foi testado em mouse.
- Extração: relatórios montados por 44 chamadas em `hid.exe` (script de análise na sessão, não está no repositório).

## O protocolo acima provavelmente NÃO é o do M686 tri-mode
- A lista USB do usuário **não tem 04D9:FC5D** (o ID que este software procura): o mouse dele aparece, se for o caso, como
  `3554:FA09` ou `25A7:FA34`. Este instalador é do "M720-RGB Gaming Mouse"; o M686 tri-mode deve ter outro software e,
  possivelmente, outro protocolo. Próximo passo útil: o instalador do **software do M686 tri-mode** (site da Redragon) ou
  uma captura USB do dongle enquanto o software muda DPI e luz. Antes de qualquer escrita, só leitura no aparelho real.

## Lista USB do usuário (candidatos ao dongle/receptor)
- `3554:FA09` "HID-compliant consumer control device" e `25A7:FA34` "Dispositivo definido pelo fornecedor compatível com HID"
  aparecem na lista USB do usuário e são receptores sem fio de fabricantes comuns em mouses; **não** se sabe qual é o do
  M686 (nenhum dos dois está no instalador analisado: as ocorrências de `3554`/`25A7` nos binários são coincidências de bytes).

## Confirmado pelo usuário (10/12/2026)
- `3554:FA09` e `25A7:FA34` são do mesmo mouse M686 (os dois funcionam nele; o Syntra mostrava dois cards).
- Desligar o mouse não o tira da lista do Windows quando o receptor continua plugado: só o protocolo do mouse diria se
  ele está ligado.

## Hipótese (não verificada)
- O software é da família M720 e o usuário diz que é o do M686: não há prova no pacote de que o dongle 2,4 GHz ou o
  Bluetooth do M686 tri-mode usem o PID `FC5D`. Por isso o Syntra também reconhece o mouse pelo nome ("M686") e lista
  qualquer mouse com o seu VID:PID.

## O que o Syntra faz hoje
- Só **identifica** (Ajustes > Dispositivos > Hardware do PC, `syntra_studio/inventory.py`): lê a lista do Windows.
- **Não** controla a iluminação nem lê/grava o mouse: o protocolo não foi estudado. Próximo passo, se pedido: decompilar
  `HidDevice.dll` (.NET) estaticamente para achar os relatórios de iluminação/DPI, sempre com a confirmação em hardware.

## Bateria (software oficial v3.1)

**Confirmado (estático, 10/12/2026):** a rotina `0x440530` do `OemDrv.exe` envia o comando **4** sem argumentos (`[08] 04 00…`, checksum
0x55−soma como os outros), espera a resposta de comando 4 com status 0 (byte 1) e devolve o **byte 5** da resposta: nível de 0 a 10
(maior que 10 é rejeitado). A tela (`0x40F420`) mostra `nível × 10` com "%" (o nível 0 é desenhado como 1) e a legenda é `tc_msg4`
("Battery") do `Text/en/text.xml`. O Syntra usa isso em `mouse_proto.build_battery/parse_battery` e `mouse_hid.query_battery`
(botão "Ler bateria" e a leitura da memória), só leitura. **Ainda não observado no mouse real.**

> Correção: antes eu afirmei que o v3.1 não tinha "Battery" nem leitura de bateria. Estava errado: o `text.xml` é UTF-16 e minha busca
> era em ASCII. Os eventos 0x0A do mouse (perfil, DPI, reset) realmente não trazem a bateria; ela vem da consulta com o comando 4.
> As interfaces 0xFF03/0xFF04 não são usadas pelo software v3.1.

## Leitura real da memória (10/12/2026, mouse do usuário, só leitura)

**Confirmado** (colada pelo usuário, `Ler do mouse`; 25A7:FA34/FA35 com pares 0xFF02/0xFF01 achados, mouse também lista 3554:FA09 com 0xFF02 de 20 bytes):
- A resposta de leitura é `08 00 <endHi> <endLo> <tamanho> <dados…> <checksum>`: o eco do endereço e do tamanho **existe**.
- A memória 0x00–0xAF responde inteira e todos os 46 blocos têm checksum `0x55 − soma` correto (`mouse_mem.py`, `tests/test_mouse_mem.py` usa a leitura real).
- Bloco de luz em 0xA0 = `00 ff 00 00 13 ff | 44`: 6 bytes + checksum. O checksum bate com a hipótese `[modo, R, G, B, efeito, velocidade]`.

**Hipótese** (só fica confirmada comparando com o software oficial ou o próprio mouse):
- 0x0C + 4i (8 estágios): `0b 0b 00`, `17`, `2f`, `5f`, depois `bd` repetido. Pode ser DPI com (v+1)×100 = 1200/2400/4800/9600 ou (v+1)×50 = 600/1200/2400/4800; `bd` seria preenchimento.
- 0x2C + 4i: cores RGB dos estágios (vermelho, azul, verde, amarelo, laranja, magenta, rosa, verde-claro).
- 0x60 + 4i: botões (`01 01`, `01 02`, `01 04` = esquerdo, direito, meio por máscara de bits; `01 08`, `01 10` = laterais?).
- 0x00/0x02/0x04: provavelmente taxa de polling e afins (`01`, `05`, `01`).

A gravação continua desligada: falta confirmar qual valor corresponde a qual ajuste da tela. Depois disso, o fluxo é o do Ucal (ler, gravar bloco com checksum, reler e comparar).

## Cruzamento com as telas do software oficial (10/12/2026)

Telas enviadas pelo usuário (DPI 1000/2500/4000/8000/16000 com cores vermelho/azul/verde/amarelo/laranja, polling 1000 Hz, bateria 80%,
luz "Streaming" no brilho máximo) comparadas com a leitura real e com o `OemDrv.exe`:

**Corroborado** (bate com a leitura e com o código, nada gravado ainda):
- Sensor do mouse = PMW3335: a tabela DPI→byte do `OemDrv.exe` (0x5CA670/0x5CA8F0, 100 a 16000 de 100 em 100) dá 1000→0x0B, 4000→0x2F,
  8000→0x5F, 16000→0xBD, exatamente os bytes lidos. O byte 0x17 da leitura é 2000 DPI (a tela do software mostra 2500 no estágio 2:
  a memória do mouse não estava com o padrão do software). Cada estágio é `[x, y, flag, 0x55−soma]` em 0x0C+4i (a rotina 0x440BB0 monta assim;
  a flag vale 0 nos valores lidos, inclusive 8000 e 16000).
- Cores dos estágios em 0x2C+4i = `[R, G, B, chk]`: vermelho, azul, verde, amarelo, laranja (0xFF8000) como na tela.
- Rotina de gravação do software (`0x440620`): comando `07 00 <endHi> <endLo> <tam> <dados>` em pedaços de 10 bytes (8 quando o chamador
  pede, para não cortar entradas de 4 bytes), confirmado pelo ACK de comando 7 com status 0 e até 3 tentativas.
- Luz principal em 0xA0 = `[modo, R, G, B, código A, código B, chk]`. Streaming grava modo 0; o código A vem da tabela 0x5CB22B
  (`00 2d 28 23 1e 19 13 0f 0a 05 03`: 0x13 = índice 6, a velocidade da tela) e o código B da tabela 0x5CB243 (`00 19 … ff`: 0xFF = brilho máximo).
  Os modos 1 e 2 do software gravam modo 2 e 1 com o código A da tabela 0x5CB237; o modo 4 grava só o byte 0 (=4) e refaz o checksum com 0x51.
  Qual efeito da tela é cada número ainda não está provado.
- Endereço 0x02 recebe uma contagem de estágios de DPI (0x40B2D4–0x40B32F) e o endereço 0x00 um valor de 1 byte (1, 2 ou 8); o que eles
  significam exatamente (estágios ativos? taxa de polling?) ainda é hipótese.

**Bateria:** ver a seção "Bateria" acima (comando 4, byte 5 da resposta, nível × 10).

## Gravação do DPI no Syntra (implementada, não testada no mouse)

`mouse_proto.build_write` monta `07 00 hi lo len dados` (como a rotina 0x440620). `mouse_mem.allowed` é a lista branca: entradas de DPI
(0x0C+4i, i<5, `[b, b, 0, chk]` com b da tabela do sensor), cores (0x2C+4i) e a contagem em 0x02 (1 a 5). `mouse_hid.write_and_verify`
lê tudo e recusa se algum checksum não confere, calcula só o que mudou, envia bloco a bloco esperando o ACK (comando 7, status 0) e
relê para comparar; se um bloco falha, para e mesmo assim relê para dizer o que ficou. Estágios desligados só são aceitos do último para trás
(o mouse guarda a *quantidade*; que ela signifique "estágios ativos" é hipótese corroborada pelo 0x02=5 da leitura). O ACK de gravação
nunca foi observado: se o mouse responder de outro jeito, o Syntra acusa falha (e relê para mostrar o estado real).

Corroboração de que gravar entradas soltas não é um padrão novo: o software oficial também grava 4 bytes em 0x0C+4i (0x440D32), 4 bytes em
0x2C+4i (0x440B88) e 2 bytes em 0x02 (0x40B32F). Ele espera o ACK por até ~1 s (0x43F800) e reenvia até 3 vezes (0x440620); o Syntra faz o mesmo
(reenvia o mesmo bloco se não houver resposta; status diferente de 0 é recusa e para na hora). Antes de gravar o Syntra lê de novo e só segue
se o mouse continua igual ao que a pessoa viu e confirmou; o botão só vale para o perfil selecionado na hora da leitura.

## DPI em uso e carga (23/12/2026)

- **0x04** (2 bytes, `[estágio a partir de 0, 0x55−valor]`): estágio de DPI em uso. A linha `0x00` da família CompX é
  `[polling, ~, nº de estágios, ~, estágio atual, ~]` (documentação do projeto OpenATK, que o autor diz não ter testado em
  aparelho) e bate com a leitura real do mouse do usuário (`01`, `05`, `01`). O Syntra lê e, pelo botão "Gravar no mouse", grava.
- **Bateria**: o byte seguinte ao nível é tratado como "carregando" quando vale 1. **Não conferido.**
- **Chave ECO**: em ECO os LEDs laterais e o dragão apagam e só a rodinha acende (relato do usuário). Ainda não se sabe
  como ler a posição da chave.

## Gravação além do DPI (23/12/2026, não testada no mouse)

Cruzamento do que saiu do `OemDrv.exe` com o projeto aberto
[OpenMouse-Project/mouse-protocol](https://github.com/OpenMouse-Project/mouse-protocol) (Redragon M991/M719, família CompX):

- Antes de gravar: comando 1 (desafio `17 2a 3d 50`) e comando 2 com dado 1 ("programa conectado").
- `0x00` polling: `01` 1000, `02` 500, `04` 250, `08` 125 Hz.
- `0x4C` modo da luz do DPI: 0 desligada, 1 fixa, 2 respiração (só este par é gravado).
- `0xA0` `[modo, R, G, B, velocidade, brilho, chk]`: modo 0 Fluxo, 1 Respiração, 2 Fixo, 4 Desligado; velocidade nos
  níveis 1-10 (tabela própria do Fluxo), brilho `19 32 … ff`.
- Botões (`0x60 + 4i`) na leitura real: 0 esquerdo, 1 direito, 2 meio, 3 combinação/multimídia, 4 voltar, 6 trocar perfil,
  7 alternar DPI, 8 avançar, 10 DPI+, 11 DPI−. Qual lateral é qual não foi conferido: nada é gravado aqui.

## Botões (24/12/2026, gravação ainda não testada no mouse)

- 8 botões físicos nas vagas `0, 1, 2, 8, 4, 3, 10, 11` (último byte de `K1..K8` no `Cfg.ini`, conferido com a leitura real).
  Vaga = `0x60 + 4·vaga`, registro `[tipo, p1, p2, chk]`. Isto substitui a frase acima de que nada é gravado nos botões.
- Tipos (projeto OpenMouse, Redragon CompX): 0 desativado, 1 clique (01/02/04/08/10), 2 DPI (1 alterna, 2 +, 3 −),
  4 `32 03` três cliques, 5 combinação/multimídia, 6 macro, 7 polling, 8 luz, 9 perfil.
- Combinação/multimídia: conteúdo em `0x100 + 0x20·vaga`. O Syntra só lê; não cria nem apaga.
