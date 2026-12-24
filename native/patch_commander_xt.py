"""Patches do driver da Corsair Commander Core XT (aplicados por ``fetch_openrgb.py``).

O OpenRGB 1.1 põe as seis portas RGB de 4 pinos no tipo "QL" e não liga as portas. Fans comuns com adaptador
ficam apagadas assim. Aqui o tipo de cada porta segue o número de LEDs dela, como na escolha manual do iCUE, e
as portas são ligadas e reiniciadas depois da troca. Códigos e sequência conferidos com o driver ``ccxt`` do
projeto OpenLinkHub (GPL-3.0-or-later); só os valores do protocolo foram usados, nenhum código foi copiado.

Luz guardada (a que acende sem programa aberto): dois arquivos na memória da XT, ``0x6D64`` (entrada RGB) e
``0x6D65`` (portas 1 a 6). O tipo do arquivo é o efeito; os dados são modo de cor, velocidade, variante, cores e
portas. Formato das notas de engenharia reversa do projeto Coreglow (GPL-3.0-or-later), feitas de capturas do
iCUE com firmware 1.4.62; também aqui só os valores do protocolo. Só vai pelo botão, nunca em laço, e é relido.
"""

_DIR = "Controllers/CorsairCommanderCoreController/"
_CPP = _DIR + "CorsairCommanderCoreController.cpp"
_H = _DIR + "CorsairCommanderCoreController.h"
_DRAM = "Controllers/CorsairDRAMController/CorsairDRAMControllerDetect.cpp"
_RGB = _DIR + "RGBController_CorsairCommanderCore.cpp"
_RGB_H = _DIR + "RGBController_CorsairCommanderCore.h"

