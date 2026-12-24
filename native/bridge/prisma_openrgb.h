/*
 * Prisma RGB — ponte em C para o núcleo do OpenRGB embutido.
 *
 * Os dados de cada dispositivo são devolvidos no mesmo formato binário do
 * protocolo SDK do OpenRGB (versão 4), para o lado Python reaproveitar o
 * mesmo leitor usado na comunicação por rede.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#pragma once

#include <stdint.h>

#ifdef _WIN32
#define PRISMA_API extern "C" __declspec(dllexport)
#else
#define PRISMA_API extern "C" __attribute__((visibility("default")))
#endif

#define PRISMA_ORGB_ABI_VERSION 1

PRISMA_API int          prisma_orgb_abi_version(void);
PRISMA_API const char*  prisma_orgb_openrgb_version(void);

/* Inicializa o núcleo e começa a detecção em segundo plano. */
PRISMA_API int          prisma_orgb_init(const char* config_dir);
/* 1 enquanto a detecção roda (a lista de dispositivos não deve ser lida). */
PRISMA_API int          prisma_orgb_is_detecting(void);
/* Progresso da detecção (0-100). */
PRISMA_API int          prisma_orgb_detection_percent(void);
/* Bloqueia até a detecção terminar. */
PRISMA_API void         prisma_orgb_wait_detection(void);
/* Refaz a detecção. */
PRISMA_API void         prisma_orgb_rescan(void);
/* Contador que aumenta sempre que a lista de dispositivos muda. */
PRISMA_API uint32_t     prisma_orgb_list_version(void);

PRISMA_API int          prisma_orgb_count(void);
/* Escreve a descrição do dispositivo em buf; retorna o tamanho necessário (ou <0 em erro). */
PRISMA_API int          prisma_orgb_describe(int index, uint32_t protocol, uint8_t* buf, uint32_t buflen);
/* Mesmo corpo do pacote UPDATELEDS: u32 tamanho | u16 n | n * u32 cor (0x00BBGGRR). */
PRISMA_API int          prisma_orgb_update_leds(int index, const uint8_t* data, uint32_t len);
PRISMA_API int          prisma_orgb_set_custom_mode(int index);
/* Mesmo corpo do pacote UPDATEMODE: u32 tamanho | i32 modo | descrição do modo. */
PRISMA_API int          prisma_orgb_update_mode(int index, uint32_t protocol, const uint8_t* data, uint32_t len);
/* Espera o aparelho terminar o que está na fila e grava o modo ativo na memória dele (modos que gravam sozinhos só
   esperam). -2: o modo ativo não pode ser gravado; -3: o aparelho não devolveu o que foi gravado
   (só a Commander Core XT é relida). */
PRISMA_API int          prisma_orgb_save_mode(int index);
PRISMA_API int          prisma_orgb_resize_zone(int index, int zone, int size);

PRISMA_API void         prisma_orgb_shutdown(void);
