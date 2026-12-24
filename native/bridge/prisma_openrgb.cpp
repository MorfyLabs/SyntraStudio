/*
 * Prisma RGB — ponte em C para o núcleo do OpenRGB embutido.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "prisma_openrgb.h"

#ifdef _WIN32
#include <windows.h>
#include <timeapi.h>
#include "wmi.h"
#endif

#include <atomic>
#include <cstring>
#include <vector>

#include "CorsairCommanderCoreController.h"
#include "DetectionManager.h"
#include "RGBController.h"
#include "ResourceManager.h"
#include "ResourceManagerCallback.h"

#ifndef PRISMA_OPENRGB_VERSION
#define PRISMA_OPENRGB_VERSION "unknown"
#endif

static std::atomic<uint32_t> g_list_version{0};
static std::atomic<bool>     g_initialized{false};
static std::atomic<bool>     g_detecting{false};

static void on_resource_update(void*, unsigned int reason)
{
    if(reason == RESOURCEMANAGER_UPDATE_REASON_DETECTION_STARTED)
    {
        g_detecting = true;
    }
    if(reason == RESOURCEMANAGER_UPDATE_REASON_DETECTION_COMPLETE)
    {
        g_detecting = false;
    }
    if(reason == RESOURCEMANAGER_UPDATE_REASON_DEVICE_LIST_UPDATED
    || reason == RESOURCEMANAGER_UPDATE_REASON_DETECTION_COMPLETE)
    {
        g_list_version++;
    }
}

static RGBController* controller_at(int index)
{
    if(!g_initialized || index < 0)
    {
        return nullptr;
    }
    std::vector<RGBController*>& list = ResourceManager::get()->GetRGBControllers();
    if((std::size_t)index >= list.size())
    {
        return nullptr;
    }
    return list[index];
}

PRISMA_API int prisma_orgb_abi_version(void)
{
    return PRISMA_ORGB_ABI_VERSION;
}

PRISMA_API const char* prisma_orgb_openrgb_version(void)
{
    return PRISMA_OPENRGB_VERSION;
}

PRISMA_API int prisma_orgb_init(const char* config_dir)
{
    if(g_initialized.exchange(true))
    {
        return 0;
    }
#ifdef _WIN32
    /* como o main() do OpenRGB: temporizador de 1 ms para o ritmo dos comandos USB */
    timeBeginPeriod(1);
    /* WMI (nome da placa-mãe etc.): no OpenRGB.exe isso é um inicializador
       estático; numa DLL precisa ser feito aqui, fora do carregamento. */
    Wmi::init();
#endif
    ResourceManager* rm = ResourceManager::get();
    if(config_dir && config_dir[0])
    {
        rm->SetConfigurationDirectory(filesystem::u8path(config_dir));
    }
    rm->RegisterResourceManagerCallback(on_resource_update, nullptr);
    g_detecting = true;
    /* sem conectar a servidores, com detecção, sem servidor próprio, sem CLI, sem GUI */
    rm->Initialize(false, true, false, false, false);
    return 0;
}

PRISMA_API int prisma_orgb_is_detecting(void)
{
    return g_detecting ? 1 : 0;
}

PRISMA_API int prisma_orgb_detection_percent(void)
{
    return g_initialized ? (int)ResourceManager::get()->GetDetectionPercent() : 0;
}

PRISMA_API void prisma_orgb_wait_detection(void)
{
    if(g_initialized)
    {
        ResourceManager::get()->WaitForInitialization();
        ResourceManager::get()->WaitForDetection();
    }
}

PRISMA_API void prisma_orgb_rescan(void)
{
    if(g_initialized)
    {
        g_detecting = true;
        ResourceManager::get()->RescanDevices();
    }
}

PRISMA_API uint32_t prisma_orgb_list_version(void)
{
    return g_list_version.load();
}

PRISMA_API int prisma_orgb_count(void)
{
    return g_initialized ? (int)ResourceManager::get()->GetRGBControllers().size() : 0;
}

PRISMA_API int prisma_orgb_describe(int index, uint32_t protocol, uint8_t* buf, uint32_t buflen)
{
    /* Mesma serialização que o servidor SDK usa (funções estáticas públicas). */
    RGBController* c = controller_at(index);
    if(!c)
    {
        return -1;
    }
    uint32_t size = sizeof(uint32_t) + RGBController::GetDeviceDescriptionSize(c, protocol);
    if(buf && buflen >= size)
    {
        memcpy(buf, &size, sizeof(size));
        RGBController::GetDeviceDescriptionData(buf + sizeof(size), c, protocol);
    }
    return (int)size;
}

