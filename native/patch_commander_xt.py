"""Patches do driver da Corsair Commander Core XT (aplicados por ``fetch_openrgb.py``).

O OpenRGB 1.1 põe as seis portas RGB de 4 pinos no tipo "QL" e não liga as portas. Fans comuns com adaptador
ficam apagadas assim. Aqui o tipo de cada porta segue o número de LEDs dela, como na escolha manual do iCUE, e
as portas são ligadas e reiniciadas depois da troca. Códigos e sequência conferidos com o driver ``ccxt`` do
projeto OpenLinkHub (GPL-3.0-or-later); só os valores do protocolo foram usados, nenhum código foi copiado.
"""

_DIR = "Controllers/CorsairCommanderCoreController/"
_CPP = _DIR + "CorsairCommanderCoreController.cpp"
_H = _DIR + "CorsairCommanderCoreController.h"
_DRAM = "Controllers/CorsairDRAMController/CorsairDRAMControllerDetect.cpp"
_RGB = _DIR + "RGBController_CorsairCommanderCore.cpp"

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
]