PATCHES = [
    # um pente some da lista se uma única leitura do barramento falhar: tenta de novo antes de desistir
    (_DRAM, """                if(TestForCorsairDRAMController(buses[bus], addr))
""", """                bool found = TestForCorsairDRAMController(buses[bus], addr);

                for(int retry = 0; retry < 2 && !found; retry++)
                {
                    std::this_thread::sleep_for(10ms);
                    found = TestForCorsairDRAMController(buses[bus], addr);
                }

                if(found)
"""),
    (_H, "    void        SendCommit();\n", """    void        SendCommit();

    /* Syntra: tipo de fan por porta na Commander Core XT */
    int                                                 xt_ports[7] = {-1, -1, -1, -1, -1, -1, -1};
    void        ConfigureXTPorts(const std::vector<zone>& zones);
"""),
    (_CPP, '#include "CorsairDeviceGuard.h"\n', """#include "CorsairDeviceGuard.h"
#include "LogManager.h"

/*---------------------------------------------------------*\\
| Syntra: tipos de fan das portas de 4 pinos da XT          |
\\*---------------------------------------------------------*/
struct XTFanType
{
    unsigned int    leds;
    unsigned char   code;
};

static const XTFanType xt_fan_types[] =
{
    {  4, 0x03 },   /* ML PRO                               */
    {  8, 0x05 },   /* 8 LEDs                               */
    { 10, 0x01 },   /* fita                                 */
    { 12, 0x04 },   /* HD                                   */
    { 16, 0x02 },   /* LL                                   */
    { 34, 0x06 },   /* QL                                   */
};

static XTFanType XTTypeFor(unsigned int leds)
{
    if(leds == 0)
    {
        return { 0, 0x00 };
    }

    for(const XTFanType& type : xt_fan_types)
    {
        if(leds <= type.leds)
        {
            return type;
        }
    }

    return { 34, 0x06 };
}
"""),
    # um aparelho que não responde não pode prender a detecção para sempre
    (_CPP, """                hid_read(dev, buf, packet_size);
""", """                if(hid_read_timeout(dev, buf, packet_size, 1000) <= 0)
                {
                    break;
                }
"""),
    (_CPP, """    SetFanMode(false);
}

std::string CorsairCommanderCoreController::GetFirmwareString()""", """    if(pid == CORSAIR_COMMANDER_CORE_XT_PID)
    {
        /*-------------------------------------------------*\\
        | Syntra: modo por software e portas ligadas; o     |
        | tipo de cada porta vai junto com as cores         |
        \\*-------------------------------------------------*/
        unsigned char software[2]   = {0x01, 0x03};
        unsigned char on[2]         = {0x00, 0x02};
        SendCommand(software, on, 2, NULL);

        for(unsigned char port = 1; port <= CORSAIR_COMMANDER_CORE_NUM_CHANNELS; port++)
        {
            unsigned char init[2]   = {0x14, port};
            unsigned char enable[1] = {0x01};
            SendCommand(init, enable, 1, NULL);
        }

        std::this_thread::sleep_for(500ms);

        LOG_INFO("[Commander Core XT] firmware %s", GetFirmwareString().c_str());
        controller_ready = 1;
        return;
    }

    SetFanMode(false);
}

void CorsairCommanderCoreController::ConfigureXTPorts(const std::vector<zone>& zones)
{
    int wanted[7];

    for(unsigned int i = 0; i < 7; i++)
    {
        unsigned int leds   = (i < zones.size()) ? zones[i].leds_count : 0;
        wanted[i]           = (i == 0) ? (int)leds : (int)XTTypeFor(leds).code;
    }

    if(memcmp(wanted, xt_ports, sizeof(wanted)) == 0)
    {
        return;
    }

    /*-----------------------------------------------------*\\
    | Porta ligada: 01 + tipo. Porta vazia: só 00           |
    \\*-----------------------------------------------------*/
    unsigned char   buf[15];
    unsigned int    pos             = 0;
    unsigned char   endpoint[2]     = {0x1E, 0x00};
    unsigned char   data_type[2]    = {0x0D, 0x00};

    memset(buf, 0x00, sizeof(buf));
    buf[pos++]                      = 0x07;

    if(wanted[0] > 0)
    {
        buf[pos++]                  = 0x01;
        buf[pos++]                  = 0x01;
    }
    else
    {
        buf[pos++]                  = 0x00;
    }

    for(unsigned int i = 1; i < 7; i++)
    {
        if(wanted[i] != 0)
        {
            buf[pos++]              = 0x01;
            buf[pos++]              = (unsigned char)wanted[i];
        }
        else
        {
            buf[pos++]              = 0x00;
        }
    }

    WriteData(endpoint, data_type, buf, sizeof(buf));

    if(wanted[0] > 0)
    {
        SetLedAmount(wanted[0]);
    }

    /*-----------------------------------------------------*\\
    | Religa os LEDs para o tipo novo valer                 |
    \\*-----------------------------------------------------*/
    unsigned char reset[2]          = {0x15, 0x01};
    SendCommand(reset, NULL, 0, NULL);

    memcpy(xt_ports, wanted, sizeof(wanted));

    std::string found;

    /*-----------------------------------------------------*\\
    | Diagnóstico: o que a controladora diz de cada porta   |
    \\*-----------------------------------------------------*/
    unsigned char   status[2]       = {0x20, 0x00};
    unsigned char*  res             = new unsigned char[command_res_size];
    memset(res, 0x00, command_res_size);
    ReadData(status, res);
    for(int i = 0; i < 32 && i < command_res_size; i++)
    {
        char hex[4];
        snprintf(hex, sizeof(hex), "%02x ", res[i]);
        found += hex;
    }
    delete[] res;

    LOG_INFO("[Commander Core XT] portas: entrada RGB=%d LEDs, tipos %d %d %d %d %d %d; estado %s",
             wanted[0], wanted[1], wanted[2], wanted[3], wanted[4], wanted[5], wanted[6], found.c_str());
}

std::string CorsairCommanderCoreController::GetFirmwareString()"""),
    (_CPP, """void CorsairCommanderCoreController::SendCommit()
{
""", """void CorsairCommanderCoreController::SendCommit()
{
    DeviceGuardLock _ = guard_manager_ptr->AwaitExclusiveAccess();

"""),
    # a cor que chegava a menos de 33 ms da anterior era descartada: uma cor fixa podia nunca chegar
    (_CPP, """    if(controller_ready == 1 && ((std::chrono::steady_clock::now() - last_commit_time) > std::chrono::milliseconds(33)))
    {
""", """    std::this_thread::sleep_until(last_commit_time + std::chrono::milliseconds(34));

    DeviceGuardLock _ = guard_manager_ptr->AwaitExclusiveAccess();

    if(controller_ready == 1)
    {
        if(pid == CORSAIR_COMMANDER_CORE_XT_PID)
        {
            ConfigureXTPorts(zones);
        }

"""),
    (_CPP, """        unsigned char* usb_buf  = new unsigned char[packet_len];
""", """        unsigned char* usb_buf  = new unsigned char[packet_len];
        memset(usb_buf, 0x00, packet_len);
"""),
    (_CPP, """                packet_offset += 3 * (34 - zones[zone_idx].leds_count);
""", """                unsigned int port_leds = 34;

                if(pid == CORSAIR_COMMANDER_CORE_XT_PID)
                {
                    port_leds = XTTypeFor(zones[zone_idx].leds_count).leds;
                }

                packet_offset += 3 * (port_leds - zones[zone_idx].leds_count);
"""),
    (_RGB, """        if(zone_idx == 0 && controller->GetPidInt() == CORSAIR_COMMANDER_CORE_XT_PID)
        {
            if(zones[zone_idx].leds_count > 0)
            {
                controller->SetFanMode(true);
                controller->SetLedAmount(zones[zone_idx].leds_count);
            }
            else
            {
                controller->SetFanMode(false);
            }
        }

""", """        /* Syntra: na XT, as portas são configuradas junto com as cores (ConfigureXTPorts) */
"""),
    # ------------------------------------------------ luz guardada na memória da XT
    (_H, "class CorsairCommanderCoreController\n", """/*-----------------------------------------------------*\\
| Syntra: efeitos que a XT toca sozinha (luz guardada)  |
\\*-----------------------------------------------------*/
struct XTStoredEffect
{
    const char*     name;
    unsigned char   type[2];
    unsigned char   color_mode;     /* 08 cores do efeito, 09 cor dada, 0A sorteadas */
    unsigned char   variant;
};

extern const XTStoredEffect xt_stored_effects[];
extern const unsigned int   xt_stored_effect_count;

/* resultado da última gravação: 0 conferida, -3 a releitura não bateu */
extern int syntra_save_result;

class CorsairCommanderCoreController
"""),
    (_H, "    void        SetLedAmount(int led_amount);\n", """    void        SetLedAmount(int led_amount);
    void        StoreLighting(const XTStoredEffect& effect, unsigned int speed, RGBColor color);
"""),
    (_CPP, "void CorsairCommanderCoreController::SetFanMode(bool external_rgb_port)\n", """/*---------------------------------------------------------*\\
| Syntra: luz guardada na memória da XT                     |
\\*---------------------------------------------------------*/
const XTStoredEffect xt_stored_effects[] =
{
    { "Static",                 { 0x7E, 0x20 }, 0x09, 0x00 },
    { "Rainbow",                { 0x02, 0xA4 }, 0x08, 0x00 },
    { "Rainbow Wave",           { 0x4C, 0xB9 }, 0x08, 0x04 },
    { "Spiral Rainbow",         { 0x87, 0xAB }, 0x08, 0x06 },
    { "Color Warp",             { 0x18, 0x00 }, 0x08, 0x04 },
    { "Random Color Shift",     { 0xFA, 0xA5 }, 0x0A, 0x00 },
    { "Random Color Pulse",     { 0x4F, 0xAD }, 0x0A, 0x00 },
    { "Random Color Wave",      { 0xFF, 0x7B }, 0x0A, 0x04 },
    { "Random Arc",             { 0x1B, 0x00 }, 0x0A, 0x06 },
    { "Random Heartbeat",       { 0x1C, 0x00 }, 0x0A, 0x08 },
    { "Random Rain",            { 0x7E, 0xA0 }, 0x0A, 0x01 },
    { "Random Sequential",      { 0x17, 0x00 }, 0x0A, 0x04 },
    { "Random Strobing",        { 0x1A, 0x00 }, 0x0A, 0x00 },
    { "Random Visor",           { 0xC0, 0x90 }, 0x0A, 0x04 },
};

const unsigned int  xt_stored_effect_count  = sizeof(xt_stored_effects) / sizeof(xt_stored_effects[0]);
int                 syntra_save_result      = 0;

static std::string XTHex(const unsigned char* data, unsigned int size)
{
    std::string text;

    for(unsigned int i = 0; i < size; i++)
    {
        char hex[4];
        snprintf(hex, sizeof(hex), "%02x ", data[i]);
        text += hex;
    }

    return text;
}

void CorsairCommanderCoreController::StoreLighting(const XTStoredEffect& effect, unsigned int speed, RGBColor color)
{
    /*-----------------------------------------------------*\\
    | Só a XT tem estes arquivos com este significado       |
    \\*-----------------------------------------------------*/
    syntra_save_result = -3;

    if(pid != CORSAIR_COMMANDER_CORE_XT_PID)
    {
        return;
    }

    DeviceGuardLock _ = guard_manager_ptr->AwaitExclusiveAccess();

    bool all_ok = true;

    for(unsigned int file = 0; file < 2; file++)
    {
        unsigned char   endpoint[2] = {(unsigned char)(0x64 + file), 0x6D};
        unsigned char   type[2]     = {effect.type[0], effect.type[1]};
        unsigned char   buf[16];
        unsigned int    pos         = 0;

        memset(buf, 0x00, sizeof(buf));

        if(effect.color_mode == 0x09)
        {
            buf[pos++]              = 0x09;
            pos                    += 3;
            buf[pos++]              = 0x01;
            buf[pos++]              = 0xFF;
            buf[pos++]              = RGBGetBValue(color);
            buf[pos++]              = RGBGetGValue(color);
            buf[pos++]              = RGBGetRValue(color);
        }
        else
        {
            buf[pos++]              = effect.color_mode;
            buf[pos++]              = (unsigned char)speed;
            buf[pos++]              = effect.variant;
            pos                    += 2;
        }

        if(file == 0)
        {
            buf[pos++]              = 0x01;
            buf[pos++]              = 0x00;
        }
        else
        {
            buf[pos++]              = CORSAIR_COMMANDER_CORE_NUM_CHANNELS;

            for(unsigned char port = 1; port <= CORSAIR_COMMANDER_CORE_NUM_CHANNELS; port++)
            {
                buf[pos++]          = port;
            }
        }

        /*-------------------------------------------------*\\
        | Lê antes: anota o que havia e não regrava igual   |
        \\*-------------------------------------------------*/
        std::vector<unsigned char>  res(command_res_size, 0x00);
        bool                        same = false;

        for(int attempt = 0; attempt < 2 && !same; attempt++)
        {
            unsigned char   open[2]     = {0x0D, 0x00};
            unsigned char   read[2]     = {0x08, 0x00};
            unsigned char   first[1]    = {0x01};
            unsigned char   close[2]    = {0x05, 0x01};

            if(attempt == 1)
            {
                WriteData(endpoint, type, buf, (unsigned short int)pos);
            }

            std::fill(res.begin(), res.end(), 0x00);
            SendCommand(open, endpoint, 2, NULL);
            SendCommand(read, first, 1, res.data());
            SendCommand(close, NULL, 0, NULL);

            same = (memcmp(&res[0], type, 2) == 0) && (memcmp(&res[2], buf, pos) == 0);

            LOG_INFO("[Commander Core XT] luz guardada %02x6d, %s: %s", endpoint[0], attempt ? "depois" : "antes",
                     XTHex(res.data(), 24).c_str());
        }

        all_ok = all_ok && same;
    }

    LOG_INFO("[Commander Core XT] luz guardada: %s, %s", effect.name, all_ok ? "conferida" : "NAO conferiu");
    syntra_save_result = all_ok ? 0 : -3;
}

void CorsairCommanderCoreController::SetFanMode(bool external_rgb_port)
"""),
    (_RGB_H, "    void        DeviceUpdateMode();\n", """    void        DeviceUpdateMode();
    void        DeviceSaveMode();
"""),
    # estes modos só servem para gravar: escolher um deles não muda a luz ao vivo
    (_RGB, "    modes.push_back(Direct);\n", """    modes.push_back(Direct);

    if(controller->GetPidInt() == CORSAIR_COMMANDER_CORE_XT_PID)
    {
        for(unsigned int i = 0; i < xt_stored_effect_count; i++)
        {
            mode Stored;
            Stored.name             = xt_stored_effects[i].name;
            Stored.value            = i + 1;
            Stored.flags            = MODE_FLAG_MANUAL_SAVE;

            if(xt_stored_effects[i].color_mode == 0x09)
            {
                Stored.flags       |= MODE_FLAG_HAS_MODE_SPECIFIC_COLOR;
                Stored.color_mode   = MODE_COLORS_MODE_SPECIFIC;
                Stored.colors_min   = 1;
                Stored.colors_max   = 1;
                Stored.colors.resize(1);
            }
            else
            {
                Stored.flags       |= MODE_FLAG_HAS_SPEED;
                Stored.color_mode   = MODE_COLORS_NONE;
                Stored.speed_min    = 3;
                Stored.speed_max    = 5;
                Stored.speed        = 4;
            }

            modes.push_back(Stored);
        }
    }
"""),
    (_RGB, "void RGBController_CorsairCommanderCore::DeviceUpdateMode()\n", """void RGBController_CorsairCommanderCore::DeviceSaveMode()
{
    const mode& stored = modes[active_mode];

    if(stored.value < 1 || (unsigned int)stored.value > xt_stored_effect_count)
    {
        return;
    }

    controller->StoreLighting(xt_stored_effects[stored.value - 1], stored.speed, stored.colors.empty() ? 0 : stored.colors[0]);
}

void RGBController_CorsairCommanderCore::DeviceUpdateMode()
"""),
]