PRISMA_API int prisma_orgb_update_leds(int index, const uint8_t* data, uint32_t len)
{
    RGBController* c = controller_at(index);
    if(!c || !data || len < 6)
    {
        return -1;
    }
    uint16_t n;
    memcpy(&n, data + 4, sizeof(n));
    if(6u + 4u * n > len)
    {
        return -2;
    }
    unsigned int total = c->GetLEDCount();
    for(unsigned int i = 0; i < n && i < total; i++)
    {
        RGBColor color;
        memcpy(&color, data + 6 + 4 * i, sizeof(color));
        c->SetColor(i, color);
    }
    c->UpdateLEDs();
    return 0;
}

PRISMA_API int prisma_orgb_set_custom_mode(int index)
{
    RGBController* c = controller_at(index);
    if(!c)
    {
        return -1;
    }
    c->SetCustomMode();
    return 0;
}

PRISMA_API int prisma_orgb_update_mode(int index, uint32_t protocol, const uint8_t* data, uint32_t len)
{
    RGBController* c = controller_at(index);
    if(!c || !data || len < 8)
    {
        return -1;
    }
    unsigned char* p = const_cast<unsigned char*>(data) + sizeof(uint32_t);
    int32_t mode_idx;
    memcpy(&mode_idx, p, sizeof(mode_idx));
    p += sizeof(mode_idx);
    if(mode_idx < 0 || (unsigned int)mode_idx >= c->GetModeCount())
    {
        return -2;
    }

    mode m;
    if(!RGBController::SetModeDescription(p, len - (uint32_t)(p - data), &m, protocol))
    {
        return -3;
    }

    /* Aplica só os campos ajustáveis, pela API pública (que trava o acesso). */
    unsigned int idx = (unsigned int)mode_idx;
    unsigned int flags = c->GetModeFlags(idx);
    if(flags & MODE_FLAG_HAS_SPEED)
    {
        c->SetModeSpeed(idx, m.speed);
    }
    if(flags & MODE_FLAG_HAS_BRIGHTNESS)
    {
        c->SetModeBrightness(idx, m.brightness);
    }
    if(flags & (MODE_FLAG_HAS_DIRECTION_LR | MODE_FLAG_HAS_DIRECTION_UD | MODE_FLAG_HAS_DIRECTION_HV))
    {
        c->SetModeDirection(idx, m.direction);
    }
    c->SetModeColorMode(idx, m.color_mode);
    if(!m.colors.empty())
    {
        c->SetModeColorsCount(idx, (unsigned int)m.colors.size());
        for(unsigned int i = 0; i < m.colors.size(); i++)
        {
            c->SetModeColor(idx, i, m.colors[i]);
        }
    }
    c->SetActiveMode(mode_idx);   /* já chama UpdateMode() */
    return 0;
}

PRISMA_API int prisma_orgb_save_mode(int index)
{
    RGBController* c = controller_at(index);
    if(!c)
    {
        return -1;
    }
    /* trocar modo e cores vai para a fila do aparelho; gravar antes disso guardaria a luz antiga */
    c->WaitForDeviceUpdate();
    unsigned int flags = c->GetModeFlags(c->GetActiveMode());
    if(flags & MODE_FLAG_MANUAL_SAVE)
    {
        syntra_save_result = 0;      /* quem relê o que gravou (Commander Core XT) diz se conferiu */
        c->SaveMode();
        return syntra_save_result;
    }
    return (flags & MODE_FLAG_AUTOMATIC_SAVE) ? 0 : -2;
}

PRISMA_API int prisma_orgb_resize_zone(int index, int zone, int size)
{
    RGBController* c = controller_at(index);
    if(!c)
    {
        return -1;
    }
    c->ResizeZone(zone, size);
    return 0;
}

PRISMA_API void prisma_orgb_shutdown(void)
{
    if(g_initialized.exchange(false))
    {
        ResourceManager::get()->UnregisterResourceManagerCallback(on_resource_update, nullptr);
        ResourceManager::get()->ServiceShutdown();
        DetectionManager::get()->Cleanup();
#ifdef _WIN32
        timeEndPeriod(1);
#endif
    }
}
