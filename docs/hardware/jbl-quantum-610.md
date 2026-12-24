# JBL Quantum 610 Wireless — protocolo HID

Origem: instalador `JBL_QuantumENGINE_Installer_2.9.4_x64.exe` (SHA-256
`8f96f99649b1228e423c40febd7f3a4721ad65934bf6d3cf0f6b49f186e25f78`), **analisado só de forma estática**: extração com `7z` e
descompilação dos assemblies .NET (`QuantumServer.dll`, `QuantumEngine.dll`) com ILSpy. Nada foi executado. O repositório
guarda só estas notas e a implementação própria: nenhum arquivo, imagem ou código da JBL.

## Aparelho
- Dongle `0ECB:205C` (com cabo aparece como `0ECB:205B`, não usado). Comandos na coleção de usage page `0xFF13`.
- Tudo é Feature Report `[ID][valores]`, preenchido até o tamanho informado pelo Windows.

| Função | Ler | Gravar | Valor |
|---|---|---|---|
| Luz ligada | 0x4A | 0x4B | 0/1 |
| Animação do logo | | 0x4C | grupo (0 = logo), velocidade, nº de quadros |
| Quadro | | 0x4D | grupo, índice, R, G, B, efeito, segmento inicial (0–9) |
| Retorno do microfone | 0x5C | 0x5D | 0–3 |
| Desligar sozinho | 0x75 | 0x75 | 0, 6, 12, 24 (nunca, 30 min, 1 h, 2 h) |
| Bateria | 0x49 | | 0–100 |
| Fone ligado | 0x68 | | 0/1 |
| Microfone mudo / balanço jogo-chat | 0x67 / 0x62 | | sentido não confirmado, não usados |
| Firmware | 0x51 | | 12 bytes: (build, minor, major) × 4 |

Efeitos: 0 respiração, 1 fixa, 2 onda, 3 glitch. Velocidade: 100 = 0,5x, 75 = 1x, 50 = 1,5x, 25 = 2x. Até 10 blocos (quadros).
Ordem para a luz: ligar se estiver desligada, animação, quadros, `0x4B 1`, com 5 ms entre envios.

**Nunca enviar** 0x60 (reset de fábrica), reinício ou firmware (`jbl_proto.WRITE_ALLOWED`).

## Feito pelo computador, não pelo fone
Equalizador, som espacial/DTS, Footstep Booster e redução de ruído rodam no driver de áudio da JBL.

## Ainda não testado no fone real
Inclusive se o fone guarda a luz ao ser desligado (o Syntra reenvia ao reconectar, como o software da JBL).

## Rodinha jogo/voz

Feature `0x62` (só leitura no 610): posição de 0 a 16 (o `QuantumEngine` desenha o controle com `MaxValue = 16`), meio em 8.
No meio voz e jogo ficam em 100%; virando para um lado, o outro abaixa. O usuário viu o valor 8 com a rodinha no meio. Qual
ponta é a voz ainda não foi conferida no fone.
