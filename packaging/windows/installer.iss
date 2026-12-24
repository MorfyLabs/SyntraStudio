; Instalador do Syntra Studio (Inno Setup 6)
; Compilar: iscc /DAppVersion=1.2.3 packaging\windows\installer.iss
; Instala por usuário (sem pedir administrador), o que também permite a
; atualização automática silenciosa pelo próprio app.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1E9C3A-58B2-4C7D-9A41-2B7D3E5C8F10}
AppName=Syntra Studio
AppVersion={#AppVersion}
AppVerName=Syntra Studio {#AppVersion}
AppPublisher=MorfyLabs
AppPublisherURL=https://github.com/MorfyLabs/SyntraStudio
AppUpdatesURL=https://github.com/MorfyLabs/SyntraStudio/releases
DefaultDirName={localappdata}\Programs\Syntra Studio
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=SyntraStudio-Setup-{#AppVersion}
SetupIconFile=icon.ico
LicenseFile=..\..\LICENSE
UninstallDisplayIcon={app}\SyntraStudio.exe
UninstallDisplayName=Syntra Studio
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Iniciar o Syntra Studio junto com o Windows"; GroupDescription: "Inicialização:"
Name: "rtss"; Description: "Instalar o RivaTuner Statistics Server (overlay de FPS dentro de qualquer jogo; baixado pelo winget, da Guru3D)"; GroupDescription: "Drivers opcionais:"
Name: "pawnio"; Description: "Baixar e instalar o driver PawnIO (necessário para o RGB da memória RAM e de algumas placas-mãe)"; GroupDescription: "Drivers opcionais:"; Flags: unchecked

[InstallDelete]
; remove arquivos da versão anterior para não sobrar DLL velha
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\SyntraStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Syntra Studio"; Filename: "{app}\SyntraStudio.exe"
Name: "{autodesktop}\Syntra Studio"; Filename: "{app}\SyntraStudio.exe"; Tasks: desktopicon

[Registry]
; nome antigo (até a 0.5.4) da inicialização com o Windows. A chave "SyntraStudio" é só um pedido: o app
; (que sempre abre como administrador) troca por uma tarefa agendada com privilégio elevado na primeira abertura
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "PrismaRGB"; Flags: deletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SyntraStudio"; ValueData: """{app}\SyntraStudio.exe"" --minimized"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
; instalação normal: oferece abrir no final
; shellexec: o app pede administrador (sem isso o Windows recusa abrir com o erro 740)
Filename: "{app}\SyntraStudio.exe"; Description: "{cm:LaunchProgram,Syntra Studio}"; Flags: nowait postinstall skipifsilent shellexec
; atualização silenciosa (vinda do próprio app): reabre sozinho
Filename: "{app}\SyntraStudio.exe"; Flags: nowait shellexec; Check: WizardSilent

[Code]
{ Baixa o instalador oficial do PawnIO (github.com/namazso/PawnIO.Setup) e o abre.
  O próprio instalador do PawnIO pede permissão de administrador. Não roda em
  atualizações silenciosas feitas pelo app. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  ErrorCode: Integer;
  SetupPath: String;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('rtss') and not WizardSilent then
  begin
    { o RivaTuner é gratuito mas não pode ser redistribuído: vem do pacote oficial do winget (Guru3D.RTSS) }
    if not ShellExec('runas', 'winget.exe', 'install -e --id Guru3D.RTSS --silent --accept-package-agreements --accept-source-agreements',
                     '', SW_SHOWMINIMIZED, ewWaitUntilTerminated, ErrorCode) then
      MsgBox('Não foi possível instalar o RivaTuner agora. Dá para instalar depois pela tela Overlay do Syntra.', mbInformation, MB_OK);
  end;
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('pawnio') and not WizardSilent then
  begin
    try
      DownloadTemporaryFile('https://github.com/namazso/PawnIO.Setup/releases/latest/download/PawnIO_setup.exe',
        'PawnIO_setup.exe', '', nil);
      SetupPath := ExpandConstant('{tmp}\PawnIO_setup.exe');
      if not ShellExec('runas', SetupPath, '', '', SW_SHOWNORMAL, ewWaitUntilTerminated, ErrorCode) then
        MsgBox('Não foi possível abrir o instalador do PawnIO (código ' + IntToStr(ErrorCode) + ').' + #13#10 +
          'Você pode instalá-lo depois pelo site https://pawnio.eu', mbError, MB_OK);
    except
      MsgBox('Não foi possível baixar o PawnIO: ' + GetExceptionMessage + #13#10 +
        'Você pode instalá-lo depois pelo site https://pawnio.eu', mbError, MB_OK);
    end;
  end;
end;

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM SyntraStudio.exe /F"; Flags: runhidden; RunOnceId: "KillApp"
